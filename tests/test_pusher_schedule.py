"""票 04：run 命令的调度行为。测试接缝仍是推送入口 pusher.cli.main（注入时间、站点读取、发送、状态文件）。

样本：tests/fixtures/site/ 的 2026-12-26（周六）、12-27（周日）、12-28（周一）。
"""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from test_pusher import (BJ, OK_REPLY, SITE, FakeClock, FakeSite, Recorder, big_day, day_obj,  # noqa: F401
                         fixture_json, item, run)  # run 是 fixture


def at(y, m, d, hh=9, mm=30) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=BJ)


def sent_texts(rec: Recorder) -> list[str]:
    return [p["text"]["content"] for _, p in rec.calls]


@pytest.mark.parametrize("now", [at(2026, 12, 26, 10), at(2026, 12, 27, 13)])
def test_weekend_sends_nothing(run, now):
    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")
    code, rec = run(["run"], now=now)
    assert code == 0
    assert rec.calls == []


def test_monday_merges_saturday_sunday_and_monday_into_one_digest(run):
    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")  # 上周五推过
    code, rec = run(["run"], now=at(2026, 12, 28, 9, 15))
    assert code == 0
    text = "\n".join(sent_texts(rec))
    assert "keed 安全资讯 · 2026-12-26 ~ 2026-12-28" in text
    assert "共 14 篇" in text  # 3 + 7 + 4
    for title in ("Exploiting SSRF via PDF render", "Kerberos 约束委派攻击实战", "供应链投毒：npm 包植入窃密木马"):
        assert title in text
    assert json.loads(run.state.read_text(encoding="utf-8"))["last_pushed"] == "2026-12-28"


def test_before_nine_sends_nothing_even_if_data_is_ready(run):
    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")
    code, rec = run(["run"], now=at(2026, 12, 28, 8, 59))
    assert code == 0 and rec.calls == []
    assert json.loads(run.state.read_text(encoding="utf-8")) == {"last_pushed": "2026-12-25"}


def test_repeated_runs_on_the_same_day_send_only_once(run):
    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")
    first, rec = run(["run"], now=at(2026, 12, 28, 9, 15))
    assert first == 0 and len(rec.calls) >= 1
    for hh, mm in ((9, 30), (11, 45), (12, 0), (15, 0), (23, 45)):
        code, again = run(["run"], now=at(2026, 12, 28, hh, mm))
        assert code == 0 and again.calls == [], (hh, mm)


def test_first_run_without_state_pushes_only_today(run):
    assert not run.state.exists()
    code, rec = run(["run"], now=at(2026, 12, 28, 10))
    assert code == 0
    text = "\n".join(sent_texts(rec))
    assert "keed 安全资讯 · 2026-12-28" in text and "2026-12-26" not in text
    assert "共 4 篇" in text
    assert "Kerberos 约束委派攻击实战" not in text  # 周日的
    assert json.loads(run.state.read_text(encoding="utf-8"))["last_pushed"] == "2026-12-28"


def site_with(extra_dates: list[str]) -> FakeSite:
    """三天样本之外，再给每个日期放一篇「<日期> 的文章」，索引同步登记（倒序）。"""
    idx = fixture_json("index.json")
    routes = {}
    for i, d in enumerate(extra_dates):
        routes[f"{SITE}/feed/{d}.json"] = day_obj(d, [item(9000 + i, "web", title=f"{d} 的文章")])
    days = idx["days"] + [{"date": d, "count": 1} for d in extra_dates]
    idx["days"] = sorted(days, key=lambda x: x["date"], reverse=True)
    routes[f"{SITE}/index.json"] = idx
    return FakeSite(routes)


