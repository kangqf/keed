/* 核心模块单元测试：JSON / HTML 清洗 / 榜单与正文解析 / 请求构造 / 字体目录扫描 */
#define _DARWIN_C_SOURCE 1
#define _POSIX_C_SOURCE 200809L

#include "../src/font.h"
#include "../src/json.h"
#include "../src/keed_cache.h"
#include "../src/sources.h"
#include "../src/text.h"
#include "../src/util.h"

#include <dirent.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
extern void tzset(void);

static int passed = 0, failed = 0;

#define CHECK(cond, msg)                                                       \
    do {                                                                       \
        if (cond) {                                                            \
            passed++;                                                          \
        } else {                                                               \
            failed++;                                                          \
            printf("FAIL %s:%d  %s\n", __FILE__, __LINE__, msg);               \
        }                                                                      \
    } while (0)

static int has_hdr(const HttpRequest *req, const char *want) {
    for (int i = 0; i < req->nheaders; i++)
        if (req->headers[i] && strcmp(req->headers[i], want) == 0) return 1;
    return 0;
}

static char *read_fixture(const char *name) {
    char path[512];
    snprintf(path, sizeof(path), "tests/fixtures/%s", name);
    size_t len = 0;
    char *s = read_file(path, &len);
    if (!s) {
        printf("FATAL missing fixture %s\n", path);
        exit(2);
    }
    return s;
}

static void test_json(void) {
    const char *src = "{\"a\":\"\\u4eca\\u65e5\",\"b\":[1,2.5,{\"c\":true}],\"d\":null,\"e\":\"x\\ny\"}";
    char *err = NULL;
    JVal *v = json_parse(src, strlen(src), &err);
    CHECK(v && v->type == JSON_OBJ, "json object parses");
    CHECK(v && strcmp(json_str(v, "a"), "今日") == 0, "json \\u escape decodes UTF-8");
    CHECK(v && json_int(v, "b", -1) == -1, "json_int on array returns default");
    if (v) {
        const JVal *b = json_obj_get(v, "b");
        CHECK(b && json_len(b) == 3, "json array length");
        CHECK(json_arr_get(b, 1) && json_arr_get(b, 1)->type == JSON_NUM &&
                  json_arr_get(b, 1)->u.num.d == 2.5,
              "json float number");
        CHECK(json_bool(json_arr_get(b, 2), "c", 0) == 1, "json nested bool");
        CHECK(json_obj_get(v, "d") && json_obj_get(v, "d")->type == JSON_NULL, "json null");
        CHECK(strcmp(json_str(v, "e"), "x\ny") == 0, "json newline escape");
    }
    json_free(v);
    CHECK(json_parse("{bad", 4, &err) == NULL && err != NULL, "json invalid reports error");
    free(err);

    const char *arr = "[{\"id\":\"a\"},{\"id\":2}]";
    JVal *a = json_parse(arr, strlen(arr), NULL);
    CHECK(a && json_len(a) == 2, "json root array");
    char *id2 = json_scalar_to_str(json_arr_get(a, 1), "id");
    CHECK(id2 && strcmp(id2, "2") == 0, "json scalar number to string");
    free(id2);
    json_free(a);
}

static void test_text_helpers(void) {
    char *e = text_decode_entities("A&amp;B&#x4ECA;&#22825;&hellip;&nbsp;&unknown;");
    CHECK(strcmp(e, "A&B今天… &unknown;") == 0, "decode entities");
    free(e);

    StrList lines = text_html_lines(
        "<div>第一段<br>第二行</div><script>var x=1;</script>"
        "<p>第三&nbsp;&nbsp;段</p><p></p>");
    CHECK(lines.n == 3, "html lines count");
    if (lines.n == 3) {
        CHECK(strcmp(lines.v[0], "第一段") == 0, "html line 1");
        CHECK(strcmp(lines.v[1], "第二行") == 0, "html line 2");
        CHECK(strcmp(lines.v[2], "第三 段") == 0, "html line 3 with nbsp collapsed");
    }
    strlist_free(&lines);

    char *t = text_headline("  这是一段   很长的标题文字用来测试截断  ", 10);
    CHECK(utf8_count(t, strlen(t)) == 11, "headline truncates to max+ellipsis");
    CHECK(strstr(t, "…") != NULL, "headline ends with ellipsis");
    free(t);

    char buf[32];
    format_hot(14130851, buf, sizeof(buf));
    CHECK(strcmp(buf, "1413.1万") == 0, "format_hot 1413.1万");
    format_hot(843697, buf, sizeof(buf));
    CHECK(strcmp(buf, "84.4万") == 0, "format_hot 84.4万");
    format_hot(100000000, buf, sizeof(buf));
    CHECK(strcmp(buf, "1亿") == 0, "format_hot 1亿");
    format_hot(1234, buf, sizeof(buf));
    CHECK(strcmp(buf, "1234") == 0, "format_hot small");

    format_datetime_prefix("2026-12-24 19:34:24", buf, sizeof(buf));
    CHECK(strcmp(buf, "12-24 19:34") == 0, "format datetime prefix");
    format_datetime_prefix("bad", buf, sizeof(buf));
    CHECK(buf[0] == '\0', "format datetime invalid");

    format_time_epoch(1798112100LL, buf, sizeof(buf));
    CHECK(strlen(buf) == 11 && buf[2] == '-' && buf[5] == ' ' && buf[8] == ':',
          "format epoch -> MM-DD HH:MM");
}

