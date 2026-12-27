"""订阅源 issue 命令（票 17）：owner 开一个带命令标题的 issue，Action 校验后改 config/ 并提交到 main。

命令（标题；票 18 的页面按钮会生成同样的格式）：
    feed+: <url> [分类id]     添加订阅源（RSS 地址或网站首页，首页自动发现 RSS）；分类id 固定分类
    feed-: <url>              屏蔽一个订阅源（规范化 URL 精确匹配）
    group-: <合集名>/<分组名>  屏蔽整个 OPML 分组

存储（机器维护）：
    添加 → config/rss/CustomRSS.opml 追加 <outline ... keedCategory="<id>" keedIssue="<N>" />
    屏蔽 → config/blocked_feeds.txt / config/blocked_groups.txt，每行一条，行尾 `# #<N>`

入口：
    handle_feed_issue(root, cfg, number, gh=..., getter=..., data_dir=..., action=..., repo=...)
重新打开一个已经生效的命令 issue = 撤销（只删这个 issue 自己写入的那一条），回复后关闭。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import urljoin, urlsplit
from pathlib import Path
from typing import Callable

from .classify import Classifier
from .fetch import Getter, http_get, looks_like_html, parse_feed
from .reading import GitHubClient
from .sources import BLOCKED_FEEDS_FILE, BLOCKED_GROUPS_FILE, parse_block_line, parse_opml, read_blocked_lines
from .site import load_json
from .util import clip, normalize_url, now_local

PREFIXES = ("feed+:", "feed-:", "group-:")
_CMD_RE = re.compile(r"^\s*(feed\+|feed-|group-)\s*:\s*(.*?)\s*$", re.I | re.S)
PREVIEW_N = 5
STATS_DAYS = 7


# ---------------------------------------------------------------- GitHub 客户端

class FeedGitHubClient(GitHubClient):
    """精读的 GitHub 客户端 + 关闭 issue。"""

    def close_issue(self, number: int) -> None:
        self._req("PATCH", f"/issues/{number}", json={"state": "closed", "state_reason": "completed"})


# ---------------------------------------------------------------- 命令解析

@dataclass
class Command:
    kind: str           # "feed+" / "feed-" / "group-"
    arg: str            # URL 或 "合集/分组"
    category: str = ""  # feed+ 的分类 id（原样，校验在后面）
    extra: list[str] = field(default_factory=list)   # 多余的参数


def is_feed_issue(issue: dict, owner: str) -> bool:
    login = ((issue.get("user") or {}).get("login") or "")
    title = (issue.get("title") or "").lstrip().lower()
    return (bool(owner) and login == owner and "pull_request" not in issue
            and any(title.startswith(p) for p in PREFIXES))


def _strip_url(s: str) -> str:
    s = s.strip()
    if s.startswith("<") and s.endswith(">"):
        s = s[1:-1].strip()
    return s


def parse_command(title: str) -> Command | None:
    """宽松解析：允许多余空格、URL 用 <> 包起来、分类 id 大小写不限。不认识的标题返回 None。"""
    m = _CMD_RE.match(title or "")
    if not m:
        return None
    kind, rest = m.group(1).lower(), m.group(2)
    if kind == "group-":
        return Command(kind, rest.strip())
    parts = re.findall(r"<[^>]*>|\S+", rest)
    url = _strip_url(parts[0]) if parts else ""
    args = parts[1:]
    cat = args[0].strip().lower() if (kind == "feed+" and args) else ""
    extra = args[1:] if kind == "feed+" else args
    return Command(kind, url, cat, extra)


# ---------------------------------------------------------------- 入口

def handle_feed_issue(root: Path | None, cfg: dict, number: int, gh=None, getter: Getter = http_get,
                      data_dir: Path | None = None, action: str = "opened", now=None, repo=None) -> int:
    root = Path(root or cfg["_root"])
    gh = gh or FeedGitHubClient.from_env(cfg["repo"])
    now = now or now_local(cfg["timezone_offset"])
    iss = gh.get_issue(number)
    if not is_feed_issue(iss, cfg.get("owner", "")):
        print(f"[i] #{number} 不是 owner 创建的订阅源命令 issue，忽略")
        return 0
    if iss.get("state") != "open":
        print(f"[i] #{number} 已关闭，忽略")
        return 0
    cmd = parse_command(iss.get("title", ""))
    ctx = Ctx(root, cfg, number, getter, Path(data_dir) if data_dir else None, now)

    if action == "reopened" and owns_entry(root, number, cfg):
        change = Change(lambda: undo(ctx))
    elif cmd.kind == "feed+":
        change = plan_add(ctx, cmd)
    elif cmd.kind == "feed-":
        change = plan_block_feed(ctx, cmd)
    else:
        change = plan_block_group(ctx, cmd)

    result = commit_change(root, change, repo)
    gh.comment(number, result.comment)
    if result.close:
        gh.close_issue(number)
    return 0


# ---------------------------------------------------------------- 上下文与结果

@dataclass
class Ctx:
    root: Path
    cfg: dict
    number: int
    getter: Getter
    data_dir: Path | None
    now: object

    def custom_path(self) -> Path:
        for src in self.cfg.get("sources", []):
            if src.get("name") == CUSTOM_COLLECTION:
                return self.root / src["file"]
        return self.root / "config/rss/CustomRSS.opml"


@dataclass
class Result:
    comment: str
    close: bool = False
    message: str = ""        # 提交信息；空 = 没有改动文件


@dataclass
class Change:
    """apply() 在当前工作区上（重新）应用命令并返回结果：读文件、重新检查、写文件。
    联网的部分（试抓、自动发现）在生成 Change 之前做完，重试推送时只重放 apply。"""
    apply: Callable[[], Result]


def fixed(result: Result) -> Change:
    return Change(lambda: result)


# ---------------------------------------------------------------- 文件读写

CUSTOM_COLLECTION = "CustomRSS"
FEEDS_HEADER = """\
# 屏蔽的订阅源：由 feed- issue 命令维护（.github/workflows/feed.yml、crawler/feedcmd.py），也可以手工编辑。
# 每行一个 feed 地址，按规范化 URL 精确匹配（不是子串）；行尾 `# #<issue 编号>` 注明是哪个 issue 写入的。
# 加载时和 config/keed.yml 的 exclude_feeds 合并。撤销：重新打开对应的 issue（或直接删掉这一行）。
"""
GROUPS_HEADER = """\
# 屏蔽的 OPML 分组：由 group- issue 命令维护（.github/workflows/feed.yml、crawler/feedcmd.py），也可以手工编辑。
# 每行一条 `<合集名>/<分组名>`（合集名是 config/keed.yml 里 sources 的 name），不区分大小写；
# 行尾 `# #<issue 编号>` 注明是哪个 issue 写入的。加载时和 config/keed.yml 的 exclude_groups 合并。
# 撤销：重新打开对应的 issue（或直接删掉这一行）。
"""


def _parse_xml(path: Path) -> ET.Element:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))   # 保留 OPML 里的说明注释
    return ET.fromstring(path.read_text(encoding="utf-8").lstrip("\ufeff").encode("utf-8"), parser=parser)


def _write_xml(path: Path, root: ET.Element) -> None:
    path.write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n",
                    encoding="utf-8")


def append_outline(path: Path, attrs: dict[str, str]) -> None:
    """在 OPML 的 body 末尾追加一个 outline，沿用前一个兄弟节点的换行缩进。用 ElementTree 写，属性自动转义。"""
    root = _parse_xml(path)
    body = root.find("body")
    if body is None:
        body = ET.SubElement(root, "body")
    kids = list(body)
    el = ET.Element("outline", attrs)
    if kids:
        last = kids[-1]
        sep = kids[-2].tail if len(kids) > 1 else body.text
        el.tail = last.tail
        last.tail = sep if sep and sep.strip() == "" else "\n"
    else:
        body.text = (body.text or "").rstrip(" \t") or "\n"
        el.tail = "\n"
    body.append(el)
    _write_xml(path, root)


def remove_outlines(path: Path, number: int) -> list[dict]:
    """删掉 keedIssue == number 的 outline（任意层级），返回被删的属性。"""
    if not path.exists():
        return []
    root = _parse_xml(path)
    removed: list[dict] = []
    for parent in root.iter():
        kids = list(parent)
        for i, el in enumerate(kids):
            if el.tag == "outline" and el.get("keedIssue") == str(number):
                if i == len(kids) - 1 and i > 0:
                    kids[i - 1].tail = el.tail
                parent.remove(el)
                removed.append(dict(el.attrib))
    if removed:
        _write_xml(path, root)
    return removed


def append_block_line(path: Path, entry: str, number: int, header: str) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else header
    if text and not text.endswith("\n"):
        text += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + f"{entry}  # #{number}\n", encoding="utf-8")


def remove_block_lines(path: Path, match: Callable[[str, int | None], bool]) -> list[tuple[str, int | None]]:
    """删掉 match(条目, issue) 为真的行（注释行不动），返回被删的条目。"""
    if not path.exists():
        return []
    keep, removed = [], []
    for raw in path.read_text(encoding="utf-8").splitlines(keepends=True):
        parsed = parse_block_line(raw)
        if parsed and match(*parsed):
            removed.append(parsed)
        else:
            keep.append(raw)
    if removed:
        path.write_text("".join(keep), encoding="utf-8")
    return removed


@dataclass
class Sub:
    url: str
    title: str
    collection: str
    group: str


def all_subscriptions(ctx: Ctx) -> dict[str, list[Sub]]:
    """全部合集（包括 enabled: false 的）里的源，按规范化 URL 分组。"""
    out: dict[str, list[Sub]] = {}
    for src in ctx.cfg.get("sources", []):
        path = ctx.root / src["file"]
        if not path.exists():
            continue
        try:
            feeds = parse_opml(path.read_text(encoding="utf-8", errors="replace"), src["name"])
        except ET.ParseError:
            continue
        for f in feeds:
            out.setdefault(normalize_url(f.url), []).append(Sub(f.url, f.title, f.collection, f.group))
    return out


def owns_entry(root: Path, number: int, cfg: dict | None = None) -> bool:
    ctx = Ctx(root, cfg or {}, number, http_get, None, None)
    if any(n == number for _, n in read_blocked_lines(root / BLOCKED_FEEDS_FILE)):
        return True
    if any(n == number for _, n in read_blocked_lines(root / BLOCKED_GROUPS_FILE)):
        return True
    path = ctx.custom_path()
    if not path.exists():
        return False
    return any(el.get("keedIssue") == str(number) for el in _parse_xml(path).iter("outline"))


# ---------------------------------------------------------------- 试抓与 RSS 自动发现

FEED_TYPES = {"application/rss+xml": 0, "application/atom+xml": 1}   # 值越小越优先：RSS 在 Atom 前面


def discover_feeds(html_bytes: bytes, page_url: str) -> list[str]:
    """从 HTML 的 <link rel="alternate" type="application/rss+xml|atom+xml" href> 找 feed 地址。
    相对地址按页面 URL（有 <base href> 时按它）补全；RSS 优先，同类按出现顺序；去重。"""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_bytes, "html.parser")
    base = page_url
    b = soup.find("base", href=True)
    if b:
        base = urljoin(page_url, b["href"].strip())
    found: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    for i, link in enumerate(soup.find_all("link", href=True)):
        rel = link.get("rel") or []
        rel = [r.lower() for r in (rel if isinstance(rel, list) else rel.split())]
        typ = (link.get("type") or "").split(";")[0].strip().lower()
        if "alternate" not in rel or typ not in FEED_TYPES:
            continue
        url = urljoin(base, link["href"].strip())
        if not url.startswith(("http://", "https://")) or normalize_url(url) in seen:
            continue
        seen.add(normalize_url(url))
        found.append((FEED_TYPES[typ], i, url))
    return [u for _, _, u in sorted(found)]


def _fetch_error(e: Exception) -> str:
    import requests

    if isinstance(e, (requests.Timeout, TimeoutError)):
        return f"超时（{type(e).__name__}）"
    if isinstance(e, requests.HTTPError):
        code = getattr(getattr(e, "response", None), "status_code", None)
        return f"HTTP {code}" if code else clip(str(e).split(" for url")[0], 120)
    if isinstance(e, requests.ConnectionError):
        return f"连接失败（{clip(str(e), 120)}）"
    return clip(f"{type(e).__name__}: {e}", 160)


@dataclass
class Probe:
    ok: bool
    feed_url: str = ""
    title: str = ""
    entries: list = field(default_factory=list)
    others: list[str] = field(default_factory=list)   # 自动发现时没选中的其他候选
    discovered: bool = False
    error: str = ""


def probe(url: str, ctx: Ctx) -> Probe:
    """试抓：RSS/Atom 直接解析；拿到 HTML 时自动发现 RSS 再抓。"""
    try:
        data = ctx.getter(url, ctx.cfg)
    except Exception as e:  # noqa: BLE001
        return Probe(False, error=f"抓取 `{url}` 失败：{_fetch_error(e)}")
    others: list[str] = []
    feed_url, discovered = url, False
    if looks_like_html(data):
        cands = discover_feeds(data, url)
        if not cands:
            return Probe(False, error="返回的是 HTML 页面，里面没有找到 RSS/Atom 链接"
                                      "（`<link rel=\"alternate\" type=\"application/rss+xml\">`）")
        feed_url, others, discovered = cands[0], cands[1:], True
        try:
            data = ctx.getter(feed_url, ctx.cfg)
        except Exception as e:  # noqa: BLE001
            return Probe(False, feed_url=feed_url, others=others, discovered=True,
                         error=f"自动发现了 `{feed_url}`，但抓取失败：{_fetch_error(e)}")
    try:
        title, entries = parse_feed(data)
    except Exception as e:  # noqa: BLE001
        return Probe(False, feed_url=feed_url, others=others, discovered=discovered,
                     error=f"`{feed_url}` 解析失败：{clip(str(e), 200)}")
    return Probe(True, feed_url, title.strip(), entries, others, discovered)


# ---------------------------------------------------------------- 评论文本

def code(s: str) -> str:
    """放进行内代码：外部文本（feed 标题、文章标题）里的 @提及、#编号、markdown 不会被 GitHub 解析。"""
    s = re.sub(r"\s+", " ", s or "").replace("`", "'").strip()
    return f"`{s}`" if s else "（无标题）"


