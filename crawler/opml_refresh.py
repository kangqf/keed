"""从上游下载 OPML 合集更新 config/rss 下的副本（refresh-opml 工作流调用，结果以 PR 形式提交）。"""
from __future__ import annotations

from pathlib import Path

import requests

from .sources import parse_opml


def refresh(cfg: dict) -> int:
    root = Path(cfg["_root"])
    changed = 0
    for src in cfg.get("sources", []):
        url = src.get("url")
        if not url:
            continue
        path = root / src["file"]
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": "keed-rss/1.0"})
            r.raise_for_status()
            text = r.text
            feeds = parse_opml(text, src["name"])
            if len(feeds) < 10:
                print(f"[-] {src['name']}: 只有 {len(feeds)} 个源，疑似异常，跳过")
                continue
        except Exception as e:  # noqa: BLE001
            print(f"[-] {src['name']}: {e}")
            continue
        old = path.read_text(encoding="utf-8") if path.exists() else ""
        if old != text:
            path.write_text(text, encoding="utf-8")
            changed += 1
            print(f"[+] {src['name']}: 已更新（{len(feeds)} 个源）")
        else:
            print(f"[=] {src['name']}: 无变化")
    print(f"changed={changed}")
    return 0
