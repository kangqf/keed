"""精读处理：issue → 全文 JSON（docs/a/<id>.json）→ 待读列表（docs/reading.json / reading.html）。

入口：
    handle_issue(data_dir, cfg, number, gh=..., getter=...)   # issues 事件（opened / closed / reopened）
    rebuild_reading(data_dir, cfg, gh=...)                    # 只重建待读列表（workflow_dispatch）

只处理 owner 创建、标题以 `read:` 开头的 issue（工作流 if 条件里也检查一次）。
全文来源（票 06）：文章所在 feed 自带的 content:encoded（纯文本超过 500 字才用）；
没有时用摘要兜底并在评论里说明。原网页回退、补地址重试属于票 07。
"""
from __future__ import annotations

import html
import os
import re
from datetime import datetime
from pathlib import Path

import requests

from .fetch import Getter, http_get, parse_feed
from .paras import html_to_paras
from .site import SCHEMA_VERSION, _dump, _page, load_json
from .util import clip, html_to_text, make_id, normalize_url, now_local, tz

READ_PREFIX = "read:"
FULLTEXT_MIN_CHARS = 500
_ID_RE = re.compile(r"^read:\s*([0-9a-f]{12})(?![0-9a-f])")


# ---------------------------------------------------------------- GitHub 客户端

class GitHubClient:
    """GitHub REST API 的最小封装（requests）。token 来自环境变量 GITHUB_TOKEN。"""

    API = "https://api.github.com"

    def __init__(self, repo: str, token: str, session: requests.Session | None = None):
        self.repo = repo
        self.s = session or requests.Session()
        self.s.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "keed-reading",
        })

    @classmethod
    def from_env(cls, repo: str) -> "GitHubClient":
        token = os.environ.get("GITHUB_TOKEN", "")
        if not token:
            raise SystemExit("缺少环境变量 GITHUB_TOKEN")
        return cls(repo, token)

    def _req(self, method: str, path: str, **kw):
        r = self.s.request(method, f"{self.API}/repos/{self.repo}{path}", timeout=20, **kw)
        r.raise_for_status()
        return r

    def get_issue(self, number: int) -> dict:
        return self._req("GET", f"/issues/{number}").json()

    def list_open_read_issues(self, creator: str) -> list[dict]:
        """creator 创建的、打开的、标题以 read: 开头的 issue（不含 PR），按创建时间倒序。"""
        out: list[dict] = []
        page = 1
        while True:
            batch = self._req("GET", "/issues", params={
                "state": "open", "creator": creator, "per_page": 100, "page": page,
                "sort": "created", "direction": "desc",
            }).json()
            for it in batch:
                if "pull_request" in it:
                    continue
                if (it.get("title") or "").startswith(READ_PREFIX):
                    out.append(it)
            if len(batch) < 100:
                return out
            page += 1

    def set_title(self, number: int, title: str) -> None:
        self._req("PATCH", f"/issues/{number}", json={"title": title})

    def comment(self, number: int, body: str) -> None:
        self._req("POST", f"/issues/{number}/comments", json={"body": body})


# ---------------------------------------------------------------- 入口

def is_read_issue(issue: dict, owner: str) -> bool:
    login = ((issue.get("user") or {}).get("login") or "")
    return (bool(owner) and login == owner and "pull_request" not in issue
            and (issue.get("title") or "").startswith(READ_PREFIX))


def parse_issue_id(title: str) -> str | None:
    m = _ID_RE.match(title or "")
    return m.group(1) if m else None


def handle_issue(data_dir: Path, cfg: dict, number: int, gh=None, getter: Getter = http_get, now=None) -> int:
    data_dir = Path(data_dir)
    gh = gh or GitHubClient.from_env(cfg["repo"])
    now = now or now_local(cfg["timezone_offset"])
    iss = gh.get_issue(number)
    if not is_read_issue(iss, cfg.get("owner", "")):
        print(f"[i] #{number} 不是 owner 创建的 read: issue，忽略")
        return 0
    if iss.get("state") == "open":
        _mark(data_dir, cfg, iss, gh, getter)
    rebuild_reading(data_dir, cfg, gh=gh, now=now)
    return 0