static void test_qq(void) {
    char *json = read_fixture("qq_rank.json");
    ItemList list;
    itemlist_init(&list);
    char *err = NULL;
    int rc = sources_parse_qq_rank(json, strlen(json), &list, &err);
    CHECK(rc == 0 && err == NULL, "qq rank parses");
    CHECK(list.n == 50, "qq rank has 50 items after dropping TIP");
    if (list.n > 0) {
        Item *it = &list.v[0];
        CHECK(strcmp(it->kind, "qq") == 0, "qq rank kind");
        CHECK(strcmp(it->id, "20261224A04ZSD00") == 0, "qq rank first id");
        CHECK(strstr(it->title, "这一年") != NULL, "qq rank first title");
        CHECK(it->hot == 843697, "qq rank hot score");
        CHECK(strlen(it->time_text) == 11, "qq rank time text");
        CHECK(strstr(it->url, "view.inews.qq.com/k/20261224A04ZSD00") != NULL, "qq rank url");
    }
    /* 热点榜显示 hotEvent.title（与腾讯新闻网页/App 热点榜一致），而不是文章长标题 */
    if (list.n > 1) {
        CHECK(strcmp(list.v[1].title, "中美经贸休战期延长6个月") == 0,
              "qq rank uses hotEvent title for list display");
    }
    itemlist_free(&list);
    free(err);
    err = NULL;

    /* 榜单解析失败路径 */
    rc = sources_parse_qq_rank("not json", 8, &list, &err);
    CHECK(rc == -1 && err != NULL, "qq rank invalid json errors");
    free(err);
    free(json);

    json = read_fixture("qq_channel_tech.json");
    itemlist_init(&list);
    err = NULL;
    Cursor next;
    int has_more = 0;
    const Feed *tech = sources_find("qq_tech");
    CHECK(tech && tech->mode == FEED_QQ_CHANNEL, "qq_tech feed defined");
    HttpRequest req;
    sources_build_request(tech, NULL, &req);
    CHECK(strcmp(req.method, "POST") == 0, "qq channel uses POST");
    CHECK(strncmp(req.url, "https://i.news.qq.com/web_feed/getHotModuleList?_t=", 51) == 0,
          "qq channel url with cache buster");
    CHECK(has_hdr(&req, "Cache-Control: no-cache") && has_hdr(&req, "Pragma: no-cache"),
          "qq channel no-cache headers");
    CHECK(strstr(req.body, "\"flush_num\":1") != NULL, "qq channel body flush_num 1");
    CHECK(strstr(req.body, "\"channel_id\":\"news_news_tech\"") != NULL, "qq channel body channel_id");
    Cursor p2 = {1, 2, 0};
    sources_build_request(tech, &p2, &req);
    CHECK(strstr(req.body, "\"flush_num\":2") != NULL, "qq channel body flush_num 2");

    rc = sources_parse_page(tech, json, strlen(json), NULL, &list, &next, &has_more, &err);
    CHECK(rc == 0, "qq channel page parses");
    CHECK(list.n == 18, "qq channel keeps 18 text articles");
    CHECK(has_more == 1 && next.valid && next.page == 2, "qq channel next page 2");
    if (list.n > 0) {
        Item *it = &list.v[0];
        CHECK(strcmp(it->source, "财联社") == 0, "qq channel source from media_info");
        CHECK(strcmp(it->time_text, "12-24 19:00") == 0, "qq channel publish time formatted");
        CHECK(strstr(it->title, "Anthropic") != NULL, "qq channel first title");
        CHECK(strlen(it->abstract) > 0, "qq channel abstract populated");
    }
    itemlist_free(&list);
    free(err);
    free(json);

    /* 正文：频道文章 + 热榜文章 */
    json = read_fixture("qq_channel_article.html");
    Item item;
    memset(&item, 0, sizeof(item));
    item.title = xstrdup("列表标题");
    item.source = xstrdup("财联社");
    item.time_text = xstrdup("12-24 19:00");
    Doc doc;
    err = NULL;
    rc = text_parse_qq_article(json, &item, &doc, &err);
    CHECK(rc == 0, "qq article parses");
    CHECK(doc.nparas >= 1, "qq article has paragraphs");
    {
        int bad = 0;
        for (int i = 0; i < doc.nparas; i++) {
            if (strstr(doc.paras[i], "听全文") || strstr(doc.paras[i], "责任编辑")) bad++;
        }
        CHECK(bad == 0, "qq article paragraphs cleaned");
        CHECK(doc.time_text && strlen(doc.time_text) > 0, "qq article datetime found");
        CHECK(doc.source && strlen(doc.source) > 0, "qq article source found");
        CHECK(doc.title && strlen(doc.title) > 0, "qq article title found");
    }
    doc_free(&doc);
    free(json);

    json = read_fixture("qq_article.html");
    rc = text_parse_qq_article(json, &item, &doc, &err);
    CHECK(rc == 0 && doc.nparas >= 1, "qq hot article parses");
    for (int i = 0; i < doc.nparas; i++) {
        CHECK(strstr(doc.paras[i], "听全文") == NULL, "qq hot article no widget text");
    }
    doc_free(&doc);
    free(json);
    item_free(&item);
}

static void test_toutiao(void) {
    char *json = read_fixture("tt_hot.json");
    ItemList list;
    itemlist_init(&list);
    char *err = NULL;
    int rc = sources_parse_toutiao_hot(json, strlen(json), &list, &err);
    CHECK(rc == 0 && list.n == 50, "tt hot 50 items");
    if (list.n > 0) {
        Item *it = &list.v[0];
        CHECK(strcmp(it->kind, "tt_topic") == 0, "tt hot kind");
        CHECK(it->cluster && strcmp(it->cluster, "7722761928359022122") == 0, "tt hot cluster");
        CHECK(it->hot == 14130851, "tt hot hotvalue");
        CHECK(strcmp(it->label, "hot") == 0, "tt hot label");
    }
    itemlist_free(&list);
    free(err);
    free(json);

    const Feed *fin = sources_find("tt_finance");
    CHECK(fin && fin->mode == FEED_TT_CHANNEL, "tt_finance feed defined");
    HttpRequest req;
    Cursor cur = {1, 0, 1798107301LL};
    sources_build_request(fin, &cur, &req);
    CHECK(strcmp(req.method, "GET") == 0, "tt channel GET");
    CHECK(strstr(req.url, "i.snssdk.com/api/news/feed/v88/") != NULL, "tt channel url");
    CHECK(strstr(req.url, "category=news_finance") != NULL, "tt channel category");
    CHECK(strstr(req.url, "max_behot_time=1798107301") != NULL, "tt channel cursor param");

    json = read_fixture("tt_channel_finance.json");
    itemlist_init(&list);
    Cursor next;
    int has_more = 0;
    err = NULL;
    rc = sources_parse_page(fin, json, strlen(json), NULL, &list, &next, &has_more, &err);
    CHECK(rc == 0, "tt channel parses");
    CHECK(list.n == 8, "tt channel keeps 6 micro + 2 articles");
    int micros = 0, arts = 0;
    for (int i = 0; i < list.n; i++) {
        if (strcmp(list.v[i].kind, "tt_micro") == 0) micros++;
        if (strcmp(list.v[i].kind, "tt_article") == 0) arts++;
    }
    CHECK(micros == 6 && arts == 2, "tt channel mix matches fixture");
    CHECK(list.n > 0 && strcmp(list.v[0].kind, "tt_micro") == 0 &&
              strcmp(list.v[0].source, "江钟鸣") == 0,
          "tt micro author from user.name");
    CHECK(has_more == 1 && next.valid && next.max_behot_time > 0, "tt channel next cursor");
    CHECK(list.n > 0 && strlen(list.v[0].text) > 20, "tt micro carries full text");
    itemlist_free(&list);
    free(err);
    free(json);

    json = read_fixture("tt_channel_finance_p2.json");
    Cursor cur2;
    cur2.valid = 1;
    cur2.max_behot_time = next.max_behot_time;
    itemlist_init(&list);
    err = NULL;
    rc = sources_parse_page(fin, json, strlen(json), &cur2, &list, &next, &has_more, &err);
    CHECK(rc == 0 && list.n >= 6, "tt channel page 2 parses");
    CHECK(next.valid && next.max_behot_time > 0, "tt channel page 2 cursor");
    itemlist_free(&list);
    free(err);
    free(json);

    /* 微头条正文 */
    Item micro;
    memset(&micro, 0, sizeof(micro));
    micro.title = xstrdup("微头条标题");
    micro.source = xstrdup("头条用户");
    micro.text = xstrdup("第一段内容\n第二段内容");
    Doc doc;
    rc = text_parse_toutiao_micro(&micro, &doc, NULL);
    CHECK(rc == 0 && doc.nparas == 2, "tt micro splits lines into paragraphs");
    doc_free(&doc);
    item_free(&micro);

    /* 头条文章正文 */
    json = read_fixture("tt_article.html");
    Item art;
    memset(&art, 0, sizeof(art));
    art.title = xstrdup("手机为啥卖不动了");
    art.source = xstrdup("钛媒体");
    art.time_text = xstrdup("12-24 10:00");
    err = NULL;
    rc = text_parse_toutiao_article(json, &art, &doc, &err);
    CHECK(rc == 0 && doc.nparas >= 1, "tt article parses paragraphs");
    {
        int bad = 0;
        for (int i = 0; i < doc.nparas; i++) {
            if (strstr(doc.paras[i], "去听全文")) bad++;
        }
        CHECK(bad == 0, "tt article removes 去听全文 chrome");
        CHECK(doc.title && !strstr(doc.title, "今日头条"), "tt article title strips suffix");
    }
    doc_free(&doc);
    free(json);
    item_free(&art);

    /* 热榜话题聚合 */
    char *header = read_fixture("tt_topic.json");
    char *feed = read_fixture("tt_feed.json");
    Item topic;
    memset(&topic, 0, sizeof(topic));
    topic.title = xstrdup("列表里的标题");
    topic.cluster = xstrdup("7722761928359022122");
    err = NULL;
    rc = text_parse_toutiao_topic(header, strlen(header), feed, strlen(feed), &topic, &doc, &err);
    CHECK(rc == 0, "tt topic parses");
    CHECK(doc.nparas > 0, "tt topic has posts");
    CHECK(doc.title && strlen(doc.title) > 0, "tt topic title from header");
    CHECK(doc.nparas > 0 && strstr(doc.paras[0], "· 微头条 1/") != NULL, "tt topic post header");
    doc_free(&doc);
    free(header);
    free(feed);
    item_free(&topic);
}

