"""精读处理测试接缝：issue 处理入口 handle_issue，注入假的 GitHub 客户端和假的 HTTP 获取函数。"""
from __future__ import annotations

import copy
import os
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from crawler.daily import run_daily
from crawler.reading import handle_issue

from conftest import FakeHTTP, bj, read_json

FEED = "https://blog-a.example.com/feed/"
POST = "https://blog-a.example.com/p/fuzzing-the-kernel"
OWNER = "kangqf"

# 超过 500 字的 content:encoded（真实博客 feed 的常见写法：段落 + 小标题 + 列表 + 代码 + 图片）
LONG_HTML = (
    "<p>We spent the last month fuzzing the Linux kernel network stack and found three bugs. "
    + "This paragraph is long enough to look like a real article body. " * 6
    + "</p>"
    "<h2>Setup</h2>"
    "<ul><li>syzkaller with custom descriptions</li><li>QEMU with KASAN enabled</li></ul>"
    "<pre><code>$ ./syz-manager -config my.cfg\nstarting 8 VMs</code></pre>"
    '<p><img src="https://blog-a.example.com/crash.png" alt="crash"></p>'
    "<p>The first crash was a use-after-free in the packet scheduler.</p>"
)


def rss_full(title: str, entries: list[dict]) -> bytes:
    """RSS 2.0 + content:encoded（WordPress 等全文 feed 的格式）。"""
    items = []
    for e in entries:
        parts = [f"<title>{escape(e['title'])}</title>", f"<link>{escape(e['link'])}</link>",
                 f"<pubDate>{format_datetime(e['pub'])}</pubDate>"]
        if e.get("desc"):
            parts.append(f"<description>{escape(e['desc'])}</description>")
        if e.get("content"):
            parts.append(f"<content:encoded><![CDATA[{e['content']}]]></content:encoded>")
        items.append("<item>" + "".join(parts) + "</item>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
        f"<title>{escape(title)}</title><link>https://blog-a.example.com/</link><description>x</description>"
        + "".join(items) + "</channel></rss>"
    ).encode("utf-8")


class FakeGitHub:
    """按 GitHub REST 的 issue 结构保存状态；记录标题修改和评论。"""

    def __init__(self, issues: list[dict]):
        self.issues = {i["number"]: copy.deepcopy(i) for i in issues}
        self.comments: list[tuple[int, str]] = []
        self.titles: list[tuple[int, str]] = []

    def get_issue(self, number: int) -> dict:
        return copy.deepcopy(self.issues[number])

    def list_open_read_issues(self, creator: str) -> list[dict]:
        """对应 GET /repos/{repo}/issues?state=open&creator=<login>，再按标题前缀 read: 筛选；按创建时间倒序。"""
        return [copy.deepcopy(i) for n, i in sorted(self.issues.items(), reverse=True)
                if i["state"] == "open" and i["user"]["login"] == creator and i["title"].startswith("read:")]

    def list_closed_read_issues(self, creator: str) -> list[dict]:
        """对应 GET /repos/{repo}/issues?state=closed&creator=<login>（分页取全），再排除 PR、按标题前缀 read: 筛选。
        返回顺序和真实接口一样按创建时间倒序，不按关闭时间。"""
        return [copy.deepcopy(i) for n, i in sorted(self.issues.items(), reverse=True)
                if i["state"] == "closed" and i["user"]["login"] == creator and i["title"].startswith("read:")]

    def close(self, number: int, at: str) -> None:
        """在手机上关闭 issue：GitHub 把 state 改成 closed 并记下 closed_at。"""
        self.issues[number].update(state="closed", closed_at=at)

    def reopen(self, number: int) -> None:
        """重新打开：state 回到 open，closed_at 清空（GitHub 返回 null）。"""
        self.issues[number].update(state="open", closed_at=None)

    def set_title(self, number: int, title: str) -> None:
        self.titles.append((number, title))
        self.issues[number]["title"] = title

    def comment(self, number: int, body: str) -> None:
        self.comments.append((number, body))


def issue(number: int, title: str, login: str = OWNER, state: str = "open",
          created_at: str = "2026-12-28T02:02:00Z", body: str = "", closed_at: str | None = None) -> dict:
    return {"number": number, "title": title, "body": body, "state": state,
            "user": {"login": login}, "created_at": created_at, "closed_at": closed_at,
            "labels": [{"name": "read"}]}


def crawl(env, entries: list[dict]):
    """先跑一次每日抓取，得到真实格式的最近 30 天列表；返回 (cfg, data, http, day_items)。"""
    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED)])
    http = FakeHTTP({FEED: rss_full("Blog A", entries)})
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))
    day = read_json(data / "docs" / "feed" / "2026-12-28.json")
    return cfg, data, http, day["items"]