def rebuild_reading(data_dir: Path, cfg: dict, gh=None, now=None) -> dict:
    docs = Path(data_dir) / "docs"
    gh = gh or GitHubClient.from_env(cfg["repo"])
    now = now or now_local(cfg["timezone_offset"])
    off = cfg["timezone_offset"]
    owner = cfg.get("owner", "")
    items = []
    seen: set[str] = set()
    issues = [i for i in gh.list_open_read_issues(owner) if i.get("state") == "open" and is_read_issue(i, owner)]
    for iss in sorted(issues, key=lambda i: -int(i["number"])):
        aid = parse_issue_id(iss.get("title", ""))
        if not aid or aid in seen:
            continue
        art = load_json(docs / "a" / f"{aid}.json")
        if not art:  # 还没有全文（抓取失败等），不进待读列表
            continue
        seen.add(aid)
        items.append({
            "id": aid, "title": art.get("title", ""), "source": art.get("source", ""),
            "time": art.get("time", ""), "url": art.get("url", ""),
            "issue": int(iss["number"]), "marked": _fmt_iso(iss.get("created_at", ""), off),
        })
    obj = {"v": SCHEMA_VERSION, "updated": now.strftime("%Y-%m-%d %H:%M"), "items": items}
    _dump(docs / "reading.json", obj)
    _write_reading_html(docs, obj, cfg)
    print(f"[+] reading.json：{len(items)} 篇待读")
    return obj


# ---------------------------------------------------------------- 打开 issue：抓全文

def _mark(data_dir: Path, cfg: dict, iss: dict, gh, getter: Getter) -> None:
    docs = data_dir / "docs"
    number = int(iss["number"])
    site = cfg.get("site_url", "").rstrip("/")
    aid = parse_issue_id(iss.get("title", ""))
    if not aid:
        gh.comment(number, "⚠️ 标题里没有找到文章 ID，标题应为 `read: <12 位 ID>`（从每日列表的 📖 链接打开即可）。")
        return
    art_path = docs / "a" / f"{aid}.json"
    art = load_json(art_path)
    if art:  # 重新打开 / 重复触发：全文已存在，只回到待读列表
        _complete_title(gh, iss, aid, art.get("title", ""))
        return

    item = find_item(docs, aid)
    if not item:
        gh.comment(number, f"⚠️ 在最近 30 天的列表里找不到文章 `{aid}`，没有生成全文。\n\n"
                           "用 issue 正文里的地址重试的功能待票 07 实现。")
        return

    entry, feed_err = _find_entry(item, cfg, getter)
    content = entry.content_html if entry else ""
    paras = html_to_paras(content) if len(html_to_text(content)) > FULLTEXT_MIN_CHARS else []
    if paras:
        how = f"已抓取全文（来源：feed 自带全文，{len(paras)} 段）。"
    else:
        summary = (entry.summary if entry else "") or item.get("abstract", "")
        if not summary:
            reason = f"抓取 feed 失败：{feed_err}" if feed_err else "feed 里既没有全文也没有摘要"
            gh.comment(number, f"⚠️ 没有生成全文：{reason}。\n\n原网页抓取和补地址重试待票 07 实现。")
            return
        paras = [summary]
        why = f"抓取 feed 失败（{feed_err}）" if feed_err else "feed 里没有全文"
        how = f"已抓取全文：{why}，暂用摘要代替。全文待 07 实现（原网页抓取）。"

    art = {
        "v": SCHEMA_VERSION, "id": aid, "title": item.get("title", ""), "source": item.get("source", ""),
        "time": item.get("time", ""), "url": item.get("url", ""), "abstract": item.get("abstract", ""),
        "paras": paras,
    }
    _dump(art_path, art)
    _complete_title(gh, iss, aid, art["title"])
    # 评论里不放文章标题等外部文本，避免 feed 里的 @提及 之类被 GitHub 解析
    gh.comment(number, f"✅ {how}\n\n- 全文：{site}/a/{aid}.json\n- 待读列表：{site}/reading.html\n\n"
                       "关闭这个 issue 即视为读完，文章会从待读列表移除（全文保留）。")


