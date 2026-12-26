"""并发抓取 RSS/Atom，单篇容错（缺日期/坏条目只丢这一篇）。"""
from __future__ import annotations

import re
import ssl
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

import feedparser
import requests
from requests.adapters import HTTPAdapter

from .sources import Feed
from .util import html_to_text, struct_to_ts

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36 keed-rss/1.0 (+https://github.com/kangqf/keed)")


@dataclass
class RawEntry:
    title: str
    link: str
    ts: int | None
    summary: str          # 纯文本摘要
    content_html: str     # content:encoded 等全文（可能为空）
    text_len: int         # 摘要/正文纯文本长度（取较大者）


@dataclass
class FeedResult:
    feed: Feed
    ok: bool
    error: str = ""
    title: str = ""
    entries: list[RawEntry] = field(default_factory=list)


Getter = Callable[[str, dict], bytes]


class _TLS12Adapter(HTTPAdapter):
    """把 TLS 最高版本限制在 1.2。阿里云 WAF 等会按 TLS 指纹拦截 Python 默认的 TLS 1.3 握手，
    返回 JS 挑战页（例如 FreeBuf）；同样的请求走 TLS 1.2 就能拿到 RSS。"""

    def init_poolmanager(self, *args, **kwargs):
        ctx = ssl.create_default_context()
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        kwargs["ssl_context"] = ctx
        return super().init_poolmanager(*args, **kwargs)


FEED_ACCEPT = "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.8"
PAGE_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"


def _download(session, url: str, f: dict, accept: str = FEED_ACCEPT) -> bytes:
    start = time.monotonic()
    with session.get(
        url,
        headers={"User-Agent": UA, "Accept": accept},
        timeout=(f["connect_timeout"], f["read_timeout"]),
        stream=True,
    ) as r:
        r.raise_for_status()
        buf = bytearray()
        for chunk in r.iter_content(64 * 1024):
            buf += chunk
            if len(buf) > f["max_feed_bytes"]:
                raise ValueError(f"feed 超过 {f['max_feed_bytes'] // 1_000_000}MB")
            if time.monotonic() - start > f["total_timeout"]:
                raise TimeoutError(f"下载超过 {f['total_timeout']} 秒")
        return bytes(buf)


def http_get(url: str, cfg: dict) -> bytes:
    f = cfg["fetch"]
    data = _download(requests, url, f)
    if looks_like_html(data):
        # 拿到的是 HTML：可能是 WAF 挑战页，用 TLS 1.2 重试一次；仍是 HTML 就原样返回，由解析阶段报错
        with requests.Session() as s:
            s.mount("https://", _TLS12Adapter())
            try:
                retry = _download(s, url, f)
            except Exception:  # noqa: BLE001
                return data
        if not looks_like_html(retry):
            return retry
    return data


def http_get_page(url: str, cfg: dict) -> bytes:
    """抓原网页（精读回退用）。被拒绝（HTTP 4xx/5xx）时用 TLS 1.2 再试一次（阿里云 WAF 等按 TLS 指纹拦截）。"""
    f = cfg["fetch"]
    try:
        return _download(requests, url, f, PAGE_ACCEPT)
    except requests.HTTPError:
        with requests.Session() as s:
            s.mount("https://", _TLS12Adapter())
            return _download(s, url, f, PAGE_ACCEPT)


IMAGE_ACCEPT = "image/webp,image/png,image/jpeg,image/gif,image/*;q=0.8"
IMAGE_MAX_BYTES = 5 * 1024 * 1024      # 原图上限：超过的不转换（精读调用 http_get_image 时显式传入）
ImageGetter = Callable[[str, dict, dict, int], "tuple[str, bytes]"]


def http_get_image(url: str, cfg: dict, headers: dict, max_bytes: int) -> tuple[str, bytes]:
    """下载一张图片（精读用）。返回 (Content-Type, 原始字节)；HTTP 错误抛 requests.HTTPError。

    连接/读取超时用 cfg.fetch 里的设置，总时长不超过 total_timeout。最多读 max_bytes + 1 字节就停：
    调用方看到长度超过 max_bytes 即可判定"原图过大"，不必把整张大图下完。"""
    f = cfg["fetch"]
    start = time.monotonic()
    h = {"User-Agent": UA, "Accept": IMAGE_ACCEPT, **headers}
    with requests.get(url, headers=h, timeout=(f["connect_timeout"], f["read_timeout"]), stream=True) as r:
        r.raise_for_status()
        ctype = r.headers.get("Content-Type", "")
        buf = bytearray()
        for chunk in r.iter_content(64 * 1024):
            buf += chunk
            if len(buf) > max_bytes:
                break
            if time.monotonic() - start > f["total_timeout"]:
                raise TimeoutError(f"下载超过 {f['total_timeout']} 秒")
        return ctype, bytes(buf)


_HTML_RE = re.compile(rb"^\s*(?:<!--.*?-->\s*)*<(?:!doctype\s+html|html[\s>])", re.I | re.S)


def looks_like_html(data: bytes) -> bool:
    return bool(_HTML_RE.match(data.lstrip(b"\xef\xbb\xbf")[:4096]))


def parse_feed(data: bytes, sanitize: bool = True) -> tuple[str, list[RawEntry]]:
    """sanitize=False 时保留正文 HTML 的全部属性（feedparser 的清洗会删掉 data-src、srcset 等图片属性）。
    只给精读用：正文随后只经 html_to_paras 转成纯文本段落，不会原样输出到网页。"""
    d = feedparser.parse(data, sanitize_html=sanitize)
    if not d.entries and (not d.get("version") or d.bozo):
        # 绝大多数是源已失效、被重定向到首页或 WAF 挑战页，返回的是 HTML
        if looks_like_html(data):
            raise ValueError("返回的是 HTML 页面，不是 RSS/Atom（源可能已失效或被 WAF 拦截）")
        if d.bozo:
            raise ValueError(f"XML 解析失败: {type(d.bozo_exception).__name__}: {d.bozo_exception}")
        raise ValueError("不是 RSS/Atom feed")
    title = (d.feed.get("title") or "").strip()
    out: list[RawEntry] = []
    for e in d.entries:
        try:
            link = (e.get("link") or "").strip()
            etitle = html_to_text(e.get("title") or "").strip()
            if not link or not etitle:
                continue
            ts = None
            for k in ("published_parsed", "updated_parsed", "created_parsed"):
                if dict.get(e, k):  # 绕开 feedparser 的 updated→published 兼容映射（会刷 DeprecationWarning）
                    ts = struct_to_ts(dict.get(e, k))
                    break
            summary_html = e.get("summary") or ""
            content_html = ""
            for c in e.get("content") or []:
                v = c.get("value") or ""
                if len(v) > len(content_html):
                    content_html = v
            summary = html_to_text(summary_html)
            text_len = max(len(summary), len(html_to_text(content_html)) if content_html else 0)
            out.append(RawEntry(etitle, link, ts, summary, content_html, text_len))
        except Exception:  # 单篇坏数据不影响整个源
            continue
    return title, out


def fetch_one(feed: Feed, cfg: dict, getter: Getter) -> FeedResult:
    try:
        data = getter(feed.url, cfg)
        title, entries = parse_feed(data)
        del data
        # 每日抓取只用到摘要前 200 字和长度；丢掉全文、截短摘要，2400 个源同时驻留时内存可控
        for e in entries:
            e.content_html = ""
            e.summary = e.summary[:400]
        return FeedResult(feed, True, title=feed.title or title, entries=entries)
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        return FeedResult(feed, False, error=msg[:200], title=feed.title)


def fetch_all(feeds: list[Feed], cfg: dict, getter: Getter = http_get) -> list[FeedResult]:
    results: list[FeedResult] = []
    with ThreadPoolExecutor(max_workers=cfg["fetch"]["workers"]) as ex:
        futs = [ex.submit(fetch_one, f, cfg, getter) for f in feeds]
        for fut in as_completed(futs):
            results.append(fut.result())
    return results
