"""本机部署：生成并加载 launchd 的 LaunchAgent（install / uninstall / status），以及日志截断。

launchctl 通过参数注入（launchctl(args) -> (退出码, 输出)），测试里不调用真的 launchctl。
"""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = "io.github.kangqf.keed.pusher"
START_INTERVAL = 900  # 秒，每 15 分钟一次
STATUS_KEYS = ("path", "state", "pid", "runs", "last exit code", "run interval")
TAIL_LINES = 20
LOG_MAX_BYTES = 1024 * 1024   # run 开始时日志超过 1MB
LOG_KEEP_BYTES = 200 * 1024   # 就只保留最后 200KB


def plist_path(home: Path) -> Path:
    return Path(home) / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_path(home: Path) -> Path:
    return Path(home) / "Library" / "Logs" / "keed" / "pusher.log"


def truncate_log(path: Path, max_bytes: int = LOG_MAX_BYTES, keep_bytes: int = LOG_KEEP_BYTES) -> None:
    """日志超过 max_bytes 时原地截断到最后 keep_bytes（从整行开始）。
    原地改写而不是换新文件：launchd 以追加方式打开日志并交给本进程当 stdout/stderr，
    换文件会让本次运行的输出写进已删除的旧文件。"""
    try:
        if path.stat().st_size <= max_bytes:
            return
    except FileNotFoundError:
        return
    with path.open("r+b") as f:
        f.seek(-keep_bytes, os.SEEK_END)
        tail = f.read()
        nl = tail.find(b"\n")
        tail = tail[nl + 1:] if nl >= 0 else tail
        f.seek(0)
        f.write(tail)
        f.truncate()


def build_plist(*, python: str, repo_root: str, log: str, env_path: str) -> dict:
    """EnvironmentVariables 只放 env 文件的路径，webhook 等密钥只留在 env 文件里。"""
    return {
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "pusher", "run"],
        "WorkingDirectory": repo_root,
        "StartInterval": START_INTERVAL,
        "RunAtLoad": True,
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "EnvironmentVariables": {"KEED_ENV": env_path},
    }


ENV_TEMPLATE = """\
KEED_SEATALK_WEBHOOK=https://openapi.seatalk.io/webhook/group/<token>
KEED_SITE=https://kangqingfei.cn/keed
KEED_REPO=kangqf/keed
KEED_FORMAT=markdown
KEED_PER_CAT=5
"""


def _check_env(cfg) -> bool:
    """env 文件存在且配置了 webhook 才继续；否则给出模板。权限不是 600 时只提醒。"""
    path = Path(cfg.path)
    if path.is_file() and cfg.webhook:
        if path.stat().st_mode & 0o077:
            print(f"提醒：env 文件里有 webhook，建议只让自己可读：chmod 600 {path}", file=sys.stderr)
        return True
    why = "不存在" if not path.is_file() else "里没有配置 KEED_SEATALK_WEBHOOK"
    print(f"env 文件 {path} {why}，没有安装。按下面的模板写好（<token> 换成群系统账号 webhook 的 token）：\n",
          file=sys.stderr)
    print(ENV_TEMPLATE, file=sys.stderr)
    print(f"写好后执行：chmod 600 {path}，然后重新执行 install。", file=sys.stderr)
    return False


def system_launchctl(args: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(["launchctl", *args], capture_output=True, text=True)
    except FileNotFoundError:
        return 127, "找不到 launchctl（install / uninstall / status 只能在 macOS 上用）"
    return p.returncode, (p.stdout + p.stderr).strip()


def install(cfg, *, launchctl, home: Path, python: str, repo_root: str, uid: int) -> int:
    """幂等：先 bootout 旧任务（没有就忽略），再写 plist，然后 enable + bootstrap。
    enable 放在 bootstrap 之前：任务如果被 launchctl disable 过，bootstrap 会直接失败。"""
    if not _check_env(cfg):
        return 2
    log = log_path(home)
    log.parent.mkdir(parents=True, exist_ok=True)
    pl = build_plist(python=python, repo_root=repo_root, log=str(log), env_path=cfg.path)
    target = plist_path(home)
    service = f"gui/{uid}/{LABEL}"
    launchctl(["bootout", service])  # 没加载过时会失败，忽略
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb") as f:
        plistlib.dump(pl, f)
    for args in (["enable", service], ["bootstrap", f"gui/{uid}", str(target)]):
        code, out = launchctl(args)
        if code != 0:
            print(f"launchctl {' '.join(args)} 失败（退出码 {code}）：{out}", file=sys.stderr)
            print("plist 已写好，可以稍等几秒再执行一次 install", file=sys.stderr)
            return 1
    print(f"已安装：{target}")
    print(f"每 {START_INTERVAL // 60} 分钟运行一次（加载时先运行一次），日志：{log}")
    return 0


def uninstall(*, launchctl, home: Path, uid: int) -> int:
    """install 的反操作：bootout（没加载就忽略）并删除 plist。env 文件、状态文件和日志都保留。"""
    target = plist_path(home)
    launchctl(["bootout", f"gui/{uid}/{LABEL}"])
    if target.exists():
        target.unlink()
        print(f"已卸载，删除了 {target}")
    else:
        print(f"没有安装（{target} 不存在）")
    print(f"env 文件、状态文件和日志 {log_path(home)} 保留，不需要的话手动删除")
    return 0


def _tail(path: Path, n: int) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]


def status(*, launchctl, home: Path, uid: int, state_path: Path) -> int:
    """plist 是否存在、launchctl print 的关键状态、日志最后 20 行、状态文件内容。已加载退出码 0，否则 1。"""
    target, log = plist_path(home), log_path(home)
    print(f"plist：{target}（{'存在' if target.exists() else '不存在'}）")
    code, out = launchctl(["print", f"gui/{uid}/{LABEL}"])
    if code == 0:
        print("launchd：已加载")
        found = {}
        for line in out.splitlines():
            key, sep, _ = line.strip().partition(" = ")
            if sep and key in STATUS_KEYS and key not in found:
                found[key] = line.strip()
        for key in STATUS_KEYS:
            if key in found:
                print(f"  {found[key]}")
    else:
        print(f"launchd：未加载（{out}）")
    if log.exists():
        print(f"\n日志 {log} 最后 {TAIL_LINES} 行：")
        for line in _tail(log, TAIL_LINES):
            print(f"  {line}")
    else:
        print(f"\n日志：{log}（不存在）")
    if state_path.exists():
        print(f"\n状态文件 {state_path}：")
        print(state_path.read_text(encoding="utf-8", errors="replace").rstrip())
    else:
        print(f"\n状态文件：{state_path}（不存在，还没有推送过）")
    return 0 if code == 0 else 1
