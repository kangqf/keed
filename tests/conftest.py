"""抓取端测试接缝：每日运行入口 run_daily，注入假的 HTTP 获取函数和固定时间。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from crawler.config import load_config

BJ = timezone(timedelta(hours=8))


def bj(y, m, d, hh=7, mm=30) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=BJ)


def rss(title: str, entries: list[dict]) -> bytes:
    """生成 RSS 2.0（字段与真实 WordPress/常见博客 feed 一致：pubDate 为 RFC 822）。"""
    items = []
    for e in entries:
        parts = [f"<title>{escape(e['title'])}</title>", f"<link>{escape(e['link'])}</link>"]
        if e.get("pub") is not None:
            parts.append(f"<pubDate>{format_datetime(e['pub'])}</pubDate>")
        if e.get("desc"):
            parts.append(f"<description>{escape(e['desc'])}</description>")
        items.append("<item>" + "".join(parts) + "</item>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f"<title>{escape(title)}</title><link>https://example.com/</link><description>x</description>"
        + "".join(items)
        + "</channel></rss>"
    ).encode("utf-8")


class FakeHTTP:
    """按 URL 返回 fixture；未登记的 URL 抛出与 requests 相同类型的 HTTPError。"""

    def __init__(self, routes: dict[str, bytes] | None = None):
        self.routes = dict(routes or {})
        self.calls: list[str] = []

    def __call__(self, url: str, cfg: dict) -> bytes:
        import requests

        self.calls.append(url)
        if url not in self.routes:
            raise requests.HTTPError(f"404 Client Error: Not Found for url: {url}")
        return self.routes[url]


def write_opml(path: Path, feeds: list[tuple[str, str, str]]) -> None:
    """feeds: [(group, title, xmlUrl)]，group 为空表示不分组。"""
    by_group: dict[str, list[str]] = {}
    for group, title, url in feeds:
        line = f'<outline type="rss" text="{escape(title)}" title="{escape(title)}" xmlUrl="{escape(url)}"/>'
        by_group.setdefault(group, []).append(line)
    body = []
    for group, lines in by_group.items():
        if group:
            body.append(f'<outline text="{escape(group)}" title="{escape(group)}">' + "".join(lines) + "</outline>")
        else:
            body.extend(lines)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?><opml version="2.0"><head><title>t</title></head><body>'
        + "".join(body) + "</body></opml>",
        encoding="utf-8",
    )


@pytest.fixture
def env(tmp_path):
    """返回 (cfg, data_dir, set_feeds)。cfg 基于仓库里的 keed.yml，只把订阅源换成临时 OPML。"""
    root = tmp_path / "repo"
    data = tmp_path / "data"
    cfg = load_config()
    cfg["_root"] = str(root)
    cfg["sources"] = [{"name": "CustomRSS", "file": "config/rss/CustomRSS.opml"}]
    cfg["fetch"]["workers"] = 4

    def set_feeds(feeds):
        write_opml(root / "config/rss/CustomRSS.opml", feeds)

    return cfg, data, set_feeds


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class FakeImages:
    """图片下载的假实现，签名同 crawler.fetch.http_get_image：(url, cfg, headers, max_bytes) → (Content-Type, 原始字节)。
    记录每次请求的 URL、请求头和 max_bytes；未登记的 URL 抛出与 requests 相同类型的 HTTPError（真实实现 raise_for_status）。"""

    def __init__(self, routes: dict[str, tuple[str, bytes]] | None = None):
        self.routes = dict(routes or {})
        self.calls: list[tuple[str, dict]] = []
        self.max_bytes: list[int] = []

    def __call__(self, url: str, cfg: dict, headers: dict, max_bytes: int) -> tuple[str, bytes]:
        import requests

        self.calls.append((url, dict(headers)))
        self.max_bytes.append(max_bytes)
        if url not in self.routes:
            resp = requests.Response()
            resp.status_code, resp.url, resp.reason = 404, url, "Not Found"
            raise requests.HTTPError(f"404 Client Error: Not Found for url: {url}", response=resp)
        return self.routes[url]

    @property
    def urls(self) -> list[str]:
        return [u for u, _ in self.calls]


def make_image(w: int, h: int, fmt: str = "PNG", mode: str = "RGB", frames: int = 1) -> bytes:
    """用 Pillow 生成测试图片：彩色渐变 + 几块实色，像素值远多于 16 级（用来验证灰度量化）。"""
    import io

    from PIL import Image, ImageDraw

    imgs = []
    for f in range(frames):
        img = Image.new("RGB", (w, h))
        px = img.load()
        for y in range(h):
            for x in range(w):
                px[x, y] = ((x * 255) // max(w - 1, 1), (y * 255) // max(h - 1, 1), (f * 97) % 256)
        d = ImageDraw.Draw(img)
        d.rectangle([w // 8, h // 8, w // 3, h // 3], fill=(255, 255, 255) if f == 0 else (0, 0, 0))
        d.ellipse([w // 2, h // 2, w - 4, h - 4], fill=(30, 60, 200))
        if mode == "RGBA":
            img = img.convert("RGBA")
            img.putalpha(Image.new("L", (w, h), 0).point(lambda _: 0))  # 全透明
            d = ImageDraw.Draw(img)
            d.rectangle([0, 0, w // 2, h // 2], fill=(0, 0, 0, 255))   # 左上角不透明黑块
        imgs.append(img)
    buf = io.BytesIO()
    if fmt == "GIF" and frames > 1:
        imgs[0].save(buf, "GIF", save_all=True, append_images=imgs[1:], duration=100, loop=0)
    else:
        imgs[0].save(buf, fmt)
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _no_real_image_download(monkeypatch):
    """没有显式传 image_getter 的测试不能碰真网络：默认的图片下载一律 404。"""
    import crawler.reading as reading

    if hasattr(reading, "http_get_image"):
        monkeypatch.setattr(reading, "http_get_image", FakeImages())
