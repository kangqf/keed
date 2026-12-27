"""订阅源 issue 命令（票 17、19）：owner 开一个带命令标题的 issue，Action 校验后改 config/ 并提交到 main。

命令（标题；票 18 的页面按钮会生成同样的格式，前缀定义在 site.FEED_PREFIXES）：
    feed+: <url> [分类]       添加订阅源（RSS 地址或网站首页，首页自动发现 RSS）；分类固定分类
    feed-: <url>              屏蔽一个订阅源（规范化 URL 精确匹配）
    group-: <合集名>/<分组名>  屏蔽整个 OPML 分组

存储（机器维护）：
    添加 → CustomRSS 合集的 OPML（路径取 config 里 sources 的 file）追加 <outline ... keedCategory keedIssue />
    屏蔽 → config/blocked_feeds.txt / config/blocked_groups.txt，每行一条，行尾 `# #<N>`
    效果记录 → config/feed_effects.json：{issue 编号: [这个 issue 实际做过的改动]}，撤销时逐条反做

状态机（handle_feed_issue）：
    执行成功 → 记下效果、关闭 issue；失败 → 只回复原因，issue 保持打开（改标题后重新打开或手动触发即可重试）
    有效果记录的 issue 被重新打开 → 按记录撤销、加 undone 标签、关闭
    带 undone 标签的 issue 被重新打开 → 重新执行，成功后去掉 undone 标签
"""
from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin, urlsplit

from .classify import Classifier
from .config import (CATEGORIES_EXTRA_FILE, CATEGORIES_EXTRA_HEADER, custom_section, extra_line, merge_categories,
                     parse_extra_line, read_extra_categories)
from .fetch import Getter, http_get, looks_like_html, parse_feed
from .gh import GitHubClient, GitRepo, is_owner_command, issue_labels, publish_with_retry
from .sources import (BLOCKED_FEEDS_FILE, BLOCKED_GROUPS_FILE, Blocklist, custom_source, parse_block_line,
                      read_blocked_lines, read_collection)
from .site import FEED_ADD, FEED_BLOCK, FEED_PREFIXES, GROUP_BLOCK, load_json
from .util import clip, normalize_url, now_local

_CMD_RE = re.compile(r"^\s*(" + "|".join(re.escape(p[:-1]) for p in FEED_PREFIXES) + r")\s*:\s*(.*?)\s*$",
                     re.I | re.S)
PREVIEW_N = 5
STATS_DAYS = 7
ADD, BLOCK, GROUP = FEED_ADD[:-1], FEED_BLOCK[:-1], GROUP_BLOCK[:-1]   # 命令名（前缀去掉冒号）："feed+" 等
EFFECTS_FILE = "config/feed_effects.json"
UNDONE_LABEL = "undone"


# ---------------------------------------------------------------- 命令解析

@dataclass
class Command:
    kind: str           # ADD / BLOCK / GROUP（"feed+" / "feed-" / "group-"）
    arg: str            # URL 或 "合集/分组"
    category: str = ""  # feed+ 的分类：id、名称或新分类名（URL 后面的整段）
    extra: list[str] = field(default_factory=list)   # 多余的参数


def is_feed_issue(issue: dict, owner: str) -> bool:
    return is_owner_command(issue, owner, FEED_PREFIXES, ignore_case=True)


def _strip_url(s: str) -> str:
    s = s.strip()
    if s.startswith("<") and s.endswith(">"):
        s = s[1:-1].strip()
    return s


def parse_command(title: str) -> Command | None:
    """宽松解析：允许多余空格、URL 用 <> 包起来。feed+ 的分类是 URL 后面的整段（可以有空格，原样保留大小写）。
    不认识的标题返回 None。"""
    m = _CMD_RE.match(title or "")
    if not m:
        return None
    kind, rest = m.group(1).lower(), m.group(2)
    if kind == GROUP:
        return Command(kind, rest.strip())
    t = re.match(r"\s*(<[^>]*>|\S+)?\s*(.*)$", rest, re.S)
    url = _strip_url(t.group(1) or "")
    tail = t.group(2).strip()
    if kind == ADD:
        return Command(kind, url, re.sub(r"\s+", " ", tail))
    return Command(kind, url, "", tail.split())


