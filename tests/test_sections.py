"""大类（sections）：每个大类的合集和分类、每天的收录上限，以及源梳理的删除清单和换地址。"""
from __future__ import annotations

from pathlib import Path

from crawler.config import load_config
from crawler.daily import cap_sections, run_daily
from crawler.sources import load_feeds

from conftest import FakeHTTP, bj, read_json, rss, write_opml

LONG = "正文" * 200


def _cfg(tmp_path, sections):
    """在临时仓库里写 keed.yml：复用真实配置的规则，只换 sections。"""
    import yaml

    real = yaml.safe_load((Path(__file__).parent.parent / "config/keed.yml").read_text(encoding="utf-8"))
    real["sections"] = sections
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config/keed.yml").write_text(yaml.safe_dump(real, allow_unicode=True), encoding="utf-8")
    cfg = load_config(tmp_path / "config/keed.yml", root=tmp_path)
    cfg["fetch"]["workers"] = 4
    return cfg


SEC_CATS = [{"id": "vuln", "name": "漏洞"}, {"id": "web", "name": "Web"}, {"id": "misc", "name": "综合"}]


def _items(n, cat, section, hot=False, start=0):
    return [{"id": f"{cat}{start + i:03d}", "category": cat, "section": section, "hot": hot, "len": 0,
             "ts": 1_800_000_000 - (start + i)} for i in range(n)]


def test_real_config_has_three_sections_with_limits():
    cfg = load_config()
    assert [(s["id"], s["name"], s["max_items"], s["per_category"], s["rules"]) for s in cfg["sections"]] == [
        ("security", "安全资讯", 50, 10, True), ("llm", "大模型与 Agent", 50, None, False),
        ("personal", "个人资讯", 50, None, False), ("feedly", "feedly", 50, None, False)]
    assert cfg["sources"][0]["name"] == "LLM"   # priority 1：先于安全资讯加载
    assert {s["section"] for s in cfg["sources"] if s["name"] in ("CyberSecurityRSS", "wechat2rss")} == {"security"}
    assert [s["section"] for s in cfg["sources"] if s["name"] in ("CustomRSS", "Feedly")] == ["personal", "feedly"]


def test_cap_without_per_category_keeps_top_max_items_by_rank(tmp_path):
    cfg = _cfg(tmp_path, [{"id": "p", "name": "个人", "max_items": 3, "sources": []}])
    items = _items(5, "p", "p") + _items(1, "p", "p", hot=True, start=10)
    kept, dropped = cap_sections(items, cfg)
    assert [it["id"] for it in kept] == ["p000", "p001", "p010"]   # 🔥 优先，其次按时间新
    assert dropped == {"p": 3}


def test_cap_per_category_takes_max_of_both_limits(tmp_path):
    cfg = _cfg(tmp_path, [{"id": "s", "name": "安全", "max_items": 5, "per_category": 2, "rules": True,
                           "categories": SEC_CATS, "sources": []}])
    # 分类多、每类都满：每类 2 篇，合计 6 > max_items 5（两者取大）
    items = _items(4, "vuln", "s") + _items(4, "web", "s") + _items(4, "misc", "s")
    kept, dropped = cap_sections(items, cfg)
    assert sorted(it["id"] for it in kept) == ["misc000", "misc001", "vuln000", "vuln001", "web000", "web001"]
    assert dropped == {"s": 6}
    # 只有一个分类有文章：每类 2 篇保底只有 2 篇，再按排序补到 max_items 5
    kept, _ = cap_sections(_items(8, "vuln", "s"), cfg)
    assert [it["id"] for it in kept] == ["vuln000", "vuln001", "vuln002", "vuln003", "vuln004"]


def test_cap_counts_items_already_collected_today(tmp_path):
    cfg = _cfg(tmp_path, [{"id": "s", "name": "安全", "max_items": 3, "per_category": 2, "rules": True,
                           "categories": SEC_CATS, "sources": []}])
    existing = _items(2, "vuln", "s", start=50) + [{"id": "old", "category": "web"}]   # 旧数据没有 section 字段
    kept, _ = cap_sections(_items(3, "vuln", "s") + _items(3, "web", "s"), cfg, existing)
    assert [it["id"] for it in kept] == ["web000"]   # vuln 已满 2 篇；web 已有 1 篇，再收 1 篇；总数 4 已超过 3


