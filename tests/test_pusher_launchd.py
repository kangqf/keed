"""推送端本机部署（install / uninstall / status）与日志截断。

接缝仍是推送入口 pusher.cli.main，额外注入：
  launchctl=  假的 launchctl（记录参数，按预设返回 (退出码, 输出)），测试里绝不调用真的 launchctl
  home=       用户目录（LaunchAgents、日志都在它下面）
  python= / repo_root= / uid=  plist 里的解释器、工作目录和 gui/<uid> 域
沙箱是 Linux，没有 plutil，用 plistlib 读回生成的 plist 校验。
"""
from __future__ import annotations

import plistlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pusher.cli import main

LABEL = "io.github.kangqf.keed.pusher"
UID = 501
WEBHOOK_ENV = "KEED_SEATALK_WEBHOOK=https://hook.example/webhook/group/SECRET-TOKEN\n"


class FakeLaunchctl:
    """记录每次调用的参数。replies: {子命令: (退出码, 输出)}，没登记的子命令返回 (0, "")。"""

    def __init__(self, replies=None):
        self.calls: list[list[str]] = []
        self.replies = dict(replies or {})

    def __call__(self, args: list[str]):
        self.calls.append(list(args))
        return self.replies.get(args[0], (0, ""))

    @property
    def subcommands(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def mac(tmp_path):
    """mac(argv, env_text=..., launchctl=...) -> (退出码, launchctl)。"""
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "code" / "keed"
    repo.mkdir(parents=True)
    env_file = home / ".config" / "keed" / "keed.env"
    state = home / ".config" / "keed" / "state.json"

    def _mac(argv, env_text=WEBHOOK_ENV, launchctl=None):
        if env_text is not None:
            env_file.parent.mkdir(parents=True, exist_ok=True)
            env_file.write_text(env_text, encoding="utf-8")
            env_file.chmod(0o600)
        lc = launchctl or FakeLaunchctl()
        code = main(argv, launchctl=lc, home=home, python="/opt/homebrew/bin/python3", repo_root=repo,
                    uid=UID, state_path=state, environ={"KEED_ENV": str(env_file)})
        return code, lc

    _mac.home = home
    _mac.repo = repo
    _mac.env_file = env_file
    _mac.state = state
    _mac.plist = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    _mac.log = home / "Library" / "Logs" / "keed" / "pusher.log"
    return _mac


def test_install_writes_launch_agent_plist_with_all_key_fields(mac):
    code, _ = mac(["install"])
    assert code == 0
    with mac.plist.open("rb") as f:
        pl = plistlib.load(f)
    log = str(mac.home / "Library/Logs/keed/pusher.log")
    assert pl == {
        "Label": "io.github.kangqf.keed.pusher",
        "ProgramArguments": ["/opt/homebrew/bin/python3", "-m", "pusher", "run"],
        "WorkingDirectory": str(mac.repo),
        "StartInterval": 900,
        "RunAtLoad": True,
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "EnvironmentVariables": {"KEED_ENV": str(mac.env_file)},
    }
    assert "SECRET-TOKEN" not in mac.plist.read_text(encoding="utf-8")
    assert mac.log.parent.is_dir()


# 没加载过时 launchctl bootout 的真实输出（macOS 14/15）
NOT_LOADED = (113, "Boot-out failed: 113: Could not find specified service")


def test_install_boots_out_old_job_then_loads_new_plist_and_is_idempotent(mac):
    seen_at_bootstrap = []

    class Lc(FakeLaunchctl):
        def __call__(self, args):
            if args[0] == "bootstrap":
                seen_at_bootstrap.append(Path(args[2]).read_bytes())
            return super().__call__(args)

    first = Lc({"bootout": NOT_LOADED})
    code1, _ = mac(["install"], launchctl=first)
    second = Lc()
    code2, _ = mac(["install"], launchctl=second)

    assert (code1, code2) == (0, 0)
    expected = [
        ["bootout", f"gui/{UID}/{LABEL}"],
        ["enable", f"gui/{UID}/{LABEL}"],
        ["bootstrap", f"gui/{UID}", str(mac.plist)],
    ]
    assert first.calls == expected
    assert second.calls == expected
    # bootstrap 时 plist 已经写好；两次生成的内容一致，LaunchAgents 里只有这一个文件
    assert seen_at_bootstrap[0] == seen_at_bootstrap[1] == mac.plist.read_bytes()
    assert [p.name for p in mac.plist.parent.iterdir()] == [f"{LABEL}.plist"]


def test_install_reports_failure_when_bootstrap_fails(mac, capsys):
    code, _ = mac(["install"], launchctl=FakeLaunchctl({"bootstrap": (5, "Bootstrap failed: 5: Input/output error")}))
    err = capsys.readouterr().err
    assert code == 1
    assert "Bootstrap failed: 5: Input/output error" in err


@pytest.mark.parametrize("env_text", [None, "KEED_SITE=https://kangqingfei.cn/keed\n", "KEED_SEATALK_WEBHOOK=\n"],
                         ids=["env 文件不存在", "没有 webhook", "webhook 为空"])
def test_install_without_webhook_prints_template_and_loads_nothing(mac, capsys, env_text):
    code, lc = mac(["install"], env_text=env_text)
    err = capsys.readouterr().err
    assert code == 2
    assert lc.calls == []
    assert not mac.plist.exists()
    assert str(mac.env_file) in err
    for line in ("KEED_SEATALK_WEBHOOK=https://openapi.seatalk.io/webhook/group/<token>",
                 "KEED_SITE=https://kangqingfei.cn/keed", "KEED_REPO=kangqf/keed",
                 "KEED_FORMAT=markdown", "KEED_PER_CAT=5", f"chmod 600 {mac.env_file}"):
        assert line in err


def test_env_template_has_a_single_source():
    """README 不再抄一份 env 模板，只说明由 install 输出（模板只定义在 launchd.ENV_TEMPLATE）。"""
    from pusher.launchd import ENV_TEMPLATE

    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    for line in ENV_TEMPLATE.splitlines():
        assert line not in readme, line
    assert "python3 -m pusher install" in readme and "ENV_TEMPLATE" in readme


def test_install_warns_when_env_file_readable_by_others(mac, capsys):
    mac.env_file.parent.mkdir(parents=True)
    mac.env_file.write_text(WEBHOOK_ENV, encoding="utf-8")
    mac.env_file.chmod(0o644)
    code = main(["install"], launchctl=FakeLaunchctl(), home=mac.home, python="/usr/bin/python3",
                repo_root=mac.repo, uid=UID, environ={"KEED_ENV": str(mac.env_file)})
    err = capsys.readouterr().err
    assert code == 0
    assert f"chmod 600 {mac.env_file}" in err
    assert "SECRET-TOKEN" not in err


def test_uninstall_boots_out_and_removes_plist_but_keeps_env_state_and_log(mac):
    mac(["install"])
    mac.state.write_text('{"last_pushed": "2026-12-25"}\n', encoding="utf-8")
    mac.log.write_text("旧日志\n", encoding="utf-8")
    code, lc = mac(["uninstall"])
    assert code == 0
    assert lc.calls == [["bootout", f"gui/{UID}/{LABEL}"]]
    assert not mac.plist.exists()
    assert mac.env_file.exists() and mac.state.exists() and mac.log.exists()


def test_uninstall_twice_is_harmless(mac):
    mac(["uninstall"], launchctl=FakeLaunchctl({"bootout": NOT_LOADED}))
    code, _ = mac(["uninstall"], launchctl=FakeLaunchctl({"bootout": NOT_LOADED}))
    assert code == 0
    assert not mac.plist.exists()


# launchctl print gui/<uid>/<label> 的输出（按 macOS 14 的格式截取，省略了无关的段落）
PRINT_LOADED = (0, f"""gui/{UID}/{LABEL} = {{
	active count = 0
	path = /Users/me/Library/LaunchAgents/{LABEL}.plist
	type = LaunchAgent
	state = not running

	program = /opt/homebrew/bin/python3
	arguments = {{
		/opt/homebrew/bin/python3
		-m
		pusher
		run
	}}

	working directory = /Users/me/code/keed

	stdout path = /Users/me/Library/Logs/keed/pusher.log
	stderr path = /Users/me/Library/Logs/keed/pusher.log
	environment = {{
		KEED_ENV => /Users/me/.config/keed/keed.env
		XPC_SERVICE_NAME => {LABEL}
	}}

	domain = gui/{UID} [100005]
	minimum runtime = 10
	exit timeout = 5
	runs = 3
	last exit code = 0

	run interval = 900 seconds
	properties = runatload | inferred program
}}
""")
PRINT_NOT_LOADED = (113, f'Could not find service "{LABEL}" in domain for user gui: {UID}')


def test_status_shows_plist_launchctl_state_log_tail_and_state_file(mac, capsys):
    mac(["install"])
    mac.log.write_text("".join(f"日志第 {i} 行\n" for i in range(1, 26)), encoding="utf-8")
    mac.state.write_text('{"last_pushed": "2026-12-25", "last_reminded": "2026-12-25"}\n', encoding="utf-8")
    capsys.readouterr()
    code, lc = mac(["status"], launchctl=FakeLaunchctl({"print": PRINT_LOADED}))
    out = capsys.readouterr().out
    assert code == 0
    assert lc.calls == [["print", f"gui/{UID}/{LABEL}"]]
    assert f"{mac.plist}（存在）" in out
    for line in ("state = not running", "runs = 3", "last exit code = 0", "run interval = 900 seconds"):
        assert line in out
    assert "XPC_SERVICE_NAME" not in out
    assert "日志第 6 行" in out and "日志第 25 行" in out
    assert "日志第 5 行\n" not in out
    assert '"last_pushed": "2026-12-25"' in out


def test_status_when_not_installed_says_so_and_exits_nonzero(mac, capsys):
    code, _ = mac(["status"], launchctl=FakeLaunchctl({"print": PRINT_NOT_LOADED}))
    out = capsys.readouterr().out
    assert code == 1
    assert f"{mac.plist}（不存在）" in out
    assert "未加载" in out
    assert f"{mac.log}（不存在）" in out
    assert f"{mac.state}（不存在" in out


SATURDAY = datetime(2026, 12, 26, 10, 0, tzinfo=timezone(timedelta(hours=8)))


def run_on_saturday(mac):
    """周六的 run 不读站点也不发送，只用来观察 run 开始时对日志的处理。"""
    mac.env_file.parent.mkdir(parents=True, exist_ok=True)
    mac.env_file.write_text(WEBHOOK_ENV, encoding="utf-8")
    return main(["run"], now=SATURDAY, home=mac.home, state_path=mac.state,
                fetch_json=lambda url: pytest.fail(f"不该读站点：{url}"),
                send=lambda *a: pytest.fail("不该发送"), environ={"KEED_ENV": str(mac.env_file)})


def test_run_truncates_log_over_1mb_to_last_200kb_at_line_boundary(mac):
    mac.log.parent.mkdir(parents=True)
    lines = [f"{i:07d} 运行日志 run 输出\n".encode("utf-8") for i in range(60000)]
    data = b"".join(lines)
    assert len(data) > 1024 * 1024
    mac.log.write_bytes(data)

    assert run_on_saturday(mac) == 0
    kept = mac.log.read_bytes()
    assert 200 * 1024 - len(lines[0]) <= len(kept) <= 200 * 1024
    assert data.endswith(kept)
    assert kept.startswith(b"00") and kept.decode("utf-8")  # 从整行开始，没有截断半个汉字


def test_run_leaves_log_under_1mb_untouched(mac):
    mac.log.parent.mkdir(parents=True)
    data = b"x" * (1024 * 1024 - 1) + b"\n"
    mac.log.write_bytes(data)
    assert run_on_saturday(mac) == 0
    assert mac.log.read_bytes() == data


def test_run_without_log_file_still_runs_and_stamps_time(mac, capsys):
    assert run_on_saturday(mac) == 0
    assert not mac.log.exists()
    assert "[2026-12-26 10:00] run" in capsys.readouterr().out
