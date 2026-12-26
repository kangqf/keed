"""读取 OPML，按规范化 URL 去重，应用分组/源排除。"""
from __future__ import annotations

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
                out.append(Feed(url=url, title=title, group=group, collection=collection))
            else:
                walk(o, title or group)

    walk(body, "")
    return out


def load_feeds(cfg: dict) -> list[Feed]:
    root = Path(cfg["_root"])
    excl_groups = {g.lower() for g in cfg.get("exclude_groups", [])}
    excl_feeds = [s.lower() for s in cfg.get("exclude_feeds", [])]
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
            if f.group.lower() in excl_groups:
                n_group += 1
                continue
            low = f.url.lower()
            if any(x in low for x in excl_feeds):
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