def _complete_title(gh, iss: dict, aid: str, title: str) -> None:
    want = f"{READ_PREFIX} {aid} {clip(title, 200)}".strip()
    if title and iss.get("title") != want:
        gh.set_title(int(iss["number"]), want)


def find_item(docs: Path, aid: str) -> dict | None:
    """在最近 30 天的每日列表（docs/feed/*.json，新→旧）里找文章。"""
    for p in sorted((docs / "feed").glob("*.json"), reverse=True):
        for it in (load_json(p, {}) or {}).get("items", []):
            if it.get("id") == aid:
                return it
    return None


def _find_entry(item: dict, cfg: dict, getter: Getter):
    """重新抓文章所在的 feed，按 ID（规范化 URL）找到对应条目。返回 (entry 或 None, 错误信息)。"""
    feed = item.get("feed")
    if not feed:
        return None, "列表里没有 feed 地址"
    try:
        _, entries = parse_feed(getter(feed, cfg))
    except Exception as e:  # noqa: BLE001
        return None, clip(f"{type(e).__name__}: {e}", 160)
    want = normalize_url(item.get("url", ""))
    for e in entries:
        if make_id(e.link) == item["id"] or normalize_url(e.link) == want:
            return e, ""
    return None, ""


def _fmt_iso(s: str, off: int) -> str:
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return dt.astimezone(tz(off)).strftime("%m-%d %H:%M")


# ---------------------------------------------------------------- 精读网页

def _paras_html(paras: list[str]) -> str:
    out: list[str] = []
    code: list[str] = []
    for p in paras:
        if p.startswith("    "):
            code.append(p[4:])
            continue
        if code:
            out.append("<pre>" + html.escape("\n".join(code)) + "</pre>")
            code = []
        if p.startswith("■ "):
            out.append(f"<h3>{html.escape(p[2:])}</h3>")
        elif p.startswith("• "):
            out.append(f'<p class="li">• {html.escape(p[2:])}</p>')
        elif p.startswith("> "):
            out.append(f"<blockquote>{html.escape(p[2:])}</blockquote>")
        elif p == "[图]":
            out.append('<p class="sub">[图]</p>')
        else:
            out.append(f"<p>{html.escape(p)}</p>")
    if code:
        out.append("<pre>" + html.escape("\n".join(code)) + "</pre>")
    return "".join(out)


def _write_reading_html(docs: Path, obj: dict, cfg: dict) -> None:
    repo = cfg.get("repo", "")
    parts = [
        '<nav class="sub"><a href="index.html">← 首页</a></nav>',
        "<h1>keed · 精读</h1>",
        f'<div class="sub">{len(obj["items"])} 篇待读 · 更新于 {html.escape(obj["updated"])} · '
        "关闭对应 issue 即视为读完</div>",
    ]
    if not obj["items"]:
        parts.append('<p class="sub">暂无待读文章。</p>')
    else:
        parts.append("<ul>")
        for it in obj["items"]:
            art = load_json(docs / "a" / f"{it['id']}.json", {}) or {}
            meta = " · ".join(x for x in (it["source"], it["time"], f"标记于 {it['marked']}") if x)
            issue_url = f"https://github.com/{repo}/issues/{it['issue']}"
            parts.append(
                f'<li><a href="{html.escape(it["url"])}" target="_blank" rel="noopener">{html.escape(it["title"])}</a>'
                f'<div class="m">{html.escape(meta)} · <a href="{html.escape(issue_url)}">#{it["issue"]}</a> · '
                f'<a href="a/{it["id"]}.json">全文 JSON</a></div>'
                f'<details><summary class="sub">阅读全文</summary>{_paras_html(art.get("paras", []))}</details></li>'
            )
        parts.append("</ul>")
    (docs / "reading.html").write_text(_page("keed · 精读", "".join(parts)), encoding="utf-8")