static void test_feeds_table(void) {
    int n = 0;
    const Feed *qq = sources_qq_feeds(&n);
    CHECK(n == 27 && strcmp(qq[0].key, "qq_board") == 0, "27 qq feeds including board");
    const Feed *tt = sources_tt_feeds(&n);
    CHECK(n == 26 && strcmp(tt[0].key, "tt_board") == 0, "26 tt feeds including board");
    const Feed *qs = sources_qq_sections(&n);
    CHECK(n == 26, "26 qq sections");
    const Feed *ts = sources_tt_sections(&n);
    CHECK(n == 25, "25 tt sections");
    CHECK(sources_find("tt_hot") && strcmp(sources_find("tt_hot")->title, "今日头条 · 热点") == 0,
          "tt_hot resolves to channel not board");
    CHECK(sources_find("qq_nope") == NULL, "unknown feed key");

    /* 全部板块 key 唯一、标题不重复、板块顺序与 feeds 表一致 */
    int dup = 0;
    for (int i = 0; i < n; i++) {
        for (int j = 0; j < n; j++) {
            if (i == j) continue;
            if (strcmp(qs[i].key, qs[j].key) == 0 || strcmp(qs[i].title, qs[j].title) == 0) dup++;
            if (strcmp(ts[i].key, ts[j].key) == 0 || strcmp(ts[i].title, ts[j].title) == 0) dup++;
        }
    }
    CHECK(dup == 0, "section keys and titles unique");
    CHECK(strcmp(qs[0].key, qq[1].key) == 0 && strcmp(ts[0].key, tt[1].key) == 0,
          "sections start right after board feed");

    /* 腾讯 getPCList 板块：请求走 getPCList，首页 forward=2，翻页 forward=1，带 is_local_chlid */
    const Feed *hist = sources_find("qq_history");
    CHECK(hist && hist->mode == FEED_QQ_PC && strcmp(hist->channel, "news_news_history") == 0,
          "qq_history uses getPCList mode");
    HttpRequest req;
    Cursor cur;
    memset(&cur, 0, sizeof(cur));
    sources_build_request(hist, &cur, &req);
    CHECK(strcmp(req.method, "POST") == 0 &&
              strncmp(req.url, "https://i.news.qq.com/web_feed/getPCList?_t=", 44) == 0 &&
              has_hdr(&req, "Cache-Control: no-cache"),
          "qq pc request url with cache buster");
    CHECK(strstr(req.url, "_t=") != NULL, "qq pc cache buster present");
    CHECK(strstr(req.body, "\"channel_id\":\"news_news_history\"") != NULL, "qq pc body channel");
    CHECK(strstr(req.body, "\"forward\":\"2\"") != NULL, "qq pc first page forward=2");
    CHECK(strstr(req.body, "\"is_local_chlid\":\"0\"") != NULL, "qq pc body is_local_chlid");
    CHECK(strstr(req.body, "\"flush_num\":1") != NULL, "qq pc first page flush_num=1");
    cur.valid = 1;
    cur.page = 2;
    sources_build_request(hist, &cur, &req);
    CHECK(strstr(req.body, "\"forward\":\"1\"") != NULL && strstr(req.body, "\"flush_num\":2") != NULL,
          "qq pc next page forward=1 flush_num=2");
    /* getHotModuleList 板块仍走原接口、始终 forward=2 */
    const Feed *top = sources_find("qq_top");
    CHECK(top && top->mode == FEED_QQ_CHANNEL, "qq_top keeps hot module mode");
    sources_build_request(top, &cur, &req);
    CHECK(strncmp(req.url, "https://i.news.qq.com/web_feed/getHotModuleList?_t=", 51) == 0 &&
              strstr(req.body, "\"forward\":\"2\"") != NULL &&
              strstr(req.body, "\"is_local_chlid\"") == NULL,
          "qq hot module request unchanged");
    /* 头条新板块走 v88 频道接口 */
    const Feed *home = sources_find("tt_home");
    CHECK(home && home->mode == FEED_TT_CHANNEL && strcmp(home->channel, "news_home") == 0,
          "tt_home category");
    sources_build_request(home, &cur, &req);
    CHECK(strstr(req.url, "category=news_home") != NULL && strstr(req.url, "&_t=") != NULL,
          "tt_home request category with cache buster");
    CHECK(has_hdr(&req, "Cache-Control: no-cache"), "tt_home no-cache header");
    /* 腾讯热榜/头条热榜也带唯一 _t 与 no-cache，且每次调用 _t 不同 */
    const Feed *qqrank = sources_find("qq_board");
    const Feed *ttrank = sources_find("tt_board");
    CHECK(qqrank && ttrank, "rank feeds defined");
    HttpRequest r1, r2;
    memset(&r1, 0, sizeof(r1));
    memset(&r2, 0, sizeof(r2));
    sources_build_request(qqrank, NULL, &r1);
    sources_build_request(qqrank, NULL, &r2);
    CHECK(strstr(r1.url, "hot_ranking_list?page_size=50&_t=") != NULL &&
              has_hdr(&r1, "Cache-Control: no-cache"),
          "qq rank url cache buster + no-cache");
    CHECK(strcmp(r1.url, r2.url) != 0, "qq rank cache buster differs each request");
    sources_build_request(ttrank, NULL, &r1);
    CHECK(strstr(r1.url, "hot-board/?origin=toutiao_pc&_t=") != NULL &&
              has_hdr(&r1, "Pragma: no-cache"),
          "tt rank url cache buster + no-cache");

    /* getPCList 只有前两页有效：第 1 页 has_more=1，第 2 页 has_more 清零，避免「加载更多」卡住 */
    {
        char *fixture = read_fixture("qq_channel_tech.json");
        ItemList out;
        itemlist_init(&out);
        Cursor nc;
        int hm = -1;
        char *err = NULL;
        Cursor c1;
        memset(&c1, 0, sizeof(c1));
        int rc = sources_parse_page(hist, fixture, strlen(fixture), &c1, &out, &nc, &hm, &err);
        CHECK(rc == 0 && hm == 1 && nc.valid && nc.page == 2, "qq pc page 1 allows load more");
        Cursor c2 = nc;
        ItemList out2;
        itemlist_init(&out2);
        hm = -1;
        rc = sources_parse_page(hist, fixture, strlen(fixture), &c2, &out2, &nc, &hm, &err);
        CHECK(rc == 0 && hm == 0 && out2.n > 0, "qq pc page 2 stops load more");
        /* 普通 getHotModuleList 板块第 2 页仍允许继续加载 */
        const Feed *top2 = sources_find("qq_top");
        hm = -1;
        rc = sources_parse_page(top2, fixture, strlen(fixture), &c2, &out2, &nc, &hm, &err);
        CHECK(rc == 0 && hm == 1, "qq hot module page 2 keeps load more");
        itemlist_free(&out);
        itemlist_free(&out2);
        free(err);
        free(fixture);
    }
}