def one_line(s: str, n: int = 80) -> str:
    return clip(re.sub(r"\s+", " ", s or "").strip(), n)


USAGE = (
    "命令格式（标题）：\n"
    "- `feed+: <url> [分类id]`：添加订阅源（RSS 地址或网站首页）；分类id 可选，取值 {cats}\n"
    "- `feed-: <url>`：屏蔽一个订阅源（按规范化 URL 精确匹配）\n"
    "- `group-: <合集名>/<分组名>`：屏蔽整个 OPML 分组"
)


def usage(cfg: dict) -> str:
    return USAGE.format(cats=" / ".join(f"`{c['id']}`" for c in cfg.get("categories", [])))


def fail(ctx: Ctx, reason: str, hint: str = "") -> Change:
    return fixed(fail_result(ctx, reason, hint))


def fail_result(ctx: Ctx, reason: str, hint: str = "") -> Result:
    """失败：只回复原因，不改配置，issue 保持打开（改标题后关闭再重新打开即可重试）。"""
    body = f"⚠️ 没有修改配置：{reason}"
    if hint:
        body += f"\n\n{hint}"
    body += ("\n\nissue 保持打开。修改标题后，关闭再重新打开这个 issue 即可重试"
             f"（或者到 Actions → feed → Run workflow 填 `{ctx.number}`）。")
    return Result(body)


