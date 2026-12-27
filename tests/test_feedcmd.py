"""订阅源 issue 命令（票 17）：接缝是命令处理入口 handle_feed_issue。

注入假的 GitHub 客户端（issue 数据、评论、关闭）和假的 HTTP 获取函数（按 URL 返回 RSS / HTML），
在临时仓库目录上断言 config/ 下的文件改动和发出的评论。
"""
from __future__ import annotations

import copy
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from crawler.config import load_config
from crawler.feedcmd import handle_feed_issue
from crawler.sources import load_feeds

from conftest import FakeHTTP, bj, rss

OWNER = "kangqf"
NOW = bj(2026, 12, 28, 10, 0)

CUSTOM = """<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
<head><title>CustomRSS</title></head>
<body>
<!-- 自己的订阅源。格式：
<outline title="博客名" text="博客名" type="rss" xmlUrl="https://example.com/feed.xml" htmlUrl="https://example.com" />
-->
<outline title="先知社区" text="先知社区" type="rss" xmlUrl="https://xz.aliyun.com/feed" htmlUrl="https://xz.aliyun.com" />
<outline title="SANS ISC" text="SANS ISC" type="rss" xmlUrl="https://isc.sans.edu/rssfeed_full.xml" htmlUrl="https://isc.sans.edu" />
</body>
</opml>
"""

CYBER = """<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
<head>
<title>CyberSecurityRSS</title>
</head>
<body>
<outline title="Pwn" text="Pwn">
<outline title="Pwn Blog" text="Pwn Blog" type="rss" xmlUrl="https://pwn.example.org/feed/" />
<outline title="Heap Notes" text="Heap Notes" type="rss" xmlUrl="http://www.heap.example.net/rss.xml" />
</outline>
<outline title="Italiano" text="Italiano">
<outline title="Blog IT" text="Blog IT" type="rss" xmlUrl="https://it.example.it/feed" />
</outline>
<outline title="Offensive Security" text="Offensive Security">
<outline title="Red Blog" text="Red Blog" type="rss" xmlUrl="https://red.example.com/feed" />
</outline>
</body>
</opml>
"""

NEW_FEED = "https://newblog.example.com/feed.xml"
POSTS = [
    {"title": f"Post {i}: kernel fuzzing notes", "link": f"https://newblog.example.com/p/{i}",
     "pub": bj(2026, 12, 27 - i, 9, 0), "desc": "notes"} for i in range(7)
]
POSTS[0]["title"] = "Critical RCE in Widget Server (CVE-2026-1234)"
POSTS[1]["title"] = "Phishing kit targets banks"


class FakeGitHub:
    """按 GitHub REST 的 issue 结构保存状态；记录评论和关闭。"""

    def __init__(self, issues: list[dict]):
        self.issues = {i["number"]: copy.deepcopy(i) for i in issues}
        self.comments: list[tuple[int, str]] = []
        self.closed: list[int] = []

    def get_issue(self, number: int) -> dict:
        return copy.deepcopy(self.issues[number])

    def comment(self, number: int, body: str) -> None:
        self.comments.append((number, body))

    def close_issue(self, number: int) -> None:
        self.closed.append(number)
        self.issues[number].update(state="closed", closed_at="2026-12-28T02:05:00Z")

    def reopen(self, number: int) -> None:
        """用户在手机上重新打开 issue（不是客户端操作，测试里模拟 GitHub 的状态变化）。"""
        self.issues[number].update(state="open", closed_at=None)

    def add_label(self, number: int, name: str) -> None:
        """POST /issues/{n}/labels：已有的不重复。"""
        labels = self.issues[number]["labels"]
        if name not in [x["name"] for x in labels]:
            labels.append({"name": name})

    def remove_label(self, number: int, name: str) -> None:
        """DELETE /issues/{n}/labels/{name}：没有这个标签时真实接口返回 404，客户端忽略。"""
        self.issues[number]["labels"] = [x for x in self.issues[number]["labels"] if x["name"] != name]

    def labels(self, number: int) -> list[str]:
        return [x["name"] for x in self.issues[number]["labels"]]

    def last_comment(self, number: int) -> str:
        return [b for n, b in self.comments if n == number][-1]


def issue(number: int, title: str, login: str = OWNER, state: str = "open") -> dict:
    return {"number": number, "title": title, "body": "", "state": state, "user": {"login": login},
            "created_at": "2026-12-28T02:00:00Z", "closed_at": None, "labels": [{"name": "feed"}]}


@pytest.fixture
def repo(tmp_path):
    """临时仓库：两个合集（CustomRSS 无分组、CyberSecurityRSS 有分组），cfg 基于真实 keed.yml。"""
    root = tmp_path / "repo"
    (root / "config/rss").mkdir(parents=True)
    (root / "config/rss/CustomRSS.opml").write_text(CUSTOM, encoding="utf-8")
    (root / "config/rss/CyberSecurityRSS.opml").write_text(CYBER, encoding="utf-8")
    cfg = load_config()
    cfg["_root"] = str(root)
    cfg["sources"] = [{"name": "CustomRSS", "file": "config/rss/CustomRSS.opml"},
                      {"name": "CyberSecurityRSS", "file": "config/rss/CyberSecurityRSS.opml"}]
    return cfg, root


def run(cfg, root, gh, http, number, action="opened", data_dir=None):
    return handle_feed_issue(root, cfg, number, gh=gh, getter=http, data_dir=data_dir, action=action, now=NOW)


def custom_outlines(root: Path) -> list[dict]:
    tree = ET.parse(root / "config/rss/CustomRSS.opml")
    return [dict(o.attrib) for o in tree.getroot().find("body").findall("outline")]


# ---------------------------------------------------------------- feed+

