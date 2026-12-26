"""排序与 📖 链接，与抓取端 crawler/site.py 的 rank_key / mark_url 保持一致（tests/test_pusher.py 有对照测试）。"""
from __future__ import annotations

from urllib.parse import quote

LONG_CONTENT_CHARS = 300  # 对应 config/keed.yml 的 long_content_chars


def rank_key(it: dict, long_chars: int = LONG_CONTENT_CHARS):
    """highlight 优先 → 内容较长 → 发布时间新。"""
    return (0 if it.get("hot") else 1, 0 if it.get("len", 0) >= long_chars else 1, -(it.get("ts") or 0))


def mark_url(repo: str, item_id: str) -> str:
    return f"https://github.com/{repo}/issues/new?labels=read&title=" + quote(f"read: {item_id}")
