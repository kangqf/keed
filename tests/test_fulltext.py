"""票 07：全文来源兜底（feed 全文 → 原网页 → 失败评论）、补地址重试、HTML→段落的各种元素。

测试接缝与票 06 相同：issue 处理入口 handle_issue，注入假的 GitHub 客户端、假的 feed 获取函数和原网页获取函数。
"""
from __future__ import annotations

from crawler.reading import handle_issue

from conftest import FakeHTTP, bj, read_json
from test_reading import FEED, OWNER, POST, FakeGitHub, crawl, issue

# 让 content:encoded 超过 500 字、被当作全文的开头段落
LEAD = "Kernel fuzzing notes. " + "This opening paragraph pads the article so that it counts as full text. " * 8
LEAD_P = LEAD.strip()


def paras_of(env, body_html: str) -> list[str]:
    """把一段 HTML 作为 feed 全文走一遍精读流程，返回生成的段落（去掉开头的填充段）。"""
    cfg, data, http, items = crawl(env, [{
        "title": "Fuzzing the kernel network stack", "link": POST, "pub": bj(2026, 12, 27, 18, 30),
        "desc": "teaser", "content": f"<p>{LEAD}</p>" + body_html,
    }])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])
    handle_issue(data, cfg, 42, gh=gh, getter=http, page_getter=FakeHTTP(), now=bj(2026, 12, 28, 10, 5))
    paras = read_json(data / "docs" / "a" / f"{aid}.json")["paras"]
    assert paras[0] == LEAD_P
    return paras[1:]


def test_blockquote_paragraphs_are_prefixed_with_quote_mark(env):
    html = ("<blockquote><p>Patch early, patch often.</p><p>Second   quoted\nline.</p></blockquote>"
            "<p>After the quote.</p>")
    assert paras_of(env, html) == ["> Patch early, patch often.", "> Second quoted line.", "After the quote."]


def test_table_rows_become_paragraphs_with_cells_joined_by_pipes(env):
    html = ("<table><caption>Affected versions</caption>"
            "<thead><tr><th>Product</th><th>Version</th><th>Fixed</th></tr></thead>"
            "<tbody><tr><td>Router <b>X1</b></td><td>1.0 - 1.4</td><td>1.5</td></tr>"
            "<tr><td>Router X2</td><td></td><td>2.1</td></tr></tbody></table>"
            "<p>See vendor advisory.</p>")
    assert paras_of(env, html) == [
        "Affected versions",
        "Product | Version | Fixed",
        "Router X1 | 1.0 - 1.4 | 1.5",
        "Router X2 |  | 2.1",
        "See vendor advisory.",
    ]


def test_article_longer_than_60kb_is_truncated_with_a_notice(env):
    body = [f"第 {i} 段：" + "堆溢出利用细节。" * 40 for i in range(120)]   # 每段约 1KB（UTF-8），共约 120KB
    paras = paras_of(env, "".join(f"<p>{p}</p>" for p in body))

    total = sum(len(p.encode("utf-8")) for p in [LEAD_P] + paras)
    assert 58 * 1024 < total <= 60 * 1024
    assert "已截断" in paras[-1]
    kept = paras[:-1]
    assert kept[:-1] == body[:len(kept) - 1]          # 前面的段落原样保留
    assert body[len(kept) - 1].startswith(kept[-1])   # 最后一段可能被截短，但不会被改写


# 只有摘要的 feed（THN、先知等的常见情况）
TEASER = {"title": "Fuzzing the kernel network stack", "link": POST, "pub": bj(2026, 12, 27, 18, 30),
          "desc": "Three bugs found by fuzzing.", "content": "<p>Only a teaser, the rest is on the website.</p>"}

BODY_1 = ("We spent the last month fuzzing the Linux kernel network stack with syzkaller and found three "
          "distinct memory safety bugs, two of which are reachable from an unprivileged user namespace.")
BODY_2 = ("The first crash was a use-after-free in the packet scheduler, triggered when a qdisc is replaced "
          "while a packet is still queued on the old one. The fix landed in 6.13-rc3.")


def blog_page(article: str, title: str = "Fuzzing the kernel network stack") -> bytes:
    """真实博客页面的结构：导航、侧栏、页脚包着 <article>。"""
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{title} | Blog A</title><meta property='og:site_name' content='Blog A'>"
        "</head><body>"
        "<header><nav><a href='/'>Home</a> <a href='/about'>About</a> <a href='/rss'>RSS</a></nav></header>"
        f"<main><article><h1>{title}</h1>{article}</article></main>"
        "<aside><h3>Popular posts</h3><ul><li><a href='/p/1'>Older post one</a></li>"
        "<li><a href='/p/2'>Older post two</a></li></ul></aside>"
        "<footer><p>© 2026 Blog A. All rights reserved.</p></footer>"
        "</body></html>"
    ).encode("utf-8")


