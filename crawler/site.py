"""站点数据输出（data 分支的 docs/ 目录，由 GitHub Pages 发布）。"""
from __future__ import annotations

import html
import json
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

SCHEMA_VERSION = 1


def rank_key(it: dict, long_chars: int):
    """排序：highlight 优先 → 内容较长 → 发布时间新。pusher/ranking.py 有同样实现，改动需同步。"""
    return (0 if it.get("hot") else 1, 0 if it.get("len", 0) >= long_chars else 1, -(it.get("ts") or 0))


def mark_url(repo: str, item_id: str) -> str:
    return f"https://github.com/{repo}/issues/new?labels=read&title=" + quote(f"read: {item_id}")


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
        "categories": [{"id": c["id"], "name": c["name"]} for c in cfg["categories"]],
        "items": merged,
    }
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
        "categories": [{"id": c["id"], "name": c["name"]} for c in cfg["categories"]],
        "days": days,
    }
    dump_json(docs / "index.json", idx)
    (docs / ".nojekyll").write_text("", encoding="utf-8")
    _write_index_html(docs, idx)
    write_mark_page(docs, cfg.get("repo", ""))
    return idx


_CSS = """
:root{color-scheme:light dark;--fg:#1d1d1f;--sub:#6e6e73;--line:#e5e5ea;--bg:#fff;--acc:#0a66c2}
@media(prefers-color-scheme:dark){:root{--fg:#f2f2f7;--sub:#a1a1a6;--line:#3a3a3c;--bg:#1c1c1e;--acc:#64a8ff}}
body{margin:0 auto;max-width:860px;padding:16px;font:15px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Noto Sans SC",sans-serif;color:var(--fg);background:var(--bg)}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
h1{font-size:22px;margin:8px 0 4px}h2{font-size:17px;margin:24px 0 6px;padding-bottom:4px;border-bottom:1px solid var(--line)}
.sub{color:var(--sub);font-size:13px}ul{list-style:none;padding:0;margin:0}
li{padding:6px 0;border-bottom:1px dashed var(--line)}li .m{color:var(--sub);font-size:12px}
.mark{margin-left:6px;font-size:13px}nav a{margin-right:10px}
"""


def html_page(title: str, body: str) -> str:
    """站点网页的公共外壳（含样式）。站点和精读页面共用。"""
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{html.escape(title)}</title><style>{_CSS}</style></head><body>{body}</body></html>")


def write_day_html(docs: Path, day_obj: dict, cfg: dict) -> None:
    repo = cfg.get("repo", "")
    long_chars = cfg["long_content_chars"]
    groups: dict[str, list[dict]] = {}
    for it in day_obj["items"]:
        groups.setdefault(it.get("category", "misc"), []).append(it)
    parts = [
        f'<nav class="sub"><a href="../index.html">← 全部日期</a></nav>',
        f"<h1>keed 安全资讯 · {day_obj['date']}</h1>",
        f'<div class="sub">共 {day_obj["count"]} 篇 · 更新于 {html.escape(day_obj["updated"])} · '
        f"点 📖 标记精读（会打开 GitHub 新建 issue，提交即可）</div>",
    ]
    for c in day_obj["categories"]:
        items = sorted(groups.get(c["id"], []), key=lambda it: rank_key(it, long_chars))
        if not items:
            continue
        parts.append(f'<h2 id="{c["id"]}">{html.escape(c["name"])} <span class="sub">({len(items)})</span></h2><ul>')
        for it in items:
            fire = "🔥 " if it.get("hot") else ""
            meta = " · ".join(x for x in (it.get("source", ""), it.get("time", "")) if x)
            parts.append(
                f'<li>{fire}<a href="{html.escape(it["url"])}" target="_blank" rel="noopener">'
                f'{html.escape(it["title"])}</a>'
                f'<a class="mark" href="{html.escape(mark_url(repo, it["id"]))}" target="_blank" title="标记精读">📖</a>'
                f'<div class="m">{html.escape(meta)}</div></li>'
            )
        parts.append("</ul>")
    path = docs / "day" / f"{day_obj['date']}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_page(f"keed {day_obj['date']}", "".join(parts)), encoding="utf-8")


def _write_index_html(docs: Path, idx: dict) -> None:
    rows = "".join(
        f'<li><a href="day/{d["date"]}.html">{d["date"]}</a> <span class="sub">{d["count"]} 篇</span></li>'
        for d in idx["days"]
    )
    body = (f"<h1>keed 安全资讯</h1><div class=\"sub\">更新于 {html.escape(idx['updated'])} · "
            f'<a href="reading.html">精读列表</a> · <a href="health.html">抓取健康</a> · '
            f'<a href="https://github.com/{idx["repo"]}">GitHub</a></div>'
            f"<ul>{rows}</ul>")
    (docs / "index.html").write_text(html_page("keed 安全资讯", body), encoding="utf-8")


def write_health(docs: Path, health: dict) -> None:
    """docs/health.json + docs/health.html：本次运行的成功/失败源数和失败源列表（URL、标题、错误）。"""
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "health.json").write_text(json.dumps(health, ensure_ascii=False, indent=1), encoding="utf-8")
    failed = health["failed"]
    rows = "".join(
        f'<li><a href="{html.escape(f["url"])}" target="_blank" rel="noopener">{html.escape(f["url"])}</a>'
        f'<div class="m">{html.escape(f.get("title") or "")}</div>'
        f'<div class="m">{html.escape(f.get("error") or "")}</div></li>'
        for f in failed
    )
    body = (
        '<nav class="sub"><a href="index.html">← 全部日期</a></nav>'
        "<h1>keed · 抓取健康</h1>"
        f'<div class="sub">更新于 {html.escape(health["updated"])} · 共 {health["feeds"]} 个源 · '
        f'成功 {health["ok"]} · 失败 {len(failed)}</div>'
        f"<h2>失败的源 <span class=\"sub\">({len(failed)})</span></h2>"
        + (f"<ul>{rows}</ul>" if failed else '<p class="sub">没有失败的源。</p>')
    )
    (docs / "health.html").write_text(html_page("keed · 抓取健康", body), encoding="utf-8")


def write_mark_page(docs: Path, repo: str) -> None:
    """docs/m.html：📖 短链接 <site>/m.html#<id> 的静态跳转页。

    推送端的消息里放这个短地址，不放很长的 issue 地址。脚本从锚点取 id，必须是 12 位十六进制，
    合法就跳到预填好 labels=read、标题 `read: <id>` 的新建 issue 页（与 mark_url 相同），否则只显示说明。
    """
    prefix = mark_url(repo, "")  # …&title=read%3A%20，后面接 id
    js_prefix = json.dumps(prefix).replace("<", "\\u003c")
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
        f"var url={js_prefix}+id.toLowerCase();"
        'var go=document.getElementById("go");go.setAttribute("href",url);go.removeAttribute("hidden");'
        "location.replace(url);"
        "})();</script>"
    )
    page = html_page("keed · 标记精读", body).replace("<head>", '<head><meta name="robots" content="noindex">', 1)
    (docs / "m.html").write_text(page, encoding="utf-8")
