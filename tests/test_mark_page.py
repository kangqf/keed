"""📖 短链接跳转页 docs/m.html（推送端消息里的 <site>/m.html#<id>）：抓取端每天写站点时输出。

测试接缝：每日运行入口 run_daily；页面里的跳转脚本用 node 在假的 location/document 上执行（没有 node 时跳过）。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from urllib.parse import unquote

from crawler.daily import run_daily

from conftest import FakeHTTP, bj, rss

NODE = shutil.which("node") or shutil.which("nodejs")

# 在 node 里执行页面脚本：只提供脚本用得到的最小 DOM（getElementById 返回可写 textContent/href 的对象）
HARNESS = r"""
const vm = require("vm");
const [script, hash, shard] = [process.argv[1], process.argv[2], process.argv[3] || "none"];
const els = {};
const document = { getElementById: (id) => (els[id] = els[id] || { textContent: "",
  setAttribute(k, v) { this[k] = v; }, removeAttribute(k) { delete this[k]; } }) };
let redirected = null;
const location = { hash, replace: (u) => { redirected = u; }, assign: (u) => { redirected = u; },
  set href(u) { redirected = u; } };
const fetched = [];
const ctx = { document, location, encodeURIComponent, decodeURIComponent, setTimeout, clearTimeout, Promise };
if (shard !== "nofetch") {
  ctx.fetch = (u) => { fetched.push(u);
    if (shard === "fail") return Promise.reject(new Error("offline"));
    if (shard === "none") return Promise.resolve({ ok: false, status: 404, json: () => Promise.resolve(null) });
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(JSON.parse(shard)) }); };
}
vm.runInNewContext(script, ctx);
setTimeout(() => {
  const text = Object.values(els).map((e) => e.textContent).join("\n");
  console.log(JSON.stringify({ redirected, text, fetched }));
  process.exit(0);
}, 100);
"""


@pytest.fixture
def mark_page(env):
    cfg, data, set_feeds = env
    set_feeds([("", "Dead", "https://dead.example.com/feed")])
    run_daily(data, cfg, getter=FakeHTTP(), now=bj(2026, 12, 28, 7, 41))
    return (data / "docs" / "m.html").read_text(encoding="utf-8")


def run_script(page: str, hash_: str, shard: str = "none") -> dict:
    """shard：标题分片的 JSON 文本；"none"=404，"fail"=网络失败，"nofetch"=浏览器没有 fetch。"""
    scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
    assert len(scripts) == 1
    out = subprocess.run([NODE, "-e", HARNESS, scripts[0], hash_, shard], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_daily_run_writes_mark_page_next_to_index(mark_page):
    assert mark_page.startswith("<!doctype html>")
    assert "noindex" in mark_page  # 跳转页不需要被搜索引擎收录


needs_node = pytest.mark.skipif(not NODE, reason="没有 node，跳过跳转脚本的执行测试")


@needs_node
def test_valid_id_redirects_to_prefilled_read_issue(mark_page):
    r = run_script(mark_page, "#e1962df21aa4")
    assert r["redirected"] == "https://github.com/kangqf/keed/issues/new?labels=read&title=read%3A%20e1962df21aa4"


@needs_node
@pytest.mark.parametrize("hash_", ["", "#", "#e1962df21aa", "#e1962df21aa4f", "#e1962df21aaz",
                                   "#e1962df21aa4&title=x", "#../../evil", "#e1962df21aa4%0a"])
def test_invalid_id_shows_explanation_and_does_not_redirect(mark_page, hash_):
    r = run_script(mark_page, hash_)
    assert r["redirected"] is None
    assert "12 位十六进制" in r["text"]


@needs_node
def test_uppercase_id_is_accepted_and_lowercased(mark_page):
    r = run_script(mark_page, "#E1962DF21AA4")
    assert r["redirected"].endswith("title=read%3A%20e1962df21aa4")


ID_ONLY = "https://github.com/kangqf/keed/issues/new?labels=read&title=read%3A%20e1962df21aa4"


@needs_node
def test_title_found_in_shard_is_prefilled_into_issue_title(mark_page):
    shard = json.dumps({"v": 1, "titles": {"e1962df21aa4": "Spring  RCE /深入分析 (CVE-2026-1)"}})
    r = run_script(mark_page, "#e1962df21aa4", shard)
    assert r["fetched"] == ["titles/e.json"]
    assert r["redirected"].startswith("https://github.com/kangqf/keed/issues/new?labels=read&title=")
    title = unquote(r["redirected"].split("&title=", 1)[1])
    assert title == "read: e1962df21aa4 Spring RCE /深入分析 (CVE-2026-1)"


@needs_node
def test_long_title_is_truncated_to_120_chars(mark_page):
    shard = json.dumps({"v": 1, "titles": {"e1962df21aa4": "长" * 300}})
    r = run_script(mark_page, "#e1962df21aa4", shard)
    assert unquote(r["redirected"].split("&title=", 1)[1]) == "read: e1962df21aa4 " + "长" * 120


@needs_node
@pytest.mark.parametrize("shard", ["none", "fail", "nofetch", json.dumps({"v": 1, "titles": {}})])
def test_title_lookup_miss_or_failure_falls_back_to_id_only(mark_page, shard):
    r = run_script(mark_page, "#e1962df21aa4", shard)
    assert r["redirected"] == ID_ONLY


def test_daily_run_writes_title_shards_for_recent_items(env):
    cfg, data, set_feeds = env
    set_feeds([("", "F", "https://f.example.com/feed")])
    ents = [{"title": "Kubernetes escape", "link": "https://f.example.com/1", "pub": bj(2026, 12, 28, 6)}]
    run_daily(data, cfg, getter=FakeHTTP({"https://f.example.com/feed": rss("F", ents)}), now=bj(2026, 12, 28, 7, 30))
    day = json.loads((data / "docs" / "feed" / "2026-12-28.json").read_text(encoding="utf-8"))
    it = day["items"][0]
    shard = json.loads((data / "docs" / "titles" / f"{it['id'][0]}.json").read_text(encoding="utf-8"))
    assert shard["v"] == 1 and shard["titles"][it["id"]] == "Kubernetes escape"
    # 16 个分片都存在（空的也写），跳转页取不到时走 404 以外的正常路径
    assert sorted(p.stem for p in (data / "docs" / "titles").glob("*.json")) == list("0123456789abcdef")