def _sub_where(sub: Sub) -> str:
    return code(f"{sub.collection}/{sub.group}" if sub.group else sub.collection)


# ---------------------------------------------------------------- feed+

def _valid_url(url: str) -> str:
    """补全缺少的协议；不是 http(s) 地址返回空串。"""
    url = url.strip()
    if url and "://" not in url and re.match(r"^[\w.-]+\.[a-z]{2,}(?:[:/?#]|$)", url, re.I):
        url = "https://" + url
    parts = urlsplit(url)
    return url if parts.scheme in ("http", "https") and parts.hostname else ""


def plan_add(ctx: Ctx, cmd: Command) -> Change:
    cfg = ctx.cfg
    cat_ids = [c["id"] for c in cfg.get("categories", [])]
    url = _valid_url(cmd.arg)
    if not url:
        return fail(ctx, f"{code(cmd.arg) if cmd.arg else '没有填地址'}不是 http(s) 地址。", usage(cfg))
    if cmd.extra:
        return fail(ctx, f"参数太多：{code(' '.join(cmd.extra))}。", usage(cfg))
    if cmd.category and cmd.category not in cat_ids:
        return fail(ctx, f"分类id {code(cmd.category)} 无效，可选：{' / '.join(f'`{c}`' for c in cat_ids)}。")
    # 输入地址本身已经在某个合集里：不用联网
    if normalize_url(url) in all_subscriptions(ctx):
        return Change(lambda: apply_add(ctx, cmd, url, None))
    p = probe(url, ctx)
    if not p.ok:
        return fail(ctx, p.error)
    return Change(lambda: apply_add(ctx, cmd, url, p))