def test_owner_issue_with_feed_fulltext_writes_article_reading_list_title_and_comment(env):
    cfg, data, http, items = crawl(env, [
        {"title": "Fuzzing the kernel network stack", "link": POST, "pub": bj(2026, 12, 27, 18, 30),
         "desc": "Three bugs found by fuzzing.", "content": LONG_HTML},
    ])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])

    handle_issue(data, cfg, 42, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))

    docs = data / "docs"
    art = read_json(docs / "a" / f"{aid}.json")
    assert art == {
        "v": 1,
        "id": aid,
        "title": "Fuzzing the kernel network stack",
        "source": "Blog A",
        "time": "12-27 18:30",
        "url": POST,
        "abstract": "Three bugs found by fuzzing.",
        "feed": FEED,   # 票 18：记下来源 feed，订阅源页统计精读次数用（文章滚出 30 天列表后仍能查到）
        "paras": [
            "We spent the last month fuzzing the Linux kernel network stack and found three bugs. "
            + ("This paragraph is long enough to look like a real article body. " * 6).strip(),
            "■ Setup",
            "• syzkaller with custom descriptions",
            "• QEMU with KASAN enabled",
            "    $ ./syz-manager -config my.cfg",
            "    starting 8 VMs",
            "[图]",
            "The first crash was a use-after-free in the packet scheduler.",
        ],
    }

    reading = read_json(docs / "reading.json")
    assert reading == {
        "v": 1,
        "updated": "2026-12-28 10:05",
        "items": [{"id": aid, "title": "Fuzzing the kernel network stack", "source": "Blog A",
                   "time": "12-27 18:30", "url": POST, "issue": 42, "marked": "12-28 10:02"}],
    }
    page = (docs / "reading.html").read_text(encoding="utf-8")
    assert "Fuzzing the kernel network stack" in page
    assert f"a/{aid}.json" in page

    assert gh.titles == [(42, f"read: {aid} Fuzzing the kernel network stack")]
    assert len(gh.comments) == 1 and gh.comments[0][0] == 42
    assert "已抓取全文" in gh.comments[0][1]


ENTRY = {"title": "Fuzzing the kernel network stack", "link": POST, "pub": bj(2026, 12, 27, 18, 30),
         "desc": "Three bugs found by fuzzing.", "content": LONG_HTML}


@pytest.mark.parametrize("login,title", [
    ("someone-else", "read: {aid}"),      # 非 owner
    (OWNER, "Bug: read: {aid}"),          # 标题不是 read: 开头
    (OWNER, "Read: {aid}"),               # 大小写也要一致
])
def test_issue_not_opened_by_owner_or_without_read_prefix_is_ignored(env, login, title):
    cfg, data, http, items = crawl(env, [ENTRY])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(7, title.format(aid=aid), login=login)])

    handle_issue(data, cfg, 7, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))

    assert not (data / "docs" / "a").exists()
    assert not (data / "docs" / "reading.json").exists()
    assert gh.titles == [] and gh.comments == []


def test_closing_issue_removes_article_from_reading_list_but_keeps_fulltext_and_reopen_restores(env):
    cfg, data, http, items = crawl(env, [ENTRY])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])
    docs = data / "docs"
    handle_issue(data, cfg, 42, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))
    art_before = read_json(docs / "a" / f"{aid}.json")

    gh.close(42, "2026-12-29T00:30:00Z")
    handle_issue(data, cfg, 42, gh=gh, getter=FakeHTTP(), now=bj(2026, 12, 29, 9, 0))

    assert read_json(docs / "reading.json") == {"v": 1, "updated": "2026-12-29 09:00", "items": []}
    assert read_json(docs / "a" / f"{aid}.json") == art_before
    page = (docs / "reading.html").read_text(encoding="utf-8")
    todo, done = page.split('<section id="done">', 1)
    assert "Fuzzing the kernel network stack" not in todo and "Fuzzing the kernel network stack" in done

    gh.reopen(42)
    # 重新打开时 feed 已经抓不到了，也要直接用保留的全文回到列表
    handle_issue(data, cfg, 42, gh=gh, getter=FakeHTTP(), now=bj(2026, 12, 30, 9, 0))

    reading = read_json(docs / "reading.json")
    assert [(it["id"], it["issue"]) for it in reading["items"]] == [(aid, 42)]
    assert read_json(docs / "a" / f"{aid}.json") == art_before
    # 关闭和重新打开都不再改标题、不再发评论
    assert len(gh.titles) == 1 and len(gh.comments) == 1


