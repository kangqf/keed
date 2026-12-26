"""票 02：全量合集加载、降噪、单篇容错、补抓、单源上限（都通过 run_daily 验证）。"""
from __future__ import annotations

from pathlib import Path

from crawler.daily import run_daily

from conftest import FakeHTTP, bj, read_json, rss, write_opml


def add_collection(cfg, name, feeds):
    rel = f"config/rss/{name}.opml"
    write_opml(Path(cfg["_root"]) / rel, feeds)
    cfg["sources"].append({"name": name, "file": rel})


def day_items(data, day):
    return read_json(data / "docs" / "feed" / f"{day}.json")["items"]


def post(title, link, pub=None, desc=None):
    d = {"title": title, "link": link}
    if pub is not None:
        d["pub"] = pub
    if desc:
        d["desc"] = desc
    return d


def test_collections_are_merged_deduped_by_normalized_url_and_excluded_groups_dropped(env, capsys):
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", "https://blog-a.example.com/feed/")])
    # 同一个源在另一个合集里写成 http + www + 无末尾斜杠，应只抓一次
    add_collection(cfg, "Big", [
        ("Misc", "Blog A again", "http://www.blog-a.example.com/feed"),
        ("Misc", "Blog B", "https://blog-b.example.com/rss"),
        ("Italiano", "Blog IT", "https://it.example.com/feed"),
        ("reddit", "r/netsec", "https://www.reddit.com/r/netsec/.rss"),
        ("Misc", "Noisy", "https://noisy.example.com/feed"),
    ])
    cfg["exclude_feeds"] = ["noisy.example.com"]
    fetched = []
    routes = {
        "https://blog-a.example.com/feed/": rss("A", [post("A1", "https://blog-a.example.com/1", bj(2026, 12, 28, 6))]),
        "http://www.blog-a.example.com/feed": rss("A", [post("A1", "https://blog-a.example.com/1", bj(2026, 12, 28, 6))]),
        "https://blog-b.example.com/rss": rss("B", [post("B1", "https://blog-b.example.com/1", bj(2026, 12, 28, 6))]),
        "https://it.example.com/feed": rss("IT", [post("Ciao", "https://it.example.com/1", bj(2026, 12, 28, 6))]),
        "https://www.reddit.com/r/netsec/.rss": rss("R", [post("R1", "https://reddit.com/1", bj(2026, 12, 28, 6))]),
        "https://noisy.example.com/feed": rss("N", [post("N1", "https://noisy.example.com/1", bj(2026, 12, 28, 6))]),
    }
    http = FakeHTTP(routes)

    def spy(url, c):
        fetched.append(url)
        return http(url, c)

    run_daily(data, cfg, getter=spy, now=bj(2026, 12, 28, 7, 30))

    assert sorted(fetched) == ["https://blog-a.example.com/feed/", "https://blog-b.example.com/rss"]
    day = read_json(data / "docs" / "feed" / "2026-12-28.json")
    assert sorted(it["title"] for it in day["items"]) == ["A1", "B1"]
    assert day["stats"]["feeds"] == 2
    a1 = next(it for it in day["items"] if it["title"] == "A1")
    assert a1["collection"] == "CustomRSS"   # 先出现的合集为准
    out = capsys.readouterr().out
    assert "2 feeds" in out
    assert "Big" in out and "CustomRSS" in out


def test_tracking_params_do_not_split_one_article_into_two(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", "https://a.example.com/feed"), ("", "Aggregator", "https://agg.example.com/feed"),
               ("", "WX1", "https://wx1.example.com/feed"), ("", "WX2", "https://wx2.example.com/feed")])
    wx = "https://mp.weixin.qq.com/s?__biz=MzA5&mid=2650&idx=1&sn=abcd"
    http = FakeHTTP({
        "https://a.example.com/feed": rss("A", [post("Bug writeup", "https://a.example.com/p/1/", bj(2026, 12, 28, 6))]),
        "https://agg.example.com/feed": rss("Agg", [post("Bug writeup (via agg)",
                                                        "http://www.a.example.com/p/1?utm_source=rss&utm_medium=feed#comments",
                                                        bj(2026, 12, 28, 6))]),
        "https://wx1.example.com/feed": rss("WX1", [post("公众号文章", wx + "&chksm=9f1&scene=21#wechat_redirect",
                                                        bj(2026, 12, 28, 6))]),
        "https://wx2.example.com/feed": rss("WX2", [post("公众号文章 转载", wx + "&scene=126&sessionid=17&subscene=0",
                                                        bj(2026, 12, 28, 6))]),
    })

    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))

    items = day_items(data, "2026-12-28")
    assert len(items) == 2
    assert len({it["id"] for it in items}) == 2


