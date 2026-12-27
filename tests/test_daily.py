"""每日运行入口的行为测试（票 01：输出契约、同日合并、去重记录）。"""
from __future__ import annotations

from pathlib import Path

from crawler.daily import run_daily

from conftest import FakeHTTP, bj, read_json, rss

FEED_A = "https://blog-a.example.com/feed/"
FEED_B = "https://blog-b.example.com/rss.xml"


def test_first_run_writes_day_list_index_page_and_seen(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED_A), ("", "Blog B", FEED_B), ("", "Dead", "https://dead.example.com/feed")])
    http = FakeHTTP({
        FEED_A: rss("Blog A", [
            {"title": "Exploiting a pre-auth RCE in FooCMS", "link": "https://blog-a.example.com/p/1",
             "pub": bj(2026, 12, 27, 18, 30), "desc": "We found a bug."},
        ]),
        FEED_B: rss("Blog B", [
            {"title": "周末随笔", "link": "https://blog-b.example.com/2",
             "pub": bj(2026, 12, 28, 6, 0), "desc": "随便写写"},
        ]),
    })

    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 41))

    docs = data / "docs"
    day = read_json(docs / "feed" / "2026-12-28.json")
    assert day["v"] == 1
    assert day["date"] == "2026-12-28"
    assert day["updated"] == "2026-12-28 07:41"
    assert day["count"] == 2
    assert day["stats"] == {"feeds": 3, "ok": 2, "failed": 1, "new": 2}
    assert [c["id"] for c in day["categories"]] == [
        "vuln", "web", "redteam", "binary", "mobile", "threat", "cloud", "misc", "vendor", "agent", "people", "zh", "personal", "feedly", "media"]
    assert day["categories"][0] == {"id": "vuln", "name": "漏洞与利用", "section": "security"}
    # 大类：安全资讯（8 个分类）、大模型与 Agent（4 个）、个人资讯（1 个）、feedly（2 个）
    assert [(s["id"], s["name"], len(s["categories"])) for s in day["sections"]] == [
        ("security", "安全资讯", 8), ("llm", "大模型与 Agent", 4), ("personal", "个人资讯", 1), ("feedly", "feedly", 2)]

    # 命中 highlight 的排在最前
    first = day["items"][0]
    assert first["title"] == "Exploiting a pre-auth RCE in FooCMS"
    assert first["url"] == "https://blog-a.example.com/p/1"
    assert first["source"] == "Blog A"
    assert first["feed"] == FEED_A
    assert first["group"] == ""
    assert first["collection"] == "CustomRSS"
    assert first["ts"] == 1798367400          # 2026-12-27 18:30 +08:00
    assert first["time"] == "12-27 18:30"
    assert first["hot"] is True
    assert first["hot_kw"] in ("pre-auth", "RCE")
    assert first["category"] == "vuln"
    assert first["abstract"] == "We found a bug."
    assert first["len"] == len("We found a bug.")
    assert len(first["id"]) == 12 and all(ch in "0123456789abcdef" for ch in first["id"])
    second = day["items"][1]
    assert second["hot"] is False and "hot_kw" not in second

    idx = read_json(docs / "index.json")
    assert idx == {
        "v": 1,
        "updated": "2026-12-28 07:41",
        "site": "https://kangqingfei.cn/keed",
        "repo": "kangqf/keed",
        "sections": day["sections"],
        "categories": day["categories"],
        "days": [{"date": "2026-12-28", "count": 2}],
    }

    assert (docs / ".nojekyll").exists()
    page = (docs / "day" / "2026-12-28.html").read_text(encoding="utf-8")
    assert "Exploiting a pre-auth RCE in FooCMS" in page
    assert "https://github.com/kangqf/keed/issues/new?labels=read&amp;title=read%3A%20" + first["id"] in page
    assert "day/2026-12-28.html" in (docs / "index.html").read_text(encoding="utf-8")

    seen_lines = (data / "state" / "seen.tsv").read_text(encoding="utf-8").splitlines()
    assert sorted(seen_lines) == sorted(f"{it['id']}\t2026-12-28" for it in day["items"])