def test_catches_up_days_missed_while_mac_was_off(run):
    run.state.write_text('{"last_pushed": "2026-12-23"}', encoding="utf-8")  # 周三推过，周四周五关机
    site = site_with(["2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25"])
    code, rec = run(["run"], now=at(2026, 12, 28, 9, 5), site=site)
    assert code == 0
    text = "\n".join(sent_texts(rec))
    assert "keed 安全资讯 · 2026-12-24 ~ 2026-12-28" in text
    assert "共 16 篇" in text  # 1 + 1 + 3 + 7 + 4
    assert "2026-12-24 的文章" in text and "2026-12-25 的文章" in text
    assert "2026-12-23 的文章" not in text and "2026-12-22 的文章" not in text
    assert json.loads(run.state.read_text(encoding="utf-8"))["last_pushed"] == "2026-12-28"


def test_looks_back_at_most_seven_days(run):
    run.state.write_text('{"last_pushed": "2026-12-15"}', encoding="utf-8")
    site = site_with([f"2026-12-{d}" for d in range(16, 26)])
    code, rec = run(["run"], now=at(2026, 12, 28, 9, 5), site=site)
    assert code == 0
    text = "\n".join(sent_texts(rec))
    assert "keed 安全资讯 · 2026-12-22 ~ 2026-12-28" in text  # 含今天共 7 天
    assert "共 18 篇" in text  # 12-22 ~ 12-25 各 1 篇 + 样本 14 篇；12-16 ~ 12-21 不算
    assert f"{SITE}/day/2026-12-22.html" in text
    assert f"{SITE}/day/2026-12-21.html" not in text
    assert json.loads(run.state.read_text(encoding="utf-8"))["last_pushed"] == "2026-12-28"


def test_send_failure_keeps_state_and_next_run_retries(run, capsys):
    from test_pusher import BAD_WEBHOOK_REPLY

    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")
    code, rec = run(["run"], now=at(2026, 12, 28, 9, 15), send=Recorder(BAD_WEBHOOK_REPLY))
    assert code != 0 and len(rec.calls) == 1
    assert "invalid webhook url" in capsys.readouterr().err
    assert json.loads(run.state.read_text(encoding="utf-8")) == {"last_pushed": "2026-12-25"}

    code, rec = run(["run"], now=at(2026, 12, 28, 9, 30))
    assert code == 0
    assert "keed 安全资讯 · 2026-12-26 ~ 2026-12-28" in "\n".join(sent_texts(rec))
    assert json.loads(run.state.read_text(encoding="utf-8"))["last_pushed"] == "2026-12-28"


def site_without(date: str) -> FakeSite:
    """今天的数据还没生成：索引里没有这一天，feed 文件也是 404。"""
    site = FakeSite()
    site.routes[f"{SITE}/index.json"]["days"] = [d for d in site.routes[f"{SITE}/index.json"]["days"]
                                                if d["date"] != date]
    del site.routes[f"{SITE}/feed/{date}.json"]
    return site


ACTIONS_URL = "https://github.com/kangqf/keed/actions"


def test_today_missing_before_noon_does_nothing(run):
    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")
    code, rec = run(["run"], now=at(2026, 12, 28, 11, 59), site=site_without("2026-12-28"))
    assert code == 0 and rec.calls == []
    assert json.loads(run.state.read_text(encoding="utf-8")) == {"last_pushed": "2026-12-25"}


def test_today_missing_after_noon_reminds_once_then_pushes_earlier_days(run):
    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")
    site = site_without("2026-12-28")
    code, rec = run(["run"], now=at(2026, 12, 28, 12, 0), site=site)
    assert code == 0
    texts = sent_texts(rec)
    assert "2026-12-28" in texts[0] and "还没" in texts[0] and ACTIONS_URL in texts[0]
    digest = "\n".join(texts[1:])
    assert "keed 安全资讯 · 2026-12-26 ~ 2026-12-27" in digest and "共 10 篇" in digest
    assert json.loads(run.state.read_text(encoding="utf-8")) == {"last_pushed": "2026-12-27",
                                                                 "last_reminded": "2026-12-28"}

    for hh, mm in ((12, 15), (14, 30), (23, 45)):  # 数据还没来：不再提醒，也没有别的可推
        code, rec = run(["run"], now=at(2026, 12, 28, hh, mm), site=site)
        assert code == 0 and rec.calls == [], (hh, mm)