/* 字体目录扫描：内置 + 额外字体文件夹 + CJK 校验 + 变体过滤 + Bold 同族配对 + 显示名 */
static void test_font_catalog(void) {
    char tmpl[] = "/tmp/nr-fonttest-XXXXXX";
    char *dir = mkdtemp(tmpl);
    CHECK(dir != NULL, "font test temp dir");
    if (!dir) return;
    char absreg[PATH_MAX], absbold[PATH_MAX];
    CHECK(realpath("fonts/noto/NotoSansSC-Regular.otf", absreg) != NULL, "realpath bundled regular");
    CHECK(realpath("fonts/noto/NotoSansSC-Bold.otf", absbold) != NULL, "realpath bundled bold");
    char p1[PATH_MAX], p2[PATH_MAX], pbad[PATH_MAX], pital[PATH_MAX];
    snprintf(p1, sizeof(p1), "%s/SampleSong-Regular.otf", dir);
    snprintf(p2, sizeof(p2), "%s/SampleSong-Bold.otf", dir);
    snprintf(pbad, sizeof(pbad), "%s/Broken-Regular.ttf", dir);
    snprintf(pital, sizeof(pital), "%s/SampleSong-Italic.otf", dir);
    CHECK(symlink(absreg, p1) == 0 && symlink(absbold, p2) == 0, "symlink sample fonts");
    CHECK(symlink(absreg, pital) == 0, "symlink italic variant");
    CHECK(write_file(pbad, "not a font file", 15) == 0, "write broken font file");

    FontCatalog c;
    font_catalog_init(&c);
    int n = font_catalog_scan(&c, "fonts/noto", dir);
    CHECK(n >= 2, "catalog scans bundled + extra font dir");
    int ib = -1, is = -1, bad_or_variant = 0;
    for (int i = 0; i < c.n; i++) {
        FontEntry *e = &c.v[i];
        if (strcmp(e->name, "思源黑体") == 0) ib = i;
        if (strcmp(e->name, "SampleSong") == 0) is = i;
        if (strstr(e->name, "Bold") || strstr(e->name, "Italic") || strstr(e->name, "Broken") ||
            strstr(e->path, "Bold") || strstr(e->path, "Italic") || strstr(e->path, "Broken"))
            bad_or_variant++;
    }
    CHECK(bad_or_variant == 0, "Bold/Italic variants and unusable fonts are not listed");
    CHECK(ib >= 0 && strcmp(c.v[ib].source, "内置") == 0 &&
              strstr(c.v[ib].path, "NotoSansSC-Regular.otf") != NULL,
          "bundled font listed first as 内置 思源黑体");
    CHECK(ib == 0, "bundled font is the first catalog entry");
    CHECK(is >= 0 && strcmp(c.v[is].source, "字体文件夹") == 0 &&
              strstr(c.v[is].path, "SampleSong-Regular.otf") != NULL,
          "extra dir font listed as 字体文件夹");
    if (ib >= 0) {
        char *bb = font_bold_sibling(c.v[ib].path);
        CHECK(bb && strstr(bb, "NotoSansSC-Bold.otf") != NULL, "bundled bold sibling paired");
        free(bb);
    }
    if (is >= 0) {
        char *bs = font_bold_sibling(c.v[is].path);
        CHECK(bs && strstr(bs, "SampleSong-Bold.otf") != NULL, "same-family bold sibling paired");
        Font *f = font_load(c.v[is].path, bs);
        CHECK(font_ready(f), "selected font loads with paired bold");
        CHECK(font_regular_path(f) && strcmp(font_regular_path(f), c.v[is].path) == 0,
              "font_regular_path reports loaded file");
        CHECK(font_measure(f, "新闻", (int)strlen("新闻"), 24, 0) > 0, "selected font renders CJK glyphs");
        /* 字体粗细档位映射与渲染差异：细 < 常规 < 特粗（墨迹像素数） */
        CHECK(font_weight_style(0) == FONT_STYLE_THIN && font_weight_style(1) == FONT_STYLE_REGULAR &&
                  font_weight_style(2) == FONT_STYLE_MEDIUM && font_weight_style(3) == FONT_STYLE_BOLD &&
                  font_weight_style(4) == FONT_STYLE_HEAVY,
              "weight levels map to glyph styles");
        CHECK(strcmp(font_weight_name(0), "细") == 0 && strcmp(font_weight_name(1), "常规") == 0 &&
                  strcmp(font_weight_name(2), "中粗") == 0 && strcmp(font_weight_name(3), "粗") == 0 &&
                  strcmp(font_weight_name(4), "特粗") == 0,
              "weight level names");
        CHECK(font_weight_style(99) == FONT_STYLE_HEAVY && font_weight_style(-3) == FONT_STYLE_THIN,
              "weight style clamps out-of-range");
        {
            Canvas cv;
            canvas_init(&cv, 180, 64);
            int ink[3] = {0, 0, 0};
            const int styles[3] = {FONT_STYLE_THIN, FONT_STYLE_REGULAR, FONT_STYLE_HEAVY};
            for (int k = 0; k < 3; k++) {
                canvas_clear(&cv, 255);
                font_draw(&cv, f, 4, 44, "新闻", (int)strlen("新闻"), 32, styles[k], 0);
                for (int i = 0; i < cv.w * cv.h; i++)
                    if (cv.px[i] < 128) ink[k]++;
            }
            CHECK(ink[0] > 0 && ink[1] > ink[0], "thin style draws fewer ink pixels than regular");
            CHECK(ink[2] > ink[1], "heavy style draws more ink pixels than regular");
            canvas_free(&cv);
        }
        font_free(f);
        free(bs);
    }
    font_catalog_free(&c);

    char *nm = font_display_name("/x/y/MyFont-Regular.ttf", 0);
    CHECK(nm && strcmp(nm, "MyFont") == 0, "display name strips -Regular");
    free(nm);
    nm = font_display_name("/x/y/Plain.otf", 0);
    CHECK(nm && strcmp(nm, "Plain") == 0, "display name strips extension");
    free(nm);
    nm = font_display_name("/whatever/NotoSansSC-Regular.otf", 1);
    CHECK(nm && strcmp(nm, "思源黑体") == 0, "bundled display name is 思源黑体");
    free(nm);
    const char *legacy = "legacy-name.ttf";
    nm = font_display_name(legacy, 0);
    CHECK(nm && strcmp(nm, "legacy-name") == 0, "display name handles bare filename");
    free(nm);

    unlink(p1);
    unlink(p2);
    unlink(pbad);
    unlink(pital);
    rmdir(dir);
}

