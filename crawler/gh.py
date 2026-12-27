"""issue 驱动的工作流共用的部分（精读 reading.py、订阅源命令 feedcmd.py）：

- GitHubClient：GitHub REST API 的最小封装（读 issue、评论、改标题、关闭、加减标签、列 read issue）
- is_owner_command：只处理 owner 创建、标题以指定前缀开头的 issue（不含 PR）
- GitRepo：一个分支检出目录的 git 操作（拉取后 rebase 或直接对齐远端、提交、推送）
- publish_with_retry：「拉取 → 对齐或 rebase → 重新生成或应用 → 提交 → 推送」的重试骨架
"""
from __future__ import annotations

import os
import random
import subprocess
import time
from pathlib import Path
from typing import Callable, TypeVar

import requests

from .site import READ_PREFIX

T = TypeVar("T")
PUBLISH_ATTEMPTS = 5


# ---------------------------------------------------------------- GitHub 客户端

class GitHubClient:
    """GitHub REST API 的最小封装（requests）。token 来自环境变量 GITHUB_TOKEN。"""

    API = "https://api.github.com"

    def __init__(self, repo: str, token: str, session: requests.Session | None = None):
        self.repo = repo
        self.s = session or requests.Session()
        self.s.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "keed",
        })

    @classmethod
    def from_env(cls, repo: str) -> "GitHubClient":
        token = os.environ.get("GITHUB_TOKEN", "")
        if not token:
            raise SystemExit("缺少环境变量 GITHUB_TOKEN")
        return cls(repo, token)

    def _req(self, method: str, path: str, ok: tuple[int, ...] = (), **kw):
        r = self.s.request(method, f"{self.API}/repos/{self.repo}{path}", timeout=20, **kw)
        if r.status_code not in ok:
            r.raise_for_status()
        return r

    def get_issue(self, number: int) -> dict:
        return self._req("GET", f"/issues/{number}").json()

    def comment(self, number: int, body: str) -> None:
        self._req("POST", f"/issues/{number}/comments", json={"body": body})

    def set_title(self, number: int, title: str) -> None:
        self._req("PATCH", f"/issues/{number}", json={"title": title})

    def close_issue(self, number: int) -> None:
        self._req("PATCH", f"/issues/{number}", json={"state": "closed", "state_reason": "completed"})

    def add_label(self, number: int, name: str) -> None:
        """POST /issues/{n}/labels：仓库里还没有这个标签时 GitHub 会自动建一个。"""
        self._req("POST", f"/issues/{number}/labels", json={"labels": [name]})

    def remove_label(self, number: int, name: str) -> None:
        """DELETE /issues/{n}/labels/{name}；issue 上本来就没有这个标签（404）不算错。"""
        from urllib.parse import quote

        self._req("DELETE", f"/issues/{number}/labels/{quote(name, safe='')}", ok=(404,))

    def list_open_read_issues(self, creator: str) -> list[dict]:
        """creator 创建的、打开的、标题以 read: 开头的 issue（不含 PR），按创建时间倒序。"""
        return self.list_issues("open", creator, READ_PREFIX)

    def list_closed_read_issues(self, creator: str) -> list[dict]:
        """creator 创建的、已关闭的、标题以 read: 开头的 issue（不含 PR），按创建时间倒序（不是关闭时间）。"""
        return self.list_issues("closed", creator, READ_PREFIX)

    def list_issues(self, state: str, creator: str, prefix: str) -> list[dict]:
        """GET /repos/{repo}/issues?state=..&creator=..，每页 100 条翻到最后一页；接口会混入 PR，这里排除。"""
        out: list[dict] = []
        page = 1
        while True:
            batch = self._req("GET", "/issues", params={
                "state": state, "creator": creator, "per_page": 100, "page": page,
                "sort": "created", "direction": "desc",
            }).json()
            for it in batch:
                if "pull_request" in it:
                    continue
                if (it.get("title") or "").startswith(prefix):
                    out.append(it)
            if len(batch) < 100:
                return out
            page += 1


def is_owner_command(issue: dict, owner: str, prefixes, ignore_case: bool = False) -> bool:
    """owner 创建、标题以 prefixes 之一开头、不是 PR 的 issue。工作流 if 条件里也检查一次（startsWith 不区分大小写）。"""
    login = ((issue.get("user") or {}).get("login") or "")
    title = (issue.get("title") or "").lstrip() if ignore_case else (issue.get("title") or "")
    if ignore_case:
        title, prefixes = title.lower(), [p.lower() for p in prefixes]
    return (bool(owner) and login == owner and "pull_request" not in issue
            and any(title.startswith(p) for p in prefixes))