# ---------------------------------------------------------------- 入口

def handle_feed_issue(root: Path | None, cfg: dict, number: int, gh=None, getter: Getter = http_get,
                      data_dir: Path | None = None, action: str = "opened", now: datetime | None = None,
                      repo=None) -> int:
    root = Path(root or cfg["_root"])
    gh = gh or GitHubClient.from_env(cfg["repo"])
    now = now or now_local(cfg["timezone_offset"])
    iss = gh.get_issue(number)
    if not is_feed_issue(iss, cfg.get("owner", "")):
        print(f"[i] #{number} 不是 owner 创建的订阅源命令 issue，忽略")
        return 0
    if iss.get("state") != "open":
        print(f"[i] #{number} 已关闭，忽略")
        return 0
    cmd = parse_command(iss.get("title", ""))
    ctx = Ctx(root, cfg, number, getter, Path(data_dir) if data_dir else None, now, cmd)

    if str(number) in read_effects(root):
        # 已经生效：重新打开 = 撤销；其他情况（手动触发、上次推送后没来得及关闭）只提示
        change = Change(lambda: undo(ctx)) if action == "reopened" else Change(lambda: already_applied(ctx))
    else:   # 没有生效过（新开、之前失败、或者已撤销带 undone 标签）→ 执行
        if cmd.kind == ADD:
            change = plan_add(ctx, cmd)
        elif cmd.kind == BLOCK:
            change = plan_block_feed(ctx, cmd)
        else:
            change = plan_block_group(ctx, cmd)
        change = recorded(ctx, change)

    result = commit_change(root, change, repo)
    gh.comment(number, result.comment)
    labels = issue_labels(iss)
    if result.undone and UNDONE_LABEL not in labels:
        gh.add_label(number, UNDONE_LABEL)
    if result.effects is not None and UNDONE_LABEL in labels:
        gh.remove_label(number, UNDONE_LABEL)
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
    now: datetime
    cmd: Command

    def custom_path(self) -> Path:
        return self.root / custom_source(self.cfg)["file"]

    def custom_rel(self) -> str:
        return custom_source(self.cfg)["file"]


@dataclass
class Result:
    comment: str
    close: bool = False
    message: str = ""                  # 提交信息；空 = 没有改动文件
    effects: list[dict] | None = None  # 执行成功时这个 issue 做过的改动（可以为空列表）；None = 失败或不是执行
    undone: bool = False               # 撤销（加 undone 标签）


@dataclass
class Change:
    """apply() 在当前工作区上（重新）应用命令并返回结果：读文件、重新检查、写文件。
    联网的部分（试抓、自动发现）在生成 Change 之前做完，重试推送时只重放 apply。"""
    apply: Callable[[], Result]


def fixed(result: Result) -> Change:
    return Change(lambda: result)


# ---------------------------------------------------------------- 效果记录

def read_effects(root: Path) -> dict[str, list[dict]]:
    path = Path(root) / EFFECTS_FILE
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8") or "{}")