def test_feed_add_direct_rss_appends_to_custom_opml_replies_preview_and_closes(repo):
    cfg, root = repo
    gh = FakeGitHub([issue(5, f"feed+: {NEW_FEED}")])
    http = FakeHTTP({NEW_FEED: rss("New Blog & <Friends>", POSTS)})

    assert run(cfg, root, gh, http, 5) == 0

    added = custom_outlines(root)[-1]
    assert added["xmlUrl"] == NEW_FEED
    assert added["title"] == added["text"] == "New Blog & <Friends>"
    assert added["keedIssue"] == "5"
    assert "keedCategory" not in added
    # 回复：源标题、最近 5 篇标题和各自的分类（分类名），然后关闭 issue
    body = gh.last_comment(5)
    assert "New Blog & <Friends>" in body
    for p in POSTS[:5]:
        assert p["title"] in body
    assert POSTS[5]["title"] not in body
    # 手动添加的源不填分类：归入大类「个人资讯」（不走安全资讯的关键词规则）
    assert "自动（归入大类「个人资讯」）" in body and "→ 个人资讯" in body
    assert gh.closed == [5]
    # 下一次每日抓取会加载它
    assert NEW_FEED in [f.url for f in load_feeds(cfg)]


HOME = "https://blog.example.net/"
HOME_HTML = b"""<!doctype html><html><head><title>Example Blog</title>
<base href="https://blog.example.net/">
<link rel="stylesheet" href="/s.css">
<link rel="alternate" type="application/atom+xml" title="Atom" href="atom.xml">
<link rel="alternate" type="application/rss+xml; charset=utf-8" title="RSS" href="/feed.xml">
<link rel="Alternate" type="application/rss+xml" title="Comments" href="https://blog.example.net/comments/feed/">
<link rel="alternate" hreflang="en" href="/en/">
</head><body><p>hello</p></body></html>"""


def test_feed_add_homepage_discovers_rss_first_resolves_relative_and_lists_other_candidates(repo):
    cfg, root = repo
    gh = FakeGitHub([issue(6, "feed+:   <https://blog.example.net/>    WEB  ")])
    http = FakeHTTP({HOME: HOME_HTML, "https://blog.example.net/feed.xml": rss("Example Blog", POSTS)})

    run(cfg, root, gh, http, 6)

    assert http.calls == [HOME, "https://blog.example.net/feed.xml"]
    added = custom_outlines(root)[-1]
    assert added == {"title": "Example Blog", "text": "Example Blog", "type": "rss",
                     "xmlUrl": "https://blog.example.net/feed.xml", "htmlUrl": HOME,
                     "keedCategory": "web", "keedIssue": "6"}
    body = gh.last_comment(6)
    assert "https://blog.example.net/comments/feed/" in body and "https://blog.example.net/atom.xml" in body
    # 固定分类：5 篇都分到 Web 安全（即使标题命中别的关键词规则）
    assert body.count("→ Web 安全") == 5
    assert gh.closed == [6]


def test_feed_add_homepage_with_only_atom_uses_atom(repo):
    cfg, root = repo
    html = b'<html><head><link rel="alternate" type="application/atom+xml" href="/atom"></head></html>'
    gh = FakeGitHub([issue(6, "feed+: https://atom.example.com/blog/")])
    atom = (b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Atom Only</title>'
            b'<entry><title>Hello</title><link href="https://atom.example.com/p/1"/>'
            b'<updated>2026-12-27T01:00:00Z</updated></entry></feed>')
    http = FakeHTTP({"https://atom.example.com/blog/": html, "https://atom.example.com/atom": atom})
    run(cfg, root, gh, http, 6)
    assert custom_outlines(root)[-1]["xmlUrl"] == "https://atom.example.com/atom"
    assert gh.closed == [6]


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


EFFECTS = "config/feed_effects.json"


def effects(root: Path) -> dict:
    p = root / EFFECTS
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def without_effects(snap: dict[str, bytes]) -> dict[str, bytes]:
    return {k: v for k, v in snap.items() if k != EFFECTS}


def assert_failed_unchanged(gh, root, before, number, *needles):
    assert snapshot(root) == before, "失败时不能改配置"
    assert gh.closed == []
    body = gh.last_comment(number)
    assert body.startswith("⚠️")
    for s in needles:
        assert s in body


def test_feed_add_already_subscribed_in_any_collection_by_normalized_url(repo):
    cfg, root = repo
    before = snapshot(root)
    gh = FakeGitHub([issue(7, "feed+: https://heap.example.net/rss.xml/?utm_source=x")])
    http = FakeHTTP({})
    run(cfg, root, gh, http, 7)
    assert http.calls == []    # 输入地址就已经订阅过，不用联网
    assert_failed_unchanged(gh, root, before, 7, "已经订阅过", "CyberSecurityRSS/Pwn", "Heap Notes")


def test_feed_add_homepage_whose_discovered_feed_is_already_subscribed(repo):
    cfg, root = repo
    before = snapshot(root)
    html = b'<html><head><link rel="alternate" type="application/rss+xml" href="https://xz.aliyun.com/feed/"></head></html>'
    gh = FakeGitHub([issue(7, "feed+: https://xz.aliyun.com/")])
    http = FakeHTTP({"https://xz.aliyun.com/": html, "https://xz.aliyun.com/feed/": rss("先知", POSTS)})
    run(cfg, root, gh, http, 7)
    assert_failed_unchanged(gh, root, before, 7, "已经订阅过", "CustomRSS", "先知社区")


