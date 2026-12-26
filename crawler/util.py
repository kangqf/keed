"""通用工具：URL 规范化、ID、时间、HTML 转纯文本、关键词匹配。"""
from __future__ import annotations

import hashlib
import html
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# 跟踪参数：去掉后再算 ID，避免同一篇文章因来源不同被当成两篇
_DROP_PARAMS = {
    "fbclid", "gclid", "spm", "ref", "ref_src", "from", "scene", "isappinstalled",
    "chksm", "sessionid", "clicktime", "enterid", "ascene", "devicetype", "version",
    "nettype", "lang", "exportkey", "pass_ticket", "wx_header", "sharer_shareinfo",
    "sharer_shareinfo_first", "subscene", "source", "share_token", "mc_cid", "mc_eid",
}


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    scheme = (parts.scheme or "http").lower()
    if scheme in ("http", "https"):
        scheme = "https"
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if parts.port and parts.port not in (80, 443):
        host = f"{host}:{parts.port}"
    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    query = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _DROP_PARAMS
    ]
    query.sort()
    return urlunsplit((scheme, host, path, urlencode(query), ""))


def make_id(url: str) -> str:
    return hashlib.sha1(normalize_url(url).encode("utf-8")).hexdigest()[:12]


def norm_title(title: str) -> str:
    return re.sub(r"[\W_]+", "", (title or "").lower())


def tz(offset_hours: int = 8) -> timezone:
    return timezone(timedelta(hours=offset_hours))


def now_local(offset_hours: int = 8) -> datetime:
    return datetime.now(tz(offset_hours))


def struct_to_ts(st) -> int | None:
    """feedparser 的 *_parsed 是 UTC struct_time。"""
    if not st:
        return None
    try:
        import calendar
        return int(calendar.timegm(st))
    except Exception:
        return None


def fmt_time(ts: int | None, offset_hours: int = 8) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz(offset_hours)).strftime("%m-%d %H:%M")


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def html_to_text(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = _TAG_RE.sub(" ", s)
    s = html.unescape(s)
    s = _CTRL_RE.sub(" ", s)  # 非法 XML 控制字符（feedparser 宽松模式会原样保留）
    return _WS_RE.sub(" ", s).strip()


def clip(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


class KeywordMatcher:
    """大小写不敏感。英文/数字开头或结尾的词按单词边界匹配；末尾 * 表示前缀匹配。"""

    def __init__(self, keywords):
        self.keywords = [k for k in (keywords or []) if k]
        pats = []
        for kw in self.keywords:
            prefix = kw.endswith("*")
            word = kw[:-1] if prefix else kw
            if not word:
                continue
            p = re.escape(word)
            if word[0].isascii() and word[0].isalnum():
                p = r"(?<![A-Za-z0-9])" + p
            if not prefix and word[-1].isascii() and word[-1].isalnum():
                p = p + r"(?![A-Za-z0-9])"
            pats.append((kw, re.compile(p, re.IGNORECASE)))
        self._pats = pats

    def find(self, text: str) -> str | None:
        if not text:
            return None
        for kw, pat in self._pats:
            if pat.search(text):
                return kw
        return None


def retry_sleep(attempt: int) -> None:
    time.sleep(min(2 ** attempt, 8))