PAGE_ARTICLE = (
    f"<p>{BODY_1}</p>"
    "<h2>Setup</h2>"
    "<pre><code>$ ./syz-manager -config my.cfg\n  starting 8 VMs</code></pre>"
    f"<p>{BODY_2}</p>"
    "<blockquote><p>Always run with KASAN enabled.</p></blockquote>"
    "<table><tr><th>Bug</th><th>Fixed in</th></tr><tr><td>UAF in sch_api</td><td>6.13-rc3</td></tr></table>"
    "<p><img src='https://blog-a.example.com/crash.png' alt='crash'></p>"
)


def test_feed_without_fulltext_falls_back_to_original_page(env):
    cfg, data, http, items = crawl(env, [TEASER])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])
    pages = FakeHTTP({POST: blog_page(PAGE_ARTICLE)})

    handle_issue(data, cfg, 42, gh=gh, getter=http, page_getter=pages, now=bj(2026, 12, 28, 10, 5))

    art = read_json(data / "docs" / "a" / f"{aid}.json")
    assert art["url"] == POST and art["title"] == "Fuzzing the kernel network stack"
    assert art["paras"] == [
        BODY_1,
        "■ Setup",
        "    $ ./syz-manager -config my.cfg",
        "      starting 8 VMs",
        BODY_2,
        "> Always run with KASAN enabled.",
        "Bug | Fixed in",
        "UAF in sch_api | 6.13-rc3",
        "[图]",
    ]
    assert pages.calls == [POST]
    assert [it["id"] for it in read_json(data / "docs" / "reading.json")["items"]] == [aid]
    assert gh.titles == [(42, f"read: {aid} Fuzzing the kernel network stack")]
    assert len(gh.comments) == 1 and "原网页" in gh.comments[0][1] and "✅" in gh.comments[0][1]


WX_FEED = "https://wechat2rss.example.com/feed/abc.xml"
WX_POST = "https://mp.weixin.qq.com/s/AbCdEfGhIjKlMnOp"


def test_wechat_article_without_feed_fulltext_skips_original_page_and_comments_why(env):
    cfg, data, set_feeds = env
    set_feeds([("", "某安全公众号", WX_FEED)])
    from test_reading import rss_full
    from crawler.daily import run_daily
    http = FakeHTTP({WX_FEED: rss_full("某安全公众号", [{
        "title": "某 OA 前台 RCE 分析", "link": WX_POST, "pub": bj(2026, 12, 27, 20, 0),
        "desc": "本文分析某 OA 前台远程代码执行漏洞。", "content": "<p>本文分析某 OA 前台远程代码执行漏洞。</p>"}])})
    run_daily(data, cfg, getter=http, now=bj(2026, 12, 28, 7, 30))
    aid = read_json(data / "docs" / "feed" / "2026-12-28.json")["items"][0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])
    pages = FakeHTTP({WX_POST: blog_page(PAGE_ARTICLE)})   # 就算能抓到也不应该去抓

    handle_issue(data, cfg, 42, gh=gh, getter=http, page_getter=pages, now=bj(2026, 12, 28, 10, 5))

    assert pages.calls == []
    assert not (data / "docs" / "a" / f"{aid}.json").exists()
    assert read_json(data / "docs" / "reading.json")["items"] == []
    assert gh.titles == []
    assert len(gh.comments) == 1
    body = gh.comments[0][1]
    assert "只有摘要" in body and "微信文章不抓原网页" in body


def test_failure_comment_explains_each_reason_and_how_to_retry_with_an_address(env):
    cfg, data, http, items = crawl(env, [TEASER])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])

    handle_issue(data, cfg, 42, gh=gh, getter=http, page_getter=FakeHTTP(), now=bj(2026, 12, 28, 10, 5))

    assert not (data / "docs" / "a" / f"{aid}.json").exists()
    assert gh.issues[42]["state"] == "open" and gh.titles == []
    assert len(gh.comments) == 1
    body = gh.comments[0][1]
    assert "只有摘要" in body                       # feed 那一步为什么不行
    assert "404" in body                           # 原网页那一步为什么不行
    assert "issue 的正文" in body and "重新打开" in body and "Run workflow" in body and "`42`" in body