@pytest.mark.parametrize("title,routes,needle", [
    ("feed+: https://plain.example.com/about",
     {"https://plain.example.com/about": b"<!DOCTYPE html><html><head><title>About</title></head><body>hi</body></html>"},
     "没有找到 RSS/Atom"),
    ("feed+: https://slow.example.com/feed", "timeout", "超时"),
    ("feed+: https://bad.example.com/feed", {"https://bad.example.com/feed": b"\x00\x01 definitely not xml <<<"},
     "解析失败"),
    ("feed+: https://gone.example.com/feed", {}, "404"),
    ("feed+: https://ok.example.com/feed C# 安全", {}, "分类名"),
    ("feed+: ftp://ok.example.com/feed", {}, "不是 http(s) 地址"),
])
def test_feed_add_failures_reply_reason_keep_issue_open_and_change_nothing(repo, title, routes, needle):
    import requests

    cfg, root = repo
    before = snapshot(root)
    gh = FakeGitHub([issue(8, title)])
    if routes == "timeout":
        def http(url, cfg):
            raise requests.ConnectTimeout(f"HTTPSConnectionPool(host='slow.example.com'): timed out")
    else:
        http = FakeHTTP(routes)
    run(cfg, root, gh, http, 8)
    assert_failed_unchanged(gh, root, before, 8, needle)


def test_feed_add_escapes_special_characters_and_keeps_opml_layout(repo):
    cfg, root = repo
    gh = FakeGitHub([issue(9, f"feed+: {NEW_FEED} vuln")])
    http = FakeHTTP({NEW_FEED: rss('Tom & Jerry\'s "<Sec>" Blog', POSTS[:1])})
    run(cfg, root, gh, http, 9)
    expected = CUSTOM.replace(
        "</body>",
        '<outline title="Tom &amp; Jerry\'s &quot;&lt;Sec&gt;&quot; Blog" text="Tom &amp; Jerry\'s &quot;&lt;Sec&gt;&quot; Blog" '
        f'type="rss" xmlUrl="{NEW_FEED}" keedCategory="vuln" keedIssue="9" />\n</body>')
    assert (root / "config/rss/CustomRSS.opml").read_text(encoding="utf-8") == expected
    assert custom_outlines(root)[-1]["title"] == 'Tom & Jerry\'s "<Sec>" Blog'


def test_feed_add_unblocks_previously_blocked_feed(repo):
    cfg, root = repo
    (root / "config/blocked_feeds.txt").write_text(
        "# 说明\nhttps://other.example.com/rss  # #2\nhttp://www.newblog.example.com/feed.xml/  # #3\n", encoding="utf-8")
    gh = FakeGitHub([issue(10, f"feed+: {NEW_FEED}")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 10)
    assert custom_outlines(root)[-1]["xmlUrl"] == NEW_FEED
    assert (root / "config/blocked_feeds.txt").read_text(encoding="utf-8") == \
        "# 说明\nhttps://other.example.com/rss  # #2\n"
    assert "#3" in gh.last_comment(10)
    assert NEW_FEED in [f.url for f in load_feeds(cfg)]


def test_feed_add_of_blocked_feed_that_is_already_in_a_collection_only_unblocks(repo):
    cfg, root = repo
    (root / "config/blocked_feeds.txt").write_text("https://red.example.com/feed  # #4\n", encoding="utf-8")
    custom_before = (root / "config/rss/CustomRSS.opml").read_bytes()
    gh = FakeGitHub([issue(11, "feed+: https://red.example.com/feed/")])
    run(cfg, root, gh, FakeHTTP({}), 11)
    assert (root / "config/rss/CustomRSS.opml").read_bytes() == custom_before
    assert (root / "config/blocked_feeds.txt").read_text(encoding="utf-8") == ""
    assert "解除屏蔽" in gh.last_comment(11) and gh.closed == [11]
    assert "https://red.example.com/feed" in [f.url for f in load_feeds(cfg)]


def test_reopening_applied_feed_add_undoes_only_its_own_outline(repo):
    cfg, root = repo
    original = (root / "config/rss/CustomRSS.opml").read_text(encoding="utf-8")
    other = "https://other.example.org/rss"
    gh = FakeGitHub([issue(12, f"feed+: {NEW_FEED}"), issue(13, f"feed+: {other}")])
    http = FakeHTTP({NEW_FEED: rss("New Blog", POSTS), other: rss("Other", POSTS)})
    run(cfg, root, gh, http, 12)
    run(cfg, root, gh, http, 13)

    gh.reopen(12)
    gh.closed.clear()
    run(cfg, root, gh, http, 12, action="reopened")

    assert [o["keedIssue"] for o in custom_outlines(root) if "keedIssue" in o] == ["13"]
    assert gh.closed == [12]
    assert "撤销" in gh.last_comment(12) and NEW_FEED in gh.last_comment(12)
    gh.reopen(13)
    run(cfg, root, gh, http, 13, action="reopened")
    assert (root / "config/rss/CustomRSS.opml").read_text(encoding="utf-8") == original


def test_non_owner_or_non_command_issue_is_ignored(repo):
    cfg, root = repo
    before = snapshot(root)
    gh = FakeGitHub([issue(14, f"feed+: {NEW_FEED}", login="someone"), issue(15, "read: abcdef012345 x")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("x", POSTS)}), 14)
    run(cfg, root, gh, FakeHTTP({}), 15)
    assert snapshot(root) == before and gh.comments == [] and gh.closed == []


# ---------------------------------------------------------------- feed- / group-

def write_days(data: Path, days: dict[str, list[dict]]) -> None:
    for day, items in days.items():
        p = data / "docs" / "feed" / f"{day}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"v": 1, "date": day, "items": items}, ensure_ascii=False), encoding="utf-8")


