"""从上游下载 OPML 合集更新 config/rss 下的副本（refresh-opml 工作流调用，结果以 PR 形式提交）。"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import requests

from .sources import parse_opml
from .util import normalize_url

MIN_FEEDS = 10  # 上游少于这么多源视为异常（被清空、改成 HTML 页面等），跳过不更新


def _urls(text: str, name: str) -> set[str]:
    try:
        return {normalize_url(f.url) for f in parse_opml(text, name)}
    except ET.ParseError:
        return set()


def refresh(cfg: dict, summary_path: str | None = None) -> int:
    root = Path(cfg["_root"])
    changed = 0
    lines = ["| 合集 | 结果 | 源数量 | 新增 | 移除 |", "|---|---|---|---|---|"]
    for src in cfg.get("sources", []):
        url = src.get("url")
        if not url:
            continue
        name = src["name"]
        path = root / src["file"]
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": "keed-rss/1.0 (+https://github.com/kangqf/keed)"})
            r.raise_for_status()
            text = r.content.decode("utf-8", errors="replace")
            feeds = parse_opml(text, name)
        except Exception as e:  # noqa: BLE001
            print(f"[-] {name}: {type(e).__name__}: {e}")
            lines.append(f"| {name} | 下载或解析失败，跳过 | | | |")
            continue
        if len(feeds) < MIN_FEEDS:
            print(f"[-] {name}: 只有 {len(feeds)} 个源，疑似异常，跳过")
            lines.append(f"| {name} | 只有 {len(feeds)} 个源，疑似异常，跳过 | {len(feeds)} | | |")
            continue
        old = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        if old == text:
            print(f"[=] {name}: 无变化（{len(feeds)} 个源）")
            lines.append(f"| {name} | 无变化 | {len(feeds)} | | |")
            continue
        old_urls, new_urls = _urls(old, name), {normalize_url(f.url) for f in feeds}
        added, removed = len(new_urls - old_urls), len(old_urls - new_urls)
        path.write_text(text, encoding="utf-8")
        changed += 1
        print(f"[+] {name}: 已更新（{len(old_urls)} → {len(new_urls)} 个源，新增 {added}，移除 {removed}）")
        lines.append(f"| {name} | 已更新 | {len(old_urls)} → {len(new_urls)} | {added} | {removed} |")
    print(f"changed={changed}")
    if summary_path:
        Path(summary_path).write_text(
            "每周从上游合集更新 `config/rss/` 下的 OPML 副本（`python -m crawler refresh-opml`）。\n\n"
            + "\n".join(lines) + "\n\n合并后下一次每日抓取生效。新增/移除按规范化后的 feed URL 统计。\n",
            encoding="utf-8")
    return 0