def test_article_not_in_recent_lists_gets_failure_comment_and_stays_out_of_reading_list(env):
    cfg, data, http, items = crawl(env, [ENTRY])
    gh = FakeGitHub([issue(43, "read: 0123456789ab")])

    handle_issue(data, cfg, 43, gh=gh, getter=http, now=bj(2026, 12, 28, 10, 5))

    assert not (data / "docs" / "a" / "0123456789ab.json").exists()
    assert read_json(data / "docs" / "reading.json")["items"] == []
    assert gh.titles == []
    assert len(gh.comments) == 1 and "找不到" in gh.comments[0][1]


# ---------------------------------------------------------------- 跨端样本（票 09 Kindle 回放测试直接使用）

FIXTURES = Path(__file__).parent / "fixtures" / "reading"
FEED_CN = "https://sec-cn.example.com/rss.xml"

CN_HTML = (
    "<p>本文复现了某 OA 系统的<strong>前台反序列化</strong>漏洞，并给出检测思路。"
    + "漏洞位于文件上传接口，攻击者无需登录即可触发，影响多个历史版本。" * 15 + "</p>"
    "<h3>一、环境搭建</h3>"
    "<ol><li>下载 9.0 版本安装包</li><li>使用默认配置启动服务</li></ol>"
    "<h3>二、漏洞分析</h3>"
    "<p>入口在 <code>UploadServlet</code>，关键代码如下：</p>"
    "<pre>public void doPost(HttpServletRequest req) {\n"
    "    ObjectInputStream in = new ObjectInputStream(req.getInputStream());\n"
    "    in.readObject();\n}</pre>"
    '<figure><img src="https://sec-cn.example.com/1.png"><figcaption>调用栈</figcaption></figure>'
    "<p>修复建议：升级到最新版本，<br>或在网关层拦截该接口。</p>"
)


WEEKLY_PAGE = (
    "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Weekly security news roundup | Blog A</title></head>"
    "<body><header><nav><a href='/'>Home</a> <a href='/about'>About</a></nav></header><main><article>"
    "<h1>Weekly security news roundup</h1>"
    "<p>This week a browser zero-day was patched after reports of exploitation in the wild, and a new "
    "ransomware family started targeting hypervisors. Here is what you need to know.</p>"
    "<h2>Browser 0day</h2>"
    "<blockquote><p>We are aware of reports that an exploit exists in the wild.</p></blockquote>"
    "<table><tr><th>Product</th><th>Fixed version</th></tr><tr><td>Chrome</td><td>131.0.6778.204</td></tr></table>"
    "<h2>Ransomware</h2><p>The new family encrypts virtual machine disks directly on the host.</p>"
    "</article></main><footer><p>© 2026 Blog A</p></footer></body></html>"
).encode("utf-8")


# 带图的公众号文章（wechat2rss 全文 feed 的写法：图片地址在 data-src，src 是 data: 占位；票 13）
FEED_WX = "https://wechat2rss.example.com/feed/keed-fixture.xml"
WX_IMG_1 = "https://mmbiz.qpic.cn/mmbiz_png/keedFixture01/640?wx_fmt=png"
WX_IMG_2 = "https://mmbiz.qpic.cn/mmbiz_gif/keedFixture02/640?wx_fmt=gif"
WX_IMG_FAIL = "https://mmbiz.qpic.cn/mmbiz_png/keedFixtureGone/640?wx_fmt=png"   # 下载失败（404）
WX_HTML = (
    "<section><p>某 CMS 在最新版本里悄悄修复了一处前台 SQL 注入。本文从补丁对比入手，定位漏洞点并给出利用条件。"
    + "补丁只改动了一行参数过滤，但影响所有使用默认配置的站点。" * 20 + "</p>"
    "<h2>补丁对比</h2>"
    '<p><img class="rich_pages wxw-img" src="data:image/svg+xml,%3C%3Fxml%20version%3D%271.0%27%3F%3E" '
    f'data-src="{WX_IMG_1}" data-ratio="0.5625" data-w="1600"></p>'
    "<p>左边是旧版本，右边是新版本，新增了对 order 参数的白名单校验。</p>"
    f'<p><img src="data:image/svg+xml,%3Csvg%3E%3C/svg%3E" data-src="{WX_IMG_FAIL}"></p>'
    "<p>上图是补丁里新增的白名单（原图已失效）。</p>"
    "<h2>复现过程</h2>"
    f'<p><img src="data:image/svg+xml,%3Csvg%3E%3C/svg%3E" data-src="{WX_IMG_2}" data-type="gif"></p>'
    "<p>动图演示了从注入点到读出管理员密码哈希的全过程。</p></section>"
)


