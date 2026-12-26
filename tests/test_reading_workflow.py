"""精读工作流的静态约束：不把事件文本插进 shell、owner/前缀双重检查、与每日抓取共用并发组。"""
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
    # 传进环境变量的只有 issue 编号和 token
    for s in steps:
        for v in (s.get("env") or {}).values():
            assert v in ("${{ github.event.issue.number }}", "${{ secrets.GITHUB_TOKEN }}")


def test_reading_workflow_triggers_filters_owner_and_shares_data_concurrency_group():
    wf = load("reading.yml")
    on = wf[True]  # PyYAML 把 on 解析成 True
    assert sorted(on["issues"]["types"]) == ["closed", "opened", "reopened"]
    assert "workflow_dispatch" in on
    job = next(iter(wf["jobs"].values()))
    assert "github.event.issue.user.login == 'kangqf'" in job["if"]
    assert "startsWith(github.event.issue.title, 'read:')" in job["if"]
    assert wf["concurrency"] == load("daily.yml")["concurrency"]
    assert wf["concurrency"]["group"] == "keed-data"
    assert wf["permissions"] == {"contents": "write", "issues": "write"}
