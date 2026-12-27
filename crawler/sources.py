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


def load_feeds(cfg: dict) -> list[Feed]:
    root = Path(cfg["_root"])
    excl_groups = {g.lower() for g in cfg.get("exclude_groups", [])}
    excl_feeds = [s.lower() for s in cfg.get("exclude_feeds", [])]
    blocked_feeds = {normalize_url(u) for u, _ in read_blocked_lines(root / BLOCKED_FEEDS_FILE)}
    blocked_groups = {g.lower() for g, _ in read_blocked_lines(root / BLOCKED_GROUPS_FILE)}
    seen: set[str] = set()
    feeds: list[Feed] = []
    for src in cfg.get("sources", []):
        if src.get("enabled", True) is False:
            continue
        path = root / src["file"]
        if not path.exists():
            print(f"[!] OPML 不存在，跳过：{path}")
            continue
        try:
            items = parse_opml(path.read_text(encoding="utf-8", errors="replace"), src["name"])
        except ET.ParseError as e:
            print(f"[!] OPML 解析失败，跳过：{path}: {e}")
            continue
        n_group = n_feed = n_dup = 0
        for f in items:
            if f.group.lower() in excl_groups or f"{f.collection}/{f.group}".lower() in blocked_groups:
                n_group += 1
                continue
            low = f.url.lower()
            key = normalize_url(f.url)
            if any(x in low for x in excl_feeds) or key in blocked_feeds:
                n_feed += 1
                continue
            if key in seen:
                n_dup += 1
                continue
            seen.add(key)
            feeds.append(f)
        kept = len(items) - n_group - n_feed - n_dup
        print(f"[+] {src['name']}: OPML {len(items)} 个源，排除分组 {n_group}，排除源 {n_feed}，"
              f"与前面合集重复 {n_dup}，新增 {kept}")
    return feeds