# 已读列表样本（票 15）：两篇已经读完、issue 已关闭的文章，其中公众号那篇带一张图
WX_IMG_3 = "https://mmbiz.qpic.cn/mmbiz_png/keedFixture03/640?wx_fmt=png"
WX_DONE_HTML = (
    "<section><p>某品牌家用路由器的固件里藏着一个调试后门，监听在 LAN 口的非常用端口上，用固定口令即可拿到 root shell。"
    + "厂商在新固件里删除了这个服务，但没有发布任何安全公告。" * 20 + "</p>"
    "<h2>固件解包</h2>"
    f'<p><img src="data:image/svg+xml,%3Csvg%3E%3C/svg%3E" data-src="{WX_IMG_3}"></p>'
    "<p>用 binwalk 解出 squashfs 后，在启动脚本里能看到这个调试服务。</p></section>"
)
CN_DONE_HTML = (
    "<p>本文整理了近期几起供应链投毒事件的共同特征，并给出在 CI 里检测可疑依赖的思路。"
    + "攻击者往往先抢注与热门包名相近的名字，再在安装脚本里下载第二阶段载荷。" * 15 + "</p>"
    "<h3>检测思路</h3>"
    "<ul><li>锁定依赖版本并校验哈希</li><li>在隔离环境里执行安装脚本并记录网络请求</li></ul>"
)


def _png_pixels(b: bytes):
    from PIL import Image
    import io

    img = Image.open(io.BytesIO(b))
    return img.size, img.convert("L").tobytes()


