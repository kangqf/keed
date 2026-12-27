"""站点数据输出（data 分支的 docs/ 目录，由 GitHub Pages 发布）。"""
from __future__ import annotations

import html
import json
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

SCHEMA_VERSION = 1
SITE_NAME = "keed 个人资讯"   # 首页、每日页面和推送标题（pusher/digest.py 里同名常量）


def categories_meta(cfg: dict) -> list[dict]:
    """站点 JSON 里的分类列表：id、名称、所属大类（按大类顺序）。"""
    first = (cfg.get("sections") or [{"id": ""}])[0]["id"]
    return [{"id": c["id"], "name": c["name"], "section": c.get("section", first)} for c in cfg["categories"]]


def sections_meta(cfg: dict) -> list[dict]:
    """站点 JSON 里的大类列表：id、名称、分类 id（包括 feed+ 新建的分类）。"""
    cats = categories_meta(cfg)
    secs = cfg.get("sections") or [{"id": "", "name": ""}]
    return [{"id": s["id"], "name": s["name"], "categories": [c["id"] for c in cats if c["section"] == s["id"]]}
            for s in secs]


def rank_key(it: dict, long_chars: int):
    """排序：highlight 优先 → 内容较长 → 发布时间新。pusher/ranking.py 有同样实现，改动需同步。"""
    return (0 if it.get("hot") else 1, 0 if it.get("len", 0) >= long_chars else 1, -(it.get("ts") or 0))


MARK_TITLE_MAX = 120   # 预填 issue 标题里文章标题的最大字符数（m.html 脚本里同一个值）
TITLE_INDEX_DAYS = 14  # docs/titles/ 分片覆盖最近多少天（推送端最多回看 7 天）

# issue 命令的标题前缀（只在这里定义）：精读 read:；订阅源 feed+: / feed-: / group-:（票 17）。
# .github/workflows/*.yml 的 if 条件里写着同样的前缀（tests/test_feed_workflow.py 校验一致），
# sources.html 的脚本用的前缀由 sources_page 从这里写进页面。
READ_PREFIX = "read:"
FEED_ADD = "feed+:"
FEED_BLOCK = "feed-:"
GROUP_BLOCK = "group-:"
FEED_PREFIXES = (FEED_ADD, FEED_BLOCK, GROUP_BLOCK)
FEED_LABEL = "feed"    # 订阅源命令 issue 的标签

# 网页上「更新于 …」后面的时区说明。站点时间都按 config/keed.yml 的 timezone_offset（8，北京时间）生成，
# JSON 里的 updated 只有时间不带时区；tests/test_tz_display.py 校验 timezone_offset 仍是 8。
TZ_NAME = "北京时间"
TZ_NOTE = f"（{TZ_NAME}）"


def mark_title(item_id: str, title: str = "") -> str:
    """精读 issue 的标题：`read: <id> <文章标题>`。工作流只认前面的 id，后面的标题方便在新建页一眼看出是哪篇。"""
    t = " ".join((title or "").split())[:MARK_TITLE_MAX]
    return f"{READ_PREFIX} {item_id} {t}".rstrip()


def mark_url(repo: str, item_id: str, title: str = "") -> str:
    return f"https://github.com/{repo}/issues/new?labels=read&title=" + quote(mark_title(item_id, title), safe="")


def feed_issue_base(repo: str) -> str:
    """订阅源命令新建 issue 链接的前缀，后面接 URL 编码后的标题。sources.html 的脚本也用它（加 encodeURIComponent）。"""
    return f"https://github.com/{repo}/issues/new?labels={FEED_LABEL}&title="


def feed_block_url(repo: str, url: str) -> str:
    """屏蔽订阅源：`feed-: <url>`（每日网页的 🚫、健康页的「移除」）。"""
    return feed_issue_base(repo) + quote(f"{FEED_BLOCK} {url.strip()}", safe="")