def apply_add(ctx: Ctx, cmd: Command, url: str, p: Probe | None) -> Result:
    """在当前文件上应用 feed+（推送重试时重放）。p 为 None 表示输入地址已经在合集里（没有试抓）。"""
    n = ctx.number
    feed_url = p.feed_url if p else url
    keys = {normalize_url(url), normalize_url(feed_url)}
    subs = all_subscriptions(ctx)
    existing = next((subs[k] for k in keys if k in subs), None)
    blocked_path = ctx.root / BLOCKED_FEEDS_FILE
    blocked = [(e, m) for e, m in read_blocked_lines(blocked_path) if normalize_url(e) in keys]

    if existing and not blocked:
        where = "、".join(f"{_sub_where(s)}（{code(s.title)}，`{s.url}`）" for s in existing)
        return fail_result(ctx, f"已经订阅过：{where}。")

    unblocked = remove_block_lines(blocked_path, lambda e, m: normalize_url(e) in keys)
    by = "、".join(f"#{m}" if m else "手工" for _, m in unblocked)
    if existing:   # 合集里本来就有，只是被 feed- 屏蔽了：解除屏蔽即可
        s = existing[0]
        return Result(
            f"✅ 这个源已经在 {_sub_where(s)} 里（{code(s.title)}，`{s.url}`），之前被 {by} 屏蔽，现已解除屏蔽。"
            "\n\n明天的每日抓取起生效。",
            close=True, message=f"订阅源：feed+ #{n} 解除屏蔽 {one_line(s.title or s.url)}")

    if p is None:   # 规划时输入地址还在合集里，重新应用时（拉取最新 main 之后）已经不在了：没有试抓结果，让用户重试
        return fail_result(ctx, "处理期间这个地址的订阅状态被别的提交改了。")
    title = p.title or (urlsplit(feed_url).hostname or feed_url)
    attrs = {"title": title, "text": title, "type": "rss", "xmlUrl": feed_url}
    if p.discovered:
        attrs["htmlUrl"] = url
    if cmd.category:
        attrs["keedCategory"] = cmd.category
    attrs["keedIssue"] = str(n)
    append_outline(ctx.custom_path(), attrs)
    return Result(_added_comment(ctx, cmd, url, p, title, by), close=True,
                  message=f"订阅源：feed+ #{n} {one_line(title)}")


