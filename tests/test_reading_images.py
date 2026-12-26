"""票 13：精读全文保留图片（抓取端）。

测试接缝同票 06/07：issue 处理入口 handle_issue，注入假的 GitHub 客户端、feed/原网页获取函数，
以及图片下载函数 image_getter（假实现返回用 Pillow 生成的图片）。
"""
from __future__ import annotations

import io
import re

from PIL import Image

from crawler.paras import IMG_MARK as IMG_RE
from crawler.reading import handle_issue

from conftest import FakeHTTP, FakeImages, bj, make_image, read_json
from test_fulltext import LEAD, LEAD_P
from test_reading import POST, FakeGitHub, crawl, issue

def run(env, body_html: str, images: FakeImages, link: str = POST):
    """把 body_html 作为 feed 全文走一遍精读流程；返回 (docs, aid, 全文 JSON, gh)。"""
    cfg, data, http, items = crawl(env, [{
        "title": "Fuzzing the kernel network stack", "link": link, "pub": bj(2026, 12, 27, 18, 30),
        "desc": "teaser", "content": f"<p>{LEAD}</p>" + body_html,
    }])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])
    handle_issue(data, cfg, 42, gh=gh, getter=http, page_getter=FakeHTTP(), image_getter=images,
                 now=bj(2026, 12, 28, 10, 5))
    docs = data / "docs"
    art = read_json(docs / "a" / f"{aid}.json")
    assert art["paras"][0] == LEAD_P
    return docs, aid, art, gh


def png(docs, aid, n) -> Image.Image:
    img = Image.open(io.BytesIO((docs / "a" / aid / f"{n}.png").read_bytes()))
    assert img.format == "PNG"
    return img


def gray_levels(img: Image.Image) -> set[int]:
    return set(img.convert("L").tobytes())


def test_feed_image_is_saved_as_grayscale_png_with_numbered_placeholder(env):
    images = FakeImages({"https://blog-a.example.com/crash.png": ("image/png", make_image(400, 300))})

    docs, aid, art, gh = run(env, '<p><img src="https://blog-a.example.com/crash.png"></p><p>After.</p>', images)

    assert art["paras"][1:] == ["[图:1 400x300]", "After."]
    assert art["images"] == [{"n": 1, "w": 400, "h": 300}]
    img = png(docs, aid, 1)
    assert img.size == (400, 300)
    assert img.mode in ("L", "P")
    levels = gray_levels(img)
    assert 2 < len(levels) <= 16
    if img.mode == "P":   # 调色板里只有灰色
        pal = img.getpalette()[: 3 * 16]
        assert all(pal[i] == pal[i + 1] == pal[i + 2] for i in range(0, len(pal), 3))


def test_placeholders_images_field_and_png_files_agree_on_numbers_and_sizes(env):
    """N 按成功保存的顺序从 1 编号；失败的图不占编号、仍写 [图]；三处的编号和尺寸一一对应。"""
    base = "https://blog-a.example.com/img/"
    images = FakeImages({
        base + "a.png": ("image/png", make_image(320, 200)),
        base + "c.jpg": ("image/jpeg", make_image(200, 640, fmt="JPEG")),
        base + "d.webp": ("image/webp", make_image(90, 70, fmt="WEBP")),
    })   # b.png 404
    body = "".join(f'<p>段落 {k}</p><img src="{base}{k}">' for k in ("a.png", "b.png", "c.jpg", "d.webp"))

    docs, aid, art, gh = run(env, body, images)

    marks = [p for p in art["paras"] if p.startswith("[图")]
    assert marks == ["[图:1 320x200]", "[图]", "[图:2 200x640]", "[图:3 90x70]"]
    placed = [tuple(int(x) for x in IMG_RE.match(p).groups()) for p in marks if IMG_RE.match(p)]
    assert [(i["n"], i["w"], i["h"]) for i in art["images"]] == placed
    files = sorted(p.name for p in (docs / "a" / aid).iterdir())
    assert files == [f"{n}.png" for n, _, _ in placed]
    assert [(n, *png(docs, aid, n).size) for n, _, _ in placed] == placed


def test_wide_image_is_scaled_to_1000_pixels_keeping_aspect_ratio(env):
    images = FakeImages({"https://blog-a.example.com/wide.jpg": ("image/jpeg", make_image(1600, 900, fmt="JPEG"))})

    docs, aid, art, gh = run(env, '<img src="https://blog-a.example.com/wide.jpg">', images)

    assert art["paras"][1:] == ["[图:1 1000x563]"]
    assert png(docs, aid, 1).size == (1000, 563)
    assert len(gray_levels(png(docs, aid, 1))) <= 16


