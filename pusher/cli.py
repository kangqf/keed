"""推送入口。测试接缝：main(argv, now=, fetch_json=, send=, state_path=, environ=,
launchctl=, home=, python=, repo_root=, uid=, sleep=)。launchctl 到 uid 给 install / uninstall / status 和日志截断用；
sleep 是限速用的等待函数（连续发送时每两条之间至少隔 1 秒），测试里注入假时钟。

命令：
  run              定时运行用（launchd 每 15 分钟一次）：自己判断该不该发，见 _run
  preview [日期]   只打印，不发送；不给日期时用今天，今天还没有数据就用站点上最新的一天
  resend <日期>    重发某天的摘要，不修改状态
  test             发一条格式测试消息
  install          生成并加载 launchd 任务（macOS），重复执行是幂等的
  uninstall        卸载 launchd 任务
  status           查看 launchd 任务状态、日志最后 20 行和状态文件

状态文件（最后推送日期、最后提醒日期、中途失败的摘要进度）只有 run 会写，status 只读出来显示，其他命令都不碰它。
run 开始时先检查 launchd 日志（~/Library/Logs/keed/pusher.log），超过 1MB 就截断到最后 200KB。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import launchd, seatalk
from .config import ConfigError, load_config
from .digest import build_messages, reminder_message, test_message
from .site import http_fetch_json

BJ = timezone(timedelta(hours=8))
DEFAULT_STATE = "~/.config/keed/state.json"
PUSH_HOUR = 9      # 9 点之前不推送
REMIND_HOUR = 12   # 12 点后今天的数据还没生成就提醒
LOOKBACK_DAYS = 7  # 含今天
SEND_INTERVAL = 1.0  # 秒，连续发送时每两条之间的最小间隔
USAGE = "用法：python3 -m pusher {run | preview [日期] | resend <日期> | test | install | uninstall | status}"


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
    days = _site_days(cfg, fetch_json)
    if today in days or not days:
        return today
    print(f"今天（{today}）还没有数据，预览最新的 {days[0]}", file=sys.stderr)
    return days[0]


def _digest(cfg, day_obj: dict) -> list[str]:
    return build_messages([day_obj], cfg)


class _Pacer:
    """限速：同一次运行里连续发送时，每两条之间至少隔 SEND_INTERVAL 秒（SeaTalk 每分钟最多 60 条）。
    sleep 可注入，测试里用假时钟，不真正等待。"""

    def __init__(self, sleep):
        self._sleep = sleep
        self._sent_before = False

    def wait(self) -> None:
        if self._sent_before:
            self._sleep(SEND_INTERVAL)
        self._sent_before = True


def _deliver(messages: list[str], cfg, send, pacer: _Pacer) -> int:
    """逐条发送，返回成功发出的条数；遇到失败就停（等于 len(messages) 表示全部成功）。"""
    if not cfg.webhook:
        raise PushError(f"没有配置 KEED_SEATALK_WEBHOOK（env 文件：{cfg.path}）")
    for i, content in enumerate(messages, 1):
        pacer.wait()
        status, text = send(cfg.webhook, seatalk.payload(content, cfg.fmt))
        if not seatalk.is_success(status, text):
            print(f"发送失败 [{i}/{len(messages)}] HTTP {status} {text}", file=sys.stderr)
            return i - 1
        print(f"[{i}/{len(messages)}] HTTP {status} {text}")
    return len(messages)


def _send_all(messages: list[str], cfg, send, pacer: _Pacer) -> int:
    """全部成功返回 0，否则 1。"""
    return 0 if _deliver(messages, cfg, send, pacer) == len(messages) else 1


def _load_state(path: Path) -> dict:
    """{"last_pushed": 最后推送的日期, "last_reminded": 最后提醒的日期, "partial": {"key": 摘要标识, "sent": 已发条数}}。
    日期都是 YYYY-MM-DD；三项都可缺省。partial 只在一份多条消息的摘要中途发送失败时存在，发完整份后删除。"""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        for k in ("last_pushed", "last_reminded"):
            if state.get(k) is not None:
                date.fromisoformat(state[k])
        partial = state.get("partial")
        if partial is not None and not (isinstance(partial.get("key"), str) and isinstance(partial.get("sent"), int)):
            raise ValueError(f"partial 格式不对：{partial!r}")
        return state
    except FileNotFoundError:
        return {}
    except (ValueError, TypeError, AttributeError) as e:
        raise PushError(f"状态文件损坏：{path}（{e}）；确认后删除或修正它") from None


def _save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def _site_days(cfg, fetch_json) -> list[str]:
    try:
        return [d["date"] for d in fetch_json(f"{cfg.site}/index.json").get("days", [])]
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise PushError(f"读取站点索引失败：{e}") from None


def _run(cfg, now: datetime, fetch_json, send, state_path: Path, pacer: _Pacer) -> int:
    """周末、9 点前不发；把「上次推送之后到今天」（最多回看 7 天，第一次运行只算今天）站点上有的日期合并成一份摘要。
    今天的数据还没生成：12 点前什么都不做；12 点后先提醒（每天一次），再推之前还没推的日期。
    整份摘要发完才更新 last_pushed；中途失败时在 partial 里记下摘要标识和已发条数，
    下一次运行如果摘要标识没变就从失败的那一条接着发，变了（比如又多了一天数据）就整份重发。"""
    today = now.date()
    if today.weekday() >= 5:
        print(f"{today} 是周末，不推送")
        return 0
    if now.hour < PUSH_HOUR:
        print(f"{PUSH_HOUR} 点之前不推送")
        return 0
    state = _load_state(state_path)
    # 第一次运行（没有推送记录）只推当天
    last = date.fromisoformat(state["last_pushed"]) if state.get("last_pushed") else today - timedelta(days=1)
    if last >= today:
        print(f"{today} 已经推送过")
        return 0
    start = max(last + timedelta(days=1), today - timedelta(days=LOOKBACK_DAYS - 1))
    if start > last + timedelta(days=1):
        print(f"上次推送是 {last}，最多回看 {LOOKBACK_DAYS} 天，从 {start} 开始")
    available = set(_site_days(cfg, fetch_json))
    want = [(start + timedelta(days=i)).isoformat() for i in range((today - start).days + 1)]
    pending = [d for d in want if d in available]
    if today.isoformat() not in available:
        if now.hour < REMIND_HOUR:
            print(f"今天（{today}）的数据还没生成，{REMIND_HOUR} 点前先不推送")
            return 0
        if state.get("last_reminded") != today.isoformat():
            if _send_all([reminder_message(cfg, today.isoformat())], cfg, send, pacer) != 0:
                return 1
            state["last_reminded"] = today.isoformat()
            _save_state(state_path, state)
        if not pending:
            print(f"今天（{today}）的数据还没生成，也没有其他待推送的日期")
            return 0
    messages = build_messages([_load_day(cfg, fetch_json, d) for d in pending], cfg)
    # 上次同一份摘要（同样的日期范围）中途失败：从失败的那一条接着发，已发出的不重发；摘要变了就整份重发
    key = digest_key(pending)
    partial = state.get("partial") or {}
    skip = partial.get("sent", 0) if partial.get("key") == key else 0
    if skip:
        print(f"上次这份摘要已发出 {skip}/{len(messages)} 条，从第 {skip + 1} 条接着发")
    sent = skip + _deliver(messages[skip:], cfg, send, pacer)
    if sent >= len(messages):
        state["last_pushed"] = pending[-1]
        state.pop("partial", None)
        _save_state(state_path, state)
        return 0
    if sent > 0:
        state["partial"] = {"key": key, "sent": sent}
        _save_state(state_path, state)
    return 1


def digest_key(dates: list[str]) -> str:
    """摘要的标识：日期范围的哈希。日期范围不变就算同一份摘要。"""
    return hashlib.sha1(",".join(dates).encode("utf-8")).hexdigest()[:12]


def main(argv=None, *, now=None, fetch_json=None, send=None, state_path=None, environ=None,
         launchctl=None, home=None, python=None, repo_root=None, uid=None, sleep=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    now = (now or datetime.now(BJ)).astimezone(BJ)
    fetch_json = fetch_json or http_fetch_json
    send = send or seatalk.http_send
    pacer = _Pacer(sleep or time.sleep)
    state_path = Path(state_path or Path(DEFAULT_STATE).expanduser())
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    home = Path(home or Path.home())
    if cmd == "run":
        try:
            launchd.truncate_log(launchd.log_path(home))
        except OSError as e:
            print(f"截断日志失败：{e}", file=sys.stderr)
        print(f"[{now:%Y-%m-%d %H:%M}] run")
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
            return _send_all(_digest(cfg, _load_day(cfg, fetch_json, _check_date(args[0]))), cfg, send, pacer)
        if cmd == "run" and not args:
            return _run(cfg, now, fetch_json, send, state_path, pacer)
        if cmd == "test" and not args:
            return _send_all([test_message(cfg, now)], cfg, send, pacer)
        if cmd in ("install", "uninstall", "status") and not args:
            if launchctl is None and sys.platform != "darwin":
                raise PushError(f"{cmd} 只能在 macOS 上用（需要 launchd）")
            launchctl = launchctl or launchd.system_launchctl
            uid = os.getuid() if uid is None else uid
            if cmd == "install":
                return launchd.install(
                    cfg, launchctl=launchctl, home=home, uid=uid,
                    python=os.path.abspath(python or sys.executable),
                    repo_root=os.path.abspath(repo_root or Path(__file__).resolve().parent.parent))
            if cmd == "uninstall":
                return launchd.uninstall(launchctl=launchctl, home=home, uid=uid)
            return launchd.status(launchctl=launchctl, home=home, uid=uid, state_path=state_path)
    except (PushError, ConfigError) as e:
        print(e, file=sys.stderr)
        return 2
    print(USAGE, file=sys.stderr)
    return 2