def _added_comment(ctx: Ctx, cmd: Command, url: str, p: Probe, title: str, unblocked_by: str) -> str:
    cfg = ctx.cfg
    names = {c["id"]: c["name"] for c in cfg.get("categories", [])}
    clf = Classifier(cfg, year=getattr(ctx.now, "year", None))
    lines = [f"✅ 已添加订阅源 {code(title)}，明天的每日抓取起生效。", ""]
    lines.append(f"- feed 地址：`{p.feed_url}`")
    if p.discovered:
        lines.append(f"- 从 `{url}` 自动发现")
        if p.others:
            lines.append("- 其他候选（没有使用）：" + "、".join(f"`{u}`" for u in p.others))
    lines.append(f"- 分类：{'固定为 ' + names[cmd.category] + f'（`{cmd.category}`）' if cmd.category else '自动（按关键词规则）'}")
    if unblocked_by:
        lines.append(f"- 这个源之前被 {unblocked_by} 屏蔽，已顺便解除屏蔽")
    lines.append(f"- 写入 `config/rss/CustomRSS.opml`（`keedIssue=\"{ctx.number}\"`）；重新打开这个 issue 即可撤销")
    entries = sorted(p.entries, key=lambda e: -(e.ts or 0))[:PREVIEW_N]
    lines += ["", f"最近 {len(entries)} 篇和会被分到的类：" if entries else "feed 里暂时没有文章。"]
    for e in entries:
        cat = clf.category("", e.title, e.summary, pinned=cmd.category)
        hot = "🔥 " if clf.hot(e.title) else ""
        lines.append(f"- {hot}{code(e.title)} → {names.get(cat, cat)}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 近 7 天收录统计

def recent_count(ctx: Ctx, match: Callable[[dict], bool]) -> int | None:
    """docs/feed 最近 7 天（含今天）里 match 为真的条目数；没有 data 目录返回 None。"""
    if ctx.data_dir is None or not (ctx.data_dir / "docs" / "feed").is_dir():
        return None
    today = ctx.now.date()
    total = 0
    for d in range(STATS_DAYS):
        day = (today - timedelta(days=d)).isoformat()
        obj = load_json(ctx.data_dir / "docs" / "feed" / f"{day}.json", {}) or {}
        total += sum(1 for it in obj.get("items", []) if match(it))
    return total


def _recent_line(n: int | None) -> str:
    return f"近 {STATS_DAYS} 天收录了 {n} 篇。" if n is not None else f"（近 {STATS_DAYS} 天收录篇数暂时统计不到：没有读到 data 分支。）"


# ---------------------------------------------------------------- feed-

def plan_block_feed(ctx: Ctx, cmd: Command) -> Change:
    url = _valid_url(cmd.arg)
    if not url:
        return fail(ctx, f"{code(cmd.arg) if cmd.arg else '没有填地址'}不是 http(s) 地址。", usage(ctx.cfg))
    if cmd.extra:
        return fail(ctx, f"参数太多：{code(' '.join(cmd.extra))}。", usage(ctx.cfg))
    return Change(lambda: apply_block_feed(ctx, url))


def apply_block_feed(ctx: Ctx, url: str) -> Result:
    n, key = ctx.number, normalize_url(url)
    path = ctx.root / BLOCKED_FEEDS_FILE
    prior = [m for e, m in read_blocked_lines(path) if normalize_url(e) == key]
    if prior:
        by = "、".join(f"#{m}" if m else "手工添加的一行" for m in prior)
        return Result(f"ℹ️ 这个源已经被 {by} 屏蔽，无需操作。", close=True)
    low = url.lower()
    yml = [x for x in ctx.cfg.get("exclude_feeds", []) if x and x.lower() in low]
    if yml:
        return Result(f"ℹ️ 这个源已经被 `config/keed.yml` 的 exclude_feeds（{code(yml[0])}）排除，无需操作。", close=True)
    subs = all_subscriptions(ctx).get(key)
    if not subs:
        return fail_result(ctx, f"任何合集里都没有地址为 `{url}` 的订阅源（按规范化 URL 精确匹配，不是子串）。",
                           "可以从每日网页、健康页或订阅源页面上的按钮生成命令，地址会和订阅源完全一致。")
    s = subs[0]
    append_block_line(path, s.url, n, FEEDS_HEADER)
    cnt = recent_count(ctx, lambda it: normalize_url(it.get("feed", "")) == key)
    where = "、".join(_sub_where(x) for x in subs)
    return Result(
        f"🚫 已屏蔽订阅源 {code(s.title)}（`{s.url}`，在 {where}）。{_recent_line(cnt)}\n\n"
        f"写入 `{BLOCKED_FEEDS_FILE}`，明天的每日抓取起生效；重新打开这个 issue 即可撤销。",
        close=True, message=f"订阅源：feed- #{n} {one_line(s.title or s.url)}")


# ---------------------------------------------------------------- group-

def plan_block_group(ctx: Ctx, cmd: Command) -> Change:
    coll, sep, group = cmd.arg.partition("/")
    coll, group = coll.strip(), group.strip()
    if not sep or not coll or not group:
        return fail(ctx, f"{code(cmd.arg) if cmd.arg else '没有填分组'}不是 `<合集名>/<分组名>` 格式。", usage(ctx.cfg))
    return Change(lambda: apply_block_group(ctx, coll, group))


def apply_block_group(ctx: Ctx, coll: str, group: str) -> Result:
    n = ctx.number
    groups: dict[str, dict[str, str]] = {}   # 合集名（小写）→ {分组名（小写）: 原名}
    names: dict[str, str] = {}
    for subs in all_subscriptions(ctx).values():
        for s in subs:
            names[s.collection.lower()] = s.collection
            if s.group:
                groups.setdefault(s.collection.lower(), {})[s.group.lower()] = s.group
    for src in ctx.cfg.get("sources", []):
        names.setdefault(src["name"].lower(), src["name"])
    if coll.lower() not in names:
        return fail_result(ctx, f"没有叫 {code(coll)} 的合集，可选：{'、'.join(code(x) for x in sorted(names.values()))}。")
    coll = names[coll.lower()]
    have = groups.get(coll.lower(), {})
    if group.lower() not in have:
        listed = "、".join(code(x) for x in sorted(have.values())) if have else "（这个合集没有分组）"
        return fail_result(ctx, f"合集 {code(coll)} 里没有叫 {code(group)} 的分组，可选：{listed}。")
    group = have[group.lower()]
    entry = f"{coll}/{group}"
    path = ctx.root / BLOCKED_GROUPS_FILE
    prior = [m for e, m in read_blocked_lines(path) if e.lower() == entry.lower()]
    if prior:
        by = "、".join(f"#{m}" if m else "手工添加的一行" for m in prior)
        return Result(f"ℹ️ 分组 {code(entry)} 已经被 {by} 屏蔽，无需操作。", close=True)
    if group.lower() in {g.lower() for g in ctx.cfg.get("exclude_groups", [])}:
        return Result(f"ℹ️ 分组 {code(group)} 已经被 `config/keed.yml` 的 exclude_groups 排除（所有合集），无需操作。",
                      close=True)
    append_block_line(path, entry, n, GROUPS_HEADER)
    n_feeds = sum(1 for subs in all_subscriptions(ctx).values() for s in subs
                  if s.collection == coll and s.group == group)
    cnt = recent_count(ctx, lambda it: it.get("collection") == coll and it.get("group") == group)
    return Result(
        f"🚫 已屏蔽分组 {code(entry)}（{n_feeds} 个源）。{_recent_line(cnt)}\n\n"
        f"写入 `{BLOCKED_GROUPS_FILE}`，明天的每日抓取起生效；重新打开这个 issue 即可撤销。",
        close=True, message=f"订阅源：group- #{n} {one_line(entry)}")


# ---------------------------------------------------------------- 撤销（重新打开已生效的命令 issue）

def undo(ctx: Ctx) -> Result:
    n = ctx.number
    feeds = remove_block_lines(ctx.root / BLOCKED_FEEDS_FILE, lambda e, m: m == n)
    groups = remove_block_lines(ctx.root / BLOCKED_GROUPS_FILE, lambda e, m: m == n)
    outlines = remove_outlines(ctx.custom_path(), n)
    if not (feeds or groups or outlines):   # 推送重试时发现已经被撤销了（例如并发的另一次运行）
        return Result(f"ℹ️ #{n} 写入的配置已经不存在，无需撤销。", close=True)
    done, kinds = [], []
    for o in outlines:
        done.append(f"从 `config/rss/CustomRSS.opml` 删除了订阅源 {code(o.get('title', ''))}（`{o.get('xmlUrl', '')}`）")
        kinds.append(("feed+", o.get("title") or o.get("xmlUrl", "")))
    for e, _ in feeds:
        done.append(f"从 `{BLOCKED_FEEDS_FILE}` 删除了 `{e}`（解除屏蔽）")
        kinds.append(("feed-", e))
    for e, _ in groups:
        done.append(f"从 `{BLOCKED_GROUPS_FILE}` 删除了 {code(e)}（解除屏蔽）")
        kinds.append(("group-", e))
    kind, what = kinds[0]
    return Result(f"↩️ 已撤销 #{n}：\n\n" + "\n".join(f"- {d}" for d in done) + "\n\n明天的每日抓取起生效。",
                  close=True, message=f"订阅源：撤销 {kind} #{n} {one_line(what)}")


# ---------------------------------------------------------------- 提交到 main

PUBLISH_ATTEMPTS = 5
CHANGED_PATHS = ("config/rss/CustomRSS.opml", BLOCKED_FEEDS_FILE, BLOCKED_GROUPS_FILE)


def commit_change(root: Path, change: Change, repo=None, attempts: int = PUBLISH_ATTEMPTS) -> Result:
    """应用命令。repo（MainRepo 或同接口的对象）不为空时提交并推送 main：每次尝试都
    拉取最新 main → 在它上面重新应用（重新检查是否已订阅 / 已屏蔽）→ 提交 → 推送；被拒绝就重来。"""
    if repo is None:
        return change.apply()
    for attempt in range(1, attempts + 1):
        repo.sync()
        res = change.apply()
        if not res.message:
            return res
        repo.commit(res.message, CHANGED_PATHS)
        if repo.push():
            print(f"[+] 已推送 main（第 {attempt} 次尝试）：{res.message}")
            return res
        print(f"[!] 推送 main 被拒绝（远端有新提交），第 {attempt} 次，稍后重试")
        if attempt < attempts:
            repo.wait(attempt)
    raise RuntimeError(f"推送 main 失败：重试 {attempts} 次后远端仍在变化")


class MainRepo:
    """main 检出目录（工作流的仓库根）的 git 操作。推送凭据来自 actions/checkout 写入的配置。"""

    def __init__(self, path: Path, remote: str = "origin", branch: str = "main"):
        self.path, self.remote, self.branch = Path(path), remote, branch

    def _git(self, *args: str, check: bool = True):
        import subprocess

        r = subprocess.run(["git", *args], cwd=self.path, capture_output=True, text=True)
        if check and r.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} 失败：{r.stderr.strip()[:500]}")
        return r

    def sync(self) -> None:
        """拉取远端最新 main，把本地分支对齐过去（丢掉上一次尝试的本地提交，随后重新应用命令）。
        只动已跟踪的文件；data/ 等未跟踪目录不受影响。"""
        upstream = f"{self.remote}/{self.branch}"
        self._git("fetch", "-q", self.remote, f"+refs/heads/{self.branch}:refs/remotes/{upstream}")
        self._git("reset", "-q", "--hard", upstream)

    def commit(self, message: str, paths) -> None:
        present = [p for p in paths if (self.path / p).exists()
                   or self._git("ls-files", "--error-unmatch", p, check=False).returncode == 0]
        self._git("add", "-A", "--", *present)   # 只加命令会改的文件（工作区里还检出了 data 分支）
        if self._git("diff", "--cached", "--quiet", check=False).returncode != 0:
            self._git("commit", "-q", "-m", message)

    def push(self) -> bool:
        r = self._git("push", "-q", self.remote, f"HEAD:refs/heads/{self.branch}", check=False)
        if r.returncode != 0:
            print(f"[!] git push：{r.stderr.strip()[:300]}")
        return r.returncode == 0

    def wait(self, attempt: int) -> None:
        import random
        import time

        time.sleep(attempt * 3 + random.uniform(0, 2))