def test_digest_still_goes_out_when_data_arrives_after_the_reminder(run):
    run.state.write_text('{"last_pushed": "2026-12-27", "last_reminded": "2026-12-28"}', encoding="utf-8")
    code, rec = run(["run"], now=at(2026, 12, 28, 15, 0))  # 数据下午才生成
    assert code == 0
    texts = sent_texts(rec)
    assert all(ACTIONS_URL not in t for t in texts)
    text = "\n".join(texts)
    assert "keed 安全资讯 · 2026-12-28" in text and "共 4 篇" in text
    assert json.loads(run.state.read_text(encoding="utf-8")) == {"last_pushed": "2026-12-28",
                                                                 "last_reminded": "2026-12-28"}


def test_first_run_after_noon_without_todays_data_only_reminds(run):
    code, rec = run(["run"], now=at(2026, 12, 29, 12, 30))  # 周二，站点最新是 12-28
    assert code == 0
    texts = sent_texts(rec)
    assert len(texts) == 1 and ACTIONS_URL in texts[0]
    assert json.loads(run.state.read_text(encoding="utf-8")) == {"last_reminded": "2026-12-29"}


def test_reminder_failure_is_retried_next_run(run):
    from test_pusher import BAD_WEBHOOK_REPLY

    run.state.write_text('{"last_pushed": "2026-12-28"}', encoding="utf-8")
    now = at(2026, 12, 29, 12, 0)
    code, rec = run(["run"], now=now, send=Recorder(BAD_WEBHOOK_REPLY))
    assert code != 0
    assert json.loads(run.state.read_text(encoding="utf-8")) == {"last_pushed": "2026-12-28"}
    code, rec = run(["run"], now=at(2026, 12, 29, 12, 15))
    assert code == 0 and len(rec.calls) == 1 and ACTIONS_URL in sent_texts(rec)[0]


def test_merged_days_are_deduplicated_by_id(run):
    sat = fixture_json("feed/2026-12-26.json")
    mon = fixture_json("feed/2026-12-28.json")
    mon["items"].append(sat["items"][1])  # 同一篇（同 ID）在周六和周一都出现
    mon["count"] += 1
    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")
    code, rec = run(["run"], now=at(2026, 12, 28, 9, 15), site=FakeSite({f"{SITE}/feed/2026-12-28.json": mon}))
    assert code == 0
    text = "\n".join(sent_texts(rec))
    assert text.startswith("**keed 安全资讯 · 2026-12-26 ~ 2026-12-28**")
    assert "共 14 篇" in text
    assert text.count("Exploiting SSRF via PDF render") == 1


def test_corrupted_state_file_fails_loudly_without_sending(run, capsys):
    run.state.write_text('{"last_pushed": "2026-12-', encoding="utf-8")
    code, rec = run(["run"], now=at(2026, 12, 28, 9, 15))
    assert code != 0 and rec.calls == []
    assert str(run.state) in capsys.readouterr().err


# ---- 限速：连续发多条时每两条之间至少隔 1 秒（SeaTalk 每分钟最多 60 条） ----

class ClockedRecorder(Recorder):
    """记录每次发送时假时钟的读数。"""

    def __init__(self, clock: FakeClock, replies=None):
        super().__init__()
        self.clock = clock
        self.times: list[float] = []
        self.replies = list(replies or [])

    def __call__(self, webhook, payload):
        self.times.append(self.clock.t)
        super().__call__(webhook, payload)
        return self.replies.pop(0) if self.replies else OK_REPLY


def gaps(times: list[float]) -> list[float]:
    return [b - a for a, b in zip(times, times[1:])]


def test_reminder_and_digest_messages_are_sent_at_least_one_second_apart(run):
    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")
    clock = FakeClock()
    rec = ClockedRecorder(clock)
    code, _ = run(["run"], now=at(2026, 12, 28, 12, 0), site=site_without("2026-12-28"), send=rec, clock=clock)
    assert code == 0
    assert len(rec.times) >= 2               # 提醒 + 摘要
    assert all(g >= 1 for g in gaps(rec.times))
    assert rec.times[0] == 0                 # 第一条不用等