def item(feed: str, collection: str, group: str) -> dict:
    return {"id": "0" * 12, "title": "t", "feed": feed, "collection": collection, "group": group}


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    heap, red = "http://www.heap.example.net/rss.xml", "https://red.example.com/feed"
    write_days(d, {
        "2026-12-28": [item(heap, "CyberSecurityRSS", "Pwn"), item(red, "CyberSecurityRSS", "Offensive Security")],
        "2026-12-25": [item(heap, "CyberSecurityRSS", "Pwn"), item(heap, "CyberSecurityRSS", "Pwn"),
                       item("https://pwn.example.org/feed/", "CyberSecurityRSS", "Pwn")],
        "2026-12-22": [item(heap, "CyberSecurityRSS", "Pwn")],          # 第 7 天（含今天）
        "2026-12-21": [item(heap, "CyberSecurityRSS", "Pwn")] * 5,      # 第 8 天：不计
    })
    return d


def test_feed_block_writes_blocked_line_replies_7_day_count_and_closes(repo, data):
    cfg, root = repo
    gh = FakeGitHub([issue(20, "feed-:  <https://heap.example.net/rss.xml>")])
    run(cfg, root, gh, FakeHTTP({}), 20, data_dir=data)

    text = (root / "config/blocked_feeds.txt").read_text(encoding="utf-8")
    assert text.endswith("\nhttp://www.heap.example.net/rss.xml  # #20\n")   # 写 OPML 里的原地址
    assert text.startswith("#")                                              # 新建时带说明注释
    body = gh.last_comment(20)
    assert "近 7 天收录了 4 篇" in body and "Heap Notes" in body
    assert gh.closed == [20]
    urls = [f.url for f in load_feeds(cfg)]
    assert "http://www.heap.example.net/rss.xml" not in urls and "https://pwn.example.org/feed/" in urls


def test_feed_block_matches_normalized_url_exactly_not_substring(repo, data):
    cfg, root = repo
    (root / "config/blocked_feeds.txt").write_text("https://heap.example.net/rss.xml  # #20\n", encoding="utf-8")
    urls = [f.url for f in load_feeds(cfg)]
    assert "http://www.heap.example.net/rss.xml" not in urls
    (root / "config/blocked_feeds.txt").write_text("https://example.org/  # #21\n", encoding="utf-8")
    assert "https://pwn.example.org/feed/" in [f.url for f in load_feeds(cfg)]


def test_feed_block_already_blocked_replies_no_op_and_closes(repo, data):
    cfg, root = repo
    (root / "config/blocked_feeds.txt").write_text("https://red.example.com/feed  # #3\n", encoding="utf-8")
    before = snapshot(root)
    gh = FakeGitHub([issue(21, "feed-: http://www.red.example.com/feed/")])
    run(cfg, root, gh, FakeHTTP({}), 21, data_dir=data)
    assert without_effects(snapshot(root)) == before
    assert effects(root) == {"21": []}          # 无需操作也记下来：效果列表为空
    assert "无需操作" in gh.last_comment(21) and "#3" in gh.last_comment(21)
    assert gh.closed == [21]


def test_feed_block_unknown_feed_fails_and_keeps_open(repo, data):
    cfg, root = repo
    before = snapshot(root)
    gh = FakeGitHub([issue(22, "feed-: https://pwn.example.org/feed/extra")])
    run(cfg, root, gh, FakeHTTP({}), 22, data_dir=data)
    assert_failed_unchanged(gh, root, before, 22, "没有地址为")


def test_reopening_feed_block_removes_only_its_own_line(repo, data):
    cfg, root = repo
    gh = FakeGitHub([issue(23, "feed-: https://red.example.com/feed"), issue(24, "feed-: https://pwn.example.org/feed/")])
    run(cfg, root, gh, FakeHTTP({}), 23, data_dir=data)
    run(cfg, root, gh, FakeHTTP({}), 24, data_dir=data)
    gh.reopen(23)
    gh.closed.clear()
    run(cfg, root, gh, FakeHTTP({}), 23, data_dir=data, action="reopened")
    lines = [l for l in (root / "config/blocked_feeds.txt").read_text(encoding="utf-8").splitlines()
             if l and not l.startswith("#")]
    assert lines == ["https://pwn.example.org/feed/  # #24"]
    assert gh.closed == [23] and "撤销" in gh.last_comment(23)
    assert "https://red.example.com/feed" in [f.url for f in load_feeds(cfg)]


def test_group_block_is_case_insensitive_writes_canonical_names_and_counts(repo, data):
    cfg, root = repo
    gh = FakeGitHub([issue(30, "group-:  cybersecurityrss / PWN ")])
    run(cfg, root, gh, FakeHTTP({}), 30, data_dir=data)
    text = (root / "config/blocked_groups.txt").read_text(encoding="utf-8")
    assert text.startswith("#") and text.endswith("\nCyberSecurityRSS/Pwn  # #30\n")
    body = gh.last_comment(30)
    assert "近 7 天收录了 5 篇" in body and "2 个源" in body
    assert gh.closed == [30]
    urls = [f.url for f in load_feeds(cfg)]
    assert "https://pwn.example.org/feed/" not in urls and "http://www.heap.example.net/rss.xml" not in urls
    assert "https://red.example.com/feed" in urls


def test_group_block_already_blocked_or_excluded_in_yml_is_no_op(repo, data):
    cfg, root = repo
    (root / "config/blocked_groups.txt").write_text("cybersecurityrss/pwn  # #29\n", encoding="utf-8")
    before = snapshot(root)
    gh = FakeGitHub([issue(31, "group-: CyberSecurityRSS/Pwn"), issue(32, "group-: CyberSecurityRSS/Italiano")])
    run(cfg, root, gh, FakeHTTP({}), 31, data_dir=data)
    run(cfg, root, gh, FakeHTTP({}), 32, data_dir=data)
    assert without_effects(snapshot(root)) == before
    assert effects(root) == {"31": [], "32": []}
    assert "#29" in gh.last_comment(31) and "无需操作" in gh.last_comment(31)
    assert "exclude_groups" in gh.last_comment(32)
    assert gh.closed == [31, 32]


