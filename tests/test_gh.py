"""crawler/gh.py 里真实 GitHubClient 的标签接口：用假的 requests 会话按 GitHub REST 的行为回应。"""
from __future__ import annotations

import requests

from crawler.gh import GitHubClient


class FakeSession(requests.Session):
    """记录请求；DELETE 不存在的标签时按 GitHub 返回 404 {"message": "Label does not exist"}。"""

    def __init__(self, labels: set[str]):
        super().__init__()
        self.labels, self.calls = set(labels), []

    def request(self, method, url, **kw):
        self.calls.append((method, url.split("/repos/kangqf/keed", 1)[1], kw.get("json")))
        r = requests.Response()
        r.status_code, r.url = 200, url
        if method == "POST" and url.endswith("/labels"):
            self.labels |= set(kw["json"]["labels"])
        elif method == "DELETE":
            name = url.rsplit("/", 1)[1]
            if name not in self.labels:
                r.status_code, r.reason = 404, "Not Found"
            self.labels.discard(name)
        r._content = b"[]"
        return r


def test_add_and_remove_label_and_missing_label_removal_is_not_an_error():
    s = FakeSession({"feed"})
    gh = GitHubClient("kangqf/keed", "t", session=s)
    gh.add_label(7, "undone")
    gh.remove_label(7, "undone")
    gh.remove_label(7, "undone")          # 已经没有了：404 不抛异常
    assert s.calls[0] == ("POST", "/issues/7/labels", {"labels": ["undone"]})
    assert [c[:2] for c in s.calls[1:]] == [("DELETE", "/issues/7/labels/undone")] * 2
    assert s.labels == {"feed"}
