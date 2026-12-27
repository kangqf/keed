"""推送端测试接缝：推送入口 pusher.cli.main，注入当前时间、站点读取函数、发送函数、状态文件路径。

站点数据直接用票 02 提交的跨端样本 tests/fixtures/site/。
"""
from __future__ import annotations

import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pusher.cli import main

SITE_FIXTURES = Path(__file__).parent / "fixtures" / "site"
SITE = "https://kangqingfei.cn/keed"
BJ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 28, 9, 30, tzinfo=BJ)


def fixture_json(rel: str) -> dict:
    return json.loads((SITE_FIXTURES / rel).read_text(encoding="utf-8"))


class FakeSite:
    """按 URL 返回站点 JSON；未登记的 URL 抛出和 urllib 一样的 404 HTTPError。"""

    def __init__(self, extra: dict[str, dict] | None = None):
        self.routes = {f"{SITE}/index.json": fixture_json("index.json")}
        for p in sorted((SITE_FIXTURES / "feed").glob("*.json")):
            self.routes[f"{SITE}/feed/{p.name}"] = fixture_json(f"feed/{p.name}")
        self.routes.update(extra or {})

    def __call__(self, url: str) -> dict:
        if url not in self.routes:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b"404"))
        return json.loads(json.dumps(self.routes[url]))


# 真实返回（2026-12-27 实测 SeaTalk 群系统账号 webhook）：成功和失败都是 HTTP 200，靠 JSON 里的 code 区分
OK_REPLY = (200, '{"code":0,"msg":"success (ref:08f040ae95ad106d)","message_id":"u7oirumAclCxgxQB-RCpwJabvXNAhNTRf9bUojvOi4-60kfllfIHJvjn","not_mentioned":[]}')
BAD_WEBHOOK_REPLY = (200, '{"code":1,"msg":"invalid webhook url","rid":"31ad452d6302c16c"}')


class Recorder:
    def __init__(self, reply=OK_REPLY):
        self.calls: list[tuple[str, dict]] = []
        self.reply = reply

    def __call__(self, webhook: str, payload: dict):
        self.calls.append((webhook, payload))
        return self.reply