def plain_png(w: int, h: int) -> bytes:
    """白底、每隔 100 行一条黑线的灰度 PNG（长图用；逐像素生成太慢）。"""
    from PIL import ImageDraw

    img = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(img)
    for y in range(0, h, 100):
        d.line([(0, y), (w - 1, y)], fill=0, width=3)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_long_image_is_scaled_down_to_at_most_8_million_pixels_and_16384_high(env):
    """长截图：宽度不超过 1000 之外，总像素不超过 800 万、单边不超过 16384（和 Kindle 的解码上限一致）。"""
    site = "https://blog-a.example.com/"
    images = FakeImages({site + "long.png": ("image/png", plain_png(800, 12000)),     # 960 万像素
                         site + "thin.png": ("image/png", plain_png(100, 20000))})    # 200 万像素但高 20000

    docs, aid, art, gh = run(env, f'<img src="{site}long.png"><img src="{site}thin.png">', images)

    (w1, h1), (w2, h2) = png(docs, aid, 1).size, png(docs, aid, 2).size
    assert 7_900_000 < w1 * h1 <= 8_000_000 and w1 <= 1000
    assert abs(h1 / w1 - 12000 / 800) < 0.05                 # 等比缩小
    assert h2 == 16384 and abs(w2 - 82) <= 1
    assert art["paras"][1:] == [f"[图:1 {w1}x{h1}]", f"[图:2 {w2}x{h2}]"]


def test_animated_gif_keeps_only_first_frame(env):
    gif = make_image(200, 120, fmt="GIF", frames=2)   # 第一帧左上方是白块，第二帧同一位置是黑块
    images = FakeImages({"https://blog-a.example.com/demo.gif": ("image/gif", gif)})

    docs, aid, art, gh = run(env, '<img src="https://blog-a.example.com/demo.gif">', images)

    assert art["paras"][1:] == ["[图:1 200x120]"]
    img = png(docs, aid, 1)
    assert getattr(img, "n_frames", 1) == 1
    assert img.convert("L").getpixel((50, 30)) == 255


def test_transparent_background_becomes_white(env):
    images = FakeImages({"https://blog-a.example.com/logo.png": ("image/png", make_image(200, 100, mode="RGBA"))})

    docs, aid, art, gh = run(env, '<img src="https://blog-a.example.com/logo.png">', images)

    g = png(docs, aid, 1).convert("L")
    assert g.getpixel((150, 80)) == 255    # 透明处垫白
    assert g.getpixel((20, 20)) == 0       # 不透明黑块保持黑


def test_image_address_from_data_src_data_original_largest_srcset_and_relative_src(env):
    site = "https://blog-a.example.com"
    images = FakeImages({
        "https://mmbiz.qpic.cn/mmbiz_png/abc/640?wx_fmt=png": ("image/png", make_image(300, 200)),
        site + "/lazy/2.jpg": ("image/jpeg", make_image(310, 200, fmt="JPEG")),
        site + "/img/shot-1600.png": ("image/png", make_image(320, 200)),
        site + "/p/media/rel.png": ("image/png", make_image(330, 200)),
        site + "/abs.png": ("image/png", make_image(340, 200)),
    })
    body = (
        # 公众号：src 是占位的 data: URI，真实地址在 data-src
        '<img src="data:image/svg+xml,%3Csvg%3E%3C/svg%3E" data-src="https://mmbiz.qpic.cn/mmbiz_png/abc/640?wx_fmt=png">'
        '<img src="/static/blank.gif" data-original="/lazy/2.jpg">'
        '<img src="/img/shot-400.png" srcset="/img/shot-400.png 400w, /img/shot-1600.png 1600w, /img/shot-800.png 800w">'
        '<img src="media/rel.png">'          # 相对文章地址 https://blog-a.example.com/p/fuzzing-the-kernel
        '<img src="//blog-a.example.com/abs.png">'
    )

    docs, aid, art, gh = run(env, body, images)

    assert art["paras"][1:] == ["[图:1 300x200]", "[图:2 310x200]", "[图:3 320x200]", "[图:4 330x200]",
                                "[图:5 340x200]"]
    assert images.urls == list(images.routes)