def issue_labels(issue: dict) -> set[str]:
    """issue 上的标签名（REST 返回 [{name: ...}]，也接受纯字符串）。"""
    return {(x.get("name") if isinstance(x, dict) else str(x)) or "" for x in issue.get("labels") or []}


# ---------------------------------------------------------------- git

class GitRepo:
    """一个分支检出目录的 git 操作。推送凭据来自 actions/checkout 写入的配置。

    sync 有两种方式：
    - rebase=True（data 分支）：拉取后把本地提交 rebase 到远端最新版本（多个本地提交先压成一个），冲突时以本地为准；
    - rebase=False（main）：拉取后直接 reset --hard 到远端最新版本，丢掉上一次尝试的本地提交，随后重新应用。
    paths 不为空时 save 只提交这些文件（工作区里还可能检出了别的分支，例如 main 下面的 data/）。
    """

    def __init__(self, path: Path, branch: str, remote: str = "origin", rebase: bool = True,
                 paths: tuple[str, ...] | None = None):
        self.path, self.branch, self.remote, self.rebase, self.paths = Path(path), branch, remote, rebase, paths
        self._msg = f"{branch}: 更新"

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        r = subprocess.run(["git", *args], cwd=self.path, capture_output=True, text=True)
        if check and r.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} 失败：{r.stderr.strip()[:500]}")
        return r

    def save(self, message: str) -> None:
        """git add（全部或只加 paths）+ 有改动时 commit。"""
        self._msg = message
        if self.paths is None:
            self._git("add", "-A")
        else:
            present = [p for p in self.paths if (self.path / p).exists()
                       or self._git("ls-files", "--error-unmatch", p, check=False).returncode == 0]
            if present:
                self._git("add", "-A", "--", *present)
        if self._git("diff", "--cached", "--quiet", check=False).returncode != 0:
            self._git("commit", "-q", "-m", message)

    def sync(self) -> None:
        upstream = f"{self.remote}/{self.branch}"
        self._git("fetch", "-q", self.remote, f"+refs/heads/{self.branch}:refs/remotes/{upstream}")
        if not self.rebase:
            self._git("reset", "-q", "--hard", upstream)   # 只动已跟踪的文件；未跟踪的目录（data/）不受影响
            return
        base = self._git("merge-base", "HEAD", upstream).stdout.strip()
        if int(self._git("rev-list", "--count", f"{base}..HEAD").stdout.strip() or 0) > 1:
            # 之前的尝试留下了多个本地提交：压成一个再 rebase
            self._git("reset", "-q", "--soft", base)
            self._git("commit", "-q", "-m", self._msg)
        # -X theirs：rebase 里 theirs 指正在重放的本地提交。冲突只可能出在随后会重新生成的文件上，取哪一边都无所谓。
        r = self._git("rebase", "-q", "-X", "theirs", upstream, check=False)
        if r.returncode != 0:
            self._git("rebase", "--abort", check=False)
            raise RuntimeError(f"rebase 失败：{r.stderr.strip()[:500]}")

    def push(self) -> bool:
        r = self._git("push", "-q", self.remote, f"HEAD:refs/heads/{self.branch}", check=False)
        if r.returncode != 0:
            print(f"[!] git push：{r.stderr.strip()[:300]}")
        return r.returncode == 0

    def wait(self, attempt: int) -> None:
        time.sleep(attempt * 3 + random.uniform(0, 2))


def publish_with_retry(repo, step: Callable[[], tuple[str, T]], attempts: int = PUBLISH_ATTEMPTS) -> T:
    """「拉取 → 对齐或 rebase → 重新生成或应用 → 提交 → 推送」，推送被拒绝（远端有新提交）就重来，最多 attempts 次。

    step() 在 sync 之后的工作区上重新生成或应用改动，返回 (提交信息, 结果)；提交信息为空表示没有要提交的，直接返回结果。
    repo 是 GitRepo 或同接口（sync / save / push / wait）的对象。
    """
    branch = getattr(repo, "branch", "")
    for attempt in range(1, attempts + 1):
        repo.sync()
        message, result = step()
        if not message:
            return result
        repo.save(message)
        if repo.push():
            print(f"[+] 已推送 {branch} 分支（第 {attempt} 次尝试）：{message}")
            return result
        print(f"[!] 推送 {branch} 被拒绝（远端有新提交），第 {attempt} 次，稍后重试")
        if attempt < attempts:
            repo.wait(attempt)
    raise RuntimeError(f"推送 {branch} 分支失败：重试 {attempts} 次后远端仍在变化")
