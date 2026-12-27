"""订阅源命令工作流的静态约束：不把事件文本插进 shell、owner/前缀双重检查、按 issue 独立并发组、推送由 Python 重试循环完成。"""
from __future__ import annotations

from pathlib import Path

import yaml

from crawler.feedcmd import is_feed_issue

WF = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name: str) -> dict:
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


def steps():
    return [s for job in load("feed.yml")["jobs"].values() for s in job["steps"]]


def test_feed_workflow_never_interpolates_expressions_into_shell():
    runs = [s["run"] for s in steps() if "run" in s]
    assert runs and all("${{" not in r for r in runs)
    allowed = {"${{ github.event.issue.number || inputs.issue }}", "${{ secrets.GITHUB_TOKEN }}",
               "${{ github.event.action || 'opened' }}"}
    for s in steps():
        for v in (s.get("env") or {}).values():
            assert v in allowed


def test_feed_workflow_triggers_and_filters_owner_and_command_prefixes():
    wf = load("feed.yml")
    on = wf[True]  # PyYAML 把 on 解析成 True
    assert sorted(on["issues"]["types"]) == ["opened", "reopened"]
    assert "issue" in on["workflow_dispatch"]["inputs"]
    job = next(iter(wf["jobs"].values()))
    assert "github.event.issue.user.login == 'kangqf'" in job["if"]
    for p in ("feed+:", "feed-:", "group-:"):
        assert f"startsWith(github.event.issue.title, '{p}')" in job["if"]
    assert wf["permissions"] == {"contents": "write", "issues": "write"}


def test_python_checks_owner_and_prefix_too():
    def iss(title, login="kangqf"):
        return {"title": title, "user": {"login": login}}
    assert is_feed_issue(iss("feed+: https://x"), "kangqf")
    assert is_feed_issue(iss("Group-: A/B"), "kangqf")        # 和 Actions 的 startsWith 一样不区分大小写
    assert not is_feed_issue(iss("feed+: https://x", "someone"), "kangqf")
    assert not is_feed_issue(iss("read: abcdef012345"), "kangqf")
    assert not is_feed_issue({**iss("feed-: https://x"), "pull_request": {}}, "kangqf")


def test_feed_runs_use_per_issue_concurrency_group_not_shared_with_daily_or_reading():
    feed = load("feed.yml")["concurrency"]
    assert feed["group"] not in (load("daily.yml")["concurrency"]["group"], load("reading.yml")["concurrency"]["group"])
    assert "github.event.issue.number" in feed["group"] and "inputs.issue" in feed["group"]
    assert feed["cancel-in-progress"] is False


def test_feed_commits_as_actions_bot_and_pushes_via_python_retry_loop():
    runs = [s["run"] for s in steps() if "run" in s]
    assert any('git config user.name "github-actions[bot]"' in r for r in runs)
    py = [r for r in runs if "python -m crawler feed" in r]
    assert py and all("--push" in r for r in py)
    assert not any("git push" in r or "git commit" in r for r in runs)
    checkout = [s for s in steps() if s.get("uses", "").startswith("actions/checkout")]
    assert checkout[0]["with"]["ref"] == "main"


def _if_prefixes(name: str) -> set[str]:
    import re

    job = next(iter(load(name)["jobs"].values()))
    return set(re.findall(r"startsWith\(github\.event\.issue\.title, '([^']+)'\)", job["if"]))


def test_workflow_if_prefixes_match_the_single_python_definition():
    """命令前缀只在 crawler/site.py 定义一次；工作流 if 条件里的 startsWith 必须和它一致。"""
    from crawler.site import FEED_PREFIXES, READ_PREFIX

    assert _if_prefixes("feed.yml") == set(FEED_PREFIXES)
    assert _if_prefixes("reading.yml") == {READ_PREFIX}
