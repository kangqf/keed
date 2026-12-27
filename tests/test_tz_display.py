"""网页上的更新时间标明是北京时间：首页、每日网页、健康页、精读页的「更新于」后面加「（北京时间）」，
精读页说明标记/关闭时间也是北京时间；JSON 里的 updated 值不变。订阅源页（页面脚本渲染）的断言在 test_sources_page.py。

接缝：每日运行入口 run_daily、精读入口 handle_issue（注入假 HTTP / 假 GitHub 和固定时间），断言输出文件。
"""
from __future__ import annotations

import re
from pathlib import Path

from conftest import FakeHTTP, bj, read_json, rss
from crawler.config import load_config
from crawler.daily import run_daily
from crawler.reading import handle_issue
from test_reading import ENTRY, FakeGitHub, crawl, issue

ROOT = Path(__file__).resolve().parents[1]
FEED_A = "https://blog-a.example.com/feed/"
DEAD = "https://dead.example.com/feed"


def test_site_timezone_is_beijing_so_the_label_is_true():
    # 「（北京时间）」是写死的文字，前提是站点时间按 UTC+8 生成
    assert load_config(ROOT / "config" / "keed.yml")["timezone_offset"] == 8


def test_index_day_and_health_pages_say_updated_time_is_beijing_time(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED_A), ("", "Dead", DEAD)])
    http = FakeHTTP({FEED_A: rss("Blog A", [
        {"title": "Hello", "link": "https://blog-a.example.com/1", "pub": bj(2026, 12, 28, 6)}])})

    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 41))

    docs = data / "docs"
    for page in ("index.html", "day/2026-12-28.html", "health.html"):
        text = (docs / page).read_text(encoding="utf-8")
        assert "更新于 2026-12-28 07:41（北京时间）" in text, page
    # JSON 字段值不变
    assert read_json(docs / "index.json")["updated"] == "2026-12-28 07:41"
    assert read_json(docs / "feed" / "2026-12-28.json")["updated"] == "2026-12-28 07:41"
    assert read_json(docs / "health.json")["updated"] == "2026-12-28 07:41"


def test_reading_page_says_updated_marked_and_closed_times_are_beijing_time(env):
    cfg, data, http, items = crawl(env, [ENTRY])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}", created_at="2026-12-28T02:02:00Z")])
    handle_issue(data, cfg, 42, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))
    gh.close(42, "2026-12-28T13:15:00Z")
    handle_issue(data, cfg, 42, gh=gh, getter=FakeHTTP(), now=bj(2026, 12, 28, 21, 16))

    docs = data / "docs"
    page = (docs / "reading.html").read_text(encoding="utf-8")
    head = page.split('<section id="todo">', 1)[0]
    assert "更新于 2026-12-28 21:16（北京时间）" in head
    assert "标记、关闭时间均为北京时间" in head
    assert "标记于 12-28 10:02" in page and "关闭于 12-28 21:15" in page   # 条目里的时间本身不变
    assert read_json(docs / "reading.json")["updated"] == "2026-12-28 21:16"
    assert read_json(docs / "done.json")["updated"] == "2026-12-28 21:16"