static void test_request_no_cache(void) {
    /* 所有列表请求：都带唯一 _t 与 no-cache，且头部数量不超过透传上限 8 */
    int n = 0;
    const Feed *feeds = sources_qq_feeds(&n);
    for (int i = 0; i < n; i++) {
        HttpRequest req;
        sources_build_request(&feeds[i], NULL, &req);
        CHECK(req.nheaders <= 8 && has_hdr(&req, "Cache-Control: no-cache") &&
                  has_hdr(&req, "Pragma: no-cache") && strstr(req.url, "_t=") != NULL,
              "qq list request cache-busting + no-cache within header limit");
    }
    feeds = sources_tt_feeds(&n);
    for (int i = 0; i < n; i++) {
        HttpRequest req;
        sources_build_request(&feeds[i], NULL, &req);
        CHECK(req.nheaders <= 8 && has_hdr(&req, "Cache-Control: no-cache") &&
                  has_hdr(&req, "Pragma: no-cache") && strstr(req.url, "_t=") != NULL,
              "tt list request cache-busting + no-cache within header limit");
    }
    /* 正文与话题请求同样声明 no-cache（在线阅读不要旧缓存内容） */
    Item qq;
    memset(&qq, 0, sizeof(qq));
    qq.id = (char *)"20261225A0001";
    HttpRequest req;
    sources_build_qq_article_request(&qq, &req);
    CHECK(req.nheaders <= 8 && has_hdr(&req, "Cache-Control: no-cache") &&
              has_hdr(&req, "Pragma: no-cache"),
          "qq article request no-cache");
    Item tt;
    memset(&tt, 0, sizeof(tt));
    tt.id = (char *)"7400000000000000001";
    tt.group_id = (char *)"7400000000000000001";
    sources_build_tt_article_request(&tt, &req);
    CHECK(req.nheaders <= 8 && has_hdr(&req, "Cache-Control: no-cache") &&
              has_hdr(&req, "Pragma: no-cache"),
          "tt article request no-cache");
    tt.cluster = (char *)"7400000000000000002";
    HttpRequest hreq, freq;
    sources_build_topic_requests(&tt, &hreq, &freq);
    CHECK(hreq.nheaders <= 8 && has_hdr(&hreq, "Cache-Control: no-cache") &&
              freq.nheaders <= 8 && has_hdr(&freq, "Cache-Control: no-cache"),
          "tt topic requests no-cache");
}

/* ------------------------------------------------------------------ */
/* keed: 精读：待读列表 / 全文 JSON（样本由 scripts/sync_keed_fixtures.sh 从仓库根同步）     */
/* ------------------------------------------------------------------ */

static void test_keed_requests(void) {
    unsetenv("NEWSREADER_KEED_SITE");
    CHECK(strcmp(sources_keed_site(), "https://kangqingfei.cn/keed") == 0,
          "keed 站点根默认 https://kangqingfei.cn/keed");
    HttpRequest req;
    sources_build_keed_list_request(&req);
    CHECK(strcmp(req.method, "GET") == 0, "keed 待读列表 GET");
    CHECK(strncmp(req.url, "https://kangqingfei.cn/keed/reading.json?_t=", 44) == 0,
          "keed 待读列表地址 = 站点根/reading.json 且带 _t 防缓存参数");
    CHECK(req.nheaders <= 8 && has_hdr(&req, "Cache-Control: no-cache"),
          "keed 待读列表声明 no-cache");
    char first[1024];
    snprintf(first, sizeof(first), "%s", req.url);
    sources_build_keed_list_request(&req);
    CHECK(strcmp(first, req.url) != 0, "keed 待读列表每次请求 _t 不同");
    /* 通过统一分页入口（open_feed / 自动刷新走这条路）构造出的也是同一个地址 */
    const Feed *kf = sources_find("keed");
    CHECK(kf && kf == sources_keed_feed() && kf->mode == FEED_KEED, "sources_find(keed) 找到精读数据源");
    if (kf) {
        sources_build_request(kf, NULL, &req);
        CHECK(strncmp(req.url, "https://kangqingfei.cn/keed/reading.json?_t=", 44) == 0,
              "统一入口构造 keed 待读列表请求");
    }

    Item it;
    memset(&it, 0, sizeof(it));
    it.kind = (char *)"keed";
    it.id = (char *)"cf2293cd6388";
    sources_build_keed_article_request(&it, &req);
    CHECK(strcmp(req.method, "GET") == 0 &&
              strcmp(req.url, "https://kangqingfei.cn/keed/a/cf2293cd6388.json") == 0,
          "keed 全文地址 = 站点根/a/<id>.json");

    /* 运行时用 NEWSREADER_KEED_SITE 覆盖站点根（末尾斜杠去掉） */
    setenv("NEWSREADER_KEED_SITE", "http://192.168.1.5:8000/k/", 1);
    CHECK(strcmp(sources_keed_site(), "http://192.168.1.5:8000/k") == 0,
          "NEWSREADER_KEED_SITE 覆盖站点根并去掉末尾斜杠");
    sources_build_keed_list_request(&req);
    CHECK(strncmp(req.url, "http://192.168.1.5:8000/k/reading.json?_t=", 42) == 0,
          "覆盖后待读列表走新站点根");
    sources_build_keed_article_request(&it, &req);
    CHECK(strcmp(req.url, "http://192.168.1.5:8000/k/a/cf2293cd6388.json") == 0,
          "覆盖后全文走新站点根");
    setenv("NEWSREADER_KEED_SITE", "", 1);
    CHECK(strcmp(sources_keed_site(), "https://kangqingfei.cn/keed") == 0,
          "NEWSREADER_KEED_SITE 为空时回到默认站点根");
    unsetenv("NEWSREADER_KEED_SITE");
}

