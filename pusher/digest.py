"""摘要消息构建。

输入是「一组日期的列表数据」（站点 feed/<日期>.json 的对象列表）：单日摘要传一个，
票 04 的多天合并直接传多个，这里按 ID 去重、按抓取端同一套排序键排序。
"""
from __future__ import annotations

from urllib.parse import unquote_plus

from .formats import FORMATS
from .ranking import rank_key

MAX_BYTES = 4000      # 每条消息的字节上限（UTF-8）；SeaTalk 单条上限约 4096，留一点余量
MAX_MESSAGES = 3
TITLE_MAX = 120       # 标题最多显示的字符数
SITE_NAME = "keed 个人资讯"   # 摘要标题（抓取端 crawler/site.py 里同名常量）
SOURCE_MAX = 30


def _clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def short_mark_url(site: str, item_id: str) -> str:
    """📖 短链接：Pages 上的静态跳转页 m.html（抓取端输出），由它跳到 GitHub 新建 read issue。"""
    return f"{site}/m.html#{item_id}"


# 跟踪参数：与抓取端 crawler/util.py 的 _DROP_PARAMS（算文章 ID 时去掉的参数）保持一致，另有 utm_* 前缀
_TRACKING_PARAMS = {
    "fbclid", "gclid", "spm", "ref", "ref_src", "from", "scene", "isappinstalled",
    "chksm", "sessionid", "clicktime", "enterid", "ascene", "devicetype", "version",
    "nettype", "lang", "exportkey", "pass_ticket", "wx_header", "sharer_shareinfo",
    "sharer_shareinfo_first", "subscene", "source", "share_token", "mc_cid", "mc_eid",
}
_TRACKING_FRAGMENTS = {"wechat_redirect", "rd"}  # 微信文章地址末尾的锚点


def clean_url(u: str) -> str:
    """去掉跟踪参数后的原文地址。只删参数，其余（协议、域名大小写、路径、其他参数的原始编码）保持不变；
    裸 URL 遇到空白就会被截断，空白转义掉。"""
    u = "%20".join((u or "").split())
    base, hash_, frag = u.partition("#")
    if frag in _TRACKING_FRAGMENTS:
        hash_ = frag = ""
    path, q, query = base.partition("?")
    if q:
        kept = [p for p in query.split("&") if p and not _is_tracking(p.split("=", 1)[0])]
        base = path + ("?" + "&".join(kept) if kept else "")
    return base + hash_ + frag


def _is_tracking(key: str) -> bool:
    k = unquote_plus(key).lower()
    return k.startswith("utm_") or k in _TRACKING_PARAMS


def _full_list(links) -> list[str]:  # links: [(日期, url)]
    if len(links) == 1:
        return [f"完整列表：{links[0][1]}"]
    return ["完整列表："] + [f"{d[5:]} {u}" for d, u in links]


def _item(r, it, site) -> str:
    """一篇三行：标题（· 来源），原文裸 URL，📖 短链接。续行缩进两格，挂在列表项下面。"""
    fire = "🔥 " if it.get("hot") else ""
    src = f" · {r.text(_clip(it['source'], SOURCE_MAX))}" if it.get("source") else ""
    return (f"{r.bullet} {fire}{r.text(_clip(it['title'], TITLE_MAX))}{src}\n"
            f"  {clean_url(it['url'])}\n"
            f"  📖 {short_mark_url(site, it['id'])}")


def push_whitelist(days: list[dict]) -> set[str] | None:
    """推送白名单（分类 id）：取日期最新、带 push 字段的那天（抓取端按当时的 keed.yml 写入）。都没有 = 全部推送。"""
    for day in sorted(days, key=lambda d: d.get("date", ""), reverse=True):
        if day.get("push") is not None:
            return set(day["push"])
    return None


def _merge(days: list[dict]):
    """返回 (推送的篇数, 不在白名单里的篇数, [(分类名, 排好序的文章)])。"""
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
    allow = push_whitelist(days)
    groups: dict[str, list[dict]] = {}
    skipped = 0
    for it in items.values():
        cid = it.get("category", "misc")
        if allow is not None and cid not in allow:
            skipped += 1
            continue
        groups.setdefault(cid, []).append(it)
    for cid in groups:
        if cid not in seen_cat:
            cats.append({"id": cid, "name": cid})
    blocks = [(c["name"], sorted(groups[c["id"]], key=rank_key)) for c in cats if groups.get(c["id"])]
    return len(items) - skipped, skipped, blocks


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


def build_messages(days: list[dict], cfg, *, max_bytes: int = MAX_BYTES,
                   max_messages: int = MAX_MESSAGES) -> list[str]:
    """返回要发送的消息列表：每条不超过 max_bytes 字节（UTF-8），最多 max_messages 条。
    cfg 是推送配置（pusher.config.Config，用到 site、fmt、per_cat），和 test_message、reminder_message 一致。

    放不下时逐步减少每类篇数（最少 1 篇）；每类 1 篇仍放不下，就截掉后面的分类并在末尾说明。
    列表数据里有 push（推送白名单）时只推这些分类的文章，「共 N 篇」也只算它们。
    """
    r, site, per_cat = FORMATS[cfg.fmt].renderer, cfg.site, cfg.per_cat
    dates = sorted(d["date"] for d in days)
    label = dates[0] if len(dates) == 1 else f"{dates[0]} ~ {dates[-1]}"
    total, skipped, cats = _merge(days)
    more = f"（另有 {skipped} 篇不在推送白名单里，见完整列表）" if skipped else ""

    def blocks_for(n: int) -> list[list[str]]:
        head = [r.title(f"{SITE_NAME} · {label}"), f"共 {total} 篇，每类显示前 {n} 篇{more}",
                *_full_list([(d, f"{site}/day/{d}.html") for d in dates])]
        if not cats:
            head.append("（没有文章）")
        return [head] + [[r.category(name, len(items))] + [_item(r, it, site) for it in items[:n]]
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
    """格式测试消息：用和摘要相同的排版（加粗分类、列表、裸 URL、📖 短链接、特殊字符处理），
    在真实群里确认显示效果。"""
    r = FORMATS[cfg.fmt].renderer
    sample = [
        {"id": "000000000000", "hot": True, "source": "示例来源",
         "title": "示例：标题里的 *星号* 和 _下划线_ 不应变成斜体，a < b && \"c\"",
         "url": f"{cfg.site}/index.html?utm_source=keed"},
        {"id": "ffffffffffff", "source": "", "title": "第二篇：没有 🔥，没有来源", "url": f"{cfg.site}/reading.html"},
    ]
    return "\n".join([
        r.title(f"keed 格式测试 · {now:%Y-%m-%d %H:%M} · format={cfg.fmt}"),
        "下面是一类 2 篇的示例：分类名应为粗体，每篇一个列表项，原文和 📖 都是可点的裸链接。",
        "",
        r.category("示例分类", 2),
        *[_item(r, it, cfg.site) for it in sample],
    ])


def reminder_message(cfg, day: str) -> str:
    """12 点后今天的数据还没生成时发的提醒（每天最多一次）。"""
    r = FORMATS[cfg.fmt].renderer
    return "\n".join([
        r.title(f"keed 提醒 · {day}"),
        f"今天的数据还没生成，请看 Actions 是否运行失败：https://github.com/{cfg.repo}/actions",
        "数据生成后会照常推送当天的摘要。",
    ])
