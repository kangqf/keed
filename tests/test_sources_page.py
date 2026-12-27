"""订阅源管理页（票 18）：docs/sources.json + docs/sources.html，以及每日网页 🚫、健康页「移除」链接。

测试接缝：每日运行入口 run_daily（注入假的 HTTP 获取函数和固定时间），断言输出文件；
页面脚本用 node 在最小的假 DOM 上执行（没有 node 时跳过），断言过滤、排序、分批渲染和按钮生成的 URL。
issue 标题格式以票 17 为准：`feed+: <url> [分类id]`、`feed-: <url>`、`group-: <合集>/<分组>`，都带 labels=feed。
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from crawler.daily import run_daily

from conftest import FakeHTTP, bj, read_json, rss

NEW_ISSUE = "https://github.com/kangqf/keed/issues/new"
FEED_A = "https://blog-a.example.com/feed/"
DEAD = "https://dead.example.com/feed?x=1&y=2"


def issue_query(url: str) -> dict:
    """解析新建 issue 链接：返回 {"labels": ..., "title": ...}（URL 解码后）。"""
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == NEW_ISSUE
    q = parse_qs(parts.query, keep_blank_values=True)
    assert sorted(q) == ["labels", "title"], url
    return {k: v[0] for k, v in q.items()}


def hrefs(page: str) -> list[str]:
    return [html.unescape(h) for h in re.findall(r'href="([^"]*)"', page)]


def test_day_page_has_block_link_next_to_source_and_health_page_has_remove_link(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED_A), ("", "Dead", DEAD)])
    http = FakeHTTP({FEED_A: rss("Blog A", [
        {"title": "Hello", "link": "https://blog-a.example.com/1", "pub": bj(2026, 12, 28, 6)}])})

    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 41))

    docs = data / "docs"
    day = (docs / "day" / "2026-12-28.html").read_text(encoding="utf-8")
    block = [h for h in hrefs(day) if "labels=feed" in h]
    assert [issue_query(h) for h in block] == [{"labels": "feed", "title": f"feed-: {FEED_A}"}]
    assert "🚫" in day

    health = (docs / "health.html").read_text(encoding="utf-8")
    remove = [h for h in hrefs(health) if "labels=feed" in h]
    assert [issue_query(h) for h in remove] == [{"labels": "feed", "title": f"feed-: {DEAD}"}]
    assert "移除" in health
    # 编码正确：地址里的 & ? 不会把查询串拆开
    assert "feed-%3A%20https%3A%2F%2Fdead.example.com%2Ffeed%3Fx%3D1%26y%3D2" in remove[0]

    assert 'href="sources.html"' in (docs / "index.html").read_text(encoding="utf-8")