def test_daily_classifies_by_section_and_applies_moves_and_pruned(tmp_path):
    root = tmp_path / "repo"
    cfg = _cfg(root, [
        {"id": "s", "name": "安全", "max_items": 50, "per_category": 10, "rules": True, "categories": SEC_CATS,
         "sources": [{"name": "Up", "file": "config/rss/Up.opml"}]},
        {"id": "f", "name": "feedly", "max_items": 50, "sources": [{"name": "Feedly", "file": "config/rss/feedly.opml"}]},
    ])
    write_opml(root / "config/rss/Up.opml", [("WebSecurity", "Web Blog", "http://old.example.com/rss"),
                                             ("", "Dead", "https://dead.example.com/feed")])
    write_opml(root / "config/rss/feedly.opml", [("good", "My Blog", "https://me.example.com/feed")])
    (root / "config/feed_moves.txt").write_text(
        "# 注释\nhttp://old.example.com/rss\thttps://new.example.com/rss  # 重定向\n", encoding="utf-8")
    (root / "config/pruned_feeds.txt").write_text("https://dead.example.com/feed  # 停更\n", encoding="utf-8")

    feeds = load_feeds(cfg)
    assert [(f.url, f.old_url, f.section) for f in feeds] == [
        ("https://new.example.com/rss", "http://old.example.com/rss", "s"), ("https://me.example.com/feed", "", "f")]

    now = bj(2026, 12, 28)
    http = FakeHTTP({
        "https://new.example.com/rss": rss("Web Blog", [
            {"title": "RCE in kernel driver", "link": "https://new.example.com/1", "pub": bj(2026, 12, 27), "desc": LONG}]),
        "https://me.example.com/feed": rss("My Blog", [
            {"title": "RCE in kernel driver, my notes", "link": "https://me.example.com/1", "pub": bj(2026, 12, 27)}]),
    })
    run_daily(tmp_path / "data", cfg, getter=http, now=now)
    day = read_json(tmp_path / "data/docs/feed/2026-12-28.json")
    got = {it["url"]: (it["category"], it["section"]) for it in day["items"]}
    # 安全大类按分组映射（WebSecurity → web）；feedly 大类不走关键词规则，都进它唯一的分类
    assert got == {"https://new.example.com/1": ("web", "s"), "https://me.example.com/1": ("f", "f")}
    assert [s["id"] for s in day["sections"]] == ["s", "f"]
    page = (tmp_path / "data/docs/day/2026-12-28.html").read_text(encoding="utf-8")
    assert '<h2 class="sec" id="s-s">安全' in page and "<h3 id=\"web\">Web" in page
    assert '<h2 class="sec" id="f">feedly' in page and '<h3 id="f">' not in page   # 单分类大类不重复列分类标题
    assert "keed 个人资讯 · 2026-12-28" in page
    assert "https://dead.example.com/feed" not in http.calls


def test_custom_rss_is_not_affected_by_pruned_list(tmp_path):
    root = tmp_path / "repo"
    cfg = _cfg(root, [{"id": "p", "name": "个人", "sources": [{"name": "CustomRSS", "file": "config/rss/CustomRSS.opml"}]}])
    write_opml(root / "config/rss/CustomRSS.opml", [("", "Mine", "https://dead.example.com/feed")])
    (root / "config/pruned_feeds.txt").write_text("https://dead.example.com/feed  # 停更\n", encoding="utf-8")
    assert [f.url for f in load_feeds(cfg)] == ["https://dead.example.com/feed"]


def test_repo_prune_and_move_files_parse():
    """仓库里的删除清单和换地址文件：每行都能解析，没有同时出现在两边的地址。"""
    from crawler.sources import read_moves, read_pruned
    from crawler.util import normalize_url

    root = Path(__file__).parent.parent
    pruned, moves = read_pruned(root), read_moves(root)
    assert len(pruned) > 800 and len(moves) > 80
    assert not (pruned & set(moves)) and not (pruned & {normalize_url(u) for u in moves.values()})


def test_priority_section_claims_feeds_that_also_appear_in_other_sections(tmp_path):
    """同一个源出现在两个大类：priority 大的大类先加载，源归它；页面和推送仍按 sections 的顺序。"""
    root = tmp_path / "repo"
    cfg = _cfg(root, [
        {"id": "s", "name": "安全", "rules": True, "categories": SEC_CATS,
         "sources": [{"name": "Up", "file": "config/rss/Up.opml"}]},
        {"id": "ai", "name": "AI", "priority": 1, "categories": [{"id": "lab", "name": "厂商"}],
         "sources": [{"name": "LLM", "file": "config/rss/LLM.opml"}]},
    ])
    write_opml(root / "config/rss/Up.opml", [("Misc", "OpenAI", "http://openai.com/news/rss.xml"),
                                             ("Misc", "Sec Blog", "https://sec.example.com/feed")])
    write_opml(root / "config/rss/LLM.opml", [("厂商", "OpenAI News", "https://openai.com/news/rss.xml")])
    assert [s["name"] for s in cfg["sources"]] == ["LLM", "Up"]
    assert [s["id"] for s in cfg["sections"]] == ["s", "ai"]
    feeds = load_feeds(cfg)
    assert [(f.title, f.section) for f in feeds] == [("OpenAI News", "ai"), ("Sec Blog", "s")]


def test_llm_opml_pins_every_feed_to_a_category_of_its_section():
    cfg = load_config()
    from crawler.sources import read_collection

    src = next(s for s in cfg["sources"] if s["name"] == "LLM")
    feeds = read_collection(Path(cfg["_root"]), src)
    llm_cats = {c["id"] for c in cfg["categories"] if c["section"] == "llm"}
    assert len(feeds) >= 30 and all(f.category in llm_cats for f in feeds)
    assert {f.category for f in feeds} == llm_cats
