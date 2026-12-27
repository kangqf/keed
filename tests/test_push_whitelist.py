"""推送白名单：keed.yml 的 push → 列表 JSON 的 push 字段（分类 id）→ 推送端只推这些分类。"""
from __future__ import annotations

import json
from pathlib import Path

from crawler.config import load_config, resolve_push
from pusher.config import Config
from pusher.digest import build_messages, push_whitelist

FIXTURES = Path(__file__).parent / "fixtures" / "site"


def _cfg(push):
    cfg = load_config()
    cfg["push"] = push
    return cfg


def test_real_config_pushes_everything_except_media_books():
    cfg = load_config()
    assert [c["id"] for c in cfg["categories"] if c["section"] == "feedly"] == ["feedly", "media"]
    assert {c["id"]: c["name"] for c in cfg["categories"]}["media"] == "影视书籍"
    assert cfg["push_categories"] == [c["id"] for c in cfg["categories"] if c["id"] != "media"]
    from crawler.sources import read_collection

    feedly = next(s for s in cfg["sources"] if s["name"] == "Feedly")
    media = sorted(f.title for f in read_collection(Path(cfg["_root"]), feedly) if f.category == "media")
    assert media == ["BBTTBA - 磁力订阅", "WOW! eBook"]


def test_resolve_push_accepts_ids_and_names_and_skips_unknown(capsys):
    cfg = _cfg(["安全资讯/漏洞与利用", "SECURITY/web", "feedly/影视书籍", "nope", "personal/nope"])
    assert resolve_push(cfg) == ["vuln", "web", "media"]
    err = capsys.readouterr().out
    assert "没有大类 'nope'" in err and "没有分类 'nope'" in err
    assert resolve_push(_cfg(None)) is None                    # 不写 push：全部推送
    assert resolve_push(_cfg([])) == []                        # 空白名单：什么都不推
    whole = resolve_push(_cfg(["feedly", "security/misc"]))    # 整个大类 + 单个分类，按分类顺序
    assert whole == ["misc", "feedly", "media"]


def _day(push=None):
    day = json.loads((FIXTURES / "feed/2026-12-28.json").read_text(encoding="utf-8"))
    if push is not None:
        day["push"] = push
    return day


PCFG = Config(webhook="x", site="https://kangqingfei.cn/keed", fmt="text", per_cat=5)


def test_digest_only_pushes_whitelisted_categories():
    day = _day()
    cats = {it["category"] for it in day["items"]}
    keep = sorted(cats)[:1]
    names = {c["id"]: c["name"] for c in day["categories"]}
    text = "\n".join(build_messages([_day(keep)], PCFG))
    n_keep = sum(1 for it in day["items"] if it["category"] in keep)
    assert f"共 {n_keep} 篇" in text and f"另有 {len(day['items']) - n_keep} 篇不在推送白名单里" in text
    for cid in cats:
        assert (names[cid] in text) == (cid in keep)
    # 没有 push 字段：全部推送，不提白名单
    assert "白名单" not in "\n".join(build_messages([_day()], PCFG))


def test_whitelist_comes_from_newest_day_with_push_field():
    a, b, c = {"date": "2026-12-26", "push": ["vuln"]}, {"date": "2026-12-27", "push": ["web"]}, {"date": "2026-12-28"}
    assert push_whitelist([a, c, b]) == {"web"}
    assert push_whitelist([c]) is None