def write_effects(root: Path, data: dict[str, list[dict]]) -> None:
    path = Path(root) / EFFECTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = dict(sorted(data.items(), key=lambda kv: int(kv[0])))
    path.write_text(json.dumps(ordered, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def recorded(ctx: Ctx, change: Change) -> Change:
    """执行成功（effects 不为 None）时把效果写进效果记录。重新应用时如果发现别的运行已经记下了，就不再执行。"""
    def apply() -> Result:
        if str(ctx.number) in read_effects(ctx.root):
            return already_applied(ctx)
        res = change.apply()
        if res.effects is not None:
            data = read_effects(ctx.root)
            data[str(ctx.number)] = res.effects
            write_effects(ctx.root, data)
        return res
    return Change(apply)


def already_applied(ctx: Ctx) -> Result:
    return Result(f"ℹ️ #{ctx.number} 已经生效（`{EFFECTS_FILE}` 里有它的效果记录），无需重复执行。"
                  "要撤销就关闭后重新打开这个 issue。", close=True)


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


_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\ufffe\uffff]")


def clean_text(s: str) -> str:
    """去掉控制字符（XML 1.0 不允许，换行和制表符也换成空格），合并空白。写 OPML 属性和分类名之前用。"""
    return re.sub(r"\s+", " ", _CTRL_RE.sub(" ", s or "")).strip()


def append_outline(path: Path, attrs: dict[str, str]) -> None:
    """在 OPML 的 body 末尾追加一个 outline，沿用前一个兄弟节点的换行缩进。用 ElementTree 写，属性自动转义，
    写之前清洗控制字符。"""
    attrs = {k: clean_text(v) for k, v in attrs.items()}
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


def remove_outlines(path: Path, number: int, xml_url: str) -> list[dict]:
    """删掉 keedIssue == number 且 xmlUrl 相同的 outline（任意层级），返回被删的属性。"""
    if not path.exists():
        return []
    root = _parse_xml(path)
    removed: list[dict] = []
    for parent in root.iter():
        kids = list(parent)
        for i, el in enumerate(kids):
            if el.tag == "outline" and el.get("keedIssue") == str(number) and el.get("xmlUrl") == xml_url:
                if i == len(kids) - 1 and i > 0:
                    kids[i - 1].tail = el.tail
                parent.remove(el)
                removed.append(dict(el.attrib))
    if removed:
        _write_xml(path, root)
    return removed


def append_line(path: Path, line: str, header: str) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else header
    if text and not text.endswith("\n"):
        text += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + line + "\n", encoding="utf-8")


def block_line(entry: str, number: int) -> str:
    return f"{entry}  # #{number}"


@dataclass
class Removed:
    line: str            # 原始行（去掉首尾空白）
    entry: str
    issue: int | None


def remove_block_lines(path: Path, match: Callable[[str, int | None], bool], limit: int | None = None) -> list[Removed]:
    """删掉 match(条目, issue) 为真的行（注释行不动，最多 limit 行），返回被删的行。"""
    if not path.exists():
        return []
    keep, removed = [], []
    for raw in path.read_text(encoding="utf-8").splitlines(keepends=True):
        parsed = parse_block_line(raw)
        if parsed and match(*parsed) and (limit is None or len(removed) < limit):
            removed.append(Removed(raw.strip(), *parsed))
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
    """全部合集（包括 enabled: false 的）里的源，按规范化 URL 分组。CustomRSS 解析失败时抛 OpmlError。"""
    out: dict[str, list[Sub]] = {}
    for src in ctx.cfg.get("sources", []):
        for f in read_collection(ctx.root, src) or []:
            out.setdefault(normalize_url(f.url), []).append(Sub(f.url, f.title, f.collection, f.group))
    return out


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


def usage(cfg: dict) -> str:
    cats = " / ".join(f"`{c['id']}`" for c in cfg.get("categories", []))
    return ("命令格式（标题）：\n"
            f"- `{FEED_ADD} <url> [分类]`：添加订阅源（RSS 地址或网站首页），写进手动添加的合集 CustomRSS（大类「个人资讯」）；"
            f"分类可选：不填归入「个人资讯」，填现有分类的 id 或名称（{cats}）就固定到那个分类，"
            "都不是就在「个人资讯」里新建一个这个名字的分类\n"
            f"- `{FEED_BLOCK} <url>`：屏蔽一个订阅源（按规范化 URL 精确匹配）\n"
            f"- `{GROUP_BLOCK} <合集名>/<分组名>`：屏蔽整个 OPML 分组")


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
    url = _valid_url(cmd.arg)
    if not url:
        return fail(ctx, f"{code(cmd.arg) if cmd.arg else '没有填地址'}不是 http(s) 地址。", usage(cfg))
    cat = clean_text(cmd.category)
    if "#" in cat:
        return fail(ctx, f"分类名 {code(cat)} 里不能有 `#`（`#` 用来在配置文件里标注 issue 编号）。", usage(cfg))
    # 输入地址本身已经在某个合集里：不用联网
    if normalize_url(url) in all_subscriptions(ctx):
        return Change(lambda: apply_add(ctx, cmd, url, None))
    p = probe(url, ctx)
    if not p.ok:
        return fail(ctx, p.error)
    return Change(lambda: apply_add(ctx, cmd, url, p))


