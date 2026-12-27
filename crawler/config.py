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
# 每行 `id<TAB>名称  # #<issue 编号>`；加载配置时按文件顺序放进 CustomRSS 所在的大类（个人资讯）。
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


def merge_categories(base: list[dict], extras: list[ExtraCategory], section: str | None = None) -> list[dict]:
    """keed.yml 的分类 + 新建的分类（id 重复的忽略）。新分类属于 section（CustomRSS 所在的大类）：
    插在这个大类的「综合」(misc) 前面；这个大类没有 misc 就放在它的最后一个分类后面；
    section 为空或找不到时按旧规则插在 misc 前面（没有 misc 就放最后）。"""
    out = [dict(c) for c in base]
    have = {c["id"] for c in out}
    add = []
    for e in extras:
        if e.id not in have:
            have.add(e.id)
            c = {"id": e.id, "name": e.name}
            if section:
                c["section"] = section
            add.append(c)
    idx = [i for i, c in enumerate(out) if section and c.get("section") == section]
    if idx:
        misc = [i for i in idx if out[i]["id"] == "misc"]
        pos = misc[0] if misc else idx[-1] + 1
    else:
        pos = next((i for i, c in enumerate(out) if c["id"] == "misc"), len(out))
    return out[:pos] + add + out[pos:]


# ---------------------------------------------------------------- 大类（sections）
#
# keed.yml 的 sections 是「大类」：每个大类有自己的 OPML 合集（sources）和分类（categories），
# 每天的收录上限见 daily.cap_sections（max_items 和 per_category）。加大类或给大类加 OPML 只改 keed.yml。加载后展开成：
#   cfg["sections"]   [{id, name, max_items, per_category, rules, categories: [分类 id], sources: [合集名]}]，按配置顺序
#   cfg["sources"]    全部合集（加载顺序：priority 大的大类先加载，相同的按配置顺序），每项多一个 section 字段
#   cfg["categories"] 全部分类（按大类顺序），每项多一个 section 字段
# 大类没写 categories 时只有一个分类，id、名称和大类相同。rules: true 的大类用 group_map 和 keyword_rules 分类，
# 都不中落到这个大类的 misc（没有 misc 就是最后一个分类）；其他大类的文章都进它的第一个分类（除非源固定了分类）。
# 规范化 URL 相同的源只保留先加载的那个：想把别的大类（比如上游安全合集）里已有的源归到某个大类，
# 给它设 priority（默认 0）。priority 只影响加载顺序，不影响页面和推送的顺序。
# 没有 sections 的旧配置当成一个大类（id 为空，用顶层的 sources / categories，rules 打开，不限篇数）。

def _expand_sections(cfg: dict) -> None:
    raw = cfg.get("sections")
    if not raw:
        cats = cfg.get("categories") or [{"id": "misc", "name": "综合"}]
        raw = [{"id": "", "name": "", "rules": True, "categories": cats, "sources": cfg.get("sources", [])}]
    sections, sources, categories = [], [], []
    prio: list[int] = []
    seen_cat: set[str] = set()
    for s in raw:
        sid = str(s.get("id", ""))
        cats = s.get("categories") or [{"id": sid, "name": s.get("name", sid)}]
        cat_ids = []
        for c in cats:
            if c["id"] in seen_cat:
                raise ValueError(f"keed.yml：分类 id {c['id']!r} 在多个大类里重复")
            seen_cat.add(c["id"])
            categories.append({"id": c["id"], "name": c["name"], "section": sid})
            cat_ids.append(c["id"])
        srcs = [{**src, "section": sid} for src in s.get("sources", [])]
        sources += srcs
        prio += [int(s.get("priority") or 0)] * len(srcs)
        max_items, per_cat = s.get("max_items"), s.get("per_category")
        sections.append({"id": sid, "name": s.get("name", sid), "max_items": int(max_items) if max_items else None,
                         "per_category": int(per_cat) if per_cat else None,
                         "rules": bool(s.get("rules", False)), "categories": cat_ids,
                         "sources": [x["name"] for x in srcs]})
    order = sorted(range(len(sources)), key=lambda i: -prio[i])   # 稳定排序：同 priority 保持配置顺序
    cfg["sections"], cfg["sources"], cfg["categories"] = sections, [sources[i] for i in order], categories


def custom_section(cfg: dict) -> str | None:
    """CustomRSS（feed+ 写入的合集）所在的大类：以 keed.yml 的 sections 为准，sections 里没有再看 cfg["sources"]
    （没写 section 的源属于第一个大类）。都找不到返回 None。"""
    for sec in cfg.get("sections") or []:
        if "CustomRSS" in sec.get("sources", []):
            return sec["id"]
    for src in cfg.get("sources", []):
        if src.get("name") == "CustomRSS":
            return source_section(cfg, src)
    return None


def source_section(cfg: dict, src: dict) -> str:
    """合集所属的大类 id。没写 section（测试里直接替换 cfg["sources"] 的情况）属于第一个大类。"""
    if src.get("section") is not None:
        return src["section"]
    secs = cfg.get("sections") or []
    return secs[0]["id"] if secs else ""


def resolve_push(cfg: dict) -> list[str] | None:
    """keed.yml 的 push（推送到 SeaTalk 的白名单）→ 推送的分类 id 列表；没写 push 返回 None（全部推送）。

    每一项是「大类」（整个大类，包括以后新增的分类）或「大类/分类」（只推这个分类），大类和分类都可以写 id 或名称
    （不区分大小写）。写错的项打印警告后忽略，不让每日抓取失败。"""
    raw = cfg.get("push")
    if raw is None:
        return None
    first = (cfg.get("sections") or [{"id": ""}])[0]["id"]
    secs = cfg.get("sections") or []
    out: list[str] = []

    def find(items, key):
        k = key.strip().lower()
        return next((x for x in items if x["id"].lower() == k or x.get("name", "").lower() == k), None)

    for entry in raw or []:
        sec_key, _, cat_key = str(entry).partition("/")
        sec = find(secs, sec_key)
        if not sec:
            print(f"[!] keed.yml push：没有大类 {sec_key.strip()!r}，忽略 {entry!r}")
            continue
        cats = [c for c in cfg["categories"] if c.get("section", first) == sec["id"]]
        if cat_key.strip():
            cat = find(cats, cat_key)
            if not cat:
                print(f"[!] keed.yml push：大类 {sec['name']} 里没有分类 {cat_key.strip()!r}，忽略 {entry!r}")
                continue
            cats = [cat]
        out += [c["id"] for c in cats if c["id"] not in out]
    order = [c["id"] for c in cfg["categories"]]
    return sorted(out, key=order.index)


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
    _expand_sections(cfg)
    cfg.setdefault("group_map", {})
    cfg.setdefault("keyword_rules", [])
    root = Path(root) if root else ROOT
    cfg["_root"] = str(root)
    cfg["_yml_categories"] = [dict(c) for c in cfg["categories"]]
    cfg["categories"] = merge_categories(cfg["_yml_categories"], read_extra_categories(root), custom_section(cfg))
    cfg["push_categories"] = resolve_push(cfg)
    return cfg
