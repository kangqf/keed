"""HTML → 墨水屏段落（spec「数据约定」里单篇全文的 paras）。

普通段落、小标题（■ ）、列表项（• ）、代码块（每行缩进 4 个空格）、图片（[图]）、
引用（> ）、表格（每行一段，单元格用 ` | ` 连接）；单篇最多 60KB（UTF-8），超出截断并追加提示。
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


def _pre_text(node: Tag) -> str:
    """代码块文本：<br> 当换行（公众号代码块每行一个 span、行间用 <br>），&nbsp; 当空格。"""
    out: list[str] = []
    for d in node.descendants:
        if isinstance(d, Comment):
            continue
        if isinstance(d, NavigableString):
            out.append(str(d))
        elif isinstance(d, Tag) and d.name == "br":
            out.append("\n")
    return "".join(out).replace("\xa0", " ")


def _has_text(node) -> bool:
    return isinstance(node, NavigableString) and not isinstance(node, Comment) and bool(node.strip())


def _is_inline(pre: Tag, text: str) -> bool:
    """单行、并且同一段里前后还有文字的 <pre> 是行内代码。"""
    return "\n" not in text.strip() and (_has_text(pre.previous_sibling) or _has_text(pre.next_sibling))


class _Builder:
    def __init__(self) -> None:
        self.paras: list[str] = []
        self.buf: list[str] = []
        self.prefix = ""
        self.quote = 0   # 所在 blockquote 的层数

    def emit(self, text: str) -> None:
        if self.quote and not text.startswith("    ") and text != "[图]":
            text = "> " + text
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
                inner = child.find("pre")  # trafilatura 输出 <pre>（缩进排版）<pre>代码</pre></pre>
                text = _pre_text(inner or child)
                if inner is None and _is_inline(child, text):
                    self.buf.append(text)  # trafilatura 把行内 <code> 输出成段落里的 <pre>
                    continue
                self.flush()
                self._code(text)
            elif name == "img":
                self.flush()
                self.emit("[图]")
            elif name == "table":
                self.flush()
                self._table(child)
            elif name == "blockquote":
                self.flush()
                self.quote += 1
                self.walk(child)
                self.flush()
                self.quote -= 1
            elif name == "br":
                self.flush()
            elif name in _BLOCK:
                self.flush()
                self.walk(child)
                self.flush()
            else:
                self.walk(child)

    def _table(self, table: Tag) -> None:
        """标题一段，每行一段，单元格用 ` | ` 连接（空单元格保留，列不错位）；嵌套表格只取文字。"""
        cap = table.find("caption")
        if cap is not None and cap.find_parent("table") is table:
            text = _norm(cap.get_text(" "))
            if text:
                self.emit(text)
        for tr in table.find_all("tr"):
            if tr.find_parent("table") is not table:
                continue
            cells = [_norm(c.get_text(" ")) for c in tr.find_all(["td", "th"], recursive=False)]
            if any(cells):
                self.emit(" | ".join(cells))

    def _code(self, text: str) -> None:
        lines = text.replace("\r\n", "\n").replace("\t", "    ").split("\n")
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        for line in lines:
            self.emit("    " + line.rstrip())


MAX_BYTES = 60 * 1024
TRUNCATED = "……（全文超过 60KB，后面的内容已截断，完整内容请看原文链接）"


def truncate(paras: list[str], max_bytes: int = MAX_BYTES) -> list[str]:
    """段落 UTF-8 字节总数不超过 max_bytes（含截断提示）。超出时整段保留到放不下为止，
    放不下的那一段按字符截短，最后追加一段截断提示。"""
    if sum(len(p.encode("utf-8")) for p in paras) <= max_bytes:
        return paras
    budget = max_bytes - len(TRUNCATED.encode("utf-8"))
    out: list[str] = []
    for p in paras:
        n = len(p.encode("utf-8"))
        if n <= budget:
            out.append(p)
            budget -= n
            continue
        cut = p.encode("utf-8")[:budget].decode("utf-8", "ignore").rstrip()
        if cut and not p.startswith("    "):  # 代码行截一半没有意义，直接丢掉
            out.append(cut)
        break
    out.append(TRUNCATED)
    return out


def html_to_paras(html: str, max_bytes: int = MAX_BYTES) -> list[str]:
    """把一段 HTML 转成段落数组（单篇最多 max_bytes 字节）；空输入返回空列表。"""
    if not html or not html.strip():
        return []
    soup = BeautifulSoup(html, "html.parser")
    b = _Builder()
    b.walk(soup)
    b.flush()
    return truncate(b.paras, max_bytes)