class FakeClock:
    """假时钟：sleep 只把时间往前拨，不真正等待。"""

    def __init__(self):
        self.t = 0.0

    def sleep(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture
def run(tmp_path):
    """run(argv, env_text=..., site=..., send=..., clock=...) -> (退出码, recorder)。sleep 注入假时钟，测试不真正等待。"""
    env_file = tmp_path / "keed.env"
    state = tmp_path / "state.json"

    def _run(argv, env_text="KEED_SEATALK_WEBHOOK=https://hook.example/abc\n", site=None, send=None,
             environ=None, now=NOW, clock=None):
        env_file.write_text(env_text, encoding="utf-8")
        rec = send or Recorder()
        code = main(argv, now=now, fetch_json=site or FakeSite(), send=rec, state_path=state,
                    environ={"KEED_ENV": str(env_file), **(environ or {})}, home=tmp_path,  # run 会截断 home 下的日志
                    sleep=(clock or FakeClock()).sleep)
        return code, rec

    _run.state = state
    _run.env_file = env_file
    return _run


def test_preview_prints_single_day_header_and_sends_nothing(run, capsys):
    code, rec = run(["preview", "2026-12-27"])
    out = capsys.readouterr().out
    assert code == 0
    assert rec.calls == []
    assert "2026-12-27" in out
    assert "共 7 篇" in out
    assert f"{SITE}/day/2026-12-27.html" in out


def positions(text: str, needles: list[str]) -> list[int]:
    return [text.index(n) for n in needles]


def test_categories_follow_site_order_and_empty_ones_are_hidden(run, capsys):
    run(["preview", "2026-12-27"])
    out = capsys.readouterr().out
    shown = ["Web 安全", "红队与渗透", "移动与 IoT", "威胁情报与恶意软件", "云与 AI 安全", "综合"]
    pos = positions(out, shown)
    assert pos == sorted(pos)
    assert "漏洞与利用" not in out
    assert "二进制与逆向" not in out


def test_each_item_shows_plain_title_bare_url_and_short_mark_link(run, capsys):
    """SeaTalk 不支持 [文字](url)：标题用纯文字，原文和 📖 都是裸 URL（群里会自动变成可点链接）。"""
    run(["preview", "2026-12-26"])
    lines = capsys.readouterr().out.splitlines()
    assert not any("](" in l for l in lines)
    i = next(n for n, l in enumerate(lines) if "Acme VPN" in l)
    assert lines[i] == "- 🔥 CVE-2026-31337: Pre-auth RCE in Acme VPN · Misc Security Blog"
    assert lines[i + 1] == "  https://misc.example.com/acme-vpn"
    assert lines[i + 2] == "  📖 https://kangqingfei.cn/keed/m.html#e1962df21aa4"
    ssrf = next(l for l in lines if "SSRF" in l)
    assert ssrf.startswith("- Exploiting SSRF")  # 没命中 highlight，不带 🔥


def test_full_list_link_is_a_bare_url(run, capsys):
    run(["preview", "2026-12-26"])
    assert "完整列表：https://kangqingfei.cn/keed/day/2026-12-26.html" in capsys.readouterr().out.splitlines()


def item(i: int, cat: str = "web", **kw) -> dict:
    base = {"id": f"{i:012x}", "title": f"文章 {i:03d}", "url": f"https://ex.com/{i}", "source": "源",
            "feed": "https://ex.com/feed", "group": "", "collection": "CustomRSS", "ts": 1798300000 + i,
            "time": "12-27 10:00", "category": cat, "hot": False, "len": 10, "abstract": ""}
    base.update(kw)
    return base


def day_obj(date: str, items: list[dict], categories=None) -> dict:
    cats = categories or fixture_json("index.json")["categories"]
    return {"v": 1, "date": date, "updated": f"{date} 07:30", "count": len(items),
            "stats": {"feeds": 1, "ok": 1, "failed": 0, "new": len(items)}, "categories": cats, "items": items}


def titles_in_order(out: str, titles: list[str]) -> list[str]:
    return sorted(titles, key=out.index)


def test_order_within_category_matches_crawler_output_order(run, capsys):
    """样本 feed 文件里 items 已按抓取端排序；打乱后交给推送端，同类内的顺序应和样本一致。"""
    day = fixture_json("feed/2026-12-27.json")
    expected = {}
    for it in day["items"]:
        expected.setdefault(it["category"], []).append(it["title"])
    day["items"].reverse()
    run(["preview", "2026-12-27"], site=FakeSite({f"{SITE}/feed/2026-12-27.json": day}))
    out = capsys.readouterr().out
    for cat, titles in expected.items():
        assert titles_in_order(out, titles) == titles, cat


def test_order_matches_crawler_rank_key_at_boundaries(run, capsys):
    from crawler.config import load_config as crawler_config
    from crawler.site import rank_key as crawler_rank_key

    items = [
        item(1, len=299, ts=1798400000),
        item(2, len=300, ts=1798300000),
        item(3, len=5000, ts=None),
        item(4, hot=True, hot_kw="RCE", len=0, ts=1798200000),
        item(5, len=0, ts=None),
    ]
    long_chars = crawler_config()["long_content_chars"]
    expected = [it["title"] for it in sorted(items, key=lambda it: crawler_rank_key(it, long_chars))]
    assert expected == ["文章 004", "文章 002", "文章 003", "文章 001", "文章 005"]  # 独立核对一遍
    run(["preview", "2026-12-29"], site=FakeSite({f"{SITE}/feed/2026-12-29.json": day_obj("2026-12-29", items)}))
    out = capsys.readouterr().out
    assert titles_in_order(out, expected) == expected


def many(n: int, cat: str = "web", start: int = 0, **kw) -> list[dict]:
    return [item(start + i, cat, **kw) for i in range(n)]


def preview_day(run, items, date="2026-12-29", env_text="", categories=None):
    site = FakeSite({f"{SITE}/feed/{date}.json": day_obj(date, items, categories)})
    return run(["preview", date], site=site, env_text=env_text)


def test_at_most_five_items_per_category_by_default(run, capsys):
    preview_day(run, many(8, "web") + many(2, "vuln", start=100))
    out = capsys.readouterr().out
    # ts 越大越新，排在前面：web 显示 007..003，002..000 不显示
    assert [f"文章 {i:03d}" in out for i in range(8)] == [False] * 3 + [True] * 5
    assert "文章 100" in out and "文章 101" in out


def test_per_category_count_is_configurable(run, capsys):
    preview_day(run, many(8, "web"), env_text="KEED_PER_CAT=2\n")
    out = capsys.readouterr().out
    assert [f"文章 {i:03d}" in out for i in range(8)] == [False] * 6 + [True] * 2


def test_test_command_sends_one_markdown_message_to_configured_webhook(run, capsys):
    code, rec = run(["test"], env_text="KEED_SEATALK_WEBHOOK=https://hook.example/abc\nKEED_FORMAT=markdown\n")
    assert code == 0
    assert len(rec.calls) == 1
    webhook, payload = rec.calls[0]
    assert webhook == "https://hook.example/abc"
    assert payload["tag"] == "text"
    assert payload["text"]["format"] == 1
    content = payload["text"]["content"]
    # 和摘要同一套格式：粗体、列表、裸 URL、📖 短链接，不用 [文字](url)
    assert "**" in content and "\n- " in content and "](" not in content
    assert f"📖 {SITE}/m.html#" in content


@pytest.mark.parametrize("reply", [BAD_WEBHOOK_REPLY, (502, "<html>Bad Gateway</html>"), (0, "URLError: timed out")])
def test_send_failure_exits_nonzero_and_prints_reply(run, capsys, reply):
    code, rec = run(["test"], send=Recorder(reply))
    err = capsys.readouterr().err
    assert code != 0
    assert reply[1] in err


STATE_TEXT = '{"last_pushed": "2026-12-26", "last_reminded": "2026-12-20"}'


def test_resend_sends_that_days_digest_without_touching_state(run, capsys):
    run.state.write_text(STATE_TEXT, encoding="utf-8")
    code, rec = run(["resend", "2026-12-28"])
    assert code == 0
    assert len(rec.calls) == 1
    content = rec.calls[0][1]["text"]["content"]
    assert "2026-12-28" in content and "共 4 篇" in content and "供应链投毒" in content
    assert run.state.read_text(encoding="utf-8") == STATE_TEXT


def test_resend_without_state_file_does_not_create_one(run):
    run(["resend", "2026-12-28"])
    assert not run.state.exists()


def test_preview_does_not_send_or_touch_state(run, capsys):
    run.state.write_text(STATE_TEXT, encoding="utf-8")
    code, rec = run(["preview", "2026-12-28"])
    assert code == 0 and rec.calls == []
    assert run.state.read_text(encoding="utf-8") == STATE_TEXT


def test_resend_unknown_date_fails_without_sending(run, capsys):
    code, rec = run(["resend", "2026-11-01"])
    assert code != 0 and rec.calls == []
    assert "2026-11-01" in capsys.readouterr().err


def test_preview_without_date_uses_today(run, capsys):
    run(["preview"])  # NOW 是 2026-12-28，样本里有这一天
    out = capsys.readouterr().out
    assert "keed 个人资讯 · 2026-12-28" in out


def test_preview_without_date_falls_back_to_latest_day_when_today_missing(run, capsys):
    run(["preview"], now=datetime(2026, 12, 29, 8, 0, tzinfo=BJ))
    cap = capsys.readouterr()
    assert "keed 个人资讯 · 2026-12-28" in cap.out
    assert "2026-12-29" in cap.err


def test_env_file_is_located_by_keed_env_and_parsed(run, tmp_path):
    env = """
# 注释行
export KEED_SEATALK_WEBHOOK="https://hook.example/quoted"
KEED_SITE=https://mirror.example/keed/
KEED_REPO=someone/fork
"""
    site = FakeSite({"https://mirror.example/keed/feed/2026-12-28.json": fixture_json("feed/2026-12-28.json")})
    code, rec = run(["resend", "2026-12-28"], env_text=env, site=site)
    assert code == 0
    webhook, payload = rec.calls[0]
    assert webhook == "https://hook.example/quoted"
    content = payload["text"]["content"]
    assert "https://mirror.example/keed/day/2026-12-28.html" in content
    assert "📖 https://mirror.example/keed/m.html#5ec7962d88ad" in content


def test_webhook_is_only_read_from_env_file_not_process_environment(run, capsys):
    code, rec = run(["test"], env_text="KEED_FORMAT=markdown\n",
                    environ={"KEED_SEATALK_WEBHOOK": "https://hook.example/from-environ"})
    assert code != 0 and rec.calls == []
    assert "KEED_SEATALK_WEBHOOK" in capsys.readouterr().err


def test_missing_env_file_still_allows_preview_with_defaults(run, capsys, tmp_path):
    code, rec = run(["preview", "2026-12-28"], environ={"KEED_ENV": str(tmp_path / "nope.env")})
    assert code == 0
    assert f"{SITE}/day/2026-12-28.html" in capsys.readouterr().out


def test_text_format_sends_plain_text_with_bare_links(run):
    code, rec = run(["resend", "2026-12-26"], env_text="KEED_SEATALK_WEBHOOK=https://hook.example/abc\nKEED_FORMAT=text\n")
    assert code == 0
    payload = rec.calls[0][1]
    assert payload["text"]["format"] == 2
    lines = payload["text"]["content"].splitlines()
    assert not any("**" in l or "](" in l for l in lines)
    assert "【漏洞与利用】（1）" in lines
    i = lines.index("• 🔥 CVE-2026-31337: Pre-auth RCE in Acme VPN · Misc Security Blog")
    assert lines[i + 1:i + 3] == ["  https://misc.example.com/acme-vpn",
                                  "  📖 https://kangqingfei.cn/keed/m.html#e1962df21aa4"]
    assert "完整列表：https://kangqingfei.cn/keed/day/2026-12-26.html" in lines


def test_unknown_format_is_rejected(run, capsys):
    code, rec = run(["test"], env_text="KEED_SEATALK_WEBHOOK=https://hook.example/abc\nKEED_FORMAT=html\n")
    assert code != 0 and rec.calls == []
    assert "KEED_FORMAT" in capsys.readouterr().err


# ---- 字节预算：每条 ≤ 4000 字节（UTF-8），最多 3 条 ----
CATS = fixture_json("index.json")["categories"]
LIMIT = 4000


def resend_day(run, items, categories=None, env_text="KEED_SEATALK_WEBHOOK=https://hook.example/abc\n"):
    date = "2026-12-29"
    site = FakeSite({f"{SITE}/feed/{date}.json": day_obj(date, items, categories)})
    code, rec = run(["resend", date], site=site, env_text=env_text)
    assert code == 0
    return [p["text"]["content"] for _, p in rec.calls]


def big_day(per_cat_items: int, title_chars: int, cats=CATS) -> list[dict]:
    items = []
    for ci, c in enumerate(cats):
        for j in range(per_cat_items):
            n = ci * 100 + j
            items.append(item(n, c["id"], title=f"T{n:04d}" + "漏" * title_chars, ts=1798300000 + 1000 - j))
    return items


def shown_per_category(msgs: list[str], cats=CATS, per_cat_items: int = 10) -> dict[str, int]:
    text = "\n".join(msgs)
    return {c["id"]: sum(f"T{ci * 100 + j:04d}" in text for j in range(per_cat_items)) for ci, c in enumerate(cats)}


def assert_budget(msgs: list[str]):
    assert 1 <= len(msgs) <= 3
    for m in msgs:
        assert len(m.encode("utf-8")) <= LIMIT


@pytest.mark.parametrize("fmt", ["markdown", "text"])
def test_too_long_digest_reduces_items_per_category_to_fit_three_messages(run, fmt):
    msgs = resend_day(run, big_day(10, 90), env_text=f"KEED_SEATALK_WEBHOOK=https://h.example/a\nKEED_FORMAT={fmt}\n")
    assert_budget(msgs)
    shown = set(shown_per_category(msgs).values())
    assert len(shown) == 1  # 每类篇数统一缩减
    k = shown.pop()
    assert 1 <= k < 5
    assert f"每类显示前 {k} 篇" in msgs[0]


def test_moderate_digest_splits_into_messages_before_reducing_items(run):
    cats = CATS[:10]   # 10 类 × 10 篇：3 条消息正好放得下每类 5 篇
    msgs = resend_day(run, big_day(10, 30, cats))
    assert_budget(msgs)
    assert len(msgs) >= 2
    assert set(shown_per_category(msgs, cats).values()) == {5}
    assert "每类显示前 5 篇" in msgs[0]
    # 分类块不跨消息：每个分类的标题和它的 5 篇在同一条里
    for ci, c in enumerate(cats):
        holder = [m for m in msgs if f"{c['name']}**（10）" in m]
        assert len(holder) == 1
        assert all(f"T{ci * 100 + j:04d}" in holder[0] for j in range(5))


def assert_items_whole(msgs: list[str], bullet: str = "- "):
    """每篇的三行（标题、原文、📖）都在同一条消息里，不会被拆开。"""
    for m in msgs:
        lines = m.splitlines()
        for i, l in enumerate(lines):
            if l.startswith(bullet):
                assert lines[i + 1].startswith("  http") and lines[i + 2].startswith("  📖 "), (i, l)
        assert not lines[0].startswith("  ")  # 消息不从某篇的续行开始


def test_items_stay_whole_when_a_category_is_bigger_than_one_message(run):
    long_url = "https://ex.com/" + "p" * 700
    items = [item(i, "web", title=f"L{i}" + "长" * 100, url=f"{long_url}/{i}", ts=1798300000 - i) for i in range(5)]
    msgs = resend_day(run, items)
    assert_budget(msgs)
    assert len(msgs) >= 2
    assert_items_whole(msgs)
    assert all(f"L{i}" in "\n".join(msgs) for i in range(5))


@pytest.mark.parametrize("fmt, bullet", [("markdown", "- "), ("text", "• ")])
def test_split_messages_keep_items_whole(run, fmt, bullet):
    msgs = resend_day(run, big_day(10, 60), env_text=f"KEED_SEATALK_WEBHOOK=https://h.example/a\nKEED_FORMAT={fmt}\n")
    assert_budget(msgs)
    assert len(msgs) >= 2
    assert_items_whole(msgs, bullet)


def test_messages_keep_category_order_across_split(run):
    msgs = resend_day(run, big_day(10, 30))
    text = "\n".join(msgs)
    pos = positions(text, [f"**{c['name']}**" for c in CATS])
    assert pos == sorted(pos)


def test_reduction_never_exceeds_configured_per_category(run):
    msgs = resend_day(run, big_day(10, 90), env_text="KEED_SEATALK_WEBHOOK=https://h.example/a\nKEED_PER_CAT=2\n")
    assert_budget(msgs)
    assert set(shown_per_category(msgs).values()) <= {1, 2}


def test_truncates_with_note_when_one_item_per_category_still_does_not_fit(run):
    cats = [{"id": f"c{i:02d}", "name": f"分类{i:02d}"} for i in range(40)]
    msgs = resend_day(run, big_day(3, 110, cats=cats), categories=cats)
    assert_budget(msgs)
    assert len(msgs) == 3
    shown = shown_per_category(msgs, cats=cats, per_cat_items=3)
    assert set(shown.values()) == {0, 1}  # 每类最多 1 篇，后面的分类被截掉
    hidden = sum(1 for v in shown.values() if v == 0)
    assert hidden > 0
    assert msgs[-1].rstrip().endswith(f"……篇幅所限，还有 {hidden} 类没有显示，请看完整列表。")


def _exact_day(extra_chars: int) -> list[dict]:
    """1 类 5 篇，标题长度可调；用来卡 4000 字节的边界。"""
    return [item(i, "web", title=f"E{i}" + "x" * (40 + extra_chars // 5 + (1 if i < extra_chars % 5 else 0)),
                 source="", ts=1798300000 - i) for i in range(5)]


def test_message_of_exactly_4000_bytes_is_sent_as_one(run):
    # 另外 4 类各 5 篇垫底，再调 web 类 5 个 ASCII 标题的长度：每加 1 个字符整条消息多 1 字节
    filler = [item(100 * (c + 1) + i, CATS[c]["id"], title="V" * 60, source="", ts=1798200000 - i)
              for c in (0, 2, 3, 4) for i in range(5)]
    base = resend_day(run, _exact_day(0) + filler)
    assert len(base) == 1
    pad = LIMIT - len(base[0].encode("utf-8"))
    assert 0 < pad <= 5 * (120 - 42)  # 标题不能超过 120 字符的显示上限
    exact = resend_day(run, _exact_day(pad) + filler)
    assert [len(m.encode("utf-8")) for m in exact] == [LIMIT]
    over = resend_day(run, _exact_day(pad + 1) + filler)
    assert len(over) == 2
    assert_budget(over)
    assert "每类显示前 5 篇" in over[0]


@pytest.mark.parametrize("raw, shown", [
    ("https://mp.weixin.qq.com/s?__biz=MzA5&mid=2650&idx=1&sn=abc&chksm=8b1c&scene=21#wechat_redirect",
     "https://mp.weixin.qq.com/s?__biz=MzA5&mid=2650&idx=1&sn=abc"),
    ("https://Example.com/post/?id=7&utm_source=rss&utm_medium=feed&fbclid=x#section-2",
     "https://Example.com/post/?id=7#section-2"),
    ("https://ex.com/a?utm_campaign=x", "https://ex.com/a"),
    ("http://ex.com/a b", "http://ex.com/a%20b"),
])
def test_article_url_is_shown_without_tracking_parameters(run, capsys, raw, shown):
    preview_day(run, [item(1, "vuln", url=raw)])
    assert f"  {shown}" in capsys.readouterr().out.splitlines()


def test_drops_exactly_the_same_tracking_parameters_as_the_crawler_id_normalization(run, capsys):
    """双向一致：两边任何一边多了或少了一个参数，都会有一个参数在另一边没被去掉。"""
    from crawler.util import _DROP_PARAMS, normalize_url
    from pusher.digest import _TRACKING_PARAMS

    params = sorted(_DROP_PARAMS | _TRACKING_PARAMS)
    raw = "https://ex.com/p?keep=1&" + "&".join(f"{k}=v" for k in params) + "&UTM_Source=x"
    # 推送端：显示的原文地址去掉了全部参数
    preview_day(run, [item(1, "vuln", url=raw)])
    assert "  https://ex.com/p?keep=1" in capsys.readouterr().out.splitlines()
    # 抓取端：算 ID 时同样去掉了全部参数
    assert normalize_url(raw) == normalize_url("https://ex.com/p?keep=1")
    for k in params:
        assert normalize_url(f"https://ex.com/p?{k}=v") == "https://ex.com/p", k


def test_titles_are_not_html_escaped_and_long_titles_are_clipped(run, capsys):
    run(["preview", "2026-12-28"])
    out = capsys.readouterr().out
    assert "XSS 过滤器绕过：当 a < b && \"c\" 时 & 'apos'" in out
    assert "&amp;" not in out and "&lt;" not in out
    long_line = next(l for l in out.splitlines() if "A very long title" in l)
    assert "e-ink screens and chat messages" not in long_line
    assert "…" in long_line


def test_markdown_specials_in_title_and_source_do_not_turn_into_formatting(run, capsys):
    it = item(1, "vuln", title="a*b*c 用 __init__ 和 `x` ~~删~~ 的 [PoC]", source="my_blog*")
    preview_day(run, [it])
    line = next(l for l in capsys.readouterr().out.splitlines() if "PoC" in l)
    assert line == "- a＊b＊c 用 ＿＿init＿＿ 和 ｀x｀ ～～删～～ 的 [PoC] · my＿blog＊"


def test_text_format_keeps_title_characters_as_is(run, capsys):
    it = item(1, "vuln", title="a*b*c 用 __init__", source="my_blog")
    preview_day(run, [it], env_text="KEED_FORMAT=text\n")
    assert "• a*b*c 用 __init__ · my_blog" in capsys.readouterr().out.splitlines()


def test_no_seatalk_webhook_token_in_repository():
    """webhook 只能放在本机 env 文件里；仓库里出现任何带 token 的 webhook 地址都算泄露。"""
    import re

    root = Path(__file__).resolve().parent.parent
    pattern = re.compile(rb"openapi\.seatalk\.io/webhook/group/[A-Za-z0-9_-]{8,}")
    leaks = []
    for p in root.rglob("*"):
        if ".git" in p.parts or not p.is_file() or p.stat().st_size > 2_000_000:
            continue
        if pattern.search(p.read_bytes()):
            leaks.append(str(p.relative_to(root)))
    assert leaks == []


def test_new_category_created_by_feed_add_is_rendered_from_day_data(run, capsys):
    """票 19：新建分类只出现在数据的 categories 里（排在综合前面），推送端不用改代码就能显示。"""
    day = fixture_json("feed/2026-12-27.json")
    cats = [c for c in day["categories"] if c["id"] != "misc"]
    day["categories"] = cats + [{"id": "c-30caea", "name": "供应链安全"}, {"id": "misc", "name": "综合"}]
    day["items"][0]["category"] = "c-30caea"
    day["push"] = day.get("push", []) + ["c-30caea"]   # 新分类在「个人资讯」里，整个大类在推送白名单里
    title = day["items"][0]["title"]
    run(["preview", "2026-12-27"], site=FakeSite({f"{SITE}/feed/2026-12-27.json": day}))
    out = capsys.readouterr().out
    i = out.index("供应链安全")
    assert out.index("综合") > i and title[:20] in out[i:out.index("综合")]
