"""精读处理测试接缝：issue 处理入口 handle_issue，注入假的 GitHub 客户端和假的 HTTP 获取函数。"""
from __future__ import annotations

import copy
from email.utils import format_datetime
from xml.sax.saxutils import escape

from crawler.daily import run_daily
from crawler.reading import handle_issue

from conftest import FakeHTTP, bj, read_json

FEED = "https://blog-a.example.com/feed/"
POST = "https://blog-a.example.com/p/fuzzing-the-kernel"
OWNER = "kangqf"

# 超过 500 字的 content:encoded（真实博客 feed 的常见写法：段落 + 小标题 + 列表 + 代码 + 图片）
LONG_HTML = (
    "<p>We spent the last month fuzzing the Linux kernel network stack and found three bugs. "
    + "This paragraph is long enough to look like a real article body. " * 6
    + "</p>"
    "<h2>Setup</h2>"
    "<ul><li>syzkaller with custom descriptions</li><li>QEMU with KASAN enabled</li></ul>"
    "<pre><code>$ ./syz-manager -config my.cfg\nstarting 8 VMs</code></pre>"
    '<p><img src="https://blog-a.example.com/crash.png" alt="crash"></p>'
    "<p>The first crash was a use-after-free in the packet scheduler.</p>"
)


def rss_full(title: str, entries: list[dict]) -> bytes:
    """RSS 2.0 + content:encoded（WordPress 等全文 feed 的格式）。"""
    items = []
    for e in entries:
        parts = [f"<title>{escape(e['title'])}</title>", f"<link>{escape(e['link'])}</link>",
                 f"<pubDate>{format_datetime(e['pub'])}</pubDate>"]
        if e.get("desc"):
            parts.append(f"<description>{escape(e['desc'])}</description>")
        if e.get("content"):
            parts.append(f"<content:encoded><![CDATA[{e['content']}]]></content:encoded>")
        items.append("<item>" + "".join(parts) + "</item>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
        f"<title>{escape(title)}</title><link>https://blog-a.example.com/</link><description>x</description>"
        + "".join(items) + "</channel></rss>"
    ).encode("utf-8")


class FakeGitHub:
    """按 GitHub REST 的 issue 结构保存状态；记录标题修改和评论。"""

    def __init__(self, issues: list[dict]):
        self.issues = {i["number"]: copy.deepcopy(i) for i in issues}
        self.comments: list[tuple[int, str]] = []
        self.titles: list[tuple[int, str]] = []

    def get_issue(self, number: int) -> dict:
        return copy.deepcopy(self.issues[number])

    def list_open_read_issues(self, creator: str) -> list[dict]:
        """对应 GET /repos/{repo}/issues?state=open&creator=<login>，再按标题前缀 read: 筛选；按创建时间倒序。"""
        return [copy.deepcopy(i) for n, i in sorted(self.issues.items(), reverse=True)
                if i["state"] == "open" and i["user"]["login"] == creator and i["title"].startswith("read:")]

    def set_title(self, number: int, title: str) -> None:
        self.titles.append((number, title))
        self.issues[number]["title"] = title

    def comment(self, number: int, body: str) -> None:
        self.comments.append((number, body))


def issue(number: int, title: str, login: str = OWNER, state: str = "open",
          created_at: str = "2026-12-28T02:02:00Z", body: str = "") -> dict:
    return {"number": number, "title": title, "body": body, "state": state,
            "user": {"login": login}, "created_at": created_at, "labels": [{"name": "read"}]}


def crawl(env, entries: list[dict]):
    """先跑一次每日抓取，得到真实格式的最近 30 天列表；返回 (cfg, data, http, day_items)。"""
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED)])
    http = FakeHTTP({FEED: rss_full("Blog A", entries)})
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))
    day = read_json(data / "docs" / "feed" / "2026-12-28.json")
    return cfg, data, http, day["items"]


