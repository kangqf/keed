"""读取 OPML，按规范化 URL 去重，应用分组/源排除。"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from .util import normalize_url


@dataclass
class Feed:
    url: str
    title: str
    group: str        # OPML 里的分组名（没有分组为空）
    collection: str   # 来自哪个合集（config.sources[].name）
    category: str = ""  # OPML outline 的 keedCategory：固定分类（优先于分组映射和关键词规则）
    section: str | None = None  # 所属大类（config sections[].id）；None 表示合集没写 section，算第一个大类
    old_url: str = ""   # 被 config/feed_moves.txt 换过地址时，OPML 里原来的地址


def parse_opml(text: str, collection: str) -> list[Feed]:
    # 一些 OPML 有 BOM 或非法字符，尽量宽容
    text = text.lstrip("\ufeff")
    root = ET.fromstring(text.encode("utf-8"))
    body = root.find("body")
    out: list[Feed] = []
    if body is None:
        return out

    def walk(node, group: str):
        for o in node.findall("outline"):
            url = (o.get("xmlUrl") or o.get("xmlurl") or "").strip()
            title = (o.get("title") or o.get("text") or "").strip()
            if url:
                out.append(Feed(url=url, title=title, group=group, collection=collection,
                                category=(o.get("keedCategory") or "").strip().lower()))
            else:
                walk(o, title or group)

    walk(body, "")
    return out


# 屏蔽列表（feed- / group- issue 命令维护，见 crawler/feedcmd.py）：每行一条，行尾 `# #<issue>` 注明来源
BLOCKED_FEEDS_FILE = "config/blocked_feeds.txt"     # feed 地址，按规范化 URL 精确匹配
BLOCKED_GROUPS_FILE = "config/blocked_groups.txt"   # <合集名>/<分组名>，不区分大小写
_BLOCK_LINE_RE = re.compile(r"^(.*?)(?:\s+#(.*))?$")
_BLOCK_ISSUE_RE = re.compile(r"#(\d+)")


def parse_block_line(raw: str) -> tuple[str, int | None] | None:
    """屏蔽列表的一行 → (条目, issue 编号或 None)；空行和 `#` 开头的注释行返回 None。"""
    s = raw.strip()
    if not s or s.startswith("#"):
        return None
    m = _BLOCK_LINE_RE.match(s)
    entry, comment = m.group(1).strip(), m.group(2) or ""
    n = _BLOCK_ISSUE_RE.search(comment)
    return (entry, int(n.group(1)) if n else None) if entry else None


def read_blocked_lines(path: Path) -> list[tuple[str, int | None]]:
    """读取屏蔽列表：[(条目, issue 编号或 None)]。文件不存在当作空列表。"""
    path = Path(path)
    if not path.exists():
        return []
    return [x for x in map(parse_block_line, path.read_text(encoding="utf-8").splitlines()) if x]


@dataclass
class Block:
    """一个源为什么被屏蔽。by：feed（按地址）/ group（整个分组）；issue：屏蔽列表行尾的 #编号（keed.yml 和手工行为 None）；
    where：file（屏蔽列表文件）/ keed.yml；entry：命中的那一条（屏蔽行的条目或 keed.yml 里的值）。"""
    by: str
    issue: int | None
    where: str
    entry: str


class Blocklist:
    """屏蔽规则：屏蔽列表文件（feed- / group- 命令维护）+ keed.yml 的 exclude_feeds / exclude_groups。
    抓取端（load_feeds）、订阅源页（sources_page）和 feed+ 命令共用这一份判断。

    - 源：屏蔽列表按规范化 URL 精确匹配；keed.yml exclude_feeds 按 URL 子串（不区分大小写）。
    - 分组：屏蔽列表是 `<合集>/<分组>`（不区分大小写，只屏蔽这一个合集的）；keed.yml exclude_groups 只写分组名，
      所有合集里同名的分组都算。没有分组的源（group 为空）不会被分组规则屏蔽。
    """

    def __init__(self, cfg: dict, root: Path | None = None):
        root = Path(root or cfg["_root"])
        self.feed_lines = read_blocked_lines(root / BLOCKED_FEEDS_FILE)
        self.group_lines = read_blocked_lines(root / BLOCKED_GROUPS_FILE)
        self._feeds: dict[str, tuple[str, int | None]] = {}
        for e, n in self.feed_lines:
            self._feeds.setdefault(normalize_url(e), (e, n))
        self._groups: dict[str, tuple[str, int | None]] = {}
        for e, n in self.group_lines:
            self._groups.setdefault(e.lower(), (e, n))
        self.yml_feeds = [x for x in cfg.get("exclude_feeds", []) if x]
        self.yml_groups = [x for x in cfg.get("exclude_groups", []) if x]

    def feed_block(self, url: str) -> Block | None:
        hit = self._feeds.get(normalize_url(url))
        if hit:
            return Block("feed", hit[1], "file", hit[0])
        low = url.lower()
        yml = next((x for x in self.yml_feeds if x.lower() in low), None)
        return Block("feed", None, "keed.yml", yml) if yml else None

    def group_block(self, collection: str, group: str) -> Block | None:
        if not group:
            return None
        hit = self._groups.get(f"{collection}/{group}".lower())
        if hit:
            return Block("group", hit[1], "file", hit[0])
        yml = next((x for x in self.yml_groups if x.lower() == group.lower()), None)
        return Block("group", None, "keed.yml", yml) if yml else None

    def block_of(self, f: Feed) -> Block | None:
        """源本身被屏蔽优先，其次是所在分组。"""
        return self.feed_block(f.url) or self.group_block(f.collection, f.group)

    def blocked_groups(self) -> list[dict]:
        """被屏蔽的分组，直接来自屏蔽列表文件（按文件顺序）和 keed.yml（collection 为 None：所有合集里的同名分组）。"""
        out = []
        for e, n in self.group_lines:
            coll, _, group = e.partition("/")
            out.append({"collection": coll.strip(), "group": group.strip(), "issue": n})
        out += [{"collection": None, "group": g, "issue": None} for g in self.yml_groups]
        return out

    def matches_group(self, g: dict, f: Feed) -> bool:
        """f 是否属于 blocked_groups() 里的这一项。"""
        if not f.group or f.group.lower() != g["group"].lower():
            return False
        return g["collection"] is None or f.collection.lower() == g["collection"].lower()


CUSTOM_COLLECTION = "CustomRSS"   # feed+ 命令写入的合集（config/keed.yml sources 里 name 为 CustomRSS 的那一项）


class OpmlError(RuntimeError):
    """机器维护的 OPML（CustomRSS）解析失败：不能静默跳过整个合集。"""


def custom_source(cfg: dict) -> dict:
    """config 里 name 为 CustomRSS 的合集（feed+ 写入它，路径取它的 file）。"""
    for src in cfg.get("sources", []):
        if src.get("name") == CUSTOM_COLLECTION:
            return src
    raise OpmlError(f"config/keed.yml 的 sources 里没有 name 为 {CUSTOM_COLLECTION} 的合集")


# 源梳理（2026-12-27 起）：上游合集的 OPML 副本保持和上游一致（每周同步会覆盖），删除和换地址在读取时应用
PRUNED_FEEDS_FILE = "config/pruned_feeds.txt"   # 删除的源：每行一个 feed 地址（规范化 URL 精确匹配），`#` 后写原因
FEED_MOVES_FILE = "config/feed_moves.txt"       # 换地址：每行 `旧地址<TAB>新地址`，`#` 后写原因；合集和分组保持不变


def read_pruned(root: Path) -> set[str]:
    """删除清单里的规范化 URL。"""
    return {normalize_url(e) for e, _ in read_blocked_lines(Path(root) / PRUNED_FEEDS_FILE)}


def read_moves(root: Path) -> dict[str, str]:
    """换地址：规范化的旧地址 → 新地址。格式不对的行忽略。"""
    path = Path(root) / FEED_MOVES_FILE
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.lstrip().startswith("#"):
            continue
        parts = re.split(r"\s+#", raw, maxsplit=1)[0].split()   # 行尾注释以「空白 + #」开头，URL 里的 # 不算
        if len(parts) == 2 and all(x.startswith(("http://", "https://")) for x in parts):
            out.setdefault(normalize_url(parts[0]), parts[1])
    return out


def read_collection(root: Path, src: dict) -> list[Feed] | None:
    """读取一个合集的 OPML。文件不存在返回 None；解析失败时，上游合集打印原因后返回 None（跳过），
    CustomRSS（机器维护，feed+ 命令写入）抛 OpmlError，让运行报错。

    返回前应用源梳理：先按 feed_moves.txt 换地址，再去掉 pruned_feeds.txt 里的源（CustomRSS 不受删除清单影响，
    手动加的源以 OPML 为准）；每个源带上合集所属的大类（src["section"]）。"""
    path = Path(root) / src["file"]
    if not path.exists():
        return None
    try:
        feeds = parse_opml(path.read_text(encoding="utf-8", errors="replace"), src["name"])
    except ET.ParseError as e:
        if src.get("name") == CUSTOM_COLLECTION:
            raise OpmlError(f"{src['file']} 解析失败：{e}（这个合集由 feed+ 命令维护，不能跳过；请修复文件后重跑）") from e
        print(f"[!] OPML 解析失败，跳过：{path}: {e}")
        return None
    moves = read_moves(root)
    pruned = read_pruned(root) if src.get("name") != CUSTOM_COLLECTION else set()
    out = []
    for f in feeds:
        new = moves.get(normalize_url(f.url))
        if new:
            f.old_url, f.url = f.url, new
        if pruned and (normalize_url(f.url) in pruned or (f.old_url and normalize_url(f.old_url) in pruned)):
            continue
        f.section = src.get("section")
        out.append(f)
    return out


def load_feeds(cfg: dict) -> list[Feed]:
    root = Path(cfg["_root"])
    blocks = Blocklist(cfg, root)
    seen: set[str] = set()
    feeds: list[Feed] = []
    for src in cfg.get("sources", []):
        if src.get("enabled", True) is False:
            continue
        items = read_collection(root, src)
        if items is None:
            if not (root / src["file"]).exists():
                print(f"[!] OPML 不存在，跳过：{root / src['file']}")
            continue
        n_group = n_feed = n_dup = 0
        for f in items:
            blk = blocks.block_of(f)
            if blk:
                if blk.by == "group":
                    n_group += 1
                else:
                    n_feed += 1
                continue
            key = normalize_url(f.url)
            if key in seen:
                n_dup += 1
                continue
            seen.add(key)
            feeds.append(f)
        kept = len(items) - n_group - n_feed - n_dup
        print(f"[+] {src['name']}: OPML {len(items)} 个源，排除分组 {n_group}，排除源 {n_feed}，"
              f"与前面合集重复 {n_dup}，新增 {kept}")
    return feeds
