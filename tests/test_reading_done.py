"""已读列表（票 15）：已关闭、有全文的 read issue → docs/done.json，和待读列表在同一次重建里生成。

接缝沿用 handle_issue / rebuild_reading；GitHub 用假的客户端（test_reading.FakeGitHub），
分页用真实 GitHubClient 套一个假的 HTTP 会话（按 GitHub REST 的分页参数返回）。
"""
from __future__ import annotations

from conftest import FakeHTTP, bj, read_json
from crawler.reading import handle_issue
from test_reading import ENTRY, FakeGitHub, crawl, issue


def test_closing_moves_article_to_done_list_and_reopening_moves_it_back(env):
    cfg, data, http, items = crawl(env, [ENTRY])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}", created_at="2026-12-28T02:02:00Z")])
    docs = data / "docs"
    handle_issue(data, cfg, 42, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))
    assert read_json(docs / "done.json") == {"v": 1, "updated": "2026-12-28 10:05", "items": []}

    gh.close(42, "2026-12-28T13:15:00Z")   # 北京时间 12-28 21:15
    handle_issue(data, cfg, 42, gh=gh, getter=FakeHTTP(), now=bj(2026, 12, 28, 21, 16))

    assert read_json(docs / "reading.json")["items"] == []
    assert read_json(docs / "done.json") == {
        "v": 1,
        "updated": "2026-12-28 21:16",
        "items": [{"id": aid, "title": "Fuzzing the kernel network stack", "source": "Blog A",
                   "time": "12-27 18:30", "url": ENTRY["link"], "issue": 42,
                   "marked": "12-28 10:02", "closed": "12-28 21:15"}],
    }

    gh.reopen(42)
    handle_issue(data, cfg, 42, gh=gh, getter=FakeHTTP(), now=bj(2026, 12, 29, 9, 0))

    assert [it["issue"] for it in read_json(docs / "reading.json")["items"]] == [42]
    assert read_json(docs / "done.json") == {"v": 1, "updated": "2026-12-29 09:00", "items": []}


def test_closed_issue_without_fulltext_stays_out_of_done_list(env):
    cfg, data, http, items = crawl(env, [ENTRY])
    gh = FakeGitHub([issue(43, "read: 0123456789ab")])   # 最近 30 天的列表里没有：抓取失败
    handle_issue(data, cfg, 43, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))

    gh.close(43, "2026-12-28T03:00:00Z")
    handle_issue(data, cfg, 43, gh=gh, getter=FakeHTTP(), now=bj(2026, 12, 28, 11, 0))

    assert not (data / "docs" / "a" / "0123456789ab.json").exists()
    assert read_json(data / "docs" / "done.json")["items"] == []


POST_2 = "https://blog-a.example.com/p/hypervisor-escape"
POST_3 = "https://blog-a.example.com/p/router-firmware"
LONG = "<p>" + "A long enough article body for the feed full-text path. " * 12 + "</p>"


def three_articles(env):
    cfg, data, http, items = crawl(env, [
        ENTRY,
        {"title": "Hypervisor escape write-up", "link": POST_2, "pub": bj(2026, 12, 27, 19, 0),
         "desc": "y", "content": LONG},
        {"title": "Router firmware teardown", "link": POST_3, "pub": bj(2026, 12, 27, 20, 0),
         "desc": "z", "content": LONG},
    ])
    ids = {it["title"]: it["id"] for it in items}
    return (cfg, data, http, ids["Fuzzing the kernel network stack"], ids["Hypervisor escape write-up"],
            ids["Router firmware teardown"])


def test_done_list_is_newest_closed_first_and_an_article_never_appears_in_both_lists(env):
    cfg, data, http, a1, a2, a3 = three_articles(env)
    gh = FakeGitHub([
        issue(41, f"read: {a1}", created_at="2026-12-28T01:00:00Z"),
        issue(42, f"read: {a2}", created_at="2026-12-28T01:30:00Z"),
        issue(43, f"read: {a3}", created_at="2026-12-28T02:00:00Z"),
    ])
    for n in (41, 42, 43):
        handle_issue(data, cfg, n, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))
    # 编号小的反而关得晚：已读按关闭时间排，不按编号或标记时间
    gh.close(43, "2026-12-28T05:00:00Z")
    gh.close(42, "2026-12-28T09:00:00Z")
    gh.close(41, "2026-12-28T12:00:00Z")
    # 读完 a1 后又从每日列表重新标记了一次：新 issue 打开着，a1 算待读，不再出现在已读里
    gh.issues[44] = issue(44, f"read: {a1}", created_at="2026-12-28T13:00:00Z")
    handle_issue(data, cfg, 44, gh=gh, getter=FakeHTTP(), now=bj(2026, 12, 28, 21, 30))

    docs = data / "docs"
    assert [(it["id"], it["issue"]) for it in read_json(docs / "reading.json")["items"]] == [(a1, 44)]
    done = read_json(docs / "done.json")["items"]
    assert [(it["id"], it["issue"], it["closed"]) for it in done] == [
        (a2, 42, "12-28 17:00"), (a3, 43, "12-28 13:00")]