def dump_json(path: Path, obj) -> None:
    """紧凑 JSON 原子写入（先写 .tmp 再替换）。站点和精读输出共用。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


def write_day(docs: Path, day: str, new_items: list[dict], stats: dict, cfg: dict, updated: str) -> dict:
    """写 docs/feed/<day>.json；同一天重跑时与已有内容合并（按 id 去重）。"""
    path = docs / "feed" / f"{day}.json"
    old = load_json(path, {}) or {}
    items = {it["id"]: it for it in old.get("items", [])}
    for it in new_items:
        items.setdefault(it["id"], it)
    merged = sorted(items.values(), key=lambda it: rank_key(it, cfg["long_content_chars"]))
    old_stats = old.get("stats") or {}
    st = dict(stats)
    st["new"] = old_stats.get("new", 0) + stats.get("new", 0)
    obj = {
        "v": SCHEMA_VERSION,
        "date": day,
        "updated": updated,
        "count": len(merged),
        "stats": st,
        "sections": sections_meta(cfg),
        "categories": categories_meta(cfg),
        "items": merged,
    }
    if cfg.get("push_categories") is not None:
        obj["push"] = cfg["push_categories"]   # 推送白名单（分类 id），推送端只推这些分类；没有这个字段 = 全部推送
    dump_json(path, obj)
    return obj


def prune(docs: Path, today: date, keep_days: int) -> list[str]:
    cutoff = (today - timedelta(days=keep_days)).isoformat()
    removed = []
    for sub, ext in (("feed", ".json"), ("day", ".html")):
        d = docs / sub
        if not d.exists():
            continue
        for p in d.glob(f"*{ext}"):
            if p.stem < cutoff:
                p.unlink()
                removed.append(f"{sub}/{p.name}")
    return removed


def write_index(docs: Path, cfg: dict, updated: str) -> dict:
    days = []
    for p in sorted((docs / "feed").glob("*.json"), reverse=True):
        obj = load_json(p, {}) or {}
        days.append({"date": p.stem, "count": obj.get("count", 0)})
    idx = {
        "v": SCHEMA_VERSION,
        "updated": updated,
        "site": cfg.get("site_url", ""),
        "repo": cfg.get("repo", ""),
        "sections": sections_meta(cfg),
        "categories": categories_meta(cfg),
        "days": days,
    }
    dump_json(docs / "index.json", idx)
    (docs / ".nojekyll").write_text("", encoding="utf-8")
    _write_index_html(docs, idx)
    write_mark_page(docs, cfg.get("repo", ""))
    write_title_index(docs)
    return idx


_CSS = """
:root{color-scheme:light dark;--fg:#1d1d1f;--sub:#6e6e73;--line:#e5e5ea;--bg:#fff;--acc:#0a66c2}
@media(prefers-color-scheme:dark){:root{--fg:#f2f2f7;--sub:#a1a1a6;--line:#3a3a3c;--bg:#1c1c1e;--acc:#64a8ff}}
body{margin:0 auto;max-width:860px;padding:16px;font:15px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Noto Sans SC",sans-serif;color:var(--fg);background:var(--bg)}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
h1{font-size:22px;margin:8px 0 4px}h2{font-size:17px;margin:24px 0 6px;padding-bottom:4px;border-bottom:1px solid var(--line)}
h2.sec{font-size:19px;margin-top:32px;border-bottom:2px solid var(--fg)}h3{font-size:16px;margin:18px 0 6px}
.sub{color:var(--sub);font-size:13px}ul{list-style:none;padding:0;margin:0}
li{padding:6px 0;border-bottom:1px dashed var(--line)}li .m{color:var(--sub);font-size:12px}
.mark{margin-left:6px;font-size:13px}.block{margin-left:6px;opacity:.6}nav a{margin-right:10px}
.tabs{margin:12px 0 0;font-size:15px}
"""


def html_page(title: str, body: str) -> str:
    """站点网页的公共外壳（含样式）。站点和精读页面共用。"""
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{html.escape(title)}</title><style>{_CSS}</style></head><body>{body}</body></html>")


def _day_sections(day_obj: dict) -> list[dict]:
    """列表数据里的大类；没有 sections 的旧数据当成一个没有名字的大类，包含全部分类。"""
    secs = day_obj.get("sections")
    if secs:
        return secs
    return [{"id": "", "name": "", "categories": [c["id"] for c in day_obj.get("categories", [])]}]


def write_day_html(docs: Path, day_obj: dict, cfg: dict) -> None:
    """每日页面：按大类分节（大类只有一个分类时不再列分类标题），大类内按分类、排序键排列。"""
    repo = cfg.get("repo", "")
    long_chars = cfg["long_content_chars"]
    groups: dict[str, list[dict]] = {}
    for it in day_obj["items"]:
        groups.setdefault(it.get("category", "misc"), []).append(it)
    names = {c["id"]: c["name"] for c in day_obj["categories"]}
    parts = [
        f'<nav class="sub"><a href="../index.html">← 全部日期</a></nav>',
        f"<h1>{SITE_NAME} · {day_obj['date']}</h1>",
        f'<div class="sub">共 {day_obj["count"]} 篇 · 更新于 {html.escape(day_obj["updated"])}{TZ_NOTE} · '
        f"点 📖 标记精读（会打开 GitHub 新建 issue，提交即可）</div>",
    ]

    def item_li(it: dict) -> str:
        fire = "🔥 " if it.get("hot") else ""
        meta = html.escape(" · ".join(x for x in (it.get("source", ""), it.get("time", "")) if x))
        if it.get("feed"):
            meta += (f'<a class="block" href="{html.escape(feed_block_url(repo, it["feed"]))}" target="_blank" '
                     f'title="屏蔽这个源（打开 GitHub 新建 feed- issue）">🚫</a>')
        return (f'<li>{fire}<a href="{html.escape(it["url"])}" target="_blank" rel="noopener">'
                f'{html.escape(it["title"])}</a>'
                f'<a class="mark" href="{html.escape(mark_url(repo, it["id"], it["title"]))}" target="_blank" title="标记精读">📖</a>'
                f'<div class="m">{meta}</div></li>')

    for sec in _day_sections(day_obj):
        cats = [(cid, sorted(groups.get(cid, []), key=lambda it: rank_key(it, long_chars))) for cid in sec["categories"]]
        cats = [(cid, items) for cid, items in cats if items]
        if not cats:
            continue
        total = sum(len(items) for _, items in cats)
        single = len(sec["categories"]) == 1
        if sec["name"]:
            anchor = cats[0][0] if single else f"s-{sec['id']}"
            parts.append(f'<h2 class="sec" id="{html.escape(anchor)}">{html.escape(sec["name"])} '
                         f'<span class="sub">({total})</span></h2>')
        for cid, items in cats:
            if not (single and sec["name"]):
                tag = "h3" if sec["name"] else "h2"
                parts.append(f'<{tag} id="{html.escape(cid)}">{html.escape(names.get(cid, cid))} '
                             f'<span class="sub">({len(items)})</span></{tag}>')
            parts.append("<ul>" + "".join(item_li(it) for it in items) + "</ul>")
    path = docs / "day" / f"{day_obj['date']}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_page(f"keed {day_obj['date']}", "".join(parts)), encoding="utf-8")


def _write_index_html(docs: Path, idx: dict) -> None:
    rows = "".join(
        f'<li><a href="day/{d["date"]}.html">{d["date"]}</a> <span class="sub">{d["count"]} 篇</span></li>'
        for d in idx["days"]
    )
    body = (f"<h1>{SITE_NAME}</h1><div class=\"sub\">更新于 {html.escape(idx['updated'])}{TZ_NOTE} · "
            f'<a href="reading.html">精读</a> · <a href="sources.html">订阅源</a> · <a href="health.html">抓取健康</a> · '
            f'<a href="https://github.com/{idx["repo"]}">GitHub</a></div>'
            f"<ul>{rows}</ul>")
    (docs / "index.html").write_text(html_page(SITE_NAME, body), encoding="utf-8")


def write_health(docs: Path, health: dict, repo: str = "") -> None:
    """docs/health.json + docs/health.html：本次运行的成功/失败源数和失败源列表（URL、标题、错误）。
    每个失败源旁边有「移除」链接（新建 `feed-: <url>` issue）。"""
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "health.json").write_text(json.dumps(health, ensure_ascii=False, indent=1), encoding="utf-8")
    failed = health["failed"]
    rows = "".join(
        f'<li><a href="{html.escape(f["url"])}" target="_blank" rel="noopener">{html.escape(f["url"])}</a>'
        f' <a class="mark" href="{html.escape(feed_block_url(repo, f["url"]))}" target="_blank" '
        f'title="屏蔽这个源（打开 GitHub 新建 feed- issue）">移除</a>'
        f'<div class="m">{html.escape(f.get("title") or "")}</div>'
        f'<div class="m">{html.escape(f.get("error") or "")}</div></li>'
        for f in failed
    )
    body = (
        '<nav class="sub"><a href="index.html">← 全部日期</a></nav>'
        "<h1>keed · 抓取健康</h1>"
        f'<div class="sub">更新于 {html.escape(health["updated"])}{TZ_NOTE} · 共 {health["feeds"]} 个源 · '
        f'成功 {health["ok"]} · 失败 {len(failed)}</div>'
        f"<h2>失败的源 <span class=\"sub\">({len(failed)})</span></h2>"
        + (f"<ul>{rows}</ul>" if failed else '<p class="sub">没有失败的源。</p>')
    )
    (docs / "health.html").write_text(html_page("keed · 抓取健康", body), encoding="utf-8")


def write_title_index(docs: Path, days: int = TITLE_INDEX_DAYS) -> None:
    """docs/titles/<id 首字符>.json：最近 days 天文章的 id → 标题，供 m.html 预填 issue 标题。

    按 id 首个十六进制字符分 16 片（每片几十 KB），手机上跳转只需取一个小文件。空分片也写，保证 m.html 取到的是 200。
    """
    shards: dict[str, dict[str, str]] = {c: {} for c in "0123456789abcdef"}
    for p in sorted((docs / "feed").glob("*.json"), reverse=True)[:days]:
        for it in (load_json(p, {}) or {}).get("items", []):
            iid = it.get("id", "")
            if len(iid) == 12 and iid[0] in shards:
                shards[iid[0]].setdefault(iid, it.get("title", ""))
    for c, titles in shards.items():
        dump_json(docs / "titles" / f"{c}.json", {"v": SCHEMA_VERSION, "titles": titles})


def write_mark_page(docs: Path, repo: str) -> None:
    """docs/m.html：📖 短链接 <site>/m.html#<id> 的静态跳转页。

    推送端的消息里放这个短地址，不放很长的 issue 地址。脚本从锚点取 id，必须是 12 位十六进制，否则只显示说明。
    合法时先到 titles/<首字符>.json 查文章标题（最多等 2.5 秒），再跳到预填 labels=read、
    标题 `read: <id> <文章标题>` 的新建 issue 页（与 mark_title 相同规则）；查不到或失败就只带 id。
    """
    base = f"https://github.com/{repo}/issues/new?labels=read&title="
    js_base = json.dumps(base).replace("<", "\\u003c")
    body = (
        '<h1>keed · 标记精读</h1>'
        '<p id="msg" class="sub">正在跳转到 GitHub 新建精读 issue…</p>'
        '<p><a id="go" hidden>没有自动跳转就点这里</a></p>'
        '<noscript><p>需要启用 JavaScript 才能跳转。</p></noscript>'
        "<script>(function(){"
        'var id=(location.hash||"").replace(/^#/,"");'
        'var msg=document.getElementById("msg");'
        "if(!/^[0-9a-fA-F]{12}$/.test(id)){"
        'msg.textContent="链接无效：锚点里的文章 ID 应为 12 位十六进制（形如 m.html#e1962df21aa4），这里不跳转。";'
        "return;}"
        "id=id.toLowerCase();var done=false;"
        "function go(title){if(done)return;done=true;"
        'var t=String(title||"").replace(/\\s+/g," ").trim().slice(0,' + str(MARK_TITLE_MAX) + ');'
        f'var url={js_base}+encodeURIComponent(t?"read: "+id+" "+t:"read: "+id);'
        'var a=document.getElementById("go");a.setAttribute("href",url);a.removeAttribute("hidden");'
        "location.replace(url);}"
        'if(typeof fetch!=="function"){go("");return;}'
        'setTimeout(function(){go("");},2500);'
        'fetch("titles/"+id.charAt(0)+".json",{cache:"no-store"})'
        ".then(function(r){return r.ok?r.json():null;})"
        ".then(function(d){go(d&&d.titles&&d.titles[id]);})"
        '.catch(function(){go("");});'
        "})();</script>"
    )
    page = html_page("keed · 标记精读", body).replace("<head>", '<head><meta name="robots" content="noindex">', 1)
    (docs / "m.html").write_text(page, encoding="utf-8")