def test_same_day_rerun_merges_with_existing_list_by_id(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED_A)])
    p1 = {"title": "First post", "link": "https://blog-a.example.com/p/1", "pub": bj(2026, 12, 28, 6, 0)}
    p2 = {"title": "Second post", "link": "https://blog-a.example.com/p/2", "pub": bj(2026, 12, 28, 10, 0)}

    run_daily(data, cfg, getter=FakeHTTP({FEED_A: rss("Blog A", [p1])}), now=bj(2026, 12, 28, 7, 30))
    # 中午重跑：feed 已经滚动，p1 不在里面了，只有 p2
    run_daily(data, cfg, getter=FakeHTTP({FEED_A: rss("Blog A", [p2])}), now=bj(2026, 12, 28, 12, 0))

    day = read_json(data / "docs" / "feed" / "2026-12-28.json")
    assert sorted(it["title"] for it in day["items"]) == ["First post", "Second post"]
    assert day["count"] == 2
    assert day["updated"] == "2026-12-28 12:00"
    assert day["stats"]["new"] == 2
    assert read_json(data / "docs" / "index.json")["days"] == [{"date": "2026-12-28", "count": 2}]
    page = (data / "docs" / "day" / "2026-12-28.html").read_text(encoding="utf-8")
    assert "First post" in page and "Second post" in page


def test_next_run_skips_articles_already_recorded_in_seen(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED_A)])
    p1 = {"title": "Old post", "link": "https://blog-a.example.com/p/1", "pub": bj(2026, 12, 27, 20, 0)}
    p3 = {"title": "New post", "link": "https://blog-a.example.com/p/3", "pub": bj(2026, 12, 28, 21, 0)}

    run_daily(data, cfg, getter=FakeHTTP({FEED_A: rss("Blog A", [p1])}), now=bj(2026, 12, 28, 7, 30))
    # 第二天 p1 仍在 72 小时窗口内、仍在 feed 里
    run_daily(data, cfg, getter=FakeHTTP({FEED_A: rss("Blog A", [p3, p1])}), now=bj(2026, 12, 29, 7, 30))

    d28 = read_json(data / "docs" / "feed" / "2026-12-28.json")
    d29 = read_json(data / "docs" / "feed" / "2026-12-29.json")
    assert [it["title"] for it in d28["items"]] == ["Old post"]
    assert [it["title"] for it in d29["items"]] == ["New post"]
    assert d29["stats"]["new"] == 1
    assert read_json(data / "docs" / "index.json")["days"] == [
        {"date": "2026-12-29", "count": 1}, {"date": "2026-12-28", "count": 1}]
    seen = dict(line.split("\t") for line in (data / "state" / "seen.tsv").read_text(encoding="utf-8").splitlines())
    assert seen == {d28["items"][0]["id"]: "2026-12-28", d29["items"][0]["id"]: "2026-12-29"}


def test_disabled_collections_are_not_fetched(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED_A)])
    from conftest import write_opml
    write_opml(Path(cfg["_root"]) / "config/rss/Other.opml", [("Misc", "Blog B", FEED_B)])
    cfg["sources"].append({"name": "Other", "file": "config/rss/Other.opml", "enabled": False})
    http = FakeHTTP({
        FEED_A: rss("Blog A", [{"title": "A1", "link": "https://blog-a.example.com/1", "pub": bj(2026, 12, 28, 6)}]),
        FEED_B: rss("Blog B", [{"title": "B1", "link": "https://blog-b.example.com/1", "pub": bj(2026, 12, 28, 6)}]),
    })

    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))

    day = read_json(data / "docs" / "feed" / "2026-12-28.json")
    assert [it["title"] for it in day["items"]] == ["A1"]
    assert day["stats"]["feeds"] == 1
