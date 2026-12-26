"""票 02：两层分类、highlight 与排序、当天网页分组（都通过 run_daily 验证）。"""
from __future__ import annotations

from urllib.parse import quote

from pathlib import Path

from crawler.daily import run_daily

from conftest import FakeHTTP, bj, read_json, rss, write_opml


def run_one_feed(env, group, entries, now=None, collection="CustomRSS"):
    cfg, data, set_feeds = env
    url = "https://f.example.com/feed"
    if collection == "CustomRSS":
        set_feeds([(group, "F", url)])
    else:
        set_feeds([])
        write_opml(Path(cfg["_root"]) / f"config/rss/{collection}.opml", [(group, "F", url)])
        cfg["sources"].append({"name": collection, "file": f"config/rss/{collection}.opml"})
    ents = [{"title": t, "link": f"https://f.example.com/{i}", "pub": bj(2026, 12, 28, 6, i), "desc": d}
            for i, (t, d) in enumerate(entries)]
    now = now or bj(2026, 12, 28, 7, 30)
    run_daily(data, cfg, getter=FakeHTTP({url: rss("F", ents)}), now=now)
    day = read_json(data / "docs" / "feed" / f"{now.date().isoformat()}.json")
    return {it["title"]: it for it in day["items"]}


def test_group_map_decides_category_before_keywords(env):
    # WebSecurity 组映射到 web，即使标题里有 Android 也不走关键词
    items = run_one_feed(env, "WebSecurity", [("Android WebView tricks", ""), ("Weekly notes", "")])
    assert items["Android WebView tricks"]["category"] == "web"
    assert items["Weekly notes"]["category"] == "web"


def test_misc_group_ungrouped_and_wechat_sources_go_through_keyword_rules(env):
    items = run_one_feed(env, "Misc", [("Analyzing a new Android banking trojan dropper", ""),
                                       ("Kubernetes RBAC pitfalls", ""),
                                       ("我的 2026 年终总结", "")])
    assert items["Analyzing a new Android banking trojan dropper"]["category"] == "threat"   # threat 规则在 mobile 之前
    assert items["Kubernetes RBAC pitfalls"]["category"] == "cloud"
    assert items["我的 2026 年终总结"]["category"] == "misc"


def test_wechat_collection_uses_keyword_rules(env):
    items = run_one_feed(env, "安全技术公众号", [("某 OA 系统反序列化漏洞分析", ""), ("周末闲谈", "")],
                         collection="wechat2rss")
    assert items["某 OA 系统反序列化漏洞分析"]["category"] == "web"
    assert items["周末闲谈"]["category"] == "misc"


def test_keyword_matching_word_boundary_prefix_and_abstract(env):
    items = run_one_feed(env, "", [
        ("Thoughts on maintainability", ""),            # 含 "AI" 字母但不是单词，不能归 cloud
        ("Notes from the trenches", "We used Ghidra to look at it."),   # 摘要命中 binary
        ("Fuzzers in 2026", ""),                         # fuzz* 前缀匹配
        ("Plain diary", "x" * 200 + " Kubernetes"),       # 摘要 200 字以后的不算
    ])
    assert items["Thoughts on maintainability"]["category"] == "misc"
    assert items["Notes from the trenches"]["category"] == "binary"
    assert items["Fuzzers in 2026"]["category"] == "binary"
    assert items["Plain diary"]["category"] == "misc"


def test_highlight_then_long_content_then_newest(env):
    cfg, data, set_feeds = env
    set_feeds([("WebSecurity", "F", "https://f.example.com/feed")])
    long_desc = "长" * 300
    ents = [
        {"title": "Short new", "link": "https://f.example.com/1", "pub": bj(2026, 12, 28, 7), "desc": "短"},
        {"title": "Long old", "link": "https://f.example.com/2", "pub": bj(2026, 12, 27, 7), "desc": long_desc},
        {"title": "Long new", "link": "https://f.example.com/3", "pub": bj(2026, 12, 28, 6), "desc": long_desc},
        {"title": "Short hot: zero-day in Foo", "link": "https://f.example.com/4", "pub": bj(2026, 12, 26, 9)},
        {"title": "CVE-2026-12345 analysis", "link": "https://f.example.com/5", "pub": bj(2026, 12, 26, 8)},
        {"title": "Undated short", "link": "https://f.example.com/6"},
    ]
    run_daily(data, cfg, getter=FakeHTTP({"https://f.example.com/feed": rss("F", ents)}), now=bj(2026, 12, 28, 7, 30))
    day = read_json(data / "docs" / "feed" / "2026-12-28.json")
    assert [it["title"] for it in day["items"]] == [
        "Short hot: zero-day in Foo", "CVE-2026-12345 analysis", "Long new", "Long old", "Short new", "Undated short"]
    hot = {it["title"]: it.get("hot_kw") for it in day["items"] if it["hot"]}
    assert hot == {"Short hot: zero-day in Foo": "zero-day", "CVE-2026-12345 analysis": "CVE-2026-"}
    assert day["items"][2]["len"] == 300


def test_day_page_groups_by_category_hides_empty_and_links_mark_issue(env):
    cfg, data, set_feeds = env
    set_feeds([("", "F", "https://f.example.com/feed")])
    ents = [
        {"title": "Kubernetes escape", "link": "https://f.example.com/1", "pub": bj(2026, 12, 28, 6)},
        {"title": "SSRF in FooApp", "link": "https://f.example.com/2", "pub": bj(2026, 12, 28, 6)},
        {"title": "Diary", "link": "https://f.example.com/3", "pub": bj(2026, 12, 28, 6)},
    ]
    run_daily(data, cfg, getter=FakeHTTP({"https://f.example.com/feed": rss("F", ents)}), now=bj(2026, 12, 28, 7, 30))
    page = (data / "docs" / "day" / "2026-12-28.html").read_text(encoding="utf-8")
    day = read_json(data / "docs" / "feed" / "2026-12-28.json")
    # 只出现有文章的 3 个分类，且按配置顺序：Web 安全 → 云与 AI 安全 → 综合
    for absent in ("漏洞与利用", "红队与渗透", "二进制与逆向", "移动与 IoT", "威胁情报与恶意软件"):
        assert f">{absent} <" not in page
    pos = [page.index(f">{name} <") for name in ("Web 安全", "云与 AI 安全", "综合")]
    assert pos == sorted(pos)
    assert page.index("SSRF in FooApp") < page.index("Kubernetes escape") < page.index("Diary")
    for it in day["items"]:
        # 📖 预填标题带上文章标题，新建 issue 页不再只显示一串 ID
        assert f"issues/new?labels=read&amp;title=read%3A%20{it['id']}%20{quote(it['title'], safe='')}" in page


def test_only_recent_year_cves_are_highlighted(env):
    items = run_one_feed(env, "WebSecurity", [("CVE-2026-1001 deep dive", ""), ("Revisiting CVE-2025-9999", ""),
                                              ("Lessons from CVE-2021-44228 (Log4Shell)", "")],
                         now=bj(2026, 12, 28, 7, 30))
    assert items["CVE-2026-1001 deep dive"]["hot"] is True
    assert items["CVE-2026-1001 deep dive"]["hot_kw"] == "CVE-2026-"
    assert items["Revisiting CVE-2025-9999"]["hot"] is True        # 年初还会有大量上一年编号的 CVE
    assert items["Lessons from CVE-2021-44228 (Log4Shell)"]["hot"] is False
