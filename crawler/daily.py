"""每日抓取主流程。"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .classify import Classifier
from .enrich import enrich
from .fetch import FeedResult, Getter, fetch_all, http_get
from .site import prune, write_day, write_day_html, write_index
from .sources import load_feeds
from .state import Seen
from .util import clip, fmt_time, make_id, norm_title, now_local


def build_items(results: list[FeedResult], cfg: dict, seen: Seen, now_ts: int, today: str) -> list[dict]:
    clf = Classifier(cfg)
    window = cfg["fetch"]["window_hours"] * 3600
    per_feed = cfg["fetch"]["max_per_feed"]
    off = cfg["timezone_offset"]
    titles: set[str] = set()
    items: list[dict] = []
    # 稳定顺序：按合集、源 URL 排序，保证同标题去重结果可复现
    for res in sorted(results, key=lambda r: (r.feed.collection, r.feed.url)):
        if not res.ok:
            continue
        entries = sorted(res.entries, key=lambda e: -(e.ts or 0))
        taken = 0
        for e in entries:
            if taken >= per_feed:
                break
            ts = e.ts
            if ts and ts > now_ts + 86400:  # 未来时间（时区写错）按现在算
                ts = now_ts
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
                "category": clf.category(res.feed.group, e.title, e.summary),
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
    items = build_items(results, cfg, seen, now_ts, today)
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
    (docs / "health.json").write_text(json.dumps(health, ensure_ascii=False, indent=1), encoding="utf-8")
    by_cat: dict[str, int] = {}
    for it in items:
        by_cat[it["category"]] = by_cat.get(it["category"], 0) + 1
    summary = {"date": today, "new": len(items), "day_total": day_obj["count"], "by_category": by_cat,
               "removed_files": len(removed), "seen_pruned": pruned, "seconds": round(time.time() - t0)}
    print("[+] " + json.dumps(summary, ensure_ascii=False))
    return summary