def test_cross_end_samples_match_committed_fixtures(env):
    from conftest import FakeImages, make_image

    cfg, data, set_feeds = env
    set_feeds([("", "Blog A", FEED), ("", "安全客博客", FEED_CN), ("", "某安全公众号", FEED_WX)])
    http = FakeHTTP({
        FEED: rss_full("Blog A", [
            ENTRY,
            {"title": "Weekly security news roundup", "link": "https://blog-a.example.com/p/weekly-52",
             "pub": bj(2026, 12, 26, 9, 0), "desc": "This week: browser 0day patched, new ransomware family.",
             "content": "<p>Short teaser.</p>"},
        ]),
        FEED_CN: rss_full("安全客博客", [
            {"title": "某 OA 前台反序列化漏洞分析", "link": "https://sec-cn.example.com/post/1024?utm_source=rss",
             "pub": bj(2026, 12, 27, 21, 15), "desc": "本文复现了某 OA 系统的前台反序列化漏洞。", "content": CN_HTML},
            {"title": "供应链投毒事件的共同特征与检测", "link": "https://sec-cn.example.com/post/1019",
             "pub": bj(2026, 12, 27, 10, 0), "desc": "整理近期供应链投毒事件的共同特征。", "content": CN_DONE_HTML},
        ]),
        FEED_WX: rss_full("某安全公众号", [
            {"title": "某 CMS 前台 SQL 注入：从补丁对比到利用", "link": "https://mp.weixin.qq.com/s/KeedFixtureImg02",
             "pub": bj(2026, 12, 27, 22, 40), "desc": "从补丁对比入手定位某 CMS 前台 SQL 注入。", "content": WX_HTML},
            {"title": "某家用路由器固件调试后门分析", "link": "https://mp.weixin.qq.com/s/KeedFixtureDone01",
             "pub": bj(2026, 12, 27, 9, 20), "desc": "固件里的调试服务用固定口令即可拿到 root shell。",
             "content": WX_DONE_HTML},
        ]),
    })
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))
    items = {it["title"]: it["id"] for it in read_json(data / "docs" / "feed" / "2026-12-28.json")["items"]}
    gh = FakeGitHub([
        issue(39, f"read: {items['某家用路由器固件调试后门分析']}", created_at="2026-12-27T12:00:00Z"),
        issue(40, f"read: {items['供应链投毒事件的共同特征与检测']}", created_at="2026-12-27T13:05:00Z"),
        issue(41, f"read: {items['Fuzzing the kernel network stack']}", created_at="2026-12-28T01:10:00Z"),
        issue(42, f"read: {items['某 OA 前台反序列化漏洞分析']}", created_at="2026-12-28T02:02:00Z"),
        issue(43, f"read: {items['Weekly security news roundup']}", created_at="2026-12-28T03:30:00Z"),
        issue(44, f"read: {items['某 CMS 前台 SQL 注入：从补丁对比到利用']}", created_at="2026-12-28T03:35:00Z"),
    ])
    # 周报的 feed 只有摘要，走原网页回退（页面里有引用和表格，样本覆盖阅读器要处理的全部段落形态）
    pages = FakeHTTP({"https://blog-a.example.com/p/weekly-52": WEEKLY_PAGE})
    # 公众号文章的两张图：1600x900 的 PNG（缩到 1000 宽；不用 JPEG，免得不同 libjpeg 解码出的像素不同）和两帧 GIF（只取第一帧）；
    # 两张之间的 WX_IMG_FAIL 和另外两篇里的图下载失败（404）
    images = FakeImages({WX_IMG_1: ("image/png", make_image(1600, 900)),
                         WX_IMG_2: ("image/gif", make_image(480, 320, fmt="GIF", frames=2)),
                         WX_IMG_3: ("image/png", make_image(640, 360))})
    # 39、40 先抓到全文再关闭（读完）：进已读列表，按关闭时间新→旧，40 在前
    for n in (39, 40):
        handle_issue(data, cfg, n, gh=gh, getter=http, page_getter=pages, image_getter=images,
                     now=bj(2026, 12, 28, 11, 40))
    gh.close(39, "2026-12-28T01:20:00Z")
    gh.close(40, "2026-12-28T02:45:00Z")
    for n in (41, 42, 43, 44):
        handle_issue(data, cfg, n, gh=gh, getter=http, page_getter=pages, image_getter=images,
                     now=bj(2026, 12, 28, 11, 40))

    docs = data / "docs"
    produced = {"reading.json": (docs / "reading.json").read_bytes(), "done.json": (docs / "done.json").read_bytes()}
    for p in sorted((docs / "a").rglob("*")):
        if p.is_file():
            produced[p.relative_to(docs).as_posix()] = p.read_bytes()
    if os.environ.get("KEED_UPDATE_FIXTURES"):
        for old in FIXTURES.rglob("*"):
            if old.is_file() and old.relative_to(FIXTURES).as_posix() not in produced:
                old.unlink()
        for rel, b in produced.items():
            (FIXTURES / rel).parent.mkdir(parents=True, exist_ok=True)
            (FIXTURES / rel).write_bytes(b)
    committed = {p.relative_to(FIXTURES).as_posix(): p.read_bytes() for p in FIXTURES.rglob("*") if p.is_file()}
    assert sorted(committed) == sorted(produced)
    # JSON 逐字节一致；PNG 比较解码后的尺寸和像素（不同 zlib 版本压出来的字节可能不同）
    for rel, b in produced.items():
        if rel.endswith(".png"):
            assert _png_pixels(committed[rel]) == _png_pixels(b), rel
        else:
            assert committed[rel] == b, rel

    # 待读列表：新标记的在前
    assert [it["issue"] for it in read_json(docs / "reading.json")["items"]] == [44, 43, 42, 41]
    # 已读列表：关闭时间新→旧；带图的那篇（39）的全文和 PNG 都在样本里
    done = read_json(FIXTURES / "done.json")
    assert [(it["issue"], it["marked"], it["closed"]) for it in done["items"]] == [
        (40, "12-27 21:05", "12-28 10:45"), (39, "12-27 20:00", "12-28 09:20")]
    wx_done = read_json(FIXTURES / "a" / f"{done['items'][1]['id']}.json")
    assert wx_done["images"] == [{"n": 1, "w": 640, "h": 360}]
    assert f"a/{wx_done['id']}/1.png" in committed
    # 带图的那篇：占位、images 字段、PNG 文件三者一致
    wx = read_json(FIXTURES / "a" / f"{items['某 CMS 前台 SQL 注入：从补丁对比到利用']}.json")
    # 两张之间那张下载失败：写 [图]、不占编号，后面那张仍是 2
    assert [p for p in wx["paras"] if p.startswith("[图")] == ["[图:1 1000x563]", "[图]", "[图:2 480x320]"]
    assert wx["images"] == [{"n": 1, "w": 1000, "h": 563}, {"n": 2, "w": 480, "h": 320}]
    for im in wx["images"]:
        assert _png_pixels(committed[f"a/{wx['id']}/{im['n']}.png"])[0] == (im["w"], im["h"])
    # 样本里的段落覆盖阅读器要处理的各种形态
    paras = [p for rel in produced if rel.endswith(".json") and rel.startswith("a/")
             for p in read_json(FIXTURES / rel)["paras"]]
    assert any(p.startswith("■ ") for p in paras)
    assert any(p.startswith("• ") for p in paras)
    assert any(p.startswith("    ") for p in paras)
    assert "[图]" in paras
    assert any(p.startswith("> ") for p in paras)
    assert any(" | " in p for p in paras)
    assert any(p[:1] not in ("■", "•", " ", "[", ">") for p in paras)