def test_owner_issue_with_feed_fulltext_writes_article_reading_list_title_and_comment(env):
    cfg, data, http, items = crawl(env, [
        {"title": "Fuzzing the kernel network stack", "link": POST, "pub": bj(2026, 12, 27, 18, 30),
         "desc": "Three bugs found by fuzzing.", "content": LONG_HTML},
    ])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])

    handle_issue(data, cfg, 42, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))

    docs = data / "docs"
    art = read_json(docs / "a" / f"{aid}.json")
    assert art == {
        "v": 1,
        "id": aid,
        "title": "Fuzzing the kernel network stack",
        "source": "Blog A",
        "time": "12-27 18:30",
        "url": POST,
        "abstract": "Three bugs found by fuzzing.",
        "paras": [
            "We spent the last month fuzzing the Linux kernel network stack and found three bugs. "
            + ("This paragraph is long enough to look like a real article body. " * 6).strip(),
            "■ Setup",
            "• syzkaller with custom descriptions",
            "• QEMU with KASAN enabled",
            "    $ ./syz-manager -config my.cfg",
            "    starting 8 VMs",
            "[图]",
            "The first crash was a use-after-free in the packet scheduler.",
        ],
    }

    reading = read_json(docs / "reading.json")
    assert reading == {
        "v": 1,
        "updated": "2026-12-28 10:05",
        "items": [{"id": aid, "title": "Fuzzing the kernel network stack", "source": "Blog A",
                   "time": "12-27 18:30", "url": POST, "issue": 42, "marked": "12-28 10:02"}],
    }
    page = (docs / "reading.html").read_text(encoding="utf-8")
    assert "Fuzzing the kernel network stack" in page
    assert f"a/{aid}.json" in page

    assert gh.titles == [(42, f"read: {aid} Fuzzing the kernel network stack")]
    assert len(gh.comments) == 1 and gh.comments[0][0] == 42
    assert "已抓取全文" in gh.comments[0][1]


import pytest  # noqa: E402

ENTRY = {"title": "Fuzzing the kernel network stack", "link": POST, "pub": bj(2026, 12, 27, 18, 30),
         "desc": "Three bugs found by fuzzing.", "content": LONG_HTML}


@pytest.mark.parametrize("login,title", [
    ("someone-else", "read: {aid}"),      # 非 owner
    (OWNER, "Bug: read: {aid}"),          # 标题不是 read: 开头
    (OWNER, "Read: {aid}"),               # 大小写也要一致
])
def test_issue_not_opened_by_owner_or_without_read_prefix_is_ignored(env, login, title):
    cfg, data, http, items = crawl(env, [ENTRY])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(7, title.format(aid=aid), login=login)])

    handle_issue(data, cfg, 7, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))

    assert not (data / "docs" / "a").exists()
    assert not (data / "docs" / "reading.json").exists()
    assert gh.titles == [] and gh.comments == []


def test_closing_issue_removes_article_from_reading_list_but_keeps_fulltext_and_reopen_restores(env):
    cfg, data, http, items = crawl(env, [ENTRY])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])
    docs = data / "docs"
    handle_issue(data, cfg, 42, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))
    art_before = read_json(docs / "a" / f"{aid}.json")

    gh.issues[42]["state"] = "closed"
    handle_issue(data, cfg, 42, gh=gh, getter=FakeHTTP(), now=bj(2026, 12, 29, 9, 0))

    assert read_json(docs / "reading.json") == {"v": 1, "updated": "2026-12-29 09:00", "items": []}
    assert read_json(docs / "a" / f"{aid}.json") == art_before
    assert "Fuzzing the kernel network stack" not in (docs / "reading.html").read_text(encoding="utf-8")

    gh.issues[42]["state"] = "open"
    # 重新打开时 feed 已经抓不到了，也要直接用保留的全文回到列表
    handle_issue(data, cfg, 42, gh=gh, getter=FakeHTTP(), now=bj(2026, 12, 30, 9, 0))

    reading = read_json(docs / "reading.json")
    assert [(it["id"], it["issue"]) for it in reading["items"]] == [(aid, 42)]
    assert read_json(docs / "a" / f"{aid}.json") == art_before
    # 关闭和重新打开都不再改标题、不再发评论
    assert len(gh.titles) == 1 and len(gh.comments) == 1


def test_feed_without_fulltext_uses_summary_and_comment_says_fulltext_pending_07(env):
    short = "<p>Only a teaser, the rest is on the website.</p>"   # 不足 500 字，不算全文
    cfg, data, http, items = crawl(env, [dict(ENTRY, content=short,
                                              desc="Teaser: three kernel bugs found by fuzzing, details on the site.")])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])

    handle_issue(data, cfg, 42, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))

    art = read_json(data / "docs" / "a" / f"{aid}.json")
    assert art["paras"] == ["Teaser: three kernel bugs found by fuzzing, details on the site."]
    assert [it["id"] for it in read_json(data / "docs" / "reading.json")["items"]] == [aid]
    assert gh.titles == [(42, f"read: {aid} Fuzzing the kernel network stack")]
    assert len(gh.comments) == 1 and "全文待 07 实现" in gh.comments[0][1]


def test_article_not_in_recent_lists_gets_failure_comment_and_stays_out_of_reading_list(env):
    cfg, data, http, items = crawl(env, [ENTRY])
    gh = FakeGitHub([issue(43, "read: 0123456789ab")])

    handle_issue(data, cfg, 43, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))

    assert not (data / "docs" / "a" / "0123456789ab.json").exists()
    assert read_json(data / "docs" / "reading.json")["items"] == []
    assert gh.titles == []
    assert len(gh.comments) == 1 and "找不到" in gh.comments[0][1]