def current_categories(ctx: Ctx) -> list[dict]:
    """keed.yml 的分类 + 当前（拉取最新 main 之后的）categories_extra.txt（新分类属于 CustomRSS 所在的大类）。"""
    base = ctx.cfg.get("_yml_categories", ctx.cfg.get("categories", []))
    return merge_categories(base, read_extra_categories(ctx.root), custom_section(ctx.cfg))


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def new_category_id(name: str, taken: set[str]) -> str:
    """名称是 ASCII 且只有字母、数字、空格、-、_ 时：小写、空格换成 -；否则 c- 加名称 sha1 的前 6 位。
    和已有 id 重复时加 -2、-3……"""
    if re.fullmatch(r"[A-Za-z0-9 _-]+", name) and name.strip(" -_"):
        base = re.sub(r" +", "-", name.strip().lower())
    else:
        base = "c-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:6]
    cid, i = base, 2
    while cid in taken:
        cid, i = f"{base}-{i}", i + 1
    return cid


def resolve_category(ctx: Ctx, text: str) -> tuple[str, str, bool]:
    """feed+ 的分类文本 → (id, 名称, 是否新建)。先按 id（不区分大小写），再按名称（忽略空格、不区分大小写），
    都匹配不上就新建（只算出 id，写文件由调用方做）。可以匹配任何大类的分类（固定到别的大类的分类，文章就进那个大类）；
    新分类属于 CustomRSS 所在的大类（个人资讯）。"""
    cats = current_categories(ctx)
    for c in cats:
        if c["id"].lower() == text.lower():
            return c["id"], c["name"], False
    for c in cats:
        if _squash(c["name"]) == _squash(text):
            return c["id"], c["name"], False
    return new_category_id(text, {c["id"] for c in cats}), text, True


def _by(issue: int | None) -> str:
    return f"#{issue}" if issue else "手工添加的一行"


def _blocked_elsewhere(blocks: Blocklist, urls: list[str], subs: list[Sub]) -> str:
    """feed+ 不能处理的屏蔽（不改配置，回复原因）：keed.yml 的 exclude_feeds，或者所在分组整个被屏蔽
    （合集里的每一处都被分组屏蔽才算；有一处没被屏蔽，这个源其实已经在抓了）。返回原因，空串 = 没有。"""
    for u in urls:
        b = blocks.feed_block(u)
        if b and b.where == "keed.yml":
            return (f"`{u}` 命中 `config/keed.yml` 的 exclude_feeds（{code(b.entry)}），feed+ 不改 keed.yml。"
                    "需要的话请手动编辑 keed.yml 删掉这一项。")
    if subs and all(blocks.group_block(s.collection, s.group) for s in subs):
        out = []
        for s in subs:
            b = blocks.group_block(s.collection, s.group)
            if b.where == "keed.yml":
                out.append(f"{_sub_where(s)} 被 `config/keed.yml` 的 exclude_groups（{code(b.entry)}）排除，"
                           "需要手动编辑 keed.yml")
            elif b.issue:
                out.append(f"{_sub_where(s)} 整个分组被 #{b.issue} 屏蔽，撤销它（关闭后重新打开 #{b.issue}）即可解除")
            else:
                out.append(f"{_sub_where(s)} 整个分组被 `{BLOCKED_GROUPS_FILE}` 里手工添加的一行屏蔽，删掉那一行即可解除")
        return f"这个源（{code(subs[0].title)}，`{subs[0].url}`）已经在合集里，但所在分组被屏蔽了：" + "；".join(out) + "。"
    return ""