@pytest.mark.parametrize("title,needle", [
    ("group-: CyberSecurityRSS/NoSuch", "Offensive Security"),     # 列出可选分组
    ("group-: NoSuchCollection/Pwn", "CustomRSS"),
    ("group-: Pwn", "格式"),
])
def test_group_block_invalid_fails_and_keeps_open(repo, data, title, needle):
    cfg, root = repo
    before = snapshot(root)
    gh = FakeGitHub([issue(33, title)])
    run(cfg, root, gh, FakeHTTP({}), 33, data_dir=data)
    assert_failed_unchanged(gh, root, before, 33, needle)


def test_reopening_group_block_undoes_it(repo, data):
    cfg, root = repo
    gh = FakeGitHub([issue(34, "group-: CyberSecurityRSS/Offensive Security")])
    run(cfg, root, gh, FakeHTTP({}), 34, data_dir=data)
    assert "https://red.example.com/feed" not in [f.url for f in load_feeds(cfg)]
    gh.reopen(34)
    gh.closed.clear()
    run(cfg, root, gh, FakeHTTP({}), 34, data_dir=data, action="reopened")
    assert "https://red.example.com/feed" in [f.url for f in load_feeds(cfg)]
    assert gh.closed == [34] and "撤销" in gh.last_comment(34)


def test_reopening_a_command_that_never_took_effect_retries_it(repo):
    """失败后 issue 保持打开；用户改了标题、关闭再重新打开 → 按新标题重新执行（不是撤销）。"""
    cfg, root = repo
    gh = FakeGitHub([issue(35, f"feed+: {NEW_FEED}")])
    run(cfg, root, gh, FakeHTTP({}), 35)
    assert gh.closed == []
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 35, action="reopened")
    assert custom_outlines(root)[-1]["keedIssue"] == "35" and gh.closed == [35]


# ---------------------------------------------------------------- 每日抓取尊重 keedCategory

def test_daily_run_uses_pinned_keed_category_over_group_map_and_keywords(repo, tmp_path):
    from crawler.daily import run_daily

    cfg, root = repo
    gh = FakeGitHub([issue(40, f"feed+: {NEW_FEED} Mobile")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 40)
    # Pwn 分组映射到 binary；用 keedCategory 固定之后应该以它为准
    tree = (root / "config/rss/CyberSecurityRSS.opml").read_text(encoding="utf-8")
    (root / "config/rss/CyberSecurityRSS.opml").write_text(
        tree.replace('xmlUrl="https://pwn.example.org/feed/"', 'xmlUrl="https://pwn.example.org/feed/" keedCategory="cloud"'),
        encoding="utf-8")
    pwn = [{"title": "Phishing campaign uses heap overflow", "link": "https://pwn.example.org/p/1",
            "pub": bj(2026, 12, 28, 6, 0)}]
    http = FakeHTTP({NEW_FEED: rss("New Blog", POSTS[:2]), "https://pwn.example.org/feed/": rss("Pwn Blog", pwn)})
    data = tmp_path / "data"
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))
    day = json.loads((data / "docs/feed/2026-12-28.json").read_text(encoding="utf-8"))
    cats = {it["url"]: it["category"] for it in day["items"]}
    assert cats == {POSTS[0]["link"]: "mobile", POSTS[1]["link"]: "mobile", "https://pwn.example.org/p/1": "cloud"}


# ---------------------------------------------------------------- 提交到 main：拉取 → 对齐 → 重新应用 → 推送

def git(cwd: Path, *args: str) -> str:
    import subprocess

    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.mark.skipif(__import__("shutil").which("git") is None, reason="没有 git")
