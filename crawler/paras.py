"""HTML → 墨水屏段落（spec「数据约定」里单篇全文的 paras）。

票 06 只实现基本元素：普通段落、小标题（■）、列表项（•）、代码块（每行缩进 4 个空格）、图片（[图]）。
引用、表格、长度上限等由票 07 在这里补全。
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

_WS = re.compile(r"\s+")
_SKIP = {"script", "style", "noscript", "template", "iframe", "svg", "head", "button", "form"}
_HEAD = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCK = {
    "p", "div", "section", "article", "main", "header", "footer", "aside", "nav", "figure",
    "figcaption", "ul", "ol", "dl", "dt", "dd", "table", "thead", "tbody", "tfoot", "tr", "td", "th",
    "blockquote", "hr", "body", "html", "center", "details", "summary", "address",
}


def _norm(s: str) -> str:
    return _WS.sub(" ", s).strip()


class _Builder:
    def __init__(self) -> None:
        self.paras: list[str] = []
        self.buf: list[str] = []
        self.prefix = ""

    def emit(self, text: str) -> None:
        self.paras.append(text)

    def flush(self) -> None:
        text = _norm("".join(self.buf))
        self.buf = []
        if text:
            self.emit(self.prefix + text)
            self.prefix = ""

    def walk(self, node: Tag) -> None:
        for child in node.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                self.buf.append(str(child))
                continue
            if not isinstance(child, Tag):
                continue
            name = (child.name or "").lower()
            if name in _SKIP:
                continue
            if name in _HEAD:
                self.flush()
                text = _norm(child.get_text(" "))
                if text:
                    self.emit("■ " + text)
            elif name == "li":
                self.flush()
                self.prefix = "• "
                self.walk(child)
                self.flush()
                self.prefix = ""
            elif name == "pre":
                self.flush()
                self._code(child.get_text())
            elif name == "img":
                self.flush()
                self.emit("[图]")
            elif name == "br":
                self.flush()
            elif name in _BLOCK:
                self.flush()
                self.walk(child)
                self.flush()
            else:
                self.walk(child)

    def _code(self, text: str) -> None:
        lines = text.replace("\r\n", "\n").replace("\t", "    ").split("\n")
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        for line in lines:
            self.emit("    " + line.rstrip())


def html_to_paras(html: str) -> list[str]:
    """把一段 HTML 转成段落数组；空输入返回空列表。"""
    if not html or not html.strip():
        return []
    soup = BeautifulSoup(html, "html.parser")
    b = _Builder()
    b.walk(soup)
    b.flush()
    return b.paras
