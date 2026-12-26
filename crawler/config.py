from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "keed.yml"


def load_config(path: str | Path | None = None) -> dict:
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
    fetch.setdefault("total_timeout", 40)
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
    cfg["_root"] = str(ROOT)
    return cfg
