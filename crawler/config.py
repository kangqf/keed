from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "keed.yml"

# feed+ 新建的分类（票 19，机器维护）：每行 `id<TAB>名称  # #<issue>`，加载时按文件顺序插到 misc 前面
CATEGORIES_EXTRA_FILE = "config/categories_extra.txt"
CATEGORIES_EXTRA_HEADER = """\
# feed+ 命令新建的分类：由 crawler/feedcmd.py 维护（票 19），也可以手工编辑。
# 每行 `id<TAB>名称  # #<issue 编号>`；加载配置时按文件顺序追加到 keed.yml 的 categories 里、排在「综合」(misc) 前面。
# 新分类只靠订阅源的 keedCategory 收文章，没有关键词规则。撤销：重新打开新建它的 feed+ issue（没有别的源固定到它时一并删除）。
"""
_EXTRA_RE = re.compile(r"^([^\t#]+?)\t(.*?)(?:\s+#\s*#(\d+))?\s*$")


@dataclass
class ExtraCategory:
    id: str
    name: str
    issue: int | None


def parse_extra_line(raw: str) -> ExtraCategory | None:
    """categories_extra.txt 的一行；空行、注释行、格式不对的行返回 None。"""
    s = raw.rstrip("\r\n")
    if not s.strip() or s.lstrip().startswith("#"):
        return None
    m = _EXTRA_RE.match(s.strip(" "))
    if not m or not m.group(2).strip():
        return None
    return ExtraCategory(m.group(1).strip(), m.group(2).strip(), int(m.group(3)) if m.group(3) else None)


def extra_line(cat_id: str, name: str, issue: int) -> str:
    return f"{cat_id}\t{name}  # #{issue}"


def read_extra_categories(root: str | Path) -> list[ExtraCategory]:
    path = Path(root) / CATEGORIES_EXTRA_FILE
    if not path.exists():
        return []
    return [c for c in map(parse_extra_line, path.read_text(encoding="utf-8").splitlines()) if c]


def merge_categories(base: list[dict], extras: list[ExtraCategory]) -> list[dict]:
    """keed.yml 的 categories + 新建的分类（排在 misc 前面；没有 misc 就放最后；id 重复的忽略）。"""
    out = [dict(c) for c in base]
    have = {c["id"] for c in out}
    add = []
    for e in extras:
        if e.id not in have:
            have.add(e.id)
            add.append({"id": e.id, "name": e.name})
    pos = next((i for i, c in enumerate(out) if c["id"] == "misc"), len(out))
    return out[:pos] + add + out[pos:]


def load_config(path: str | Path | None = None, root: str | Path | None = None) -> dict:
    """读取 keed.yml。root 是仓库根（OPML、屏蔽列表、categories_extra.txt 都相对它），默认是代码所在的仓库。"""
    p = Path(path) if path else DEFAULT_CONFIG
    with open(p, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    cfg.setdefault("site_url", "")
    cfg.setdefault("repo", "")
    cfg.setdefault("owner", "")
    cfg.setdefault("timezone_offset", 8)
    fetch = cfg.setdefault("fetch", {})
    fetch.setdefault("window_hours", 72)
    fetch.setdefault("max_per_feed", 10)
    fetch.setdefault("workers", 48)
    fetch.setdefault("connect_timeout", 8)
    fetch.setdefault("read_timeout", 15)
    fetch.setdefault("total_timeout", 60)
    fetch.setdefault("max_feed_bytes", 20_000_000)
    ret = cfg.setdefault("retention", {})
    ret.setdefault("feed_days", 30)
    ret.setdefault("seen_days", 90)
    cfg.setdefault("sources", [])
    cfg.setdefault("exclude_groups", [])
    cfg.setdefault("exclude_feeds", [])
    cfg.setdefault("exclude_keywords", [])
    cfg.setdefault("highlight", [])
    cfg.setdefault("long_content_chars", 300)
    cfg.setdefault("categories", [{"id": "misc", "name": "综合"}])
    cfg.setdefault("group_map", {})
    cfg.setdefault("keyword_rules", [])
    root = Path(root) if root else ROOT
    cfg["_root"] = str(root)
    cfg["_yml_categories"] = [dict(c) for c in cfg["categories"]]
    cfg["categories"] = merge_categories(cfg["_yml_categories"], read_extra_categories(root))
    return cfg
