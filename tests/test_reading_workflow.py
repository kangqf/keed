"""精读工作流的静态约束：不把事件文本插进 shell、owner/前缀双重检查、按 issue 独立并发组、推送由 Python 重试循环完成。"""
from __future__ import annotations

from pathlib import Path

import yaml

WF = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name: str) -> dict:
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


def test_reading_workflow_never_interpolates_expressions_into_shell():
    wf = load("reading.yml")
    steps = [s for job in wf["jobs"].values() for s in job["steps"]]
    runs = [s["run"] for s in steps if "run" in s]
    assert runs and all("${{" not in r for r in runs)
    # 传进环境变量的只有 issue 编号（事件里的或手动填的）和 token
    for s in steps:
        for v in (s.get("env") or {}).values():
            assert v in ("${{ github.event.issue.number || inputs.issue }}", "${{ secrets.GITHUB_TOKEN }}")


def test_reading_workflow_triggers_and_filters_owner():
    wf = load("reading.yml")
    on = wf[True]  # PyYAML 把 on 解析成 True
    assert sorted(on["issues"]["types"]) == ["closed", "opened", "reopened"]
    # 手动触发可以填 issue 编号重试（补地址之后），不填就重建待读和已读列表
    assert on["workflow_dispatch"]["inputs"]["issue"]["required"] is False
    job = next(iter(wf["jobs"].values()))
    assert "github.event.issue.user.login == 'kangqf'" in job["if"]
    assert "startsWith(github.event.issue.title, 'read:')" in job["if"]
    assert wf["permissions"] == {"contents": "write", "issues": "write"}


def test_reading_runs_use_per_issue_concurrency_group_not_shared_with_daily():
    """并发组里最多一个排队的运行，新的会取消旧的；精读和每日抓取共用一个组时，连开几个 issue 会被取消。"""
    reading, daily = load("reading.yml")["concurrency"], load("daily.yml")["concurrency"]
    assert reading["group"] != daily["group"]
    assert "github.event.issue.number" in reading["group"] and "inputs.issue" in reading["group"]
    assert reading["cancel-in-progress"] is False


def test_reading_pushes_via_python_retry_loop_not_shell():
    wf = load("reading.yml")
    runs = [s["run"] for job in wf["jobs"].values() for s in job["steps"] if "run" in s]
    py = [r for r in runs if "python -m crawler" in r]
    assert py and all("--push" in r for r in py)
    assert not any("git push" in r or "git commit" in r for r in runs)
