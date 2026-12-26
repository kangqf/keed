"""抓取端测试接缝：每日运行入口 run_daily，注入假的 HTTP 获取函数和固定时间。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from crawler.config import load_config

BJ = timezone(timedelta(hours=8))


def bj(y, m, d, hh=7, mm=30) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=BJ)


def rss(title: str, entries: list[dict]) -> bytes:
    """生成 RSS 2.0（字段与真实 WordPress/常见博客 feed 一致：pubDate 为 RFC 822）。"""
    items = []
    for e in entries:
        parts = [f"<title>{escape(e['title'])}</title>", f"<link>{escape(e['link'])}</link>"]
        if e.get("pub") is not None:
            parts.append(f"<pubDate>{format_datetime(e['pub'])}</pubDate>")
        if e.get("desc"):
            parts.append(f"<description>{escape(e['desc'])}</description>")
        items.append("<item>" + "".join(parts) + "</item>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f"<title>{escape(title)}</title><link>https://example.com/</link><description>x</description>"
        + "".join(items)
        + "</channel></rss>"
    ).encode("utf-8")


class FakeHTTP:
    """按 URL 返回 fixture；未登记的 URL 抛出与 requests 相同类型的 HTTPError。"""

    def __init__(self, routes: dict[str, bytes] | None = None):
        self.routes = dict(routes or {})
        self.calls: list[str] = []

    def __call__(self, url: str, cfg: dict) -> bytes:
        import requests

        self.calls.append(url)
        if url not in self.routes:
            raise requests.HTTPError(f"404 Client Error: Not Found for url: {url}")
        return self.routes[url]


def write_opml(path: Path, feeds: list[tuple[str, str, str]]) -> None:
    """feeds: [(group, title, xmlUrl)]，group 为空表示不分组。"""
    by_group: dict[str, list[str]] = {}
    for group, title, url in feeds:
        line = f'<outline type="rss" text="{escape(title)}" title="{escape(title)}" xmlUrl="{escape(url)}"/>'
        by_group.setdefault(group, []).append(line)
    body = []
    for group, lines in by_group.items():
        if group:
            body.append(f'<outline text="{escape(group)}" title="{escape(group)}">' + "".join(lines) + "</outline>")
        else:
            body.extend(lines)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?><opml version="2.0"><head><title>t</title></head><body>'
        + "".join(body) + "</body></opml>",
        encoding="utf-8",
    )


@pytest.fixture
def env(tmp_path):
    """返回 (cfg, data_dir, set_feeds)。cfg 基于仓库里的 keed.yml，只把订阅源换成临时 OPML。"""
    root = tmp_path / "repo"
    data = tmp_path / "data"
    cfg = load_config()
    cfg["_root"] = str(root)
    cfg["sources"] = [{"name": "CustomRSS", "file": "config/rss/CustomRSS.opml"}]
    cfg["fetch"]["workers"] = 4

    def set_feeds(feeds):
        write_opml(root / "config/rss/CustomRSS.opml", feeds)

    return cfg, data, set_feeds


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))
