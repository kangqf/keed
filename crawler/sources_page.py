"""订阅源管理页（票 18）：docs/sources.json + docs/sources.html。

列出全部 OPML 里的订阅源（包括被屏蔽的），带近 7 天篇数、精读次数、最近一次抓取状态和屏蔽状态。
屏蔽列表文件（票 17 约定，机器维护）：config/blocked_feeds.txt、config/blocked_groups.txt，每行一条，
`#` 后面是注释，行尾 `# #<issue>` 表示是哪个 issue 屏蔽的；文件不存在当作空列表。
keed.yml 的 exclude_groups（只按分组名，不分合集）、exclude_feeds（URL 子串）也算屏蔽，issue 为 null。
这里只读 OPML 和屏蔽列表，不改它们；去重规则与 sources.load_feeds 一致（被屏蔽的不占位，规范化 URL 相同的取先出现的）。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

from .fetch import FeedResult
from .site import SCHEMA_VERSION, dump_json, load_json
from .sources import parse_opml
from .util import normalize_url

BLOCKED_FEEDS_FILE = "config/blocked_feeds.txt"
BLOCKED_GROUPS_FILE = "config/blocked_groups.txt"
WEEK_FILES = 7    # 近 7 天 = 最近 7 份 docs/feed/<日期>.json（含今天）
READ_LOOKUP_DAYS = 30


def read_block_list(path: Path) -> list[tuple[str, int | None]]:
    """[(值, issue 编号或 None)]。`#` 开头的整行、空行跳过；值后面空白 + `#` 起是注释，注释里第一个 `#数字` 是 issue。"""
    out = []
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return out
    for line in lines:
        m = re.match(r"^(.*?)(?:(?:^|\s)#(.*))?$", line)
        value = m.group(1).strip()
        if not value:
            continue
        issue = re.search(r"#(\d+)", m.group(2) or "")
        out.append((value, int(issue.group(1)) if issue else None))
    return out


def _pins(text: str) -> dict[str, str]:
    """OPML 里 outline 的 keedCategory 属性（票 17 固定分类）：{规范化 URL: 分类 id}。"""
    pins = {}
    for node in ET.fromstring(text.lstrip("\ufeff").encode("utf-8")).iter("outline"):
        url = (node.get("xmlUrl") or node.get("xmlurl") or "").strip()
        if url and node.get("keedCategory"):
            pins[normalize_url(url)] = node.get("keedCategory").strip()
    return pins


def _feed_counts(docs: Path, today: date) -> tuple[dict[str, int], dict[str, str], str]:
    """返回 (近 7 天每个 feed 的篇数, 30 天内 id → feed, 近 7 天的起始日期)。feed 都按规范化 URL。"""
    files = sorted((docs / "feed").glob("*.json"))
    cutoff = (today - timedelta(days=READ_LOOKUP_DAYS)).isoformat()
    week_files = files[-WEEK_FILES:]
    week: dict[str, int] = {}
    id_feed: dict[str, str] = {}
    for p in files:
        if p.stem < cutoff:
            continue
        for it in (load_json(p, {}) or {}).get("items", []):
            key = normalize_url(it.get("feed") or "")
            if not key:
                continue
            id_feed.setdefault(it.get("id", ""), key)
            if p in week_files:
                week[key] = week.get(key, 0) + 1
    return week, id_feed, (week_files[0].stem if week_files else today.isoformat())


def _read_counts(docs: Path, id_feed: dict[str, str]) -> dict[str, int]:
    """待读 + 已读里每个 feed 的篇数：id 先在 30 天内的列表里查，查不到再看全文 JSON 的 feed 字段。"""
    ids = []
    for name in ("reading.json", "done.json"):
        ids += [it.get("id", "") for it in (load_json(docs / name, {}) or {}).get("items", [])]
    counts: dict[str, int] = {}
    for aid in dict.fromkeys(i for i in ids if i):
        feed = id_feed.get(aid)
        if not feed and re.fullmatch(r"[0-9a-f]{12}", aid):
            feed = normalize_url((load_json(docs / "a" / f"{aid}.json", {}) or {}).get("feed") or "")
        if feed:
            counts[feed] = counts.get(feed, 0) + 1
    return counts


def build_sources(docs: Path, cfg: dict, results: list[FeedResult], today: date, updated: str) -> dict:
    root = Path(cfg["_root"])
    blocked_feeds = {normalize_url(v): n for v, n in read_block_list(root / BLOCKED_FEEDS_FILE)}
    blocked_groups = {}
    for v, n in read_block_list(root / BLOCKED_GROUPS_FILE):
        coll, _, grp = v.partition("/")
        blocked_groups[(coll.strip().lower(), grp.strip().lower())] = n
    cfg_groups = {x.lower() for x in cfg.get("exclude_groups", [])}
    cfg_feeds = [x.lower() for x in cfg.get("exclude_feeds", [])]
    status = {normalize_url(r.feed.url): ("ok" if r.ok else (r.error or "失败")) for r in results}
    week, id_feed, week_from = _feed_counts(docs, today)
    reads = _read_counts(docs, id_feed)

    def block_of(f) -> dict | None:
        key = normalize_url(f.url)
        if key in blocked_feeds:
            return {"by": "feed", "issue": blocked_feeds[key]}
        if any(x in f.url.lower() for x in cfg_feeds):
            return {"by": "feed", "issue": None}
        gk = (f.collection.lower(), f.group.lower())
        if f.group and gk in blocked_groups:
            return {"by": "group", "issue": blocked_groups[gk]}
        if f.group.lower() in cfg_groups:
            return {"by": "group", "issue": None}
        return None

    # 和 load_feeds 一样：没被屏蔽的先占位；只有屏蔽状态的 URL 才用它第一次出现的位置
    picked: dict[str, tuple[int, object, dict | None, str]] = {}
    order = 0
    for src in cfg.get("sources", []):
        if src.get("enabled", True) is False:
            continue
        path = root / src["file"]
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            feeds, pins = parse_opml(text, src["name"]), _pins(text)
        except (FileNotFoundError, ET.ParseError):
            continue   # load_feeds 已经打印过原因
        for f in feeds:
            key = normalize_url(f.url)
            blk = block_of(f)
            prev = picked.get(key)
            if prev is None or (prev[2] is not None and blk is None):
                picked[key] = (order, f, blk, pins.get(key, ""))
            order += 1

    # 同一合集同一分组排在一起（按第一次出现的顺序），方便页面画分组标题
    rows = sorted(picked.items(), key=lambda kv: kv[1][0])
    group_pos: dict[tuple[str, str], int] = {}
    for _, (_, f, _, _) in rows:
        group_pos.setdefault((f.collection, f.group), len(group_pos))
    rows.sort(key=lambda kv: group_pos[(kv[1][1].collection, kv[1][1].group)])

    out_feeds, groups = [], {}
    for key, (_, f, blk, pin) in rows:
        e = {"url": f.url, "title": f.title, "collection": f.collection, "group": f.group}
        if pin:
            e["pin"] = pin
        e.update({"week": week.get(key, 0), "read": reads.get(key, 0), "status": status.get(key), "blocked": blk})
        out_feeds.append(e)
        if blk and blk["by"] == "group":
            gk = (f.collection, f.group)
            groups.setdefault(gk, {"collection": f.collection, "group": f.group, "issue": blk["issue"], "feeds": 0})
            groups[gk]["feeds"] += 1
    return {"v": SCHEMA_VERSION, "updated": updated, "week_from": week_from, "feeds": out_feeds,
            "blocked_groups": list(groups.values())}


def write_sources(docs: Path, cfg: dict, results: list[FeedResult], today: date, updated: str) -> dict:
    obj = build_sources(docs, cfg, results, today, updated)
    dump_json(docs / "sources.json", obj)
    return obj
