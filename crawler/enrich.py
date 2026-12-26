"""扩展钩子：以后在这里接 LLM（打分 / 一句话摘要 / 英文标题翻译 / 重新分类）。

约定：接收当天新文章列表（dict），原地补字段或返回新列表；失败时必须原样返回，不能阻断主流程。
"""
from __future__ import annotations


def enrich(items: list[dict], cfg: dict) -> list[dict]:
    return items
