"""精读图片 → 墨水屏灰度 PNG（票 13）。

to_png(原始字节) → (PNG 字节, 宽, 高)：GIF 等多帧图只取第一帧；透明部分垫白底；转灰度；
宽度超过 1000 等比缩到 1000；量化成 16 级灰（不抖动，截图里的文字更干净）；
输出 4 位调色板 PNG（调色板是 16 级灰 0,17,…,255），optimize=True。
"""
from __future__ import annotations

import io

from PIL import Image

MAX_WIDTH = 1000
LEVELS = 16
MAX_PIXELS = 40_000_000          # 解码前按头部尺寸拒绝（防解压炸弹）
_LUT = [(v * (LEVELS - 1) + 127) // 255 for v in range(256)]          # 0..255 → 0..15
_PALETTE = [c for i in range(LEVELS) for c in (i * 17,) * 3]          # 0..15 → 0,17,…,255 灰


class ImageError(ValueError):
    pass


def to_png(raw: bytes) -> tuple[bytes, int, int]:
    try:
        img = Image.open(io.BytesIO(raw))
    except Exception as e:  # noqa: BLE001
        raise ImageError("无法识别的图片格式") from e
    if img.width * img.height > MAX_PIXELS:
        raise ImageError(f"图片尺寸过大（{img.width}x{img.height}）")
    try:
        img.seek(0)
        img.load()
        if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info) \
                or (img.mode in ("L", "RGB") and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            img = Image.alpha_composite(bg, rgba)
        gray = img.convert("L")
    except Exception as e:  # noqa: BLE001
        raise ImageError(f"图片解码失败（{type(e).__name__}）") from e
    if gray.width > MAX_WIDTH:
        h = max(1, (gray.height * MAX_WIDTH * 2 + gray.width) // (gray.width * 2))   # 四舍五入
        gray = gray.resize((MAX_WIDTH, h), Image.LANCZOS)
    q = Image.frombytes("P", gray.size, gray.point(_LUT).tobytes())
    q.putpalette(_PALETTE)
    buf = io.BytesIO()
    q.save(buf, "PNG", optimize=True, bits=4)
    return buf.getvalue(), q.width, q.height
