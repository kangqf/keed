"""并发抓取 RSS/Atom，单篇容错（缺日期/坏条目只丢这一篇）。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

import feedparser
import requests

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


def http_get(url: str, cfg: dict) -> bytes:
    f = cfg["fetch"]
    with requests.get(
        url,
        headers={"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.8"},
        timeout=(f["connect_timeout"], f["read_timeout"]),
        stream=True,
    ) as r:
        r.raise_for_status()
        buf = bytearray()
        for chunk in r.iter_content(64 * 1024):
            buf += chunk
            if len(buf) > f["max_feed_bytes"]:
                raise ValueError("feed too large")
        return bytes(buf)


def parse_feed(data: bytes) -> tuple[str, list[RawEntry]]:
    d = feedparser.parse(data)
    if d.bozo and not d.entries:
        raise ValueError(f"parse error: {type(d.bozo_exception).__name__}")
    title = (d.feed.get("title") or "").strip()
    out: list[RawEntry] = []
    for e in d.entries:
        try:
            link = (e.get("link") or "").strip()
            etitle = html_to_text(e.get("title") or "").strip()
            if not link or not etitle:
                continue
            ts = struct_to_ts(e.get("published_parsed") or e.get("updated_parsed") or e.get("created_parsed"))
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