static void test_keed_list(void) {
    char *body = read_fixture("keed/reading.json");
    ItemList list;
    itemlist_init(&list);
    char *err = NULL;
    int rc = sources_parse_keed_list(body, strlen(body), &list, &err);
    CHECK(rc == 0 && err == NULL, "keed 待读列表样本解析成功");
    CHECK(list.n == 4, "keed 待读列表样本 4 篇");
    if (list.n == 4) {
        /* keed: 票 13 新增的带图公众号文章（issue 44，最新标记，排第一） */
        CHECK(list.v[0].kind && strcmp(list.v[0].kind, "keed") == 0 && strcmp(list.v[0].id, "35a6018df9b8") == 0 &&
                  strcmp(list.v[0].title, "某 CMS 前台 SQL 注入：从补丁对比到利用") == 0 &&
                  strcmp(list.v[0].source, "某安全公众号") == 0,
              "keed 第 1 篇（带图公众号文章）id、标题与来源");
        Item *a = &list.v[1];
        CHECK(a->kind && strcmp(a->kind, "keed") == 0, "keed 条目 kind=keed");
        CHECK(a->id && strcmp(a->id, "ce9ff8e08369") == 0, "keed 条目 id 保持列表顺序");
        CHECK(a->title && strcmp(a->title, "Weekly security news roundup") == 0, "keed 条目标题");
        CHECK(a->source && strcmp(a->source, "Blog A") == 0, "keed 条目来源");
        CHECK(a->time_text && strcmp(a->time_text, "12-26 09:00") == 0, "keed 条目时间");
        CHECK(a->url && strcmp(a->url, "https://blog-a.example.com/p/weekly-52") == 0, "keed 条目原文地址");
        CHECK(strcmp(list.v[2].id, "f0526f8c2085") == 0 &&
                  strcmp(list.v[2].title, "某 OA 前台反序列化漏洞分析") == 0 &&
                  strcmp(list.v[2].source, "安全客博客") == 0,
              "keed 第 3 篇中文标题与来源");
        CHECK(strcmp(list.v[3].id, "cf2293cd6388") == 0, "keed 第 4 篇 id");
    }
    itemlist_free(&list);
    free(err);
    free(body);

    /* 空列表合法：0 篇、不报错（待读全部读完时就是这样） */
    const char *empty = "{\"v\":1,\"updated\":\"2026-12-28 11:40\",\"items\":[]}";
    itemlist_init(&list);
    err = NULL;
    rc = sources_parse_keed_list(empty, strlen(empty), &list, &err);
    CHECK(rc == 0 && list.n == 0, "keed 空待读列表解析为 0 篇");
    itemlist_free(&list);
    free(err);

    /* 缺 id 的条目跳过（全文地址拼不出来），其余照常 */
    const char *partial = "{\"v\":1,\"items\":[{\"title\":\"no id\"},{\"id\":\"../../x\",\"title\":\"evil\"},"
                          "{\"id\":\"a b?c\"},{\"id\":\"abc123\",\"title\":\"ok\"}]}";
    itemlist_init(&list);
    err = NULL;
    rc = sources_parse_keed_list(partial, strlen(partial), &list, &err);
    CHECK(rc == 0 && list.n == 1 && strcmp(list.v[0].id, "abc123") == 0, "keed 缺 id 或 id 含路径/URL 特殊字符的条目被跳过");
    itemlist_free(&list);
    free(err);

    /* 不是待读列表（HTML 错误页 / 没有 items）→ 失败并给出原因 */
    const char *bad[] = {"<html>404</html>", "{\"v\":1}", "[1,2]"};
    for (int i = 0; i < 3; i++) {
        itemlist_init(&list);
        err = NULL;
        rc = sources_parse_keed_list(bad[i], strlen(bad[i]), &list, &err);
        CHECK(rc != 0 && list.n == 0 && err && *err, "keed 非法待读列表返回错误");
        itemlist_free(&list);
        free(err);
    }
}

static void test_keed_article(void) {
    Item it;
    memset(&it, 0, sizeof(it));
    it.kind = (char *)"keed";
    it.id = (char *)"cf2293cd6388";
    it.title = (char *)"列表里的标题";
    char *body = read_fixture("keed/a/cf2293cd6388.json");
    Doc doc;
    char *err = NULL;
    int rc = text_parse_keed_article(body, strlen(body), &it, &doc, &err);
    CHECK(rc == 0 && err == NULL, "keed 全文样本解析成功");
    CHECK(doc.title && strcmp(doc.title, "Fuzzing the kernel network stack") == 0,
          "keed 全文标题取自全文 JSON");
    CHECK(doc.source && strcmp(doc.source, "Blog A") == 0, "keed 全文来源");
    CHECK(doc.time_text && strcmp(doc.time_text, "12-27 18:30") == 0, "keed 全文时间");
    CHECK(doc.abstract && strcmp(doc.abstract, "Three bugs found by fuzzing.") == 0, "keed 全文导读");
    static const char *want[] = {
        NULL, /* 第一段很长，只比前缀 */
        "■ Setup",
        "• syzkaller with custom descriptions",
        "• QEMU with KASAN enabled",
        "    $ ./syz-manager -config my.cfg",
        "    starting 8 VMs",
        "[图]",
        "The first crash was a use-after-free in the packet scheduler.",
    };
    CHECK(doc.nparas == 8, "keed paras 一一映射为 8 个段落");
    if (doc.nparas == 8) {
        CHECK(strncmp(doc.paras[0], "We spent the last month fuzzing the Linux kernel network stack", 62) == 0,
              "keed 第一段原样");
        int same = 1;
        for (int i = 1; i < 8; i++)
            if (strcmp(doc.paras[i], want[i]) != 0) same = 0;
        CHECK(same, "keed 小标题/列表项/4 空格代码行/[图] 原样保留（不裁剪开头空格）");
    }
    doc_free(&doc);
    free(body);
    free(err);

    /* 不经过 HTML 清洗：尖括号、& 实体、连续空格都原样进入段落 */
    const char *raw = "{\"v\":1,\"id\":\"x1\",\"title\":\"T\",\"source\":\"S\",\"time\":\"\",\"url\":\"\","
                      "\"abstract\":\"\",\"paras\":[\"a < b && c > d\",\"    <div class=\\\"x\\\">&amp;</div>\","
                      "\"\",\"tail  two  spaces\"]}";
    err = NULL;
    rc = text_parse_keed_article(raw, strlen(raw), &it, &doc, &err);
    CHECK(rc == 0 && doc.nparas == 3, "keed 空段落跳过，其余段落保留");
    if (doc.nparas == 3) {
        CHECK(strcmp(doc.paras[0], "a < b && c > d") == 0 &&
                  strcmp(doc.paras[1], "    <div class=\"x\">&amp;</div>") == 0 &&
                  strcmp(doc.paras[2], "tail  two  spaces") == 0,
              "keed 段落不做 HTML 清洗/实体解码/空白折叠");
    }
    doc_free(&doc);
    free(err);

    /* 全文缺标题时退回列表条目的标题 */
    const char *notitle = "{\"v\":1,\"id\":\"x1\",\"paras\":[\"p\"]}";
    err = NULL;
    rc = text_parse_keed_article(notitle, strlen(notitle), &it, &doc, &err);
    CHECK(rc == 0 && doc.title && strcmp(doc.title, "列表里的标题") == 0, "keed 全文缺标题时用列表标题");
    doc_free(&doc);
    free(err);

    /* 不是全文 JSON / 没有段落 → 失败并给出原因，doc 为空 */
    const char *bad[] = {"<html>Not Found</html>", "{\"v\":1,\"id\":\"x\"}",
                         "{\"v\":1,\"paras\":[]}", "{\"v\":1,\"paras\":\"text\"}"};
    for (int i = 0; i < 4; i++) {
        err = NULL;
        rc = text_parse_keed_article(bad[i], strlen(bad[i]), &it, &doc, &err);
        CHECK(rc != 0 && doc.nparas == 0 && err && *err, "keed 非法全文返回错误");
        doc_free(&doc);
        free(err);
    }
}