def test_same_title_kept_once_per_day_even_across_reruns(env):
    cfg, data, set_feeds = env
    set_feeds([("", "A", "https://a.example.com/feed"), ("", "B", "https://b.example.com/feed")])
    t = "Critical Flaw in FooBar Router"
    run_daily(data, cfg, getter=FakeHTTP({
        "https://a.example.com/feed": rss("A", [post(t, "https://a.example.com/1", bj(2026, 12, 28, 6))]),
        "https://b.example.com/feed": rss("B", [post(t + "!", "https://b.example.com/x", bj(2026, 12, 28, 6))]),
    }), now=bj(2026, 12, 28, 7, 30))
    assert len(day_items(data, "2026-12-28")) == 1

    # 同一天中午重跑，又有一个源转载了同标题
    set_feeds([("", "A", "https://a.example.com/feed"), ("", "C", "https://c.example.com/feed")])
    run_daily(data, cfg, getter=FakeHTTP({
        "https://a.example.com/feed": rss("A", []),
        "https://c.example.com/feed": rss("C", [post("critical flaw in foobar router", "https://c.example.com/y",
                                                     bj(2026, 12, 28, 11))]),
    }), now=bj(2026, 12, 28, 12, 0))
    assert len(day_items(data, "2026-12-28")) == 1


def test_bad_or_undated_entries_only_affect_themselves(env):
    cfg, data, set_feeds = env
    set_feeds([("", "A", "https://a.example.com/feed")])
    feed = (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>A</title>'
        '<item><title>Good one</title><link>https://a.example.com/1</link>'
        '<pubDate>Mon, 28 Dec 2026 06:00:00 +0800</pubDate></item>'
        '<item><title>No link at all</title><pubDate>Mon, 28 Dec 2026 06:00:00 +0800</pubDate></item>'
        '<item><title>Undated post</title><link>https://a.example.com/2</link></item>'
        '<item><title>Garbage date</title><link>https://a.example.com/3</link><pubDate>someday soon</pubDate></item>'
        '<item><title>From the future</title><link>https://a.example.com/4</link>'
        '<pubDate>Mon, 28 Dec 2026 18:00:00 +0800</pubDate></item>'
        '<item><link>https://a.example.com/5</link></item>'
        "</channel></rss>"
    ).encode()

    run_daily(data, cfg, getter=FakeHTTP({"https://a.example.com/feed": feed}), now=bj(2026, 12, 28, 7, 30))

    items = {it["title"]: it for it in day_items(data, "2026-12-28")}
    assert sorted(items) == ["From the future", "Garbage date", "Good one", "Undated post"]
    assert items["Undated post"]["ts"] is None and items["Undated post"]["time"] == ""
    now_ts = int(bj(2026, 12, 28, 7, 30).timestamp())
    assert items["From the future"]["ts"] == now_ts
    assert items["From the future"]["time"] == "12-28 07:30"


def test_far_future_dates_are_treated_as_undated_and_do_not_jump_the_queue(env):
    """线上真实情况：一些博客的发布时间写成 3017 年。这种明显错误的时间按缺日期处理，
    既不能排在同组最前，也不能挤掉单源名额里的新文章。"""
    cfg, data, set_feeds = env
    set_feeds([("", "Agg", "https://agg.example.com/feed"), ("", "Blog", "https://blog.example.com/feed")])
    agg = [post("Agg from 3017", "https://agg.example.com/3017", bj(3017, 1, 5, 10))] + [
        post(f"Agg {i:02d}", f"https://agg.example.com/{i}", bj(2026, 12, 28, 6, i)) for i in range(10)]
    blog = [post("Blog from 3017", "https://blog.example.com/3017", bj(3017, 1, 5, 10)),
            post("Blog fresh", "https://blog.example.com/fresh", bj(2026, 12, 28, 5)),
            post("Blog slightly ahead", "https://blog.example.com/ahead", bj(2026, 12, 29, 6, 30)),  # 23 小时后
            post("Blog two days ahead", "https://blog.example.com/2d", bj(2026, 12, 30, 7, 30))]
    run_daily(data, cfg, getter=FakeHTTP({"https://agg.example.com/feed": rss("Agg", agg),
                                          "https://blog.example.com/feed": rss("Blog", blog)}),
              now=bj(2026, 12, 28, 7, 30))

    items = day_items(data, "2026-12-28")
    by_title = {it["title"]: it for it in items}
    # 单源名额：10 篇新文章全部保留，3017 年的那篇被挤掉
    assert sorted(t for t in by_title if t.startswith("Agg")) == [f"Agg {i:02d}" for i in range(10)]
    # 超前超过 1 天：按缺日期收录（不受窗口过滤），time 为空
    for t in ("Blog from 3017", "Blog two days ahead"):
        assert by_title[t]["ts"] is None and by_title[t]["time"] == "", t
    # 只超前 1 天以内（多半是时区写错）：改成当前时间
    assert by_title["Blog slightly ahead"]["ts"] == int(bj(2026, 12, 28, 7, 30).timestamp())
    # 同一分类里排在有日期的文章后面
    cat = by_title["Blog from 3017"]["category"]
    same = [it["title"] for it in items if it["category"] == cat]
    assert same[0] != "Blog from 3017"
    assert same.index("Blog fresh") < same.index("Blog from 3017")


