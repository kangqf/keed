"""票 02：健康报告与数据保留（通过 run_daily 验证）。"""
from __future__ import annotations

import re

from crawler.daily import run_daily

from conftest import FakeHTTP, bj, read_json, rss

OK = "https://ok.example.com/feed"
DEAD = "https://dead.example.com/feed"
HOMEPAGE = "https://moved.example.com/feed/"


def test_health_lists_failed_feeds_with_reasons(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Ok", OK), ("", "Dead", DEAD), ("", "Moved", HOMEPAGE)])
    http = FakeHTTP({
        OK: rss("Ok", [{"title": "Hi", "link": "https://ok.example.com/1", "pub": bj(2026, 12, 28, 6)}]),
        # 源失效后被重定向到首页：返回 200 的 HTML 页面
        HOMEPAGE: b"<!DOCTYPE html><html><head><title>Moved</title></head><body><p>Welcome</p></body></html>",
    })

    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))

    health = read_json(data / "docs" / "health.json")
    assert health["updated"] == "2026-12-28 07:30"
    assert health["feeds"] == 3 and health["ok"] == 1
    failed = {f["url"]: f for f in health["failed"]}
    assert set(failed) == {DEAD, HOMEPAGE}
    assert failed[DEAD]["title"] == "Dead"
    assert "404" in failed[DEAD]["error"]
    assert "HTML" in failed[HOMEPAGE]["error"]
    day = read_json(data / "docs" / "feed" / "2026-12-28.json")
    assert day["stats"] == {"feeds": 3, "ok": 1, "failed": 2, "new": 1}


def test_lists_older_than_30_days_and_seen_older_than_90_days_are_pruned(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Ok", OK)])
    docs = data / "docs"
    (docs / "feed").mkdir(parents=True)
    (docs / "day").mkdir(parents=True)
    for d in ("2026-11-27", "2026-11-28", "2026-12-01"):
        (docs / "feed" / f"{d}.json").write_text('{"v":1,"count":3,"items":[]}', encoding="utf-8")
        (docs / "day" / f"{d}.html").write_text("<html></html>", encoding="utf-8")
    (data / "state").mkdir(parents=True)
    (data / "state" / "seen.tsv").write_text(
        "aaaaaaaaaaaa\t2026-09-28\nbbbbbbbbbbbb\t2026-09-29\ncccccccccccc\t2026-12-01\n", encoding="utf-8")

    run_daily(data, cfg, getter=FakeHTTP({OK: rss("Ok", [])}), now=bj(2026, 12, 28, 7, 30))

    assert sorted(p.name for p in (docs / "feed").glob("*.json")) == [
        "2026-11-28.json", "2026-12-01.json", "2026-12-28.json"]
    assert sorted(p.name for p in (docs / "day").glob("*.html")) == [
        "2026-11-28.html", "2026-12-01.html", "2026-12-28.html"]
    assert [d["date"] for d in read_json(docs / "index.json")["days"]] == ["2026-12-28", "2026-12-01", "2026-11-28"]
    seen = (data / "state" / "seen.tsv").read_text(encoding="utf-8").splitlines()
    assert seen == ["bbbbbbbbbbbb\t2026-09-29", "cccccccccccc\t2026-12-01"]


def test_health_page_shows_counts_and_failed_feeds_and_is_linked_from_index(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Ok", OK), ("", "Dead <&> feed", DEAD), ("", "Moved", HOMEPAGE)])
    http = FakeHTTP({
        OK: rss("Ok", [{"title": "Hi", "link": "https://ok.example.com/1", "pub": bj(2026, 12, 28, 6)}]),
        HOMEPAGE: b"<!DOCTYPE html><html><head><title>Moved</title></head><body><p>Welcome</p></body></html>",
    })

    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))

    page = (data / "docs" / "health.html").read_text(encoding="utf-8")
    text = re.sub(r"<[^>]+>", " ", page)
    assert "2026-12-28 07:30" in text
    assert re.search(r"成功\s*1\b", text) and re.search(r"失败\s*2\b", text)
    assert DEAD in page and HOMEPAGE in page
    assert "Dead &lt;&amp;&gt; feed" in page            # 标题转义
    assert "404" in text and "HTML" in text            # 失败原因
    assert page.index(DEAD) < page.index(HOMEPAGE)     # 按 URL 排序，和 health.json 一致
    index = (data / "docs" / "index.html").read_text(encoding="utf-8")
    assert 'href="health.html"' in index