/* ------------------------------------------------------------------ */
/* keed: 精读本地缓存                                                    */
/* ------------------------------------------------------------------ */

static char *keed_tmp_home(char *tmpl) {
    char *dir = mkdtemp(tmpl);
    CHECK(dir != NULL, "keed 缓存测试临时目录");
    return dir;
}

static void test_keed_cache_list(void) {
    char tmpl[] = "/tmp/nr-keedcache-XXXXXX";
    char *home = keed_tmp_home(tmpl);
    if (!home) return;
    size_t len = 123;
    CHECK(keed_cache_load_list(home, &len) == NULL, "没有缓存时读取待读列表返回 NULL");
    CHECK(keed_cache_count(home) == -1, "没有缓存时篇数为 -1");

    char *body = read_fixture("keed/reading.json");
    CHECK(keed_cache_save_list(home, body, strlen(body)) == 0, "保存待读列表");
    char *got = keed_cache_load_list(home, &len);
    CHECK(got && len == strlen(body) && memcmp(got, body, len) == 0, "读回的待读列表与保存的逐字节一致");
    CHECK(keed_cache_count(home) == 4, "缓存列表篇数 = 样本 4 篇");
    free(got);
    free(body);
}

static int dir_has_tmp(const char *dir) {
    DIR *d = opendir(dir);
    if (!d) return 0;
    int found = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL)
        if (strstr(de->d_name, ".tmp")) found = 1;
    closedir(d);
    return found;
}

static void test_keed_cache_articles(void) {
    char tmpl[] = "/tmp/nr-keedcache-XXXXXX";
    char *home = keed_tmp_home(tmpl);
    if (!home) return;
    const char *ids[] = {"ce9ff8e08369", "f0526f8c2085", "cf2293cd6388"};
    CHECK(!keed_cache_has_article(home, ids[0]), "没有缓存时全文不存在");
    size_t len = 7;
    CHECK(keed_cache_load_article(home, ids[0], &len) == NULL, "没有缓存时读取全文返回 NULL");

    char *bodies[3];
    for (int i = 0; i < 3; i++) {
        char name[64];
        snprintf(name, sizeof(name), "keed/a/%s.json", ids[i]);
        bodies[i] = read_fixture(name);
        CHECK(keed_cache_save_article(home, ids[i], bodies[i], strlen(bodies[i])) == 0, "保存全文");
    }
    CHECK(keed_cache_has_article(home, ids[1]), "保存后全文存在");
    char *got = keed_cache_load_article(home, ids[2], &len);
    CHECK(got && len == strlen(bodies[2]) && memcmp(got, bodies[2], len) == 0, "读回的全文与保存的逐字节一致");
    free(got);
    /* 缓存里的全文能直接交给 text_parse_keed_article */
    Item it;
    memset(&it, 0, sizeof(it));
    it.kind = (char *)"keed";
    it.id = (char *)ids[2];
    got = keed_cache_load_article(home, ids[2], &len);
    Doc doc;
    char *err = NULL;
    CHECK(got && text_parse_keed_article(got, len, &it, &doc, &err) == 0 && doc.nparas == 8,
          "缓存的全文可直接解析为 8 段");
    doc_free(&doc);
    free(err);
    free(got);

    /* 覆盖写：新内容替换旧内容，目录里不留临时文件 */
    const char *newer = "{\"v\":1,\"id\":\"cf2293cd6388\",\"paras\":[\"updated\"]}";
    CHECK(keed_cache_save_article(home, ids[2], newer, strlen(newer)) == 0, "覆盖保存全文");
    got = keed_cache_load_article(home, ids[2], &len);
    CHECK(got && strcmp(got, newer) == 0, "覆盖后读到的是新内容");
    free(got);
    char adir[512];
    snprintf(adir, sizeof(adir), "%s/keed/a", home);
    CHECK(!dir_has_tmp(adir), "全文目录里不留 .tmp 临时文件");

    /* id 白名单：路径穿越 / 空 / 特殊字符一律拒绝，不在缓存目录外落盘 */
    const char *bad_ids[] = {"../evil", "", "a/b", "a b", NULL};
    for (int i = 0; i < 5; i++) {
        CHECK(keed_cache_save_article(home, bad_ids[i], "{}", 2) != 0, "非法 id 拒绝保存");
        CHECK(!keed_cache_has_article(home, bad_ids[i]), "非法 id 视为不存在");
    }
    char evil[512];
    snprintf(evil, sizeof(evil), "%s/keed/evil.json", home);
    CHECK(!file_exists(evil), "路径穿越 id 没有写到 a/ 目录外");

    /* 和离线文章目录分开：在 offline/ 放一个同名文件，清理缓存时不受影响 */
    char odir[512], ofile[600];
    snprintf(odir, sizeof(odir), "%s/offline", home);
    mkdir_p(odir);
    snprintf(ofile, sizeof(ofile), "%s/%s.json", odir, ids[2]);
    write_file(ofile, "x", 1);
    /* 残留的临时文件（模拟写到一半断电）也会被清掉 */
    char stale[600];
    snprintf(stale, sizeof(stale), "%s/%s.json.tmp", adir, ids[0]);
    write_file(stale, "half", 4);

    ItemList keep;
    itemlist_init(&keep);
    Item k;
    memset(&k, 0, sizeof(k));
    k.kind = xstrdup("keed");
    k.id = xstrdup(ids[0]);
    itemlist_push(&keep, k);
    memset(&k, 0, sizeof(k));
    k.kind = xstrdup("keed");
    k.id = xstrdup("aaaaaaaaaaaa"); /* 列表里有、本地还没有：不影响清理 */
    itemlist_push(&keep, k);
    int removed = keed_cache_prune(home, &keep);
    CHECK(removed == 2, "清理删掉列表里已经没有的 2 篇");
    CHECK(keed_cache_has_article(home, ids[0]), "列表里还有的全文保留");
    CHECK(!keed_cache_has_article(home, ids[1]) && !keed_cache_has_article(home, ids[2]),
          "列表里已经没有的全文被删除");
    CHECK(!dir_has_tmp(adir), "清理时一并删掉残留的临时文件");
    CHECK(file_exists(ofile), "清理不动离线文章目录");
    itemlist_free(&keep);

    /* 清理不动待读列表本身 */
    char *list = read_fixture("keed/reading.json");
    keed_cache_save_list(home, list, strlen(list));
    itemlist_init(&keep);
    CHECK(keed_cache_prune(home, &keep) == 1 && keed_cache_count(home) == 4, "清空全文后待读列表缓存仍在");
    itemlist_free(&keep);
    free(list);

    /* 缓存里的列表版本不兼容：篇数按没有缓存处理 */
    const char *v2 = "{\"v\":2,\"items\":[{\"id\":\"abc\"}]}";
    keed_cache_save_list(home, v2, strlen(v2));
    CHECK(keed_cache_count(home) == -1, "缓存列表 v=2 时篇数为 -1");
    for (int i = 0; i < 3; i++) free(bodies[i]);
}

