"""每日抓取主流程。"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from .classify import Classifier
from .enrich import enrich
from .fetch import FeedResult, Getter, fetch_all, http_get
from .site import load_json, prune, rank_key, write_day, write_day_html, write_health, write_index
from .sources import load_feeds
from .sources_page import write_sources
from .state import Seen
from .util import clip, fmt_time, make_id, norm_title, now_local, tz


FUTURE_TOLERANCE = 86400  # 发布时间最多比"现在"晚 1 天，按时区写错处理


def effective_ts(ts: int | None, now_ts: int) -> int | None:
    """发布时间比现在晚 1 天以内（多半是时区写错）改成现在；晚超过 1 天（如 URL 年份 3017 的文章）
    明显是错的，按缺日期处理（None：不受窗口过滤，排序排在最后，time 为空）。"""
    if ts and ts > now_ts:
        return now_ts if ts - now_ts <= FUTURE_TOLERANCE else None
    return ts


def build_items(results: list[FeedResult], cfg: dict, seen: Seen, now_ts: int, today: str,
                existing: list[dict] = ()) -> list[dict]:
    """existing：当天已经收录的文章（同一天重跑时），参与同标题去重和单源每日上限。"""
    clf = Classifier(cfg, year=datetime.fromtimestamp(now_ts, tz(cfg["timezone_offset"])).year)
    window = cfg["fetch"]["window_hours"] * 3600
    per_feed = cfg["fetch"]["max_per_feed"]
    off = cfg["timezone_offset"]
    titles: set[str] = {norm_title(it.get("title", "")) for it in existing} - {""}
    items: list[dict] = []
    taken_today: dict[str, int] = {}
    for it in existing:
        taken_today[it.get("feed", "")] = taken_today.get(it.get("feed", ""), 0) + 1
    # 稳定顺序：按合集、源 URL 排序，保证同标题去重结果可复现
    for res in sorted(results, key=lambda r: (r.feed.collection, r.feed.url)):
        if not res.ok:
            continue
        # 先修正时间再排序：明显错误的未来时间按缺日期处理，排在最后，不占单源名额里的新文章
        entries = sorted(((e, effective_ts(e.ts, now_ts)) for e in res.entries), key=lambda p: -(p[1] or 0))
        taken = taken_today.get(res.feed.url, 0)  # 单源上限按天计算：当天已收录的也算
        for e, ts in entries:
            if taken >= per_feed:
                break
            if ts and ts < now_ts - window:
                continue
            iid = make_id(e.link)
            if iid in seen:
                continue
            if clf.excluded(e.title):
                seen.add(iid, today)
                continue
            nt = norm_title(e.title)
            if nt and nt in titles:
                seen.add(iid, today)
                continue
            titles.add(nt)
            hot = clf.hot(e.title)
            cat = clf.category(res.feed.group, e.title, e.summary, pinned=res.feed.category, section=res.feed.section)
            item = {
                "id": iid,
                "title": e.title,
                "url": e.link,
                "source": res.title or res.feed.title or "",
                "feed": res.feed.url,
                "group": res.feed.group,
                "collection": res.feed.collection,
                "ts": ts,
                "time": fmt_time(ts, off),
                "category": cat,
                "section": clf.section_of(cat),
                "hot": bool(hot),
                "len": e.text_len,
                "abstract": clip(e.summary, 160),
            }
            if hot:
                item["hot_kw"] = hot
            items.append(item)
            seen.add(iid, today)
            taken += 1
    return items


def cap_sections(items: list[dict], cfg: dict, existing: list[dict] = ()) -> tuple[list[dict], dict[str, int]]:
    """每个大类每天的收录上限（同一天重跑时，当天已收录的 existing 也计入）。返回 (保留的文章, 每个大类去掉的篇数)。

    - 只有 max_items：按排序键（highlight → 内容较长 → 新）取前 max_items 篇。
    - 有 per_category：每个分类先各取前 per_category 篇；合计不到 max_items 时，再从各分类剩下的文章里
      按排序键补到 max_items。所以大类的总数是 max(max_items, 各分类保底之和)，分类多时可以超过 max_items。
    - 都没有：不限。
    去掉的文章已经记进 seen，不会在之后的运行里再出现。"""
    long_chars = cfg["long_content_chars"]
    first = (cfg.get("sections") or [{"id": ""}])[0]["id"]
    cat_section = {c["id"]: c.get("section", first) for c in cfg.get("categories", [])}

    def sec_of(it: dict) -> str:   # 旧数据没有 section 字段：按分类推
        return it["section"] if it.get("section") is not None else cat_section.get(it.get("category"), first)

    keep: set[int] = set()
    dropped: dict[str, int] = {}
    by_sec: dict[str, list[tuple[int, dict]]] = {}
    for i, it in enumerate(items):
        by_sec.setdefault(sec_of(it), []).append((i, it))
    limits = {s["id"]: s for s in cfg.get("sections") or []}
    for sid, group in by_sec.items():
        s = limits.get(sid) or {}
        max_items, per_cat = s.get("max_items"), s.get("per_category")
        if not max_items and not per_cat:
            keep.update(i for i, _ in group)
            continue
        old = [it for it in existing if sec_of(it) == sid]
        ranked = sorted(group, key=lambda p: rank_key(p[1], long_chars))
        picked: list[int] = []
        if per_cat:
            used: dict[str, int] = {}
            for it in old:
                used[it.get("category")] = used.get(it.get("category"), 0) + 1
            for i, it in ranked:
                c = it.get("category")
                if used.get(c, 0) < per_cat:
                    used[c] = used.get(c, 0) + 1
                    picked.append(i)
        room = (max_items or 0) - len(old) - len(picked)
        if room > 0:
            chosen = set(picked)
            picked += [i for i, _ in ranked if i not in chosen][:room]
        keep.update(picked)
        if len(group) > len(picked):
            dropped[sid] = len(group) - len(picked)
    return [it for i, it in enumerate(items) if i in keep], dropped


def run_daily(data_dir: Path, cfg: dict, getter: Getter = http_get, now=None) -> dict:
    data_dir = Path(data_dir)
    docs = data_dir / "docs"
    now = now or now_local(cfg["timezone_offset"])
    now_ts = int(now.timestamp())
    today = now.date().isoformat()
    updated = now.strftime("%Y-%m-%d %H:%M")

    t0 = time.time()
    feeds = load_feeds(cfg)
    print(f"[+] {len(feeds)} feeds")
    results = fetch_all(feeds, cfg, getter)
    ok = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]
    print(f"[+] fetched ok={len(ok)} failed={len(failed)} in {time.time() - t0:.0f}s")

    seen = Seen(data_dir / "state" / "seen.tsv")
    existing = (load_json(docs / "feed" / f"{today}.json", {}) or {}).get("items", [])
    items = build_items(results, cfg, seen, now_ts, today, existing)
    items, dropped = cap_sections(items, cfg, existing)
    if dropped:
        print("[+] 超过大类上限去掉：" + json.dumps(dropped, ensure_ascii=False))
    items = enrich(items, cfg)
    stats = {"feeds": len(feeds), "ok": len(ok), "failed": len(failed), "new": len(items)}
    day_obj = write_day(docs, today, items, stats, cfg, updated)
    write_day_html(docs, day_obj, cfg)
    removed = prune(docs, now.date(), cfg["retention"]["feed_days"])
    write_index(docs, cfg, updated)
    pruned = seen.prune(now.date(), cfg["retention"]["seen_days"])
    seen.save()

    health = {
        "updated": updated,
        "feeds": len(feeds),
        "ok": len(ok),
        "failed": sorted(({"url": r.feed.url, "title": r.feed.title, "error": r.error} for r in failed),
                         key=lambda x: x["url"]),
    }
    write_health(docs, health, cfg.get("repo", ""))
    write_sources(docs, cfg, results, now.date(), updated)
    by_cat: dict[str, int] = {}
    for it in items:
        by_cat[it["category"]] = by_cat.get(it["category"], 0) + 1
    summary = {"date": today, "new": len(items), "day_total": day_obj["count"], "by_category": by_cat,
               "capped": dropped,
               "removed_files": len(removed), "seen_pruned": pruned, "seconds": round(time.time() - t0)}
    print("[+] " + json.dumps(summary, ensure_ascii=False))
    return summary