def test_multi_message_digest_is_throttled(run):
    date = "2026-12-29"
    site = FakeSite({f"{SITE}/feed/{date}.json": day_obj(date, big_day(10, 30))})
    clock = FakeClock()
    rec = ClockedRecorder(clock)
    code, _ = run(["resend", date], site=site, send=rec, clock=clock)
    assert code == 0 and len(rec.times) >= 2
    assert all(g >= 1 for g in gaps(rec.times))


# ---- 多条消息中途失败：同一份摘要从失败的那一条接着发，摘要变了就整份重发 ----

FAIL_REPLY = (200, '{"code":1,"msg":"invalid webhook url","rid":"31ad452d6302c16c"}')


def big_site(dates=("2026-12-28",)) -> FakeSite:
    """把这些日期换成文章很多的列表（摘要会分成多条消息），索引里登记上。"""
    idx = fixture_json("index.json")
    routes = {}
    for k, d in enumerate(dates):
        items = [dict(it, id=f"{k:02d}{it['id'][2:]}") for it in big_day(10, 40)]
        routes[f"{SITE}/feed/{d}.json"] = day_obj(d, items)
        if d not in {x["date"] for x in idx["days"]}:
            idx["days"].append({"date": d, "count": len(items)})
    idx["days"].sort(key=lambda x: x["date"], reverse=True)
    routes[f"{SITE}/index.json"] = idx
    return FakeSite(routes)


def reference_digest(run, site, now) -> list[str]:
    """同样的状态下全部发送成功时会发出的整份摘要（跑完把状态改回去）。"""
    saved = run.state.read_text(encoding="utf-8")
    code, rec = run(["run"], now=now, site=site)
    assert code == 0
    run.state.write_text(saved, encoding="utf-8")
    return sent_texts(rec)


def test_partial_failure_resumes_from_the_failed_message_without_resending(run):
    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")
    site = big_site()
    full = reference_digest(run, site, at(2026, 12, 28, 9, 15))
    assert len(full) >= 3

    code, rec = run(["run"], now=at(2026, 12, 28, 9, 15), site=site,
                    send=ClockedRecorder(FakeClock(), replies=[OK_REPLY, OK_REPLY, FAIL_REPLY]))
    assert code != 0
    assert sent_texts(rec)[:2] == full[:2]
    assert json.loads(run.state.read_text(encoding="utf-8"))["last_pushed"] == "2026-12-25"

    code, rec = run(["run"], now=at(2026, 12, 28, 9, 30), site=site)
    assert code == 0
    assert sent_texts(rec) == full[2:]              # 只发剩下的，前两条不重发
    state = json.loads(run.state.read_text(encoding="utf-8"))
    assert state["last_pushed"] == "2026-12-28"
    assert "partial" not in state                  # 发完整份后清掉进度

    code, rec = run(["run"], now=at(2026, 12, 28, 9, 45), site=site)  # 发完了，不再发
    assert code == 0 and rec.calls == []


def test_partial_failure_then_digest_changes_resends_the_whole_new_digest(run):
    run.state.write_text('{"last_pushed": "2026-12-25"}', encoding="utf-8")
    code, rec = run(["run"], now=at(2026, 12, 28, 9, 15), site=big_site(),
                    send=ClockedRecorder(FakeClock(), replies=[OK_REPLY, FAIL_REPLY]))
    assert code != 0 and len(rec.calls) == 2

    # 周一一直没补上，周二又多了一天数据：摘要换成 12-26 ~ 12-29，整份从头发
    site = big_site(("2026-12-28", "2026-12-29"))
    full = reference_digest(run, site, at(2026, 12, 29, 9, 15))
    code, rec = run(["run"], now=at(2026, 12, 29, 9, 15), site=site)
    assert code == 0
    texts = sent_texts(rec)
    assert texts == full
    assert "keed 安全资讯 · 2026-12-26 ~ 2026-12-29" in texts[0]
    assert json.loads(run.state.read_text(encoding="utf-8"))["last_pushed"] == "2026-12-29"