def apply_add(ctx: Ctx, cmd: Command, url: str, p: Probe | None) -> Result:
    """在当前文件上应用 feed+（推送重试时重放）。p 为 None 表示输入地址已经在合集里（没有试抓）。"""
    n = ctx.number
    feed_url = p.feed_url if p else url
    keys = {normalize_url(url), normalize_url(feed_url)}
    subs = all_subscriptions(ctx)
    existing = next((subs[k] for k in keys if k in subs), [])
    blocks = Blocklist(ctx.cfg, ctx.root)

    why = _blocked_elsewhere(blocks, list(dict.fromkeys([url, feed_url] + [s.url for s in existing])), existing)
    if why:
        return fail_result(ctx, why)
    line_blocked = any(blocks.feed_block(u) for u in (url, feed_url))
    if existing and not line_blocked:
        where = "、".join(f"{_sub_where(s)}（{code(s.title)}，`{s.url}`）" for s in existing)
        return fail_result(ctx, f"已经订阅过：{where}。")
    if p is None and not existing:
        # 规划时输入地址还在合集里，重新应用时（拉取最新 main 之后）已经不在了：没有试抓结果，让用户重试
        return fail_result(ctx, "处理期间这个地址的订阅状态被别的提交改了。")

    effects: list[dict] = []
    if not existing and cmd.category:
        cat_id, cat_name, created = resolve_category(ctx, clean_text(cmd.category))
        if created:
            line = extra_line(cat_id, cat_name, n)
            append_line(ctx.root / CATEGORIES_EXTRA_FILE, line, CATEGORIES_EXTRA_HEADER)
            effects.append({"op": "add_category", "file": CATEGORIES_EXTRA_FILE, "line": line})
    else:
        cat_id, cat_name, created = "", "", False
    unblocked = remove_block_lines(ctx.root / BLOCKED_FEEDS_FILE, lambda e, m: normalize_url(e) in keys)
    effects += [{"op": "remove_block", "file": BLOCKED_FEEDS_FILE, "line": r.line} for r in unblocked]
    by = "、".join(_by(r.issue) for r in unblocked)
    if existing:   # 合集里本来就有，只是被 feed- 屏蔽了：解除屏蔽即可
        s = existing[0]
        return Result(
            f"✅ 这个源已经在 {_sub_where(s)} 里（{code(s.title)}，`{s.url}`），之前被 {by} 屏蔽，现已解除屏蔽。"
            "\n\n明天的每日抓取起生效；重新打开这个 issue 即可撤销（恢复屏蔽）。",
            close=True, message=f"订阅源：{ADD} #{n} 解除屏蔽 {one_line(s.title or s.url)}", effects=effects)

    title = clean_text(p.title) or (urlsplit(feed_url).hostname or feed_url)
    attrs = {"title": title, "text": title, "type": "rss", "xmlUrl": feed_url}
    if p.discovered:
        attrs["htmlUrl"] = url
    if cat_id:
        attrs["keedCategory"] = cat_id
    attrs["keedIssue"] = str(n)
    append_outline(ctx.custom_path(), attrs)
    effects.append({"op": "add_outline", "file": ctx.custom_rel(), "attrs": {k: clean_text(v) for k, v in attrs.items()}})
    msg = f"订阅源：{ADD} #{n} {one_line(title)}" + (f"（新建分类 {cat_name}）" if created else "")
    return Result(_added_comment(ctx, url, p, title, by, cat_id, created), close=True, message=msg, effects=effects)


