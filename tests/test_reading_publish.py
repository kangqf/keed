"""精读写 data 分支的一致性：每个 issue 独立运行、互相不排队时，靠
“拉取 → rebase → 在最新内容上重新生成待读列表 → 提交 → 推送”的重试循环保证最后的待读列表完整。

接缝仍是 handle_issue；git 远端用假的实现（文件快照 + 非快进拒绝），不依赖真实 git。
另有一个用本地裸仓库验证真实 DataRepo（gh.GitRepo）的测试（没有 git 时跳过）。
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from crawler.reading import DataRepo, handle_issue

from conftest import FakeHTTP, bj, read_json
from test_reading import FEED, FakeGitHub, crawl, issue

POST_1 = "https://blog-a.example.com/p/fuzzing-the-kernel"
POST_2 = "https://blog-a.example.com/p/hypervisor-escape"
LONG = "<p>" + "A long enough article body for the feed full-text path. " * 12 + "</p>"


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def restore(root: Path, files: dict[str, bytes]) -> None:
    if root.exists():
        shutil.rmtree(root)
    for rel, b in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b)


class FakeRemote:
    """远端 data 分支：只保存最新快照；推送时如果远端已经前进（非快进）就拒绝。"""

    def __init__(self, files: dict[str, bytes]):
        self.head = dict(files)
        self.version = 0
        self.before_push = None   # 测试用：在某次推送检查之前插入另一个运行

    def clone(self, workdir: Path) -> "FakeClone":
        restore(workdir, self.head)
        return FakeClone(self, workdir)


class FakeClone:
    """一个 data 分支检出。save = git add -A && commit；sync = fetch + rebase（冲突时以本地提交为准，
    对应 git rebase -X theirs）；push 非快进返回 False。"""

    def __init__(self, remote: FakeRemote, workdir: Path):
        self.remote, self.dir = remote, workdir
        self.base, self.base_version = dict(remote.head), remote.version
        self.local: dict[str, bytes | None] = {}   # 尚未推送的本地提交（路径 → 内容，None 表示删除）
        self.pushes = 0

    def save(self, message: str) -> None:
        cur = snapshot(self.dir)
        committed = {**self.base, **{k: v for k, v in self.local.items() if v is not None}}
        for k in [k for k, v in self.local.items() if v is None]:
            committed.pop(k, None)
        for k in set(cur) | set(committed):
            if cur.get(k) != committed.get(k):
                self.local[k] = cur.get(k)

    def sync(self) -> None:
        self.base, self.base_version = dict(self.remote.head), self.remote.version
        files = dict(self.base)
        for k, v in self.local.items():
            if v is None:
                files.pop(k, None)
            else:
                files[k] = v
        restore(self.dir, files)

    def push(self) -> bool:
        self.pushes += 1
        if self.remote.before_push:
            hook, self.remote.before_push = self.remote.before_push, None
            hook()
        if self.remote.version != self.base_version:
            return False
        if self.local:
            self.remote.head = snapshot(self.dir)
            self.remote.version += 1
        self.base, self.base_version, self.local = dict(self.remote.head), self.remote.version, {}
        return True

    def wait(self, attempt: int) -> None:
        pass


def two_articles(env):
    cfg, data, http, items = crawl(env, [
        {"title": "Fuzzing the kernel network stack", "link": POST_1, "pub": bj(2026, 12, 27, 18, 30),
         "desc": "x", "content": LONG},
        {"title": "Hypervisor escape write-up", "link": POST_2, "pub": bj(2026, 12, 27, 19, 0),
         "desc": "y", "content": LONG},
    ])
    ids = {it["title"]: it["id"] for it in items}
    return cfg, data, http, ids["Fuzzing the kernel network stack"], ids["Hypervisor escape write-up"]


def test_two_issues_writing_alternately_both_end_up_in_reading_list(env, tmp_path):
    cfg, data, http, id1, id2 = two_articles(env)
    gh = FakeGitHub([issue(41, f"read: {id1}", created_at="2026-12-28T02:00:00Z"),
                     issue(42, f"read: {id2}", created_at="2026-12-28T02:01:00Z")])
    remote = FakeRemote(snapshot(data))
    a = remote.clone(tmp_path / "run-41")
    b = remote.clone(tmp_path / "run-42")   # 两个运行几乎同时检出同一个版本

    # #41 已经写好全文、正要推送时，#42 的运行从头到尾跑完并先推送成功
    remote.before_push = lambda: handle_issue(b.dir, cfg, 42, gh=gh, getter=http, page_getter=FakeHTTP(),
                                              now=bj(2026, 12, 28, 10, 6), repo=b)
    handle_issue(a.dir, cfg, 41, gh=gh, getter=http, page_getter=FakeHTTP(), now=bj(2026, 12, 28, 10, 7), repo=a)

    final = Path(tmp_path / "final")
    restore(final, remote.head)
    reading = read_json(final / "docs" / "reading.json")
    assert sorted((it["id"], it["issue"]) for it in reading["items"]) == sorted([(id1, 41), (id2, 42)])
    assert (final / "docs" / "a" / f"{id1}.json").exists() and (final / "docs" / "a" / f"{id2}.json").exists()
    page = (final / "docs" / "reading.html").read_text(encoding="utf-8")
    assert "Fuzzing the kernel network stack" in page and "Hypervisor escape write-up" in page
    assert b.pushes == 1 and a.pushes == 2   # #41 第一次被拒绝，重试一次成功


def test_reading_list_comes_from_api_and_branch_files_not_from_this_run(env, tmp_path):
    """#42 在别的运行里被关闭：本次运行处理 #41 时，最后推送的列表里不应再有 #42。"""
    cfg, data, http, id1, id2 = two_articles(env)
    gh = FakeGitHub([issue(41, f"read: {id1}"), issue(42, f"read: {id2}")])
    remote = FakeRemote(snapshot(data))
    b = remote.clone(tmp_path / "run-42")
    handle_issue(b.dir, cfg, 42, gh=gh, getter=http, page_getter=FakeHTTP(), now=bj(2026, 12, 28, 10, 0), repo=b)
    a = remote.clone(tmp_path / "run-41")

    def close_42_elsewhere():
        gh.close(42, "2026-12-29T00:30:00Z")
        c = remote.clone(tmp_path / "run-42-closed")
        handle_issue(c.dir, cfg, 42, gh=gh, getter=http, page_getter=FakeHTTP(), now=bj(2026, 12, 28, 10, 8), repo=c)

    remote.before_push = close_42_elsewhere
    handle_issue(a.dir, cfg, 41, gh=gh, getter=http, page_getter=FakeHTTP(), now=bj(2026, 12, 28, 10, 9), repo=a)

    final = tmp_path / "final"
    restore(final, remote.head)
    assert [it["issue"] for it in read_json(final / "docs" / "reading.json")["items"]] == [41]
    assert (final / "docs" / "a" / f"{id2}.json").exists()   # 全文保留
    # 已读列表和待读列表在同一次重建、同一个提交里生成：#42 出现在已读里
    assert [(it["issue"], it["closed"]) for it in read_json(final / "docs" / "done.json")["items"]] == [(42, "12-29 08:30")]


