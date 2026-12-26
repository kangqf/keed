"""摘要消息构建。

输入是「一组日期的列表数据」（站点 feed/<日期>.json 的对象列表）：单日摘要传一个，
票 04 的多天合并直接传多个，这里按 ID 去重、按抓取端同一套排序键排序。
"""
from __future__ import annotations

from .ranking import mark_url, rank_key

MAX_BYTES = 4000      # 每条消息的字节上限（UTF-8）；SeaTalk 单条上限约 4096，留一点余量
MAX_MESSAGES = 3
TITLE_MAX = 120       # 标题最多显示的字符数
SOURCE_MAX = 30


def _clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _md_text(s: str) -> str:
    """链接文字里的方括号会打断 markdown 链接，换成全角。"""
    return s.replace("[", "［").replace("]", "］")


def _md_url(u: str) -> str:
    return u.replace(" ", "%20").replace("(", "%28").replace(")", "%29")


class _Markdown:
    def title(self, s):
        return f"**{s}**"

    def link(self, text, url):
        return f"[{_md_text(text)}]({_md_url(url)})"

    def full_list(self, links):  # links: [(日期, url)]
        if len(links) == 1:
            return self.link("完整列表", links[0][1])
        return "完整列表：" + " · ".join(self.link(d[5:], u) for d, u in links)

    def category(self, name, total):
        return f"**{name}**（{total}）"

    def item(self, it, repo):
        fire = "🔥 " if it.get("hot") else ""
        src = f" · {_md_text(_clip(it['source'], SOURCE_MAX))}" if it.get("source") else ""
        return (f"- {fire}{self.link(_clip(it['title'], TITLE_MAX), it['url'])}{src} "
                f"{self.link('📖', mark_url(repo, it['id']))}")


class _Text:
    def title(self, s):
        return s

    def full_list(self, links):
        return "\n".join(f"完整列表{'（' + d + '）' if len(links) > 1 else ''}：{u}" for d, u in links)

    def category(self, name, total):
        return f"【{name}】（{total}）"

    def item(self, it, repo):
        fire = "🔥 " if it.get("hot") else ""
        src = f"（{_clip(it['source'], SOURCE_MAX)}）" if it.get("source") else ""
        return f"• {fire}{_clip(it['title'], TITLE_MAX)}{src}\n  {it['url']}\n  📖 {mark_url(repo, it['id'])}"


RENDERERS = {"markdown": _Markdown(), "text": _Text()}


def _merge(days: list[dict]):
    cats: list[dict] = []
    seen_cat = set()
    items: dict[str, dict] = {}
    for day in days:
        for c in day.get("categories", []):
            if c["id"] not in seen_cat:
                seen_cat.add(c["id"])
                cats.append(c)
        for it in day.get("items", []):
            items.setdefault(it["id"], it)
    groups: dict[str, list[dict]] = {}
    for it in items.values():
        groups.setdefault(it.get("category", "misc"), []).append(it)
    for cid in groups:
        if cid not in seen_cat:
            cats.append({"id": cid, "name": cid})
    blocks = [(c["name"], sorted(groups[c["id"]], key=rank_key)) for c in cats if groups.get(c["id"])]
    return len(items), blocks


def _size(s: str) -> int:
    return len(s.encode("utf-8"))


def _fit(line: str, limit: int) -> str:
    """单行超过整条消息上限时按字节截断（不切坏 UTF-8 字符）。"""
    if _size(line) <= limit:
        return line
    return line.encode("utf-8")[: limit - 3].decode("utf-8", "ignore") + "…"


def _pack(blocks: list[list[str]], limit: int) -> list[str]:
    """按顺序把块装进消息，块之间空一行；整块放不下就换一条消息，单块比整条消息还大时按行拆开。"""
    msgs: list[str] = []
    cur = ""
    for block in blocks:
        text = "\n".join(block)
        if _size(cur + "\n\n" + text if cur else text) <= limit:
            cur = cur + "\n\n" + text if cur else text
            continue
        if cur and _size(text) <= limit:
            msgs.append(cur)
            cur = text
            continue
        for i, line in enumerate(block):
            line = _fit(line, limit)
            joined = (cur + ("\n\n" if i == 0 else "\n") + line) if cur else line
            if _size(joined) <= limit:
                cur = joined
            else:
                msgs.append(cur)
                cur = line
    if cur:
        msgs.append(cur)
    return msgs


def build_messages(days: list[dict], *, site: str, repo: str, fmt: str = "markdown", per_cat: int = 5,
                   max_bytes: int = MAX_BYTES, max_messages: int = MAX_MESSAGES) -> list[str]:
    """返回要发送的消息列表：每条不超过 max_bytes 字节（UTF-8），最多 max_messages 条。

    放不下时逐步减少每类篇数（最少 1 篇）；每类 1 篇仍放不下，就截掉后面的分类并在末尾说明。
    """
    r = RENDERERS[fmt]
    dates = sorted(d["date"] for d in days)
    label = dates[0] if len(dates) == 1 else f"{dates[0]} ~ {dates[-1]}"
    total, cats = _merge(days)

    def blocks_for(n: int) -> list[list[str]]:
        head = [r.title(f"keed 安全资讯 · {label}"), f"共 {total} 篇，每类显示前 {n} 篇",
                r.full_list([(d, f"{site}/day/{d}.html") for d in dates])]
        if not cats:
            head.append("（没有文章）")
        return [head] + [[r.category(name, len(items))] + [r.item(it, repo) for it in items[:n]]
                         for name, items in cats]

    for n in range(max(per_cat, 1), 0, -1):
        msgs = _pack(blocks_for(n), max_bytes)
        if len(msgs) <= max_messages:
            return msgs
    blocks = blocks_for(1)
    for keep in range(len(blocks) - 1, 0, -1):
        note = [f"……篇幅所限，还有 {len(blocks) - keep} 类没有显示，请看完整列表。"]
        msgs = _pack(blocks[:keep] + [note], max_bytes)
        if len(msgs) <= max_messages:
            return msgs
    return _pack([blocks[0]], max_bytes)[:max_messages]


def test_message(cfg, now) -> str:
    """格式测试消息：加粗、链接、列表、🔥/📖，用来在真实群里确认显示效果。"""
    return "\n".join([
        f"**keed 格式测试** · {now:%Y-%m-%d %H:%M} · format={cfg.fmt}",
        "如果格式生效：第一行「keed 格式测试」是粗体，下面是 3 项列表，链接文字可点击。",
        f"- 🔥 [示例链接：keed 首页]({cfg.site}/index.html)",
        f"- **粗体列表项** · 来源 [📖]({mark_url(cfg.repo, '000000000000')})",
        "- 特殊字符：a < b && \"c\" & 'd' [方括号] *星号* _下划线_",
    ])
