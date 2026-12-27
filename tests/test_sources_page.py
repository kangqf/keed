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


# ---------------------------------------------------------------- sources.json

FEED_P = "https://plain.example.com/rss.xml"            # 未分组、抓取失败
FEED_BLK = "https://blocked.example.com/rss"            # blocked_feeds.txt 屏蔽（按规范化 URL 精确匹配）
FEED_M1 = "https://m1.example.com/atom.xml"
FEED_M2 = "https://m2.example.com/feed"
FEED_IT = "https://italia.example.com/feed"             # keed.yml exclude_groups: Italiano
FEED_X = "https://x.example.com/feed"                   # blocked_groups.txt 屏蔽整组


def opml(outlines: str) -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?><opml version="2.0"><head><title>t</title></head>'
            f"<body>{outlines}</body></opml>")


def o(title: str, url: str, extra: str = "") -> str:
    return f'<outline type="rss" text="{title}" title="{title}" xmlUrl="{html.escape(url)}"{extra}/>'


def g(name: str, *children: str) -> str:
    return f'<outline text="{name}" title="{name}">{"".join(children)}</outline>'


def day_file(docs: Path, day: str, items: list[tuple[str, str]]) -> None:
    """预置某天的列表：items = [(id, feed)]。"""
    p = docs / "feed" / f"{day}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"v": 1, "date": day, "updated": f"{day} 07:30", "count": len(items),
                             "items": [{"id": i, "title": i, "url": f"https://x/{i}", "feed": f} for i, f in items]}),
                 encoding="utf-8")


@pytest.fixture
def sources_env(env):
    """两个合集、分组、keedCategory、两种屏蔽、预置 8 天列表和精读列表；返回 (cfg, data)。"""
    cfg, data, _ = env
    root = Path(cfg["_root"])
    (root / "config/rss").mkdir(parents=True, exist_ok=True)
    (root / "config/rss/CustomRSS.opml").write_text(opml(
        o("Blog A", FEED_A, ' keedCategory="vuln" keedIssue="7"') + o("Plain", FEED_P) + o("Blocked", FEED_BLK)),
        encoding="utf-8")
    (root / "config/rss/Big.opml").write_text(opml(
        g("Misc", o("M1", FEED_M1), o("M2", FEED_M2), o("Blog A again", "http://www.blog-a.example.com/feed")) +
        g("Italiano", o("IT", FEED_IT)) + g("Blogs", o("X", FEED_X))), encoding="utf-8")
    cfg["sources"] = [{"name": "CustomRSS", "file": "config/rss/CustomRSS.opml"},
                      {"name": "Big", "file": "config/rss/Big.opml"}]
    (root / "config/blocked_feeds.txt").write_text(
        "# 机器维护：feed- 命令写入\n"
        "http://www.blocked.example.com/rss/  # #12\n"
        "https://blog-a.example.com  # #99   （只是前缀，不能误伤 Blog A）\n", encoding="utf-8")
    (root / "config/blocked_groups.txt").write_text("# 注释\n\nBig/Blogs # #13\n", encoding="utf-8")

    docs = data / "docs"
    for d in range(20, 28):   # 12-20 … 12-27 每天 Blog A 一篇；只有最近 7 份（含今天）计入近 7 天
        day_file(docs, f"2026-12-{d}", [(f"a000000000{d}", FEED_A)])
    day_file(docs, "2026-12-27", [("a00000000027", FEED_A), ("b00000000027", FEED_M2)])
    # 精读：a…20（12-20 的列表里，Blog A）、c…（列表里没有，全文 JSON 带 feed=M1）、d…（哪里都查不到）；
    # 已读：a…21（Blog A）
    (docs / "reading.json").write_text(json.dumps({"v": 1, "items": [
        {"id": "a00000000020"}, {"id": "c00000000001"}, {"id": "d00000000001"}]}), encoding="utf-8")
    (docs / "done.json").write_text(json.dumps({"v": 1, "items": [{"id": "a00000000021"}]}), encoding="utf-8")
    (docs / "a").mkdir(parents=True, exist_ok=True)
    (docs / "a" / "c00000000001.json").write_text(json.dumps({"v": 1, "id": "c00000000001", "feed": FEED_M1}),
                                                   encoding="utf-8")
    (docs / "a" / "d00000000001.json").write_text(json.dumps({"v": 1, "id": "d00000000001"}), encoding="utf-8")

    http = FakeHTTP({
        FEED_A: rss("Blog A", [{"title": "A today 1", "link": "https://blog-a.example.com/t1", "pub": bj(2026, 12, 28, 6)},
                               {"title": "A today 2", "link": "https://blog-a.example.com/t2", "pub": bj(2026, 12, 28, 5)}]),
        FEED_M1: rss("M1", []), FEED_M2: rss("M2", []), FEED_X: rss("X", []), FEED_BLK: rss("B", []),
    })
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 41))
    return cfg, data


def test_sources_json_lists_every_feed_with_counts_status_and_block_state(sources_env):
    _, data = sources_env
    src = read_json(data / "docs" / "sources.json")
    assert src["v"] == 1 and src["updated"] == "2026-12-28 07:41"
    assert src["week_from"] == "2026-12-22"
    by_url = {f["url"]: f for f in src["feeds"]}
    # 规范化 URL 相同的只列一次（以先出现的合集为准），被屏蔽的也列出来
    assert [f["url"] for f in src["feeds"]] == [FEED_A, FEED_P, FEED_BLK, FEED_M1, FEED_M2, FEED_IT, FEED_X]

    assert by_url[FEED_A] == {"url": FEED_A, "title": "Blog A", "collection": "CustomRSS", "group": "",
                              "pin": "vuln", "week": 8, "read": 2, "status": "ok", "blocked": None}
    assert "pin" not in by_url[FEED_P]
    assert "404" in by_url[FEED_P]["status"]   # 失败原因原样带出
    assert (by_url[FEED_P]["week"], by_url[FEED_P]["read"], by_url[FEED_P]["blocked"]) == (0, 0, None)
    assert by_url[FEED_M1]["read"] == 1 and by_url[FEED_M1]["group"] == "Misc"
    assert by_url[FEED_M2]["week"] == 1
    assert by_url[FEED_BLK]["blocked"] == {"by": "feed", "issue": 12}
    assert by_url[FEED_X]["blocked"] == {"by": "group", "issue": 13}
    assert by_url[FEED_IT]["blocked"] == {"by": "group", "issue": None}   # keed.yml 里的排除分组，没有 issue
    assert by_url[FEED_IT]["status"] is None                                # 没有抓取

    assert src["blocked_groups"] == [
        {"collection": "Big", "group": "Italiano", "issue": None, "feeds": 1},
        {"collection": "Big", "group": "Blogs", "issue": 13, "feeds": 1},
    ]


def test_missing_block_list_files_mean_nothing_is_blocked(env):
    cfg, data, set_feeds = env
    set_feeds([("Misc", "Blog A", FEED_A)])
    assert not (Path(cfg["_root"]) / "config/blocked_feeds.txt").exists()

    run_daily(data, cfg, getter=FakeHTTP({FEED_A: rss("Blog A", [])}), now=bj(2026, 12, 28, 7, 41))

    src = read_json(data / "docs" / "sources.json")
    assert [(f["url"], f["blocked"], f["status"]) for f in src["feeds"]] == [(FEED_A, None, "ok")]
    assert src["blocked_groups"] == []