def _added_comment(ctx: Ctx, url: str, p: Probe, title: str, unblocked_by: str, cat_id: str, created: bool) -> str:
    cats = current_categories(ctx)   # 已经包含这次新建的分类
    names = {c["id"]: c["name"] for c in cats}
    clf = Classifier({**ctx.cfg, "categories": cats}, year=ctx.now.year)
    lines = [f"✅ 已添加订阅源 {code(title)}，明天的每日抓取起生效。", ""]
    lines.append(f"- feed 地址：`{p.feed_url}`")
    if p.discovered:
        lines.append(f"- 从 `{url}` 自动发现")
        if p.others:
            lines.append("- 其他候选（没有使用）：" + "、".join(f"`{u}`" for u in p.others))
    if created:
        lines.append(f"- 分类：新建了分类 {names[cat_id]}（`{cat_id}`），这个源固定到它"
                     f"（写入 `{CATEGORIES_EXTRA_FILE}`；新分类只收固定到它的源，没有关键词规则）")
    elif cat_id:
        lines.append(f"- 分类：固定为 {names[cat_id]}（`{cat_id}`）")
    else:
        sec = next((x for x in ctx.cfg.get("sections") or [] if x["id"] == custom_section(ctx.cfg)), None)
        lines.append("- 分类：自动（按关键词规则）" if not sec or sec.get("rules")
                     else f"- 分类：自动（归入大类「{sec['name']}」）")
    if unblocked_by:
        lines.append(f"- 这个源之前被 {unblocked_by} 屏蔽，已顺便解除屏蔽")
    lines.append(f"- 写入 `{ctx.custom_rel()}`（`keedIssue=\"{ctx.number}\"`）；重新打开这个 issue 即可撤销")
    entries = sorted(p.entries, key=lambda e: -(e.ts or 0))[:PREVIEW_N]
    lines += ["", f"最近 {len(entries)} 篇和会被分到的类：" if entries else "feed 里暂时没有文章。"]
    for e in entries:
        cat = clf.category("", e.title, e.summary, pinned=cat_id, section=custom_section(ctx.cfg))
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


def _noop(ctx: Ctx, kind: str, what: str, reason: str) -> Result:
    """已经是目标状态：效果列表为空，也要记下来（撤销它时什么都不做）。"""
    return Result(f"ℹ️ {reason}，无需操作。重新打开这个 issue 也不会改动任何配置。", close=True,
                  message=f"订阅源：{kind} #{ctx.number} 无需操作 {one_line(what)}", effects=[])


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
    b = Blocklist(ctx.cfg, ctx.root).feed_block(url)
    if b and b.where == "file":
        return _noop(ctx, BLOCK, url, f"这个源已经被 {_by(b.issue)} 屏蔽")
    if b:
        return _noop(ctx, BLOCK, url, f"这个源已经被 `config/keed.yml` 的 exclude_feeds（{code(b.entry)}）排除")
    subs = all_subscriptions(ctx).get(key)
    if not subs:
        return fail_result(ctx, f"任何合集里都没有地址为 `{url}` 的订阅源（按规范化 URL 精确匹配，不是子串）。",
                           "可以从每日网页、健康页或订阅源页面上的按钮生成命令，地址会和订阅源完全一致。")
    s = subs[0]
    line = block_line(s.url, n)
    append_line(ctx.root / BLOCKED_FEEDS_FILE, line, FEEDS_HEADER)
    cnt = recent_count(ctx, lambda it: normalize_url(it.get("feed", "")) == key)
    where = "、".join(_sub_where(x) for x in subs)
    return Result(
        f"🚫 已屏蔽订阅源 {code(s.title)}（`{s.url}`，在 {where}）。{_recent_line(cnt)}\n\n"
        f"写入 `{BLOCKED_FEEDS_FILE}`，明天的每日抓取起生效；重新打开这个 issue 即可撤销。",
        close=True, message=f"订阅源：{BLOCK} #{n} {one_line(s.title or s.url)}",
        effects=[{"op": "add_block", "file": BLOCKED_FEEDS_FILE, "line": line}])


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
    b = Blocklist(ctx.cfg, ctx.root).group_block(coll, group)
    if b and b.where == "file":
        return _noop(ctx, GROUP, entry, f"分组 {code(entry)} 已经被 {_by(b.issue)} 屏蔽")
    if b:
        return _noop(ctx, GROUP, entry,
                     f"分组 {code(group)} 已经被 `config/keed.yml` 的 exclude_groups 排除（所有合集）")
    line = block_line(entry, n)
    append_line(ctx.root / BLOCKED_GROUPS_FILE, line, GROUPS_HEADER)
    n_feeds = sum(1 for subs in all_subscriptions(ctx).values() for s in subs
                  if s.collection == coll and s.group == group)
    cnt = recent_count(ctx, lambda it: it.get("collection") == coll and it.get("group") == group)
    return Result(
        f"🚫 已屏蔽分组 {code(entry)}（{n_feeds} 个源）。{_recent_line(cnt)}\n\n"
        f"写入 `{BLOCKED_GROUPS_FILE}`，明天的每日抓取起生效；重新打开这个 issue 即可撤销。",
        close=True, message=f"订阅源：{GROUP} #{n} {one_line(entry)}",
        effects=[{"op": "add_block", "file": BLOCKED_GROUPS_FILE, "line": line}])