MIRROR = "https://mirror.example.org/2026/12/fuzzing-the-kernel.html"


def test_after_failure_adding_an_address_to_the_body_and_reopening_succeeds(env):
    cfg, data, http, items = crawl(env, [TEASER])
    aid = items[0]["id"]
    gh = FakeGitHub([issue(42, f"read: {aid}")])
    pages = FakeHTTP()   # 原网页 404
    handle_issue(data, cfg, 42, gh=gh, getter=http, page_getter=pages, now=bj(2026, 12, 28, 10, 5))
    assert len(gh.comments) == 1 and "⚠️" in gh.comments[0][1]

    # 用户在正文里补地址，关闭再重新打开（重新打开触发的是同一个入口）
    gh.issues[42]["body"] = f"原文打不开，换这个：\r\n{MIRROR}\r\n"
    pages.routes[MIRROR] = blog_page(PAGE_ARTICLE)
    handle_issue(data, cfg, 42, gh=gh, getter=http, page_getter=pages, now=bj(2026, 12, 28, 10, 30))

    art = read_json(data / "docs" / "a" / f"{aid}.json")
    assert art["paras"][0] == BODY_1 and "[图]" in art["paras"]
    assert art["title"] == "Fuzzing the kernel network stack" and art["url"] == POST   # 文章信息仍来自列表
    assert pages.calls[-1] == MIRROR
    assert [it["id"] for it in read_json(data / "docs" / "reading.json")["items"]] == [aid]
    assert gh.titles == [(42, f"read: {aid} Fuzzing the kernel network stack")]
    assert len(gh.comments) == 2
    assert "✅" in gh.comments[1][1] and MIRROR in gh.comments[1][1]


def test_article_missing_from_recent_lists_uses_address_in_issue_body(env):
    cfg, data, http, items = crawl(env, [TEASER])
    gh = FakeGitHub([issue(43, "read: 0123456789ab", body=f"{MIRROR}")])
    pages = FakeHTTP({MIRROR: blog_page(PAGE_ARTICLE, title="Old post about kernel fuzzing")})

    handle_issue(data, cfg, 43, gh=gh, getter=http, page_getter=pages, now=bj(2026, 12, 28, 10, 5))

    art = read_json(data / "docs" / "a" / "0123456789ab.json")
    assert art["url"] == MIRROR
    assert art["title"] == "Old post about kernel fuzzing"
    assert art["source"] == "Blog A"
    assert art["paras"][0] == BODY_1
    assert [it["issue"] for it in read_json(data / "docs" / "reading.json")["items"]] == [43]
    assert gh.titles == [(43, "read: 0123456789ab Old post about kernel fuzzing")]
    assert len(gh.comments) == 1 and "✅" in gh.comments[0][1]


def test_code_block_lines_separated_by_br_are_split(env):
    """公众号（wechat2rss 全文）的代码块：每行一个 <span>，行之间用 <br>，空格是 &nbsp;。"""
    html = ('<pre><code><span><span>curl -sk&nbsp;https://t.example.com/</span></span><span><br /></span>'
            '<span><span>&nbsp;&nbsp;├─ print_r 回显</span></span><span><br /></span>'
            '<span><span>grep -oE livewire blog.html</span></span></code></pre>')
    assert paras_of(env, html) == [
        "    curl -sk https://t.example.com/",
        "      ├─ print_r 回显",
        "    grep -oE livewire blog.html",
    ]


def test_inline_code_on_original_page_stays_inside_its_paragraph(env):
    """trafilatura 把行内 <code> 输出成段落里的 <pre>，不能当成代码块拆开。"""
    cfg, data, http, items = crawl(env, [TEASER])
    aid = items[0]["id"]
    article = (f"<p>{BODY_1}</p>"
               "<p>The form uses <code>&lt;s:textfield&gt;</code> to render the card number input field.</p>"
               f"<p>{BODY_2}</p><pre><code>mvn package\njava -jar app.jar</code></pre>")
    gh = FakeGitHub([issue(42, f"read: {aid}")])
    handle_issue(data, cfg, 42, gh=gh, getter=http, page_getter=FakeHTTP({POST: blog_page(article)}),
                 now=bj(2026, 12, 28, 10, 5))

    assert read_json(data / "docs" / "a" / f"{aid}.json")["paras"] == [
        BODY_1,
        "The form uses <s:textfield> to render the card number input field.",
        BODY_2,
        "    mvn package",
        "    java -jar app.jar",
    ]
