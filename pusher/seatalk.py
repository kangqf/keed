"""SeaTalk 群系统账号 webhook。发送函数签名：send(webhook, payload) -> (HTTP 状态码, 返回内容)。"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .formats import FORMATS


def payload(content: str, fmt: str) -> dict:
    return {"tag": "text", "text": {"content": content, "format": FORMATS[fmt].seatalk}}


def http_send(webhook: str, body: dict, timeout: float = 15) -> tuple[int, str]:
    req = urllib.request.Request(
        webhook, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "keed-pusher"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as e:
        return 0, f"{type(e).__name__}: {e}"


def is_success(status: int, text: str) -> bool:
    if status != 200:
        return False
    try:
        return json.loads(text).get("code") == 0
    except (ValueError, AttributeError):
        return False
