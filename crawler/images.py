"""精读图片 → 墨水屏灰度 PNG（票 13）。

to_png(原始字节) → (PNG 字节, 宽, 高)：GIF 等多帧图只取第一帧；透明部分垫白底；转灰度；
等比缩小到宽不超过 MAX_WIDTH、高不超过 MAX_HEIGHT、总像素不超过 MAX_PIXELS；量化成 16 级灰
（不抖动，截图里的文字更干净）；输出 4 位调色板 PNG（调色板是 16 级灰 0,17,…,255），optimize=True。

MAX_HEIGHT / MAX_PIXELS 是 Kindle 端能解码的上限（kindle/src/keed_image.h 的 KEED_IMAGE_MAX_SIDE /
KEED_IMAGE_MAX_PIXELS），两边的取值统一在 spec「数据约定」里说明，tests/test_reading_images.py 校验两边一致。
"""
from __future__ import annotations

import io
import math

from PIL import Image

MAX_WIDTH = 1000
MAX_HEIGHT = 16384               # 单边上限（Kindle 端 KEED_IMAGE_MAX_SIDE）
MAX_PIXELS = 8_000_000           # 输出总像素上限（Kindle 端 KEED_IMAGE_MAX_PIXELS）
LEVELS = 16
MAX_INPUT_PIXELS = 40_000_000    # 解码前按头部尺寸拒绝（防解压炸弹）
_LUT = [(v * (LEVELS - 1) + 127) // 255 for v in range(256)]          # 0..255 → 0..15
_PALETTE = [c for i in range(LEVELS) for c in (i * 17,) * 3]          # 0..15 → 0,17,…,255 灰


class ImageError(ValueError):
    pass


def fit_size(w: int, h: int) -> tuple[int, int]:
    """等比缩小到宽 ≤ MAX_WIDTH、高 ≤ MAX_HEIGHT、宽×高 ≤ MAX_PIXELS（不放大）。"""
    if w <= MAX_WIDTH and h <= MAX_HEIGHT and w * h <= MAX_PIXELS:
        return w, h
    if h * MAX_WIDTH <= MAX_HEIGHT * w and MAX_WIDTH * h * MAX_WIDTH <= MAX_PIXELS * w:
        # 只受宽度限制：宽缩到 MAX_WIDTH，高四舍五入（和以前一致）
        return MAX_WIDTH, max(1, (h * MAX_WIDTH * 2 + w) // (w * 2))
    s = min(MAX_WIDTH / w, MAX_HEIGHT / h, math.sqrt(MAX_PIXELS / (w * h)))
    nw, nh = max(1, min(MAX_WIDTH, int(w * s))), max(1, min(MAX_HEIGHT, int(h * s)))
    while nw * nh > MAX_PIXELS:                                   # 浮点误差兜底
        nh -= 1
    return nw, nh


def to_png(raw: bytes) -> tuple[bytes, int, int]:
    try:
        img = Image.open(io.BytesIO(raw))
    except Exception as e:  # noqa: BLE001
        raise ImageError("无法识别的图片格式") from e
    if img.width * img.height > MAX_INPUT_PIXELS:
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
    size = fit_size(gray.width, gray.height)
    if size != gray.size:
        gray = gray.resize(size, Image.LANCZOS)
    q = Image.frombytes("P", gray.size, gray.point(_LUT).tobytes())
    q.putpalette(_PALETTE)
    buf = io.BytesIO()
    q.save(buf, "PNG", optimize=True, bits=4)
    return buf.getvalue(), q.width, q.height
