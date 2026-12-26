"""精读处理测试接缝：issue 处理入口 handle_issue，注入假的 GitHub 客户端和假的 HTTP 获取函数。"""
from __future__ import annotations

import copy
import os
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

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


def test_article_not_in_recent_lists_gets_failure_comment_and_stays_out_of_reading_list(env):
    cfg, data, http, items = crawl(env, [ENTRY])
    gh = FakeGitHub([issue(43, "read: 0123456789ab")])

    handle_issue(data, cfg, 43, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))

    assert not (data / "docs" / "a" / "0123456789ab.json").exists()
    assert read_json(data / "docs" / "reading.json")["items"] == []
    assert gh.titles == []
    assert len(gh.comments) == 1 and "找不到" in gh.comments[0][1]


# ---------------------------------------------------------------- 跨端样本（票 09 Kindle 回放测试直接使用）

FIXTURES = Path(__file__).parent / "fixtures" / "reading"
FEED_CN = "https://sec-cn.example.com/rss.xml"

CN_HTML = (
    "<p>本文复现了某 OA 系统的<strong>前台反序列化</strong>漏洞，并给出检测思路。"
    + "漏洞位于文件上传接口，攻击者无需登录即可触发，影响多个历史版本。" * 15 + "</p>"
    "<h3>一、环境搭建</h3>"
    "<ol><li>下载 9.0 版本安装包</li><li>使用默认配置启动服务</li></ol>"
    "<h3>二、漏洞分析</h3>"
    "<p>入口在 <code>UploadServlet</code>，关键代码如下：</p>"
    "<pre>public void doPost(HttpServletRequest req) {\n"
    "    ObjectInputStream in = new ObjectInputStream(req.getInputStream());\n"
    "    in.readObject();\n}</pre>"
    '<figure><img src="https://sec-cn.example.com/1.png"><figcaption>调用栈</figcaption></figure>'
    "<p>修复建议：升级到最新版本，<br>或在网关层拦截该接口。</p>"
)


WEEKLY_PAGE = (
    "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Weekly security news roundup | Blog A</title></head>"
    "<body><header><nav><a href='/'>Home</a> <a href='/about'>About</a></nav></header><main><article>"
    "<h1>Weekly security news roundup</h1>"
    "<p>This week a browser zero-day was patched after reports of exploitation in the wild, and a new "
    "ransomware family started targeting hypervisors. Here is what you need to know.</p>"
    "<h2>Browser 0day</h2>"
    "<blockquote><p>We are aware of reports that an exploit exists in the wild.</p></blockquote>"
    "<table><tr><th>Product</th><th>Fixed version</th></tr><tr><td>Chrome</td><td>131.0.6778.204</td></tr></table>"
    "<h2>Ransomware</h2><p>The new family encrypts virtual machine disks directly on the host.</p>"
    "</article></main><footer><p>© 2026 Blog A</p></footer></body></html>"
).encode("utf-8")


def test_cross_end_samples_match_committed_fixtures(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED), ("", "安全客博客", FEED_CN)])
    http = FakeHTTP({
        FEED: rss_full("Blog A", [
            ENTRY,
            {"title": "Weekly security news roundup", "link": "https://blog-a.example.com/p/weekly-52",
             "pub": bj(2026, 12, 26, 9, 0), "desc": "This week: browser 0day patched, new ransomware family.",
             "content": "<p>Short teaser.</p>"},
        ]),
        FEED_CN: rss_full("安全客博客", [
            {"title": "某 OA 前台反序列化漏洞分析", "link": "https://sec-cn.example.com/post/1024?utm_source=rss",
             "pub": bj(2026, 12, 27, 21, 15), "desc": "本文复现了某 OA 系统的前台反序列化漏洞。", "content": CN_HTML},
        ]),
    })
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))
    items = {it["title"]: it["id"] for it in read_json(data / "docs" / "feed" / "2026-12-28.json")["items"]}
    gh = FakeGitHub([
        issue(41, f"read: {items['Fuzzing the kernel network stack']}", created_at="2026-12-28T01:10:00Z"),
        issue(42, f"read: {items['某 OA 前台反序列化漏洞分析']}", created_at="2026-12-28T02:02:00Z"),
        issue(43, f"read: {items['Weekly security news roundup']}", created_at="2026-12-28T03:30:00Z"),
    ])
    # 周报的 feed 只有摘要，走原网页回退（页面里有引用和表格，样本覆盖阅读器要处理的全部段落形态）
    pages = FakeHTTP({"https://blog-a.example.com/p/weekly-52": WEEKLY_PAGE})
    for n in (41, 42, 43):
        handle_issue(data, cfg, n, gh=gh, getter=http, page_getter=pages, now=bj(2026, 12, 28, 11, 40))

    docs = data / "docs"
    produced = {"reading.json": (docs / "reading.json").read_bytes()}
    for p in sorted((docs / "a").glob("*.json")):
        produced[f"a/{p.name}"] = p.read_bytes()
    if os.environ.get("KEED_UPDATE_FIXTURES"):
        for rel, b in produced.items():
            (FIXTURES / rel).parent.mkdir(parents=True, exist_ok=True)
            (FIXTURES / rel).write_bytes(b)
    committed = {str(p.relative_to(FIXTURES)): p.read_bytes() for p in FIXTURES.rglob("*.json")}
    assert committed == produced

    # 待读列表：新标记的在前
    assert [it["issue"] for it in read_json(docs / "reading.json")["items"]] == [43, 42, 41]
    # 样本里的段落覆盖阅读器要处理的各种形态
    paras = [p for rel in produced if rel.startswith("a/") for p in read_json(FIXTURES / rel)["paras"]]
    assert any(p.startswith("■ ") for p in paras)
    assert any(p.startswith("• ") for p in paras)
    assert any(p.startswith("    ") for p in paras)
    assert "[图]" in paras
    assert any(p.startswith("> ") for p in paras)
    assert any(" | " in p for p in paras)
    assert any(p[:1] not in ("■", "•", " ", "[", ">") for p in paras)