def test_push_retry_reapplies_command_on_latest_main_without_losing_concurrent_commit(repo, data, tmp_path):
    from crawler.feedcmd import MainRepo

    cfg, seed = repo
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    for d in (seed,):
        git(d, "init", "-q", "-b", "main")
        git(d, "-c", "user.name=t", "-c", "user.email=t@x", "add", "-A")
        git(d, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q", "-m", "init")
        git(d, "push", "-q", str(remote), "main")
    work, other = tmp_path / "work", tmp_path / "other"
    git(tmp_path, "clone", "-q", str(remote), str(work))
    git(tmp_path, "clone", "-q", str(remote), str(other))
    for d in (work, other):
        git(d, "config", "user.name", "github-actions[bot]")
        git(d, "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    (work / "data" / "docs").mkdir(parents=True)          # 工作流把 data 分支检出在仓库根下面
    (work / "data" / "docs" / "x.json").write_text("{}")

    class Racing(MainRepo):
        """第一次推送前，另一个 issue 的运行抢先往 main 推了一条屏蔽。"""
        raced = False

        def push(self):
            if not Racing.raced:
                Racing.raced = True
                (other / "config/blocked_feeds.txt").write_text("https://red.example.com/feed  # #50\n")
                git(other, "add", "-A")
                git(other, "commit", "-q", "-m", "订阅源：feed- #50 Red Blog")
                git(other, "push", "-q", "origin", "main")
            return super().push()

        def wait(self, attempt):
            pass

    cfg = {**cfg, "_root": str(work)}
    gh = FakeGitHub([issue(51, "feed-: https://pwn.example.org/feed/")])
    handle_feed_issue(work, cfg, 51, gh=gh, getter=FakeHTTP({}), data_dir=data, now=NOW, repo=Racing(work))

    git(other, "pull", "-q", "origin", "main")
    lines = (other / "config/blocked_feeds.txt").read_text(encoding="utf-8").splitlines()
    assert lines == ["https://red.example.com/feed  # #50", "https://pwn.example.org/feed/  # #51"]
    log = git(other, "log", "--format=%an|%s", "-3").splitlines()
    assert log[0] == "github-actions[bot]|订阅源：feed- #51 Pwn Blog"
    assert log[1] == "github-actions[bot]|订阅源：feed- #50 Red Blog"
    assert "data/docs/x.json" not in git(other, "ls-files")
    assert gh.closed == [51] and "已屏蔽" in gh.last_comment(51)


# ---------------------------------------------------------------- 效果记录与撤销状态机

RED = "https://red.example.com/feed"


def loaded(cfg) -> list[str]:
    return [f.url for f in load_feeds(cfg)]


def reopen_and_run(cfg, root, gh, number, http=None, data_dir=None):
    gh.reopen(number)
    run(cfg, root, gh, http or FakeHTTP({}), number, action="reopened", data_dir=data_dir)


def test_reopen_undoes_and_labels_undone_then_reopening_undone_issue_reapplies(repo):
    cfg, root = repo
    gh = FakeGitHub([issue(60, f"feed-: {RED}")])
    run(cfg, root, gh, FakeHTTP({}), 60)
    assert RED not in loaded(cfg) and gh.closed == [60] and gh.labels(60) == ["feed"]

    reopen_and_run(cfg, root, gh, 60)                     # 第一次重新打开 → 撤销
    assert RED in loaded(cfg)
    assert gh.labels(60) == ["feed", "undone"] and gh.closed == [60, 60]
    assert "撤销" in gh.last_comment(60)

    reopen_and_run(cfg, root, gh, 60)                     # 带 undone 的再重新打开 → 重新执行
    assert RED not in loaded(cfg)
    assert gh.labels(60) == ["feed"] and gh.closed == [60, 60, 60]
    assert "已屏蔽" in gh.last_comment(60)

    reopen_and_run(cfg, root, gh, 60)                     # 又一次 → 再撤销
    assert RED in loaded(cfg) and "undone" in gh.labels(60)


def blocked_lines(root: Path) -> list[str]:
    p = root / "config/blocked_feeds.txt"
    return [l for l in p.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")] if p.exists() else []


@pytest.fixture
def block_then_unblock(repo):
    """#1 feed- X（屏蔽）→ #2 feed+ X（X 在合集里，只解除屏蔽）。"""
    cfg, root = repo
    gh = FakeGitHub([issue(1, f"feed-: {RED}"), issue(2, f"feed+: {RED}")])
    run(cfg, root, gh, FakeHTTP({}), 1)
    run(cfg, root, gh, FakeHTTP({}), 2)
    assert RED in loaded(cfg) and gh.closed == [1, 2]
    assert effects(root) == {
        "1": [{"op": "add_block", "file": "config/blocked_feeds.txt", "line": f"{RED}  # #1"}],
        "2": [{"op": "remove_block", "file": "config/blocked_feeds.txt", "line": f"{RED}  # #1"}],
    }
    return cfg, root, gh


def test_undoing_the_unblock_restores_the_block(block_then_unblock):
    cfg, root, gh = block_then_unblock
    reopen_and_run(cfg, root, gh, 2)
    assert RED not in loaded(cfg)
    assert blocked_lines(root) == [f"{RED}  # #1"]          # 原样恢复，仍然记在 #1 名下
    assert "恢复" in gh.last_comment(2) and "undone" in gh.labels(2)
    # 之后再撤销 #1，屏蔽解除
    reopen_and_run(cfg, root, gh, 1)
    assert RED in loaded(cfg) and blocked_lines(root) == []


def test_undoing_the_block_after_it_was_unblocked_keeps_unblocked_and_voids_the_later_restore(block_then_unblock):
    cfg, root, gh = block_then_unblock
    reopen_and_run(cfg, root, gh, 1)                        # 撤销 #1：它的屏蔽行已经被 #2 删了
    assert RED in loaded(cfg) and blocked_lines(root) == []
    assert "#2" in gh.last_comment(1) and "undone" in gh.labels(1)
    assert "1" not in effects(root)
    # 再撤销 #2：它要恢复的屏蔽来自已撤销的 #1，不恢复
    reopen_and_run(cfg, root, gh, 2)
    assert RED in loaded(cfg) and blocked_lines(root) == []
    assert "#1" in gh.last_comment(2)
    assert effects(root) == {}
    # 重新执行 #1（带 undone 标签）：屏蔽重新生效
    reopen_and_run(cfg, root, gh, 1)
    assert RED not in loaded(cfg) and "undone" not in gh.labels(1)


def test_second_block_of_same_feed_is_recorded_as_noop_and_undoing_it_changes_nothing(repo):
    cfg, root = repo
    gh = FakeGitHub([issue(3, f"feed-: {RED}"), issue(4, f"feed-: {RED}/")])
    run(cfg, root, gh, FakeHTTP({}), 3)
    run(cfg, root, gh, FakeHTTP({}), 4)
    assert "无需操作" in gh.last_comment(4) and "#3" in gh.last_comment(4)
    assert effects(root)["4"] == []
    before = without_effects(snapshot(root))
    reopen_and_run(cfg, root, gh, 4)
    assert without_effects(snapshot(root)) == before and RED not in loaded(cfg)
    assert "无需操作" in gh.last_comment(4) and "undone" in gh.labels(4) and gh.closed[-1] == 4
    assert "4" not in effects(root)


def test_undo_of_feed_add_also_restores_the_block_it_removed(repo):
    cfg, root = repo
    (root / "config/blocked_feeds.txt").write_text("http://www.newblog.example.com/feed.xml/  # #3\n", encoding="utf-8")
    gh = FakeGitHub([issue(10, f"feed+: {NEW_FEED} vuln")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 10)
    assert effects(root)["10"] == [
        {"op": "remove_block", "file": "config/blocked_feeds.txt", "line": "http://www.newblog.example.com/feed.xml/  # #3"},
        {"op": "add_outline", "file": "config/rss/CustomRSS.opml",
         "attrs": {"title": "New Blog", "text": "New Blog", "type": "rss", "xmlUrl": NEW_FEED,
                   "keedCategory": "vuln", "keedIssue": "10"}},
    ]
    reopen_and_run(cfg, root, gh, 10)
    assert (root / "config/rss/CustomRSS.opml").read_text(encoding="utf-8") == CUSTOM
    assert blocked_lines(root) == ["http://www.newblog.example.com/feed.xml/  # #3"]


def test_manual_retry_of_an_applied_issue_does_not_apply_twice(repo):
    cfg, root = repo
    gh = FakeGitHub([issue(61, f"feed-: {RED}")])
    run(cfg, root, gh, FakeHTTP({}), 61)
    gh.reopen(61)                       # 例如上次推送成功后没来得及关闭，再手动触发（按 opened 处理）
    run(cfg, root, gh, FakeHTTP({}), 61)
    assert blocked_lines(root) == [f"{RED}  # #61"] and "已经生效" in gh.last_comment(61)
    assert "undone" not in gh.labels(61)


def test_feed_add_of_feed_in_group_blocked_by_issue_is_refused_and_names_that_issue(repo):
    cfg, root = repo
    (root / "config/blocked_groups.txt").write_text("CyberSecurityRSS/Offensive Security  # #7\n", encoding="utf-8")
    before = snapshot(root)
    gh = FakeGitHub([issue(62, f"feed+: {RED}")])
    run(cfg, root, gh, FakeHTTP({}), 62)
    assert_failed_unchanged(gh, root, before, 62, "#7", "撤销")


@pytest.mark.parametrize("key,value,title", [
    ("exclude_feeds", ["red.example"], f"feed+: {RED}"),
    ("exclude_groups", ["Offensive Security"], f"feed+: {RED}"),
    ("exclude_feeds", ["newblog"], f"feed+: {NEW_FEED}"),       # 新源也一样：加进去也会被 keed.yml 排除
])
def test_feed_add_excluded_by_keed_yml_is_refused_with_hint_to_edit_it(repo, key, value, title):
    cfg, root = repo
    cfg[key] = value
    before = snapshot(root)
    gh = FakeGitHub([issue(63, title)])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 63)
    assert_failed_unchanged(gh, root, before, 63, "keed.yml", "手动编辑")


def test_feed_add_strips_control_characters_before_writing_opml(repo):
    cfg, root = repo
    gh = FakeGitHub([issue(64, f"feed+: {NEW_FEED}")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("Bell Blog", POSTS[:1]).replace(b"<title>Bell Blog", b"<title>Bell\x0b\x1b Blog\t \n x")}), 64)
    added = custom_outlines(root)[-1]                       # ET.parse 成功 = 文件是合法 XML
    assert added["title"] == added["text"] == "Bell Blog x"


def test_broken_custom_opml_makes_feed_command_and_daily_fail_loudly(repo, tmp_path):
    from crawler.daily import run_daily
    from crawler.sources import OpmlError

    cfg, root = repo
    (root / "config/rss/CustomRSS.opml").write_text(CUSTOM.replace("</body>", "<outline \x01 /></body>"), encoding="utf-8")
    gh = FakeGitHub([issue(65, f"feed-: {RED}")])
    with pytest.raises(OpmlError, match="CustomRSS"):
        run(cfg, root, gh, FakeHTTP({}), 65)
    assert gh.comments == [] and gh.closed == []
    with pytest.raises(OpmlError):
        run_daily(tmp_path / "data", cfg, getter=FakeHTTP({}), now=NOW)


# ---------------------------------------------------------------- 票 19：分类按 id / 名称匹配，匹配不上就新建

def extra_lines(root: Path) -> list[str]:
    p = root / "config/categories_extra.txt"
    return [l for l in p.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")] if p.exists() else []


@pytest.mark.parametrize("cat,want", [
    ("WEB", "web"),               # id，不区分大小写
    ("web安全", "web"),            # 名称「Web 安全」，忽略空格、不区分大小写
    ("  威胁情报 与恶意软件 ", "threat"),
])
def test_feed_add_category_matches_existing_id_then_name(repo, cat, want):
    cfg, root = repo
    gh = FakeGitHub([issue(70, f"feed+: {NEW_FEED} {cat}")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 70)
    assert custom_outlines(root)[-1]["keedCategory"] == want
    assert extra_lines(root) == [] and "新建" not in gh.last_comment(70)


@pytest.mark.parametrize("cat,cat_id", [
    ("AI Security", "ai-security"),          # ASCII：小写、空格换成 -
    ("供应链安全", "c-30caea"),               # 非 ASCII：c- 加 sha1 前 6 位
    ("C++ Sec", "c-8a6d9c"),                 # ASCII 但有不能放进 id 的字符：同样用 sha1
])
def test_feed_add_unknown_category_creates_it(repo, cat, cat_id):
    cfg, root = repo
    gh = FakeGitHub([issue(71, f"feed+: {NEW_FEED} {cat}")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 71)
    assert extra_lines(root) == [f"{cat_id}\t{cat}  # #71"]
    assert custom_outlines(root)[-1]["keedCategory"] == cat_id
    body = gh.last_comment(71)
    assert f"新建了分类 {cat}（`{cat_id}`）" in body
    assert body.count(f"→ {cat}") == 5                     # 预览按新分类显示
    assert effects(root)["71"][0] == {"op": "add_category", "file": "config/categories_extra.txt",
                                      "line": f"{cat_id}\t{cat}  # #71"}
    assert gh.closed == [71]


def test_new_category_id_never_collides_with_existing_ids(repo):
    cfg, root = repo
    (root / "config/categories_extra.txt").write_text("ai-sec\tAI 安全  # #5\n", encoding="utf-8")
    gh = FakeGitHub([issue(72, f"feed+: {NEW_FEED} AI sec")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 72)
    assert extra_lines(root) == ["ai-sec\tAI 安全  # #5", "ai-sec-2\tAI sec  # #72"]
    assert custom_outlines(root)[-1]["keedCategory"] == "ai-sec-2"


def test_existing_extra_category_is_matched_by_name(repo):
    cfg, root = repo
    (root / "config/categories_extra.txt").write_text("c-850caa\tAI 安全  # #5\n", encoding="utf-8")
    gh = FakeGitHub([issue(73, f"feed+: {NEW_FEED} ai安全")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 73)
    assert extra_lines(root) == ["c-850caa\tAI 安全  # #5"]
    assert custom_outlines(root)[-1]["keedCategory"] == "c-850caa"


OTHER_FEED = "https://other.example.org/rss"


def test_undo_removes_category_created_by_this_issue_when_nothing_else_uses_it(repo):
    cfg, root = repo
    gh = FakeGitHub([issue(74, f"feed+: {NEW_FEED} AI Security")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 74)
    reopen_and_run(cfg, root, gh, 74)
    assert extra_lines(root) == []
    assert (root / "config/rss/CustomRSS.opml").read_text(encoding="utf-8") == CUSTOM
    assert "删除了分类" in gh.last_comment(74) and "AI Security" in gh.last_comment(74)


def test_undo_keeps_created_category_while_another_feed_is_pinned_to_it(repo):
    cfg, root = repo
    http = FakeHTTP({NEW_FEED: rss("New Blog", POSTS), OTHER_FEED: rss("Other", POSTS)})
    gh = FakeGitHub([issue(74, f"feed+: {NEW_FEED} AI Security"), issue(75, f"feed+: {OTHER_FEED} ai security")])
    run(cfg, root, gh, http, 74)
    run(cfg, root, gh, http, 75)
    assert extra_lines(root) == ["ai-security\tAI Security  # #74"]
    assert custom_outlines(root)[-1]["keedCategory"] == "ai-security"

    reopen_and_run(cfg, root, gh, 74)          # #75 的源还固定在这个分类上：保留
    assert extra_lines(root) == ["ai-security\tAI Security  # #74"]
    assert "保留" in gh.last_comment(74)
    reopen_and_run(cfg, root, gh, 75)          # 分类不是 #75 新建的：撤销 #75 不删它
    assert extra_lines(root) == ["ai-security\tAI Security  # #74"]
    assert [o.get("keedIssue") for o in custom_outlines(root)] == [None, None]


@pytest.mark.skipif(__import__("shutil").which("git") is None, reason="没有 git")
def test_push_commits_everything_a_feed_add_with_new_category_changed(repo, tmp_path):
    from crawler.feedcmd import MainRepo

    cfg, seed = repo
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    git(seed, "init", "-q", "-b", "main")
    git(seed, "-c", "user.name=t", "-c", "user.email=t@x", "add", "-A")
    git(seed, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q", "-m", "init")
    git(seed, "push", "-q", str(remote), "main")
    work, check = tmp_path / "work", tmp_path / "check"
    git(tmp_path, "clone", "-q", str(remote), str(work))
    git(work, "config", "user.name", "t")
    git(work, "config", "user.email", "t@x")
    cfg = {**cfg, "_root": str(work)}
    gh = FakeGitHub([issue(76, f"feed+: {NEW_FEED} 供应链安全")])
    handle_feed_issue(work, cfg, 76, gh=gh, getter=FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), now=NOW,
                      repo=MainRepo(work, cfg))
    git(tmp_path, "clone", "-q", str(remote), str(check))
    assert extra_lines(check) == ["c-30caea\t供应链安全  # #76"]
    assert custom_outlines(check)[-1]["keedCategory"] == "c-30caea"
    assert list(effects(check)) == ["76"]
    assert git(check, "status", "--porcelain") == "" and git(work, "status", "--porcelain") == ""


def test_daily_run_puts_articles_of_feed_pinned_to_new_category_under_it(repo, tmp_path):
    from crawler.daily import run_daily

    cfg, root = repo
    gh = FakeGitHub([issue(77, f"feed+: {NEW_FEED} 供应链安全")])
    run(cfg, root, gh, FakeHTTP({NEW_FEED: rss("New Blog", POSTS)}), 77)

    nxt = load_config(root=root)              # 第二天的每日抓取：重新加载配置
    nxt["sources"] = cfg["sources"]
    data = tmp_path / "data"
    run_daily(data, nxt, getter=FakeHTTP({NEW_FEED: rss("New Blog", POSTS[:2])}), now=bj(2026, 12, 28, 7, 30))
    day = json.loads((data / "docs/feed/2026-12-28.json").read_text(encoding="utf-8"))
    assert {it["category"] for it in day["items"]} == {"c-30caea"}
    # feed+ 新建的分类属于 CustomRSS 所在的大类「个人资讯」
    assert [c["id"] for c in day["categories"]][-4:] == ["personal", "c-30caea", "feedly", "media"]
    assert {"id": "c-30caea", "name": "供应链安全", "section": "personal"} in day["categories"]
    assert {it["section"] for it in day["items"]} == {"personal"}
    page = (data / "docs/day/2026-12-28.html").read_text(encoding="utf-8")
    assert "供应链安全" in page
    idx = json.loads((data / "docs/index.json").read_text(encoding="utf-8"))
    assert {"id": "c-30caea", "name": "供应链安全", "section": "personal"} in idx["categories"]