def test_gives_up_after_limited_retries_when_push_keeps_being_rejected(env, tmp_path):
    cfg, data, http, id1, _ = two_articles(env)
    gh = FakeGitHub([issue(41, f"read: {id1}")])
    remote = FakeRemote(snapshot(data))
    a = remote.clone(tmp_path / "run-41")

    def always_moving():
        remote.version += 1
        remote.before_push = always_moving

    remote.before_push = always_moving
    with pytest.raises(RuntimeError, match="推送"):
        handle_issue(a.dir, cfg, 41, gh=gh, getter=http, page_getter=FakeHTTP(), now=bj(2026, 12, 28, 10, 7), repo=a)
    assert 2 <= a.pushes <= 10


# ---------------------------------------------------------------- 真实 git 适配器（本地裸仓库）

def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.mark.skipif(shutil.which("git") is None, reason="没有 git")
def test_git_repo_adapter_rebases_onto_newer_remote_and_regenerates(env, tmp_path):
    cfg, data, http, id1, id2 = two_articles(env)
    gh = FakeGitHub([issue(41, f"read: {id1}"), issue(42, f"read: {id2}")])
    bare = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "data", str(bare))
    seed = tmp_path / "seed"
    shutil.copytree(data, seed)
    for args in (["init", "-q", "-b", "data"], ["add", "-A"]):
        git(seed, *args)
    git(seed, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "-m", "seed")
    git(seed, "push", "-q", str(bare), "data")

    def clone(name: str) -> Path:
        d = tmp_path / name
        git(tmp_path, "clone", "-q", "--depth", "1", "-b", "data", f"file://{bare}", str(d))
        git(d, "config", "user.name", "t")
        git(d, "config", "user.email", "t@e")
        return d

    a, b = clone("run-41"), clone("run-42")
    # 两个运行检出同一版本；#42 先推送（它也改了 reading.json / reading.html），#41 之后才推送
    handle_issue(b, cfg, 42, gh=gh, getter=http, page_getter=FakeHTTP(), now=bj(2026, 12, 28, 10, 6), repo=DataRepo(b))
    handle_issue(a, cfg, 41, gh=gh, getter=http, page_getter=FakeHTTP(), now=bj(2026, 12, 28, 10, 7), repo=DataRepo(a))

    final = clone("final")
    reading = read_json(final / "docs" / "reading.json")
    assert sorted(it["issue"] for it in reading["items"]) == [41, 42]
    assert (final / "docs" / "a" / f"{id1}.json").exists() and (final / "docs" / "a" / f"{id2}.json").exists()
    assert git(a, "status", "--porcelain") == ""