# ---------------------------------------------------------------- 撤销（按效果记录逐条反做）

HEADERS = {BLOCKED_FEEDS_FILE: FEEDS_HEADER, BLOCKED_GROUPS_FILE: GROUPS_HEADER}


def _same_entry(file: str, a: str, b: str) -> bool:
    return normalize_url(a) == normalize_url(b) if file == BLOCKED_FEEDS_FILE else a.lower() == b.lower()


def undo(ctx: Ctx) -> Result:
    """把这个 issue 效果记录里的改动倒序逐条反做，然后删掉它的记录。规则见 spec「撤销」。"""
    n = ctx.number
    data = read_effects(ctx.root)
    if str(n) not in data:   # 推送重试时发现已经被并发的另一次运行撤销了
        return Result(f"ℹ️ #{n} 已经撤销过，无需操作。", close=True, undone=True)
    effects = data.pop(str(n))
    done = [_undo_one(ctx, e, data) for e in reversed(effects)]
    write_effects(ctx.root, data)
    kind = ctx.cmd.kind if ctx.cmd else "命令"
    what = one_line(ctx.cmd.arg if ctx.cmd else "")
    if not effects:
        body = f"ℹ️ #{n} 当时无需操作（没有改动任何配置），撤销也不需要改动。已标记为 `{UNDONE_LABEL}`。"
    else:
        body = (f"↩️ 已撤销 #{n}：\n\n" + "\n".join(f"- {d}" for d in done) +
                f"\n\n明天的每日抓取起生效。已标记为 `{UNDONE_LABEL}`，再次重新打开这个 issue 会重新执行命令。")
    return Result(body, close=True, message=f"订阅源：撤销 {kind} #{n} {what}", undone=True)


