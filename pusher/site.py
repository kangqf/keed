"""读取 Pages 上的站点 JSON。读取函数签名：fetch_json(url) -> dict，HTTP 错误抛 urllib.error.HTTPError。"""
from __future__ import annotations

import json
import time
import urllib.request


def http_fetch_json(url: str, timeout: float = 20) -> dict:
    # 加时间戳参数绕过 Cloudflare / Pages 缓存
    sep = "&" if "?" in url else "?"
    req = urllib.request.Request(f"{url}{sep}t={int(time.time())}", headers={"User-Agent": "keed-pusher"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))
