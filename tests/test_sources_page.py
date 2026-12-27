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
    (root / "config/blocked_groups.txt").write_text("# 注释\n\nBig/Blogs # #13\nGhost/Gone  # #14\n", encoding="utf-8")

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

    assert by_url[FEED_A] == {"url": FEED_A, "title": "Blog A", "section": "security", "collection": "CustomRSS", "group": "",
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

    # 已屏蔽分组直接来自屏蔽列表文件（按文件顺序）和 keed.yml（collection 为 null：所有合集里的同名分组）
    assert src["blocked_groups"] == [
        {"collection": "Big", "group": "Blogs", "issue": 13, "feeds": 1},
        {"collection": "Ghost", "group": "Gone", "issue": 14, "feeds": 0},     # OPML 里已经没有的分组也列出
        {"collection": None, "group": "Italiano", "issue": None, "feeds": 1},
        {"collection": None, "group": "reddit", "issue": None, "feeds": 0},
    ]


def test_missing_block_list_files_mean_nothing_is_blocked(env):
    cfg, data, set_feeds = env
    set_feeds([("Misc", "Blog A", FEED_A)])
    assert not (Path(cfg["_root"]) / "config/blocked_feeds.txt").exists()

    run_daily(data, cfg, getter=FakeHTTP({FEED_A: rss("Blog A", [])}), now=bj(2026, 12, 28, 7, 41))

    src = read_json(data / "docs" / "sources.json")
    assert [(f["url"], f["blocked"], f["status"]) for f in src["feeds"]] == [(FEED_A, None, "ok")]
    # 只剩 keed.yml 的 exclude_groups（直接列出，不从源反推）
    assert src["blocked_groups"] == [{"collection": None, "group": g, "issue": None, "feeds": 0}
                                     for g in cfg["exclude_groups"]]


# ---------------------------------------------------------------- sources.html（node 执行页面脚本）

NODE = shutil.which("node") or shutil.which("nodejs")
needs_node = pytest.mark.skipif(not NODE, reason="没有 node，跳过页面脚本的执行测试")

# 最小假 DOM：getElementById 返回可写 value/innerHTML/textContent/hidden 的对象，可以登记和触发事件。
# 动作：input/change（改 value 再触发）、click、submit（带 preventDefault 的事件）、snap（记录当前状态）。
HARNESS = r"""
const vm = require("vm");
const [script, data, actions] = [process.argv[1], process.argv[2], JSON.parse(process.argv[3])];
const els = {};
function el(id) { return els[id] = els[id] || { id, value: "", innerHTML: "", textContent: "", hidden: false, ls: {},
  addEventListener(t, f) { (this.ls[t] = this.ls[t] || []).push(f); },
  insertAdjacentHTML(pos, h) { this.innerHTML += h; },
  setAttribute(k, v) { this[k] = v; }, removeAttribute(k) { delete this[k]; } }; }
function fire(id, type) { let stopped = false;
  (el(id).ls[type] || []).forEach((f) => f({ type, target: el(id), preventDefault() { stopped = true; } })); return stopped; }
const opened = [];
const window = { open: (u) => { opened.push(u); return null; } };
const ctx = { document: { getElementById: el }, window, location: { href: "" }, encodeURIComponent, setTimeout, Promise,
  fetch: (u) => Promise.resolve(data === "fail" ? { ok: false, status: 404 }
    : { ok: true, status: 200, json: () => Promise.resolve(JSON.parse(data)) }) };
const snaps = [];
const snap = () => snaps.push({ list: el("list").innerHTML, blocked: el("blocked").innerHTML, more: !el("more").hidden,
  moreText: el("more").textContent, msg: el("msg").textContent, addmsg: el("addmsg").innerHTML || el("addmsg").textContent,
  opened: opened.slice() });
vm.runInNewContext(script, ctx);
setTimeout(() => {
  for (const a of actions) {
    if (a.type === "input" || a.type === "change") { el(a.id).value = a.value; fire(a.id, a.type); }
    else if (a.type === "click") fire(a.id, "click");
    else if (a.type === "submit") { el("addurl").value = a.url; el("addcat").value = a.cat || "";
      fire("addcat", "change"); el("addnew").value = a.newcat || "";
      snaps.push({ prevented: fire("add", "submit"), newHidden: el("addnew").hidden }); }
    else if (a.type === "snap") snap();
  }
  snap();
  process.stdout.write(JSON.stringify(snaps), () => process.exit(0));   // 输出较大，写完再退出
}, 50);
"""


def run_page(data: Path, actions: list[dict] = (), json_text: str | None = None) -> list[dict]:
    page = (data / "docs" / "sources.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
    assert len(scripts) == 1
    if json_text is None:
        json_text = (data / "docs" / "sources.json").read_text(encoding="utf-8")
    out = subprocess.run([NODE, "-e", HARNESS, scripts[0], json_text, json.dumps(list(actions))],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def rows(list_html: str) -> list[str]:
    return [html.unescape(u) for u in re.findall(r'<li data-url="([^"]*)"', list_html)]


def test_sources_page_is_static_with_add_form_on_top_and_text_without_js(sources_env):
    _, data = sources_env
    page = (data / "docs" / "sources.html").read_text(encoding="utf-8")
    assert page.index('id="add"') < page.index('id="list"')           # 添加表单在页首
    assert '<option value="">自动分类（个人资讯）</option>' in page
    assert '<option value="cloud">云与 AI 安全</option>' in page       # 8 类都在下拉框里
    assert "<noscript>" in page and "sources.json" in page             # 没有 JS 时有说明


@needs_node
def test_default_view_groups_unblocked_feeds_with_block_buttons(sources_env):
    _, data = sources_env
    s = run_page(data)[-1]
    assert rows(s["list"]) == [FEED_A, FEED_P, FEED_M1, FEED_M2]      # 被屏蔽的不在主列表
    links = [issue_query(h) for h in hrefs(s["list"]) if h.startswith(NEW_ISSUE)]
    assert {"labels": "feed", "title": f"feed-: {FEED_M1}"} in links
    assert {"labels": "feed", "title": "group-: Big/Misc"} in links
    assert not any(q["title"].startswith("group-: CustomRSS") for q in links)   # 未分组的没有「屏蔽分组」
    assert "近 7 天 8 篇" in s["list"] and "精读 2" in s["list"]
    assert "共 7 个源" in s["msg"]


@needs_node
def test_blocked_feeds_and_groups_are_listed_separately_with_their_issue(sources_env):
    _, data = sources_env
    b = run_page(data)[-1]["blocked"]
    assert FEED_BLK in b and "Big / Blogs" in b and "Italiano（所有合集）" in b and "keed.yml" in b
    assert 'href="https://github.com/kangqf/keed/issues/12"' in b
    assert 'href="https://github.com/kangqf/keed/issues/13"' in b
    assert FEED_X not in b and FEED_IT not in b       # 整组屏蔽的源只在分组下计数，不逐个列出


@needs_node
def test_search_filters_by_name_or_url_and_sort_orders_by_week_read_or_failure(sources_env):
    _, data = sources_env
    snaps = run_page(data, [
        {"type": "input", "id": "q", "value": "M1"}, {"type": "snap"},
        {"type": "input", "id": "q", "value": "plain.example"}, {"type": "snap"},
        {"type": "input", "id": "q", "value": ""},
        {"type": "change", "id": "sort", "value": "week"}, {"type": "snap"},
        {"type": "change", "id": "sort", "value": "read"}, {"type": "snap"},
        {"type": "change", "id": "sort", "value": "fail"}, {"type": "snap"},
    ])
    assert rows(snaps[0]["list"]) == [FEED_M1]                       # 源名
    assert rows(snaps[1]["list"]) == [FEED_P]                        # 地址
    assert rows(snaps[2]["list"]) == [FEED_A, FEED_M2, FEED_P, FEED_M1]   # 8、1、0、0（相同的保持原顺序）
    assert rows(snaps[3]["list"]) == [FEED_A, FEED_M1, FEED_P, FEED_M2]   # 2、1、0、0
    assert rows(snaps[4]["list"])[0] == FEED_P                       # 失败的在前


@needs_node
@pytest.mark.parametrize("url,cat,title", [
    (" https://new.example.com/blog?a=1&b=2 ", "web", "feed+: https://new.example.com/blog?a=1&b=2 web"),
    ("https://new.example.com/feed", "", "feed+: https://new.example.com/feed"),
])
def test_add_button_opens_prefilled_feed_issue(sources_env, url, cat, title):
    _, data = sources_env
    s = run_page(data, [{"type": "submit", "url": url, "cat": cat}])
    assert s[0]["prevented"] is True
    assert [issue_query(u) for u in s[-1]["opened"]] == [{"labels": "feed", "title": title}]
    if cat:   # encodeURIComponent：& ? = 空格 + 都被编码
        assert s[-1]["opened"][0] == (NEW_ISSUE + "?labels=feed&title=feed%2B%3A%20https%3A%2F%2Fnew.example.com"
                                      "%2Fblog%3Fa%3D1%26b%3D2%20web")


@needs_node
@pytest.mark.parametrize("url", ["", "new.example.com", "javascript:alert(1)"])
def test_add_button_rejects_non_http_url(sources_env, url):
    _, data = sources_env
    s = run_page(data, [{"type": "submit", "url": url}])[-1]
    assert s["opened"] == [] and "http" in s["addmsg"]


@needs_node
def test_add_form_works_even_if_sources_json_fails_to_load(sources_env):
    _, data = sources_env
    s = run_page(data, [{"type": "submit", "url": "https://n.example.com/rss"}], json_text="fail")[-1]
    assert "加载失败" in s["msg"]
    assert len(s["opened"]) == 1


@needs_node
def test_long_list_renders_in_batches_of_100(env):
    cfg, data, set_feeds = env
    set_feeds([(f"G{i // 50}", f"Feed {i}", f"https://f{i}.example.com/rss") for i in range(250)])
    run_daily(data, cfg, getter=FakeHTTP(), now=bj(2026, 12, 28, 7, 41))
    snaps = run_page(data, [
        {"type": "snap"}, {"type": "click", "id": "more"}, {"type": "snap"}, {"type": "click", "id": "more"}, {"type": "snap"},
        {"type": "input", "id": "q", "value": "f1"}, {"type": "snap"},
    ])
    assert [len(rows(s["list"])) for s in snaps[:3]] == [100, 200, 250]
    assert [s["more"] for s in snaps[:3]] == [True, True, False]
    assert "150" in snaps[0]["moreText"]
    assert rows(snaps[2]["list"])[100] == "https://f100.example.com/rss"
    # 过滤后从第一批重新渲染：f1、f10–f19、f100–f199 共 111 个，先显示 100 个
    assert len(rows(snaps[3]["list"])) == 100 and snaps[3]["more"] is True
    # 分组标题跨批次不重复
    assert snaps[2]["list"].count("group-%3A%20CustomRSS%2FG2") == 1


# ---------------------------------------------------------------- 票 19：分类下拉框（含新建的分类和「新分类…」）

@pytest.fixture
def extra_cat_env(env):
    cfg, data, set_feeds = env
    root = Path(cfg["_root"])
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config/categories_extra.txt").write_text("c-30caea\t供应链安全  # #77\n", encoding="utf-8")
    from crawler.config import load_config

    cfg = {**load_config(root=root), "sources": cfg["sources"], "fetch": cfg["fetch"]}
    set_feeds([("", "Blog A", FEED_A)])
    run_daily(data, cfg, getter=FakeHTTP({FEED_A: rss("Blog A", [])}), now=bj(2026, 12, 28, 7, 41))
    return cfg, data


def test_category_list_in_sources_json_and_dropdown_includes_new_categories(extra_cat_env):
    _, data = extra_cat_env
    src = read_json(data / "docs" / "sources.json")
    assert [c["id"] for c in src["categories"]][-4:] == ["personal", "c-30caea", "feedly", "media"]
    page = (data / "docs" / "sources.html").read_text(encoding="utf-8")
    opts = re.findall(r'<option value="([^"]*)">([^<]*)</option>', page.split('id="addcat"')[1].split("</select>")[0])
    assert opts[0] == ("", "自动分类（个人资讯）") and ("c-30caea", "供应链安全") in opts
    # 下拉框按大类分组：新分类在「个人资讯」组里
    personal = page.split('<optgroup label="个人资讯">')[1].split("</optgroup>")[0]
    assert 'value="c-30caea"' in personal and 'value="misc"' not in personal
    assert opts[-1][1] == "新分类…"


def test_page_script_takes_command_prefixes_from_python():
    """前缀只在 crawler/site.py 定义：页面脚本模板里不能再写死。"""
    from crawler.sources_page import _SCRIPT

    for p in ("feed+:", "feed-:", "group-:"):
        assert p not in _SCRIPT


@needs_node
def test_new_category_option_shows_input_and_generates_feed_add_with_the_name(extra_cat_env):
    _, data = extra_cat_env
    s = run_page(data, [{"type": "submit", "url": "https://n.example.com/rss", "cat": "__new__", "newcat": "  AI  Agent 安全 "}])
    assert s[0]["newHidden"] is False
    assert [issue_query(u) for u in s[-1]["opened"]] == [{"labels": "feed", "title": "feed+: https://n.example.com/rss AI Agent 安全"}]
    s = run_page(data, [{"type": "submit", "url": "https://n.example.com/rss", "cat": "__new__", "newcat": "  "}])[-1]
    assert s["opened"] == [] and "分类名" in s["addmsg"]
    s = run_page(data, [{"type": "submit", "url": "https://n.example.com/rss", "cat": "c-30caea"}])
    assert s[0]["newHidden"] is True
    assert [issue_query(u) for u in s[-1]["opened"]] == [{"labels": "feed", "title": "feed+: https://n.example.com/rss c-30caea"}]


def test_group_rules_never_block_ungrouped_feeds_in_crawler_or_page(env):
    """「合集/」这种空分组的屏蔽行不会屏蔽没有分组的源；抓取端和页面用同一个判断。"""
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED_A)])
    (Path(cfg["_root"]) / "config/blocked_groups.txt").write_text("CustomRSS/  # #15\n", encoding="utf-8")
    http = FakeHTTP({FEED_A: rss("Blog A", [])})
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 41))
    assert http.calls == [FEED_A]                                # 抓取端照常抓
    src = read_json(data / "docs" / "sources.json")
    assert [(f["url"], f["blocked"]) for f in src["feeds"]] == [(FEED_A, None)]


@needs_node
def test_summary_says_updated_time_is_beijing_time(sources_env):
    _, data = sources_env
    assert read_json(data / "docs" / "sources.json")["updated"] == "2026-12-28 07:41"   # JSON 值不变
    assert "更新于 2026-12-28 07:41（北京时间）" in run_page(data)[-1]["msg"]