def _undo_one(ctx: Ctx, e: dict, others: dict[str, list[dict]]) -> str:
    """反做一条效果，返回说明。others 是其他 issue 的效果记录（可能被改：作废已经没有意义的恢复）。"""
    n, op, file = ctx.number, e["op"], e.get("file", "")
    path = ctx.root / file
    if op == "add_outline":
        url = e["attrs"].get("xmlUrl", "")
        if remove_outlines(path, n, url):
            return f"从 `{file}` 删除了订阅源 {code(e['attrs'].get('title', ''))}（`{url}`）"
        return f"订阅源 `{url}` 已经不在 `{file}` 里，跳过"

    entry, _ = parse_block_line(e["line"]) or (e["line"], None)
    if op == "add_block":
        if remove_block_lines(path, lambda x, m: m == n and _same_entry(file, x, entry), limit=1):
            return f"从 `{file}` 删除了 {code(entry)}（解除屏蔽）"
        # 这一行已经被后来的 issue（feed+ 解除屏蔽）删掉了：保持现状，并作废那个 issue 记录里的「恢复这一行」，
        # 免得以后撤销它时把一个已撤销命令的屏蔽恢复出来
        by = []
        for k, effs in others.items():
            for o in effs:
                if o["op"] == "remove_block" and o.get("file") == file and not o.get("void") \
                        and parse_block_line(o["line"]) == (entry, n):
                    o["void"] = n
                    by.append(f"#{k}")
        if by:
            return f"{code(entry)} 的屏蔽已经被 {'、'.join(by)} 解除，保持解除状态（以后撤销 {'、'.join(by)} 也不会再恢复这条屏蔽）"
        return f"{code(entry)} 的屏蔽行已经不在 `{file}` 里（可能被手工删除），跳过"

    if op == "remove_block":
        if e.get("void"):
            return f"不恢复 {code(entry)} 的屏蔽：它来自已经撤销的 #{e['void']}"
        b = next(((x, m) for x, m in read_blocked_lines(path) if _same_entry(file, x, entry)), None)
        if b:
            return f"{code(entry)} 现在已经被 {_by(b[1])} 屏蔽，无需恢复"
        append_line(path, e["line"], HEADERS.get(file, ""))
        return f"恢复了 `{file}` 里的屏蔽行 `{e['line']}`"

    if op == "add_category":
        cat = parse_extra_line(e["line"])
        users = [f for src in ctx.cfg.get("sources", []) for f in read_collection(ctx.root, src) or []
                 if f.category == cat.id]
        if users:
            return (f"分类 {code(cat.name)}（`{cat.id}`）是 #{n} 新建的，但还有 {len(users)} 个源固定到它"
                    f"（{code(users[0].title or users[0].url)} 等），保留")
        if _remove_extra_category(path, cat.id, n):
            return f"从 `{file}` 删除了分类 {code(cat.name)}（`{cat.id}`）"
        return f"分类 `{cat.id}` 已经不在 `{file}` 里，跳过"

    return f"未知的效果 {code(op)}，跳过"


def _remove_extra_category(path: Path, cat_id: str, number: int) -> bool:
    if not path.exists():
        return False
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    keep = [raw for raw in lines if not ((c := parse_extra_line(raw)) and c.id == cat_id and c.issue == number)]
    if len(keep) == len(lines):
        return False
    path.write_text("".join(keep), encoding="utf-8")
    return True


# ---------------------------------------------------------------- 提交到 main

BASE_PATHS = (BLOCKED_FEEDS_FILE, BLOCKED_GROUPS_FILE, EFFECTS_FILE, CATEGORIES_EXTRA_FILE)


def commit_change(root: Path, change: Change, repo=None) -> Result:
    """应用命令。repo（MainRepo 或同接口的对象）不为空时提交并推送 main（gh.publish_with_retry）：每次尝试都
    拉取最新 main → 在它上面重新应用（重新检查是否已订阅 / 已屏蔽）→ 提交 → 推送；被拒绝就重来。"""
    if repo is None:
        return change.apply()

    def step():
        res = change.apply()
        return res.message, res

    return publish_with_retry(repo, step)


def changed_paths(cfg: dict) -> tuple[str, ...]:
    """命令会改的文件：屏蔽列表、效果记录，加上 config 里 CustomRSS 的 OPML。"""
    return (custom_source(cfg)["file"], *BASE_PATHS)


class MainRepo(GitRepo):
    """main 检出目录（工作流的仓库根）：拉取后直接对齐远端，只提交命令会改的文件（工作区里还检出了 data 分支）。
    cfg 不传时读 <path>/config/keed.yml 找 CustomRSS 的路径。"""

    def __init__(self, path: Path, cfg: dict | None = None, remote: str = "origin", branch: str = "main"):
        if cfg is None and (Path(path) / "config/keed.yml").exists():
            from .config import load_config

            cfg = load_config(Path(path) / "config/keed.yml")
        paths = changed_paths(cfg) if cfg else BASE_PATHS
        super().__init__(path, branch, remote, rebase=False, paths=paths)
