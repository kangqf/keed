"""HTML → 墨水屏段落（spec「数据约定」里单篇全文的 paras）。

普通段落、小标题（■ ）、列表项（• ）、代码块（每行缩进 4 个空格）、图片（[图]）、
引用（> ）、表格（每行一段，单元格用 ` | ` 连接）；单篇最多 60KB（UTF-8），超出截断并追加提示。

图片段落是 ImageRef（url 是要下载的图片地址，已按文章地址补全），其余段落都是 str。
精读处理按出现顺序下载，成功的换成 `[图:N WxH]`，失败的写 IMG（票 13）。

图片占位的格式（IMG、img_placeholder、IMG_MARK）只在这里定义，精读处理和测试都从这里引用。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from .images import MAX_HEIGHT, MAX_WIDTH

_WS = re.compile(r"\s+")
_SKIP = {"script", "style", "noscript", "template", "iframe", "svg", "head", "button", "form"}
_HEAD = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCK = {
    "p", "div", "section", "article", "main", "header", "footer", "aside", "nav", "figure",
    "figcaption", "ul", "ol", "dl", "dt", "dd", "table", "thead", "tbody", "tfoot", "tr", "td", "th",
    "blockquote", "hr", "body", "html", "center", "details", "summary", "address",
}


# ---- 图片占位（spec「数据约定」）：保存成功的写 `[图:N WxH]`，没保存的写 `[图]`
IMG = "[图]"
IMG_MARK = re.compile(r"^\[图:(\d+) (\d+)x(\d+)\]$")
IMAGE_MAX_COUNT = 20     # 每篇最多保存的图片数
TOO_MANY_IMAGES = f"（图片过多，每篇最多保存 {IMAGE_MAX_COUNT} 张，后面的图片见原文）"


def img_placeholder(n: int, w: int, h: int) -> str:
    """第 n 张保存成功的图（PNG 宽 w、高 h）的段落占位。"""
    return f"[图:{n} {w}x{h}]"


@dataclass(frozen=True)
class ImageRef:
    """图片段落：url 是要下载的图片地址（绝对地址）。"""

    url: str


def _largest_in_srcset(srcset: str) -> str:
    """srcset 里描述符（800w / 2x）最大的地址；没有描述符按 1x 算。"""
    best, best_v = "", -1.0
    for part in srcset.split(","):
        bits = part.split()
        if not bits:
            continue
        v = 1.0
        if len(bits) > 1 and bits[1][:-1].replace(".", "", 1).isdigit() and bits[1][-1:] in ("w", "x"):
            v = float(bits[1][:-1])
        if v > best_v:
            best, best_v = bits[0], v
    return best


def _img_url(img: Tag, base: str) -> str:
    """图片地址：data-src（公众号等懒加载）→ data-original → srcset 里最大的 → src；
    跳过 data: URI，按文章地址补全成绝对地址。没有可用地址返回空串。"""
    for cand in (img.get("data-src"), img.get("data-original"), _largest_in_srcset(img.get("srcset") or ""),
                 img.get("src")):
        cand = (cand or "").strip()
        if cand and not cand.lower().startswith("data:"):
            return urljoin(base, cand)
    return ""


def _is_data_uri_only(img: Tag) -> bool:
    """没有真实地址、只有 data: URI 的图（内联图片）。"""
    return (img.get("src") or "").strip().lower().startswith("data:")


MIN_SIDE = 64   # 宽和高都小于它的图（图标、表情）跳过
MIN_HEIGHT = 24  # 高度小于它的图（分隔线等装饰）跳过


def is_tiny(w: int | None, h: int | None) -> bool:
    """图标、表情（宽高都小于 MIN_SIDE）或装饰线（高小于 MIN_HEIGHT）：不当正文图片。不知道的边按不小算。"""
    if h is not None and h < MIN_HEIGHT:
        return True
    return w is not None and h is not None and w < MIN_SIDE and h < MIN_SIDE


def _px(v) -> int | None:
    m = re.match(r"\s*(\d+)(?:px)?\s*$", str(v or ""))
    return int(m.group(1)) if m else None


def _skip_img(img: Tag, url: str) -> bool:
    """SVG（按地址后缀或 data:image/svg）和 HTML 里标明的小图 / 装饰线不下载。
    下载后才知道的 SVG / 小图由精读处理跳过。"""
    if url and urlsplit(url).path.lower().endswith(".svg"):
        return True
    if not url and (img.get("src") or "").strip().lower().startswith("data:image/svg"):
        return True
    return is_tiny(_px(img.get("width")), _px(img.get("height")))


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
    def __init__(self, base_url: str = "") -> None:
        self.base = base_url
        self.paras: list[str | ImageRef] = []
        self.buf: list[str] = []
        self.prefix = ""
        self.quote = 0   # 所在 blockquote 的层数

    def emit(self, text: "str | ImageRef") -> None:
        if self.quote and isinstance(text, str) and not text.startswith("    ") and text != IMG:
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
                url = _img_url(child, self.base)
                if (not url and not _is_data_uri_only(child)) or _skip_img(child, url):
                    continue   # 图标、表情、装饰线、SVG、没有地址的图：不占段落，也不打断所在段落
                self.flush()
                self.emit(ImageRef(url) if url else IMG)   # 只有 data: URI：不下载，保留 [图]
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


# 图片段落按下载成功后最长的占位计算（编号、宽、高都取上限），换成 `[图:N WxH]` 后也不会超出上限
IMG_PLACEHOLDER_MAX = len(img_placeholder(IMAGE_MAX_COUNT, MAX_WIDTH, MAX_HEIGHT).encode("utf-8"))


def _size(p: "str | ImageRef") -> int:
    return IMG_PLACEHOLDER_MAX if isinstance(p, ImageRef) else len(p.encode("utf-8"))


_NOTE_SIZE = len(TOO_MANY_IMAGES.encode("utf-8"))


def _sizes(paras: "list[str | ImageRef]") -> list[int]:
    """每段的预算字节数。第 IMAGE_MAX_COUNT+1 张图起会超出每篇上限，精读处理会在超出的第一张后面
    插一段 TOO_MANY_IMAGES，这段说明的字节数算在第 IMAGE_MAX_COUNT+1 张图上。"""
    out, n_img = [], 0
    for p in paras:
        n = _size(p)
        if isinstance(p, ImageRef):
            n_img += 1
            if n_img == IMAGE_MAX_COUNT + 1:
                n += _NOTE_SIZE
        out.append(n)
    return out


def truncate(paras: "list[str | ImageRef]", max_bytes: int = MAX_BYTES) -> "list[str | ImageRef]":
    """段落 UTF-8 字节总数不超过 max_bytes（含截断提示和精读处理之后会加的「图片过多」说明）。
    超出时整段保留到放不下为止，放不下的那一段按字符截短（图片段落不截），最后追加一段截断提示。"""
    sizes = _sizes(paras)
    if sum(sizes) <= max_bytes:
        return paras
    budget = max_bytes - len(TRUNCATED.encode("utf-8"))
    out: list[str | ImageRef] = []
    for p, n in zip(paras, sizes):
        if n <= budget:
            out.append(p)
            budget -= n
            continue
        if isinstance(p, ImageRef):
            break
        cut = p.encode("utf-8")[:budget].decode("utf-8", "ignore").rstrip()
        if cut and not p.startswith("    "):  # 代码行截一半没有意义，直接丢掉
            out.append(cut)
        break
    out.append(TRUNCATED)
    return out


def html_to_paras(html: str, max_bytes: int = MAX_BYTES, base_url: str = "") -> "list[str | ImageRef]":
    """把一段 HTML 转成段落数组（单篇最多 max_bytes 字节）；空输入返回空列表。
    base_url 是文章地址，用来补全图片的相对地址。"""
    if not html or not html.strip():
        return []
    soup = BeautifulSoup(html, "html.parser")
    b = _Builder(base_url)
    b.walk(soup)
    b.flush()
    return truncate(b.paras, max_bytes)