def test_undated_article_is_taken_once_then_remembered(env):
    cfg, data, set_feeds = env
    set_feeds([("", "A", "https://a.example.com/feed")])
    http = FakeHTTP({"https://a.example.com/feed": rss("A", [post("Undated", "https://a.example.com/u")])})
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 29, 7, 30))
    assert [it["title"] for it in day_items(data, "2026-12-28")] == ["Undated"]
    assert day_items(data, "2026-12-29") == []


def test_missed_day_is_backfilled_within_72h_window(env):
    cfg, data, set_feeds = env
    set_feeds([("", "A", "https://a.example.com/feed")])
    p_old = post("Too old", "https://a.example.com/old", bj(2026, 12, 25, 7, 0))      # 72.5 小时前
    p_26 = post("Seen on 26th", "https://a.example.com/26", bj(2026, 12, 26, 6, 0))
    p_27 = post("Published 27th", "https://a.example.com/27", bj(2026, 12, 27, 9, 0))
    p_28 = post("Published 28th", "https://a.example.com/28", bj(2026, 12, 28, 6, 0))

    run_daily(data, cfg, getter=FakeHTTP({"https://a.example.com/feed": rss("A", [p_26])}), now=bj(2026, 12, 26, 7, 30))
    # 27 日漏跑；28 日的 feed 里有这几天的全部文章
    run_daily(data, cfg, getter=FakeHTTP({"https://a.example.com/feed": rss("A", [p_28, p_27, p_26, p_old])}),
              now=bj(2026, 12, 28, 7, 30))

    assert sorted(it["title"] for it in day_items(data, "2026-12-28")) == ["Published 27th", "Published 28th"]
    assert not (data / "docs" / "feed" / "2026-12-27.json").exists()


def test_one_feed_contributes_at_most_10_articles_per_day_including_reruns(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Agg", "https://agg.example.com/feed"), ("", "Small", "https://small.example.com/feed")])
    first = [post(f"Agg {i:02d}", f"https://agg.example.com/{i}", bj(2026, 12, 28, 6, i)) for i in range(14)]
    small = [post("Small 1", "https://small.example.com/1", bj(2026, 12, 28, 5))]
    run_daily(data, cfg, getter=FakeHTTP({"https://agg.example.com/feed": rss("Agg", first),
                                          "https://small.example.com/feed": rss("Small", small)}),
              now=bj(2026, 12, 28, 7, 30))
    titles = [it["title"] for it in day_items(data, "2026-12-28")]
    agg = sorted(t for t in titles if t.startswith("Agg"))
    assert agg == [f"Agg {i:02d}" for i in range(4, 14)]          # 取最新的 10 篇
    assert "Small 1" in titles

    # 同一天重跑：这个源当天已经收了 10 篇，新文章和第一次被截掉的都不再收录
    more = [post("Agg new", "https://agg.example.com/new", bj(2026, 12, 28, 11))] + first
    run_daily(data, cfg, getter=FakeHTTP({"https://agg.example.com/feed": rss("Agg", more),
                                          "https://small.example.com/feed": rss("Small", small)}),
              now=bj(2026, 12, 28, 12, 0))
    titles = [it["title"] for it in day_items(data, "2026-12-28")]
    assert len([t for t in titles if t.startswith("Agg")]) == 10
    assert "Agg new" not in titles

    # 第二天额度重新计算
    nxt = [post("Agg next day", "https://agg.example.com/next", bj(2026, 12, 29, 6))] + more
    run_daily(data, cfg, getter=FakeHTTP({"https://agg.example.com/feed": rss("Agg", nxt),
                                          "https://small.example.com/feed": rss("Small", small)}),
              now=bj(2026, 12, 29, 7, 30))
    assert "Agg next day" in [it["title"] for it in day_items(data, "2026-12-29")]


def test_marketing_titles_are_dropped(env):
    cfg, data, set_feeds = env
    set_feeds([("", "A", "https://a.example.com/feed")])
    http = FakeHTTP({"https://a.example.com/feed": rss("A", [
        post("某某安全 2027 校园招聘开启", "https://a.example.com/1", bj(2026, 12, 28, 6)),
        post("转发抽奖送书", "https://a.example.com/2", bj(2026, 12, 28, 6)),
        post("渗透测试实战课程限时优惠", "https://a.example.com/3", bj(2026, 12, 28, 6)),
        post("某路由器栈溢出分析", "https://a.example.com/4", bj(2026, 12, 28, 6)),
    ])})
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))
    assert [it["title"] for it in day_items(data, "2026-12-28")] == ["某路由器栈溢出分析"]