/* keed: 数据版本不是 1：列表与全文都返回 KEED_ERR_VERSION，并提示升级（不当成普通格式错误） */
static void test_keed_version(void) {
    const char *v2list = "{\"v\":2,\"updated\":\"2027-01-01 08:00\",\"items\":[{\"id\":\"abc123\",\"title\":\"t\"}]}";
    ItemList list;
    itemlist_init(&list);
    char *err = NULL;
    int rc = sources_parse_keed_list(v2list, strlen(v2list), &list, &err);
    CHECK(rc == KEED_ERR_VERSION && list.n == 0, "待读列表 v=2 返回版本不兼容、不产出条目");
    CHECK(err && strcmp(err, "数据版本不兼容，请升级") == 0, "待读列表 v=2 提示「数据版本不兼容，请升级」");
    itemlist_free(&list);
    free(err);

    const char *nov = "{\"items\":[]}";
    itemlist_init(&list);
    err = NULL;
    rc = sources_parse_keed_list(nov, strlen(nov), &list, &err);
    CHECK(rc == KEED_ERR_VERSION, "待读列表缺 v 也按版本不兼容处理");
    itemlist_free(&list);
    free(err);

    Item it;
    memset(&it, 0, sizeof(it));
    it.kind = (char *)"keed";
    it.id = (char *)"abc123";
    const char *v2art = "{\"v\":2,\"id\":\"abc123\",\"title\":\"T\",\"paras\":[\"p\"]}";
    Doc doc;
    err = NULL;
    rc = text_parse_keed_article(v2art, strlen(v2art), &it, &doc, &err);
    CHECK(rc == KEED_ERR_VERSION && doc.nparas == 0, "全文 v=2 返回版本不兼容、doc 为空");
    CHECK(err && strcmp(err, "数据版本不兼容，请升级") == 0, "全文 v=2 提示「数据版本不兼容，请升级」");
    doc_free(&doc);
    free(err);
}

static void test_wake_detection(void) {
    /* 正常 500ms 循环：三钟同步递增，不判唤醒 */
    CHECK(wake_from_suspend(500, 500, 500) == 0, "正常循环不触发待机唤醒");
    /* 真待机 10s：BOOTTIME 与 REALTIME 都比 MONOTONIC 多走 10s */
    CHECK(wake_from_suspend(10500, 500, 10100) == 1, "真待机唤醒：boottime/realtime 同步多走 >2s");
    /* PW4 vDSO BOOTTIME 异常跳变 +4295ms：realtime 正常，不判唤醒 */
    CHECK(wake_from_suspend(4795, 500, 500) == 0, "单 BOOTTIME 跳变 4295ms 不误判为唤醒");
    /* realtime 校时跳变也不算 */
    CHECK(wake_from_suspend(500, 500, 9500) == 0, "单 REALTIME 跳变不误判为唤醒");
    /* 两钟差过大（其中一个异常）不算 */
    CHECK(wake_from_suspend(10500, 500, 7500) == 0, "boottime/realtime 差值过大不判唤醒");
    /* 小于 2s 的短暂挂起不触发 */
    CHECK(wake_from_suspend(2500, 500, 2500) == 0, "不足 2s 的挂起不触发唤醒");
}

static void test_canvas_round_frame(void) {
    Canvas c;
    canvas_init(&c, 100, 60);
    canvas_clear(&c, 255);
    /* 只描边不填充：边线为 200，内部保持 255 白底，圆角外角不落墨 */
    canvas_round_frame(&c, 10, 10, 80, 40, 12, 3, 200);
    CHECK(c.px[10 * c.w + 50] == 200, "round_frame 顶边着陆");
    CHECK(c.px[49 * c.w + 50] == 200, "round_frame 底边着陆");
    CHECK(c.px[30 * c.w + 10] == 200, "round_frame 左边着陆");
    CHECK(c.px[30 * c.w + 89] == 200, "round_frame 右边着陆");
    CHECK(c.px[30 * c.w + 50] == 255, "round_frame 内部不填充");
    CHECK(c.px[10 * c.w + 10] == 255, "round_frame 圆角外侧不落墨");
    CHECK(c.px[10 * c.w + 9] == 255, "round_frame 左侧外不落墨");
    /* 线宽 3：距顶边 3 像素的内侧已是白底 */
    CHECK(c.px[13 * c.w + 50] == 255, "round_frame 线宽 3 不越界");
    /* 线宽过大时退化为实心圆角矩形 */
    canvas_clear(&c, 255);
    canvas_round_frame(&c, 10, 10, 20, 20, 4, 12, 0);
    CHECK(c.px[20 * c.w + 20] == 0, "round_frame 线宽过大退化为实心");
    canvas_free(&c);
}

int main(void) {
    setenv("TZ", "Asia/Shanghai", 1);
    tzset();
    test_json();
    test_text_helpers();
    test_qq();
    test_toutiao();
    test_feeds_table();
    test_font_catalog();
    test_request_no_cache();
    test_keed_requests();
    test_keed_list();
    test_keed_article();
    test_keed_version();
    test_keed_cache_list();
    test_keed_cache_articles();
    test_wake_detection();
    test_canvas_round_frame();
    printf("\n%d passed, %d failed\n", passed, failed);
    return failed ? 1 : 0;
}