class FakeIssuesAPI:
    """GitHub REST `GET /repos/{repo}/issues` 的假会话（给真实 GitHubClient 用）：
    按 state / creator 过滤，PR 也会出现在结果里（带 pull_request 字段），按创建时间倒序，
    per_page / page 分页，超出最后一页返回空数组。"""

    def __init__(self, repo: str, issues: list[dict]):
        self.repo, self.issues = repo, issues
        self.headers: dict = {}
        self.requests: list[dict] = []

    def request(self, method, url, timeout=None, params=None, **kw):
        import json

        import requests

        assert method == "GET" and url == f"https://api.github.com/repos/{self.repo}/issues", url
        params = dict(params or {})
        self.requests.append(params)
        rows = [i for i in self.issues
                if params.get("state", "open") in ("all", i["state"])
                and params.get("creator") in (None, i["user"]["login"])]
        rows.sort(key=lambda i: i["created_at"], reverse=params.get("direction", "desc") == "desc")
        per, page = int(params.get("per_page", 30)), int(params.get("page", 1))
        r = requests.Response()
        r.status_code, r.url = 200, url
        r._content = json.dumps(rows[(page - 1) * per: page * per]).encode()
        return r


def test_done_list_reads_every_page_of_closed_issues_and_skips_prs_and_other_titles(env):
    from crawler.reading import GitHubClient, rebuild_reading

    cfg, data, http, a1, a2, a3 = three_articles(env)
    owner = cfg["owner"]
    fake = FakeGitHub([issue(n, f"read: {a}") for n, a in ((1, a1), (2, a2), (3, a3))])
    for n in (1, 2, 3):
        handle_issue(data, cfg, n, gh=fake, getter=http, now=bj(2026, 12, 28, 10, 5))

    # 250 个已关闭的 issue / PR（3 页），三篇精读分散在第 1 页和第 3 页；其余是普通 issue、PR、别人开的
    rows = []
    for n in range(10, 260):
        created = f"2026-{1 + n % 12:02d}-{1 + n % 28:02d}T00:{n % 60:02d}:00Z"
        rows.append(issue(n, f"chore: 杂项 {n}", state="closed", created_at=created, closed_at=created))
    rows[5]["pull_request"] = {"url": "x"}
    rows[5]["title"] = f"read: {a2}"                               # PR，标题碰巧是 read: 开头
    rows[6]["user"] = {"login": "someone-else"}
    rows[6]["title"] = f"read: {a2}"                               # 别人开的
    rows.append(issue(1, f"read: {a1}", state="closed", created_at="2026-12-28T01:00:00Z",
                      closed_at="2026-12-28T08:00:00Z"))          # 最新创建 → 第 1 页
    rows.append(issue(2, f"read: {a2}", state="closed", created_at="2025-01-01T00:00:00Z",
                      closed_at="2026-12-28T09:00:00Z"))          # 最早创建 → 最后一页
    rows.append(issue(3, f"read: {a3}", state="closed", created_at="2025-01-01T00:01:00Z",
                      closed_at="2026-12-28T07:00:00Z"))
    api = FakeIssuesAPI(cfg["repo"], rows)
    gh = GitHubClient(cfg["repo"], "test-token", session=api)

    rebuild_reading(data, cfg, gh=gh, now=bj(2026, 12, 28, 18, 0))

    done = read_json(data / "docs" / "done.json")["items"]
    assert [(it["issue"], it["closed"]) for it in done] == [(2, "12-28 17:00"), (1, "12-28 16:00"), (3, "12-28 15:00")]
    closed_pages = [p["page"] for p in api.requests if p["state"] == "closed"]
    assert closed_pages == [1, 2, 3]
    assert all(p["creator"] == owner and p["per_page"] == 100 for p in api.requests)
    assert read_json(data / "docs" / "reading.json")["items"] == []


def test_reading_page_has_todo_and_done_columns_with_closed_time_fulltext_and_images(env):
    from conftest import FakeImages, make_image

    cfg, data, http, a1, a2, a3 = three_articles(env)
    gh = FakeGitHub([issue(41, f"read: {a1}", created_at="2026-12-28T01:00:00Z"),
                     issue(42, f"read: {a2}", created_at="2026-12-28T01:30:00Z")])
    images = FakeImages({"https://blog-a.example.com/crash.png": ("image/png", make_image(300, 200))})
    for n in (41, 42):
        handle_issue(data, cfg, n, gh=gh, getter=http, image_getter=images, now=bj(2026, 12, 28, 10, 5))
    gh.close(41, "2026-12-28T13:15:00Z")   # 带图的那篇读完了
    handle_issue(data, cfg, 41, gh=gh, getter=FakeHTTP(), now=bj(2026, 12, 28, 21, 16))

    docs = data / "docs"
    page = (docs / "reading.html").read_text(encoding="utf-8")
    assert '<section id="todo">' in page and '<section id="done">' in page
    todo, done = page.split('<section id="todo">', 1)[1].split('<section id="done">', 1)
    assert "待读" in todo and "Hypervisor escape write-up" in todo and "Fuzzing the kernel" not in todo
    assert "已读" in done and "Fuzzing the kernel network stack" in done and "Hypervisor" not in done
    assert "关闭于 12-28 21:15" in done and "标记于 12-28 09:00" in done
    assert "<details>" in done and f'src="a/{a1}/1.png"' in done and 'width="300"' in done
    assert '<a href="#done">已读 (1)</a>' in page and '<a href="#todo">待读 (1)</a>' in page

    index = (docs / "index.html").read_text(encoding="utf-8")
    assert '<a href="reading.html">精读</a>' in index
