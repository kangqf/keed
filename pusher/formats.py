"""消息格式的唯一定义：format 名 → SeaTalk 文本消息的 format 值 + 渲染器。

config（校验 KEED_FORMAT）、seatalk（payload 的 format 字段）、digest（排版）都只引用这里的 FORMATS。
"""
from __future__ import annotations

from typing import NamedTuple

# 标题、来源里会被 SeaTalk 当成格式的字符换成全角（实测 *x* 会变斜体；不确定是否支持反斜杠转义）
_MD_SPECIALS = str.maketrans({"*": "＊", "_": "＿", "`": "｀", "~": "～"})


class MarkdownRenderer:
    bullet = "-"

    def title(self, s):
        return f"**{s}**"

    def text(self, s):
        return s.translate(_MD_SPECIALS)

    def category(self, name, total):
        return f"**{name}**（{total}）"


class TextRenderer:
    bullet = "•"

    def title(self, s):
        return s

    def text(self, s):
        return s

    def category(self, name, total):
        return f"【{name}】（{total}）"


class Format(NamedTuple):
    seatalk: int        # SeaTalk 文本消息的 text.format：1 = markdown，2 = 纯文本
    renderer: object


FORMATS: dict[str, Format] = {
    "markdown": Format(1, MarkdownRenderer()),
    "text": Format(2, TextRenderer()),
}