def test_svg_icons_and_thin_lines_are_skipped_but_data_uri_only_images_keep_placeholder(env):
    """SVG、宽高都小于 64 的图标、高度小于 24 的装饰线直接跳过（不留占位）；
    只有 data: URI、没有真实地址的图不下载，但保留 [图] 占位（正文里确实有一张图）。"""
    site = "https://blog-a.example.com"
    images = FakeImages({
        site + "/diagram.png": ("image/png", make_image(400, 300)),
        site + "/emoji.png": ("image/png", make_image(32, 32)),           # 下载后才知道是小图
        site + "/badge": ("image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"/>'),
        site + "/thin.png": ("image/png", make_image(600, 40)),           # 一边不小于 64、高不小于 24：保留
        site + "/line.png": ("image/png", make_image(600, 10)),           # 下载后才知道是装饰线
    })
    body = (
        '<p>Intro <img src="/icons/logo.svg"> text <img src="data:image/png;base64,iVBORw0KGgo="> more '
        '<img src="/icons/smile.png" width="20" height="20"> end '
        '<img src="data:image/svg+xml,%3Csvg%3E%3C/svg%3E"> <img src="/hr.png" width="600" height="8"> tail.</p>'
        f'<img src="{site}/diagram.png"><img src="{site}/emoji.png"><img src="{site}/badge">'
        f'<img src="{site}/thin.png"><img src="{site}/line.png">'
    )

    docs, aid, art, gh = run(env, body, images)

    assert art["paras"][1:] == ["Intro text", "[图]", "more end tail.", "[图:1 400x300]", "[图:2 600x40]"]
    assert art["images"] == [{"n": 1, "w": 400, "h": 300}, {"n": 2, "w": 600, "h": 40}]
    # SVG 地址、data: URI、标了小尺寸或细线尺寸的图都不下载
    assert images.urls == [site + "/diagram.png", site + "/emoji.png", site + "/badge", site + "/thin.png",
                           site + "/line.png"]
    assert sorted(p.name for p in (docs / "a" / aid).iterdir()) == ["1.png", "2.png"]
    assert "图片保存 2 张、失败 0 张" in gh.comments[-1][1]


def test_image_inside_blockquote_is_saved_without_quote_prefix(env):
    site = "https://blog-a.example.com/"
    images = FakeImages({site + "q.png": ("image/png", make_image(300, 200))})

    docs, aid, art, gh = run(env, f'<blockquote><p>引用一段。</p><img src="{site}q.png"><img src="{site}x.png">'
                                  "</blockquote>", images)

    assert art["paras"][1:] == ["> 引用一段。", "[图:1 300x200]", "[图]"]


def test_non_image_content_type_and_originals_over_5mb_keep_plain_placeholder(env):
    site = "https://blog-a.example.com"
    big = make_image(300, 200, fmt="BMP")
    big += b"\0" * (5 * 1024 * 1024 + 1 - len(big))   # 合法 BMP 后面补零，恰好超过 5MB
    images = FakeImages({
        site + "/login": ("text/html; charset=utf-8", make_image(300, 200)),   # 防盗链跳到登录页之类
        site + "/huge.bmp": ("image/bmp", big),
        site + "/ok.bmp": ("image/bmp", big[: 5 * 1024 * 1024]),             # 正好 5MB：可以
        site + "/broken.png": ("image/png", b"\x89PNG\r\n\x1a\n not really"),
    })
    body = "".join(f'<img src="{site}/{k}">' for k in ("login", "huge.bmp", "ok.bmp", "broken.png"))

    docs, aid, art, gh = run(env, body, images)

    assert art["paras"][1:] == ["[图]", "[图]", "[图:1 300x200]", "[图]"]
    assert art["images"] == [{"n": 1, "w": 300, "h": 200}]
    assert set(images.max_bytes) == {5 * 1024 * 1024}          # 下载时就告诉下载函数上限（读到超出就停）
    assert "原图超过 5MB" in gh.comments[-1][1]


def test_wechat_images_are_requested_with_wechat_referer_others_with_article_address(env):
    wx = "https://mmbiz.qpic.cn/sz_mmbiz_jpg/xyz/640?wx_fmt=jpeg"
    other = "https://cdn.example.net/a.png"
    images = FakeImages({wx: ("image/jpeg", make_image(300, 200, fmt="JPEG")),
                         other: ("image/png", make_image(300, 200))})

    docs, aid, art, gh = run(env, f'<img data-src="{wx}"><img src="{other}">', images)

    assert art["paras"][1:] == ["[图:1 300x200]", "[图:2 300x200]"]
    sent = dict(images.calls)
    assert sent[wx].get("Referer") == "https://mp.weixin.qq.com/"
    assert sent[other].get("Referer") == POST


def test_at_most_20_images_per_article_rest_keep_placeholder_with_note(env):
    site = "https://blog-a.example.com/i/"
    urls = [f"{site}{k}.png" for k in range(1, 24)]                    # 23 张
    images = FakeImages({u: ("image/png", make_image(100 + k, 80)) for k, u in enumerate(urls, 1) if k != 3})
    body = "".join(f'<img src="{u}">' for u in urls)                   # 第 3 张 404

    docs, aid, art, gh = run(env, body, images)

    paras = art["paras"][1:]
    saved = [p for p in paras if IMG_RE.match(p)]
    assert len(saved) == 20 and len(art["images"]) == 20
    assert saved[-1] == "[图:20 121x80]"                               # 第 21 张原图是第 20 张保存成功的
    tail = paras[paras.index(saved[-1]) + 1:]
    assert tail[0] == "[图]" and "图片过多" in tail[1] and "见原文" in tail[1]
    assert tail[2:] == ["[图]"]
    assert images.urls == urls[:21]                                    # 超出的不下载
    assert sorted(int(p.stem) for p in (docs / "a" / aid).iterdir()) == list(range(1, 21))
    body = gh.comments[-1][1]
    assert "保存 20 张" in body and "失败 1 张" in body and "图片过多" in body


def test_success_comment_counts_saved_and_failed_images(env):
    site = "https://blog-a.example.com/"
    images = FakeImages({site + "1.png": ("image/png", make_image(300, 200)),
                         site + "3.png": ("image/png", make_image(300, 200))})

    docs, aid, art, gh = run(env, "".join(f'<img src="{site}{k}.png">' for k in (1, 2, 3)), images)

    assert len(gh.comments) == 1
    body = gh.comments[0][1]
    assert "✅" in body and "图片保存 2 张、失败 1 张" in body and "HTTP 404" in body


def test_reading_page_shows_saved_images_in_place_and_failed_ones_as_placeholder(env):
    site = "https://blog-a.example.com/"
    images = FakeImages({site + "1.png": ("image/png", make_image(300, 200))})

    docs, aid, art, gh = run(env, f'<p>Before.</p><img src="{site}1.png"><p>Middle.</p><img src="{site}2.png">'
                                  "<p>After.</p>", images)

    page = (docs / "reading.html").read_text(encoding="utf-8")
    seq = re.findall(r"<p>Before\.</p>|<img [^>]*>|<p>Middle\.</p>|<p class=\"sub\">\[图\]</p>|<p>After\.</p>", page)
    assert seq[0] == "<p>Before.</p>" and seq[2:] == ["<p>Middle.</p>", '<p class="sub">[图]</p>', "<p>After.</p>"]
    img = seq[1]
    assert f'src="a/{aid}/1.png"' in img           # 相对地址（reading.html 在站点根）
    assert 'width="300"' in img and 'height="200"' in img
    assert 'loading="lazy"' in img and "max-width:100%" in img
    assert (docs / "a" / aid / "1.png").is_file()


def test_images_on_original_page_are_saved_too(env):
    from test_fulltext import BODY_1, BODY_2, TEASER, blog_page

    cfg, data, http, items = crawl(env, [TEASER])
    aid = items[0]["id"]
    article = (f"<p>{BODY_1}</p><figure><img src='/media/fig1.png' alt='topology'></figure>"
               f"<p>{BODY_2}</p><p><img data-src='https://cdn.example.net/fig2.jpg' src='/blank.gif' alt='crash'></p>")
    images = FakeImages({"https://blog-a.example.com/media/fig1.png": ("image/png", make_image(500, 300)),
                         "https://cdn.example.net/fig2.jpg": ("image/jpeg", make_image(640, 480, fmt="JPEG"))})
    gh = FakeGitHub([issue(42, f"read: {aid}")])

    handle_issue(data, cfg, 42, gh=gh, getter=http, page_getter=FakeHTTP({POST: blog_page(article)}),
                 image_getter=images, now=bj(2026, 12, 28, 10, 5))

    art = read_json(data / "docs" / "a" / f"{aid}.json")
    assert art["paras"] == [BODY_1, "[图:1 500x300]", BODY_2, "[图:2 640x480]"]
    assert art["images"] == [{"n": 1, "w": 500, "h": 300}, {"n": 2, "w": 640, "h": 480}]


def test_reopening_issue_keeps_existing_images_without_downloading_again(env):
    site = "https://blog-a.example.com/"
    first = FakeImages({site + "1.png": ("image/png", make_image(300, 200))})
    docs, aid, art, gh = run(env, f'<img src="{site}1.png">', first)
    saved = (docs / "a" / aid / "1.png").read_bytes()
    cfg, data = env[0], docs.parent

    gh.issues[42]["state"] = "closed"
    handle_issue(data, cfg, 42, gh=gh, getter=FakeHTTP(), page_getter=FakeHTTP(), image_getter=FakeImages(),
                 now=bj(2026, 12, 29, 9, 0))
    gh.issues[42]["state"] = "open"
    again = FakeImages()
    handle_issue(data, cfg, 42, gh=gh, getter=FakeHTTP(), page_getter=FakeHTTP(), image_getter=again,
                 now=bj(2026, 12, 30, 9, 0))

    assert again.calls == []
    assert read_json(docs / "a" / f"{aid}.json") == art
    assert (docs / "a" / aid / "1.png").read_bytes() == saved
    assert f'src="a/{aid}/1.png"' in (docs / "reading.html").read_text(encoding="utf-8")


def test_real_image_download_gives_up_after_read_timeout():
    """真实下载函数：服务器接受连接但一直不回数据，按 cfg.fetch 的读超时放弃（不会卡住整个精读运行）。"""
    import socket
    import threading
    import time

    import pytest
    import requests

    from crawler.fetch import http_get_image

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    conns = []
    threading.Thread(target=lambda: conns.append(srv.accept()), daemon=True).start()
    cfg = {"fetch": {"connect_timeout": 1, "read_timeout": 1, "total_timeout": 5}}
    t0 = time.monotonic()
    try:
        with pytest.raises(requests.Timeout):
            http_get_image(f"http://127.0.0.1:{srv.getsockname()[1]}/a.png", cfg, {}, 5 * 1024 * 1024)
    finally:
        srv.close()
    assert time.monotonic() - t0 < 4


def test_truncated_article_stays_within_60kb_and_images_after_the_cut_are_not_downloaded(env):
    site = "https://blog-a.example.com/t/"
    body = "".join(f'<p>第 {i} 段：{"堆溢出利用细节。" * 40}</p>' + (f'<img src="{site}{i}.png">' if i % 10 == 9 else "")
                   for i in range(120))                    # 每段约 1KB，每 10 段一张图，共 12 张；60KB 处截断
    images = FakeImages({f"{site}{i}.png": ("image/png", make_image(1200, 900)) for i in range(9, 120, 10)})

    docs, aid, art, gh = run(env, body, images)

    assert sum(len(p.encode("utf-8")) for p in art["paras"]) <= 60 * 1024
    assert "已截断" in art["paras"][-1]
    kept = [p for p in art["paras"] if p.startswith("[图")]
    assert 3 <= len(kept) < 12 and all(IMG_RE.match(p) for p in kept)
    assert images.urls == [f"{site}{i}.png" for i in range(9, 120, 10)][: len(kept)]
    assert art["images"][-1] == {"n": len(kept), "w": 1000, "h": 750}


def test_crawler_image_limits_match_kindle_decoder_limits():
    """抓取端输出的单边 / 总像素上限必须和 Kindle 端能解码的上限一致（spec「数据约定」）。"""
    from pathlib import Path

    from crawler import images as im

    header = (Path(__file__).parents[1] / "kindle" / "src" / "keed_image.h").read_text(encoding="utf-8")
    defs = dict(re.findall(r"^#define (KEED_IMAGE_MAX_\w+) (\d+)\b", header, re.M))
    assert int(defs["KEED_IMAGE_MAX_PIXELS"]) == im.MAX_PIXELS == 8_000_000
    assert int(defs["KEED_IMAGE_MAX_SIDE"]) == im.MAX_HEIGHT == 16384
    assert im.MAX_WIDTH <= im.MAX_HEIGHT


def test_too_many_images_note_counts_toward_the_60kb_limit(env):
    """超过 20 张时的「图片过多」说明也算进 60KB：截断后加上这段说明，整篇仍不超过 60KB。"""
    site = "https://blog-a.example.com/many/"
    urls = [f"{site}{k}.png" for k in range(1, 23)]                     # 22 张，后 2 张超出上限

    def gray(w, h):
        buf = io.BytesIO()
        Image.new("L", (w, h), 200).save(buf, "PNG")
        return buf.getvalue()

    images = FakeImages({u: ("image/png", gray(1000, 1200)) for u in urls})
    body = "".join(f'<img src="{u}">' for u in urls) + "".join(
        f'<p>第 {i} 段：{"堆溢出利用细节。" * 40}</p>' for i in range(70))   # 正文约 70KB，会被截断

    docs, aid, art, gh = run(env, body, images)

    paras = art["paras"]
    assert "已截断" in paras[-1]
    assert any("图片过多" in p for p in paras)
    assert sum(len(p.encode("utf-8")) for p in paras) <= 60 * 1024
