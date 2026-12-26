"""推送入口。测试接缝：main(argv, now=, fetch_json=, send=, state_path=, environ=)。

命令：
  preview [日期]   只打印，不发送；不给日期时用今天，今天还没有数据就用站点上最新的一天
  resend <日期>    重发某天的摘要，不修改状态
  test             发一条格式测试消息

状态文件（最后推送日期等）由票 04 的 run 命令读写；这里的三个命令都不会修改它。
"""
from __future__ import annotations

import sys
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import seatalk
from .config import ConfigError, load_config
from .digest import build_messages, test_message
from .site import http_fetch_json

BJ = timezone(timedelta(hours=8))
DEFAULT_STATE = "~/.config/keed/state.json"
USAGE = "用法：python3 -m pusher {preview [日期] | resend <日期> | test}"


class PushError(Exception):
    pass


def _check_date(s: str) -> str:
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        raise PushError(f"日期格式不对：{s}（应为 YYYY-MM-DD）") from None


def _load_day(cfg, fetch_json, day: str) -> dict:
    try:
        return fetch_json(f"{cfg.site}/feed/{day}.json")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise PushError(f"站点上没有 {day} 的数据") from None
        raise PushError(f"读取 {day} 的数据失败：HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise PushError(f"读取 {day} 的数据失败：{e}") from None


def _default_day(cfg, fetch_json, now: datetime) -> str:
    today = now.date().isoformat()
    try:
        days = [d["date"] for d in fetch_json(f"{cfg.site}/index.json").get("days", [])]
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise PushError(f"读取站点索引失败：{e}") from None
    if today in days or not days:
        return today
    print(f"今天（{today}）还没有数据，预览最新的 {days[0]}", file=sys.stderr)
    return days[0]


def _digest(cfg, day_obj: dict) -> list[str]:
    return build_messages([day_obj], site=cfg.site, repo=cfg.repo, fmt=cfg.fmt, per_cat=cfg.per_cat)


def _deliver(messages: list[str], cfg, send) -> int:
    if not cfg.webhook:
        raise PushError(f"没有配置 KEED_SEATALK_WEBHOOK（env 文件：{cfg.path}）")
    for i, content in enumerate(messages, 1):
        status, text = send(cfg.webhook, seatalk.payload(content, cfg.fmt))
        if not seatalk.is_success(status, text):
            print(f"发送失败 [{i}/{len(messages)}] HTTP {status} {text}", file=sys.stderr)
            return 1
        print(f"[{i}/{len(messages)}] HTTP {status} {text}")
    return 0


def main(argv=None, *, now=None, fetch_json=None, send=None, state_path=None, environ=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    now = (now or datetime.now(BJ)).astimezone(BJ)
    fetch_json = fetch_json or http_fetch_json
    send = send or seatalk.http_send
    state_path = Path(state_path or Path(DEFAULT_STATE).expanduser())  # 票 04 的 run 使用
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    try:
        cfg = load_config(environ)
        if cmd == "preview" and len(args) <= 1:
            day = _check_date(args[0]) if args else _default_day(cfg, fetch_json, now)
            messages = _digest(cfg, _load_day(cfg, fetch_json, day))
            for i, msg in enumerate(messages, 1):
                print(f"----- 第 {i}/{len(messages)} 条 · {len(msg.encode('utf-8'))} 字节 -----")
                print(msg)
            return 0
        if cmd == "resend" and len(args) == 1:
            return _deliver(_digest(cfg, _load_day(cfg, fetch_json, _check_date(args[0]))), cfg, send)
        if cmd == "test" and not args:
            return _deliver([test_message(cfg, now)], cfg, send)
    except (PushError, ConfigError) as e:
        print(e, file=sys.stderr)
        return 2
    print(USAGE, file=sys.stderr)
    return 2
