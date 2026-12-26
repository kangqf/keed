"""跨端 JSON 样本：tests/fixtures/site/ 下的 index.json 和 feed/<日期>.json。

推送端（票 03）和阅读器（票 09）的测试直接读这些文件。这里用 run_daily 跑一个
周六、周日、周一三天的场景，断言输出与已提交的样本逐字节一致；JSON 格式或字段一变，
三端的测试会一起失败。

有意修改输出格式后，用下面的命令重新生成并提交：
    KEED_UPDATE_FIXTURES=1 python -m pytest tests/test_fixtures_contract.py
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from crawler.daily import run_daily

from conftest import FakeHTTP, bj, rss, write_opml

FIXTURES = Path(__file__).parent / "fixtures" / "site"

LONG = ("本文详细分析了漏洞成因、利用条件和修复方案。" * 20)  # 超过 300 字，排序加权
WX = "https://mp.weixin.qq.com/s?__biz=MzI0MDY1MDU4MQ==&mid=2247{0}&idx=1&sn=5f3a{0}"

# (合集, 分组, 源标题, feed URL)
FEEDS = [
    ("CustomRSS", "", "安全客", "https://custom.example.com/feed"),
    ("CyberSecurityRSS", "WebSecurity", "PortSwigger Research", "https://web.example.com/rss"),
    ("CyberSecurityRSS", "Pwn", "Binary Ninja Blog", "https://pwn.example.com/atom.xml"),
    ("CyberSecurityRSS", "RedTeam", "红队笔记", "https://redteam.example.com/feed/"),
    ("CyberSecurityRSS", "MobileSecurity", "Mobile Sec Weekly", "https://mobile.example.com/feed"),
    ("CyberSecurityRSS", "Misc", "Misc Security Blog", "https://misc.example.com/index.xml"),
    ("wechat2rss", "安全技术公众号", "某安全实验室", "https://wechat2rss.example.com/feed/abc.xml"),
]

# feed URL -> 文章列表；pub=None 表示缺日期
POSTS = {
    "https://web.example.com/rss": [
        {"title": "Exploiting SSRF via PDF renderers", "link": "https://web.example.com/ssrf-pdf",
         "pub": bj(2026, 12, 26, 1, 15), "desc": "Server-side request forgery through headless Chrome. " * 10},
        {"title": "XSS 过滤器绕过：当 a < b && \"c\" 时 & 'apos'", "link": "https://web.example.com/xss?id=1&utm_source=rss",
         "pub": bj(2026, 12, 28, 6, 40), "desc": "标题里有 HTML 特殊字符 <b>&amp;</b>，用来测转义。"},
    ],
    "https://pwn.example.com/atom.xml": [
        {"title": "V8 类型混淆漏洞利用链分析", "link": "https://pwn.example.com/v8-type-confusion",
         "pub": bj(2026, 12, 25, 22, 0), "desc": LONG},
    ],
    "https://redteam.example.com/feed/": [
        {"title": "Kerberos 约束委派攻击实战", "link": "https://redteam.example.com/kerberos",
         "pub": bj(2026, 12, 27, 0, 30), "desc": "短摘要"},
    ],
    "https://mobile.example.com/feed": [
        {"title": "iOS 18 sandbox escape write-up", "link": "https://mobile.example.com/ios18",
         "pub": bj(2026, 12, 26, 20, 5), "desc": "A short note."},
    ],
    "https://misc.example.com/index.xml": [
        {"title": "CVE-2026-31337: Pre-auth RCE in Acme VPN", "link": "https://misc.example.com/acme-vpn",
         "pub": bj(2026, 12, 25, 18, 0), "desc": "Unauthenticated attackers can execute code. Patch now."},
        {"title": "Prompt injection attack surface of LLM agents", "link": "https://misc.example.com/llm-agents",
         "pub": bj(2026, 12, 27, 3, 0), "desc": LONG},
        {"title": ("A very long title about a supply-chain-adjacent but unremarkable topic that keeps going and going "
                   "to exercise truncation in narrow layouts on e-ink screens and chat messages"),
         "link": "https://misc.example.com/long-title", "pub": bj(2026, 12, 28, 5, 0), "desc": ""},
    ],
    "https://wechat2rss.example.com/feed/abc.xml": [
        {"title": "周末读书笔记", "link": WX.format(101) + "&chksm=aa&scene=21#wechat_redirect",
         "pub": bj(2026, 12, 26, 9, 0), "desc": "随便聊聊"},
        {"title": "APT 组织利用钓鱼邮件投递新型后门", "link": WX.format(102), "pub": bj(2026, 12, 27, 6, 0), "desc": LONG},
        {"title": "某 OA 系统反序列化漏洞分析（公众号未带发布时间）", "link": WX.format(103), "pub": None,
         "desc": "这篇文章在 feed 里没有 pubDate。"},
        {"title": "供应链投毒：npm 包植入窃密木马", "link": WX.format(104), "pub": bj(2026, 12, 28, 7, 0),
         "desc": "攻击者向流行 npm 包注入恶意代码。" * 12},
    ],
    "https://custom.example.com/feed": [
        {"title": "某厂商安全公告：修复多个高危漏洞", "link": "https://custom.example.com/advisory-12",
         "pub": bj(2026, 12, 28, 2, 0), "desc": "厂商发布 12 月安全更新。"},
        {"title": "2026 年终总结", "link": "https://custom.example.com/2026", "pub": bj(2026, 12, 26, 23, 0), "desc": ""},
    ],
}

# 周六、周日、周一各跑一次；undated 那篇在第一次出现的周日 feed 里
APPEARS = {WX.format(103): bj(2026, 12, 27, 0, 0)}
RUNS = [bj(2026, 12, 26, 7, 30), bj(2026, 12, 27, 7, 32), bj(2026, 12, 28, 7, 41)]


def _feed_at(url: str, now: datetime) -> bytes:
    live = []
    for p in POSTS.get(url, []):
        visible_from = p["pub"] or APPEARS[p["link"]]
        if visible_from <= now:
            live.append(p)
    return rss(url, sorted(live, key=lambda p: -(p["pub"] or now).timestamp()))


def _generate(env) -> Path:
    cfg, data, _ = env
    root = Path(cfg["_root"])
    cfg["sources"] = []
    for coll in dict.fromkeys(c for c, *_ in FEEDS):
        write_opml(root / f"config/rss/{coll}.opml", [(g, t, u) for c, g, t, u in FEEDS if c == coll])
        cfg["sources"].append({"name": coll, "file": f"config/rss/{coll}.opml"})
    for now in RUNS:
        http = FakeHTTP({u: _feed_at(u, now) for *_, u in FEEDS})
        run_daily(data, cfg, getter=http, now=now)
    return data / "docs"


def _contract_files(docs: Path) -> list[str]:
    return ["index.json"] + sorted(f"feed/{p.name}" for p in (docs / "feed").glob("*.json"))


def test_cross_end_fixtures_match_crawler_output(env):
    docs = _generate(env)
    names = _contract_files(docs)
    assert names == ["index.json", "feed/2026-12-26.json", "feed/2026-12-27.json", "feed/2026-12-28.json"]
    if os.environ.get("KEED_UPDATE_FIXTURES"):
        for n in names:
            (FIXTURES / n).parent.mkdir(parents=True, exist_ok=True)
            (FIXTURES / n).write_bytes((docs / n).read_bytes())
    committed = sorted(str(p.relative_to(FIXTURES)) for p in FIXTURES.rglob("*.json"))
    assert committed == sorted(names), "样本文件集合与输出不一致，按模块说明重新生成"
    for n in names:
        assert (FIXTURES / n).read_bytes() == (docs / n).read_bytes(), f"{n} 与抓取端输出不一致，按模块说明重新生成"


def test_cross_end_fixtures_cover_what_pusher_and_reader_need():
    import json

    days = {n: json.loads((FIXTURES / "feed" / n).read_text(encoding="utf-8"))
            for n in ("2026-12-26.json", "2026-12-27.json", "2026-12-28.json")}
    weekdays = [datetime.fromisoformat(d["date"]).weekday() for d in days.values()]
    assert weekdays == [5, 6, 0]                                   # 周六、周日、周一
    items = [it for d in days.values() for it in d["items"]]
    assert len({it["category"] for it in items}) >= 6
    assert any(it["hot"] for it in items) and any(not it["hot"] for it in items)
    assert any(it["len"] >= 300 for it in items) and any(it["len"] < 300 for it in items)
    assert any(it["ts"] is None for it in items)
    assert all(d["count"] == len(d["items"]) for d in days.values())
    idx = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
    assert [d["date"] for d in idx["days"]] == ["2026-12-28", "2026-12-27", "2026-12-26"]
