/* 宿主预览与冒烟测试：用夹具假网络驱动原生应用，逐帧写出 PNG 并断言状态机 */
#define _DARWIN_C_SOURCE 1
#define _POSIX_C_SOURCE 200809L

#include "app.h"
#include "keed_cache.h"
#include "util.h"

#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define CANVAS_W 800
#define CANVAS_H 1200

/* keed: 精读默认站点根（与 sources.h 的 KEED_SITE_DEFAULT 一致；main 里清掉 NEWSREADER_KEED_SITE） */
#define KEED_ROOT "https://kangqingfei.cn/keed"

/* keed: 书架卡片行心 y（设计单位）：第 0 张是 keed · 精读，其后依次 腾讯热榜 / 腾讯板块 / 头条热榜 / 头条板块 */
#define HOME_CARD_CY(i) (146.0f + (float)(i) * 94.0f + 42.0f)
/* 书架离线文章区第 1 行行心 y */
#define HOME_OFFLINE_ROW0_CY (668.0f + 35.0f)

/* keed: 票 16 已读列表回放 */
typedef enum {
    DONE_LIST_SAMPLE = 0, /* 样本 done.json（19ca3c4adbcf、14873bd9ffec） */
    DONE_LIST_MOVED,      /* 35a6018df9b8 刚读完排第一 + 样本 2 篇 */
    DONE_LIST_MANY,       /* 52 篇（35a6018df9b8、样本 2 篇、d00000000004…d00000000052） */
    DONE_LIST_EMPTY       /* 空列表 */
} KeedDoneVariant;

typedef struct {
    const char *fixtures;
    int fail_all;
    int requests;
    int n_qqrank;   /* 腾讯热榜请求次数 */
    int n_qqch;     /* 腾讯板块（getHotModuleList / getPCList）请求次数 */
    int n_tthot;    /* 头条热榜请求次数 */
    int n_ttch;     /* 头条频道请求次数 */
    int qq_rank_fresh; /* 非 0 时腾讯热榜夹具返回“刷新后”的新标题，用于验证重新请求 */
    char last_qqrank_url[512]; /* 最近一次腾讯热榜请求 URL（含 _t 防缓存参数） */
    char last_qqch_url[512];   /* 最近一次腾讯板块请求 URL */
    int no_cache_seen;         /* 请求头里是否出现过 Cache-Control: no-cache */
    int n_keed_list;           /* keed 待读列表请求次数 */
    int n_keed_article;        /* keed 全文请求次数 */
    /* 待读列表回放：0 = 样本 reading.json（第一次进入）；
     * 1 = 第二次进入：新增 0a1b2c3d4e5f、移除 35a6018df9b8 和 cf2293cd6388；
     * 2 = 在 1 的基础上再加一篇 e1e2e3e4e5e6（站点上还没有全文，回 404） */
    int keed_list_variant;
    int keed_list_version;     /* 非 0 时把待读列表的 "v":1 换成 "v":N（模拟数据格式升级） */
    char keed_ids[512];        /* 依次请求过的全文 id，逗号结尾 */
    char last_keed_list_url[512];
    char last_keed_article_url[512];
    /* keed: 票 14 图片 <站点根>/a/<id>/<N>.png：默认回放 keed/a/<id>/<N>.png 夹具 */
    int n_keed_image;          /* 图片请求次数 */
    char keed_img_log[512];    /* 依次请求过的图片「<id>/<N>,」 */
    const char *tall_dir;      /* 运行时生成的大图所在目录（KEED_TALL_ID 的图片从这里取） */
    /* keed: 票 16 已读列表 <站点根>/done.json?_t=…，回放内容见 KeedDoneVariant */
    int n_keed_done;           /* 已读列表请求次数 */
    KeedDoneVariant keed_done_variant;
    int keed_done_version;     /* 非 0 时把已读列表的 "v":1 换成 "v":N */
    int keed_done_fail;        /* 非 0 时只让已读列表请求断网式失败 */
} FakeCtx;

/* keed: 跨端样本里票 13 新增的带图文章（待读列表第 1 篇） */
#define KEED_IMG_ID "35a6018df9b8"
#define KEED_IMG_TITLE "某 CMS 前台 SQL 注入：从补丁对比到利用"

/* keed: 第二次进入时待读列表里新增的一篇：列表与全文的字段形状照抄跨端样本（tests/fixtures/reading） */
#define KEED_NEW_ID "0a1b2c3d4e5f"
#define KEED_NEW_TITLE "某路由器预授权 RCE 复现"
#define KEED_NOFULL_ID "e1e2e3e4e5e6"
/* keed: 票 14 回放用的大图文章：1.png 是运行时生成的 300x1500（比一页高，要单独占一页），2.png 站点上没有（404）；
 * 3.png（1000x9000，超过 800 万像素）和 4.png（20000x10，单边超过 16384）只有 PNG 头，排版时按头部尺寸直接排成「[图]」 */
#define KEED_TALL_ID "7a11a11a11a1"
static const char KEED_NEW_ITEM[] =
    "{\"id\":\"" KEED_NEW_ID "\",\"title\":\"" KEED_NEW_TITLE "\",\"source\":\"安全客博客\","
    "\"time\":\"12-29 07:40\",\"url\":\"https://sec-cn.example.com/post/2048\",\"issue\":44,"
    "\"marked\":\"12-29 08:00\"}";
static const char KEED_NOFULL_ITEM[] =
    "{\"id\":\"" KEED_NOFULL_ID "\",\"title\":\"全文还没生成的一篇\",\"source\":\"Blog A\","
    "\"time\":\"12-29 08:20\",\"url\":\"https://blog-a.example.com/p/pending\",\"issue\":45,"
    "\"marked\":\"12-29 08:30\"}";
static const char KEED_KEEP_ITEMS[] =
    "{\"id\":\"ce9ff8e08369\",\"title\":\"Weekly security news roundup\",\"source\":\"Blog A\","
    "\"time\":\"12-26 09:00\",\"url\":\"https://blog-a.example.com/p/weekly-52\",\"issue\":43,"
    "\"marked\":\"12-28 11:30\"},"
    "{\"id\":\"f0526f8c2085\",\"title\":\"某 OA 前台反序列化漏洞分析\",\"source\":\"安全客博客\","
    "\"time\":\"12-27 21:15\",\"url\":\"https://sec-cn.example.com/post/1024?utm_source=rss\","
    "\"issue\":42,\"marked\":\"12-28 10:02\"}";
static const char KEED_NEW_ARTICLE[] =
    "{\"v\":1,\"id\":\"" KEED_NEW_ID "\",\"title\":\"" KEED_NEW_TITLE "\",\"source\":\"安全客博客\","
    "\"time\":\"12-29 07:40\",\"url\":\"https://sec-cn.example.com/post/2048\","
    "\"abstract\":\"诊断接口未登录即可命令注入。\","
    "\"paras\":[\"漏洞位于管理界面的诊断接口，未登录即可触发命令注入。\",\"■ 复现\","
    "\"    curl -d 'host=;id' http://192.168.1.1/diag\"]}";

/* keed: 票 14 大图文章（列表回放第 3 种）：1.png 比一页高，2.png 站点上没有 */
static const char KEED_TALL_ITEM[] =
    "{\"id\":\"" KEED_TALL_ID "\",\"title\":\"长截图：某云控制台越权\",\"source\":\"Blog A\","
    "\"time\":\"12-29 09:00\",\"url\":\"https://blog-a.example.com/p/long-shot\",\"issue\":46,"
    "\"marked\":\"12-29 09:10\"}";
static const char KEED_TALL_ARTICLE[] =
    "{\"v\":1,\"id\":\"" KEED_TALL_ID "\",\"title\":\"长截图：某云控制台越权\",\"source\":\"Blog A\","
    "\"time\":\"12-29 09:00\",\"url\":\"https://blog-a.example.com/p/long-shot\",\"abstract\":\"\","
    "\"paras\":[\"大图前的一段文字。\",\"[图:1 300x1500]\",\"大图后的一段文字。\",\"[图:2 200x100]\",\"结尾一段。\","
    "\"[图:3 1000x9000]\",\"[图:4 20000x10]\"],"
    "\"images\":[{\"n\":1,\"w\":300,\"h\":1500},{\"n\":2,\"w\":200,\"h\":100},{\"n\":3,\"w\":1000,\"h\":9000},"
    "{\"n\":4,\"w\":20000,\"h\":10}]}";

static char *keed_variant_list(int variant, size_t *len) {
    Buf b;
    buf_init(&b);
    buf_puts(&b, "{\"v\":1,\"updated\":\"2026-12-29 08:40\",\"items\":[");
    buf_puts(&b, KEED_NEW_ITEM);
    buf_putc(&b, ',');
    buf_puts(&b, KEED_KEEP_ITEMS);
    if (variant == 2) {
        buf_putc(&b, ',');
        buf_puts(&b, KEED_NOFULL_ITEM);
    }
    if (variant == 3) { /* keed: 票 14 */
        buf_putc(&b, ',');
        buf_puts(&b, KEED_TALL_ITEM);
    }
    buf_puts(&b, "]}");
    *len = b.len;
    return buf_detach(&b);
}

static char *slurp(const char *dir, const char *name, size_t *len);
static char *slurp_fixture_done(const FakeCtx *ctx, size_t *len) { return slurp(ctx->fixtures, "keed/done.json", len); }

/* keed: 票 16 已读列表回放（形状照抄跨端样本 done.json） */
static const char KEED_MOVED_DONE_ITEM[] =
    "{\"id\":\"" KEED_IMG_ID "\",\"title\":\"" KEED_IMG_TITLE "\",\"source\":\"某安全公众号\","
    "\"time\":\"12-27 22:40\",\"url\":\"https://mp.weixin.qq.com/s/KeedFixtureImg02\",\"issue\":44,"
    "\"marked\":\"12-28 11:35\",\"closed\":\"12-29 08:30\"},";

static char *replace_once(const char *src, const char *from, const char *to, size_t *out_len);

static char *keed_done_list(const FakeCtx *ctx, size_t *len) {
    char *fixture = slurp_fixture_done(ctx, len);
    if (!fixture || ctx->keed_done_variant == DONE_LIST_SAMPLE) return fixture;
    if (ctx->keed_done_variant == DONE_LIST_EMPTY) {
        free(fixture);
        char *e = xstrdup("{\"v\":1,\"updated\":\"2026-12-29 08:40\",\"items\":[]}");
        *len = strlen(e);
        return e;
    }
    Buf b;
    buf_init(&b);
    buf_puts(&b, "\"items\":[");
    buf_puts(&b, KEED_MOVED_DONE_ITEM);
    char *out = replace_once(fixture, "\"items\":[", b.s, len);
    buf_free(&b);
    free(fixture);
    if (ctx->keed_done_variant == DONE_LIST_MANY) {
        buf_init(&b);
        for (int i = 4; i <= 52; i++)
            buf_printf(&b, ",{\"id\":\"d%011d\",\"title\":\"已读第 %d 篇\",\"source\":\"Blog A\",\"time\":\"12-20 08:00\","
                           "\"url\":\"https://blog-a.example.com/p/done-%d\",\"issue\":%d,\"marked\":\"12-20 09:00\","
                           "\"closed\":\"12-21 09:00\"}",
                       i, i, i, 100 + i);
        buf_puts(&b, "]}");
        size_t n2 = 0;
        char *tail = strstr(out, "]}");
        if (tail) *tail = '\0';
        Buf all;
        buf_init(&all);
        buf_puts(&all, out);
        buf_puts(&all, b.s);
        buf_free(&b);
        free(out);
        n2 = all.len;
        *len = n2;
        return buf_detach(&all);
    }
    return out;
}

typedef struct {
    const char *outdir;
    int seq;
    int frames;
    int capture;
    const char *label;
    int last_full;   /* 最近一帧是否整屏刷新 */
    int full_frames; /* 整屏刷新次数 */
    /* v1.1.12 局部刷新（加载遮罩）校验 */
    int partial_frames;       /* 局部刷新次数（不受 capture 开关影响） */
    int partial_dirty_outside; /* 累计「刷新区域外像素与上一帧不一致」的局部帧数（应为 0） */
    int first_partial_valid, first_px, first_py, first_pw, first_ph; /* 第一次局部刷新的区域 */
    int last_px, last_py, last_pw, last_ph; /* 最近一次局部刷新区域 */
    unsigned char *prev_px;   /* 上一帧画布，用于逐像素核对局部刷新区域外是否未变 */
    int prev_w, prev_h;
    const App *app;           /* 记录每一帧呈现时的加载提示文字（不受 capture 开关影响） */
    char modal_log[2048];     /* 依次出现过的加载提示，形如「同步 0/3|同步 1/3|」 */
} PreviewCtx;

static void log_modal(PreviewCtx *pc) {
    if (!pc->app || pc->app->modal != 1 || !pc->app->modal_text) return;
    size_t used = strlen(pc->modal_log), n = strlen(pc->app->modal_text);
    if (used + n + 2 >= sizeof(pc->modal_log)) return;
    memcpy(pc->modal_log + used, pc->app->modal_text, n);
    pc->modal_log[used + n] = '|';
    pc->modal_log[used + n + 1] = '\0';
}

static int g_pass = 0, g_fail = 0;

#define CHECK(cond, what)                                                            \
    do {                                                                             \
        if (cond) {                                                                  \
            g_pass++;                                                                \
        } else {                                                                     \
            g_fail++;                                                                \
            fprintf(stderr, "FAIL %s:%d  %s\n", __FILE__, __LINE__, what);           \
        }                                                                            \
    } while (0)

static char *slurp(const char *dir, const char *name, size_t *len) {
    char path[1024];
    snprintf(path, sizeof(path), "%s/%s", dir, name);
    return read_file(path, len);
}

/* 把 src 中首次出现的 from 替换为 to（malloc），用于模拟刷新后的新热榜内容 */
static char *replace_once(const char *src, const char *from, const char *to, size_t *out_len) {
    const char *p = strstr(src, from);
    if (!p) {
        *out_len = strlen(src);
        return xstrdup(src);
    }
    Buf b;
    buf_init(&b);
    buf_putn(&b, src, (size_t)(p - src));
    buf_puts(&b, to);
    buf_puts(&b, p + strlen(from));
    *out_len = b.len;
    return buf_detach(&b);
}

static int fake_fetch(void *vctx, const HttpRequest *req, FetchResp *resp) {
    FakeCtx *ctx = (FakeCtx *)vctx;
    memset(resp, 0, sizeof(*resp));
    ctx->requests++;
    if (ctx->fail_all) {
        resp->error = xstrdup("模拟断网");
        return -1;
    }
    const char *name = NULL;
    for (int hi = 0; hi < req->nheaders; hi++)
        if (req->headers[hi] && strcmp(req->headers[hi], "Cache-Control: no-cache") == 0)
            ctx->no_cache_seen = 1;
    char keed_name[256];
    if (strncmp(req->url, KEED_ROOT "/done.json?", strlen(KEED_ROOT "/done.json?")) == 0) {
        /* keed: 票 16 已读列表 */
        ctx->n_keed_done++;
        if (ctx->keed_done_fail) {
            resp->error = xstrdup("模拟断网");
            return -1;
        }
        size_t dl = 0;
        char *list = keed_done_list(ctx, &dl);
        if (list && ctx->keed_done_version) {
            char vv[16];
            snprintf(vv, sizeof(vv), "\"v\":%d", ctx->keed_done_version);
            char *bumped = replace_once(list, "\"v\":1", vv, &dl);
            free(list);
            list = bumped;
        }
        if (!list) {
            resp->error = xstrdup("夹具读取失败");
            return -1;
        }
        resp->status = 200;
        resp->body = list;
        resp->len = dl;
        return 0;
    } else if (strncmp(req->url, KEED_ROOT "/reading.json?", strlen(KEED_ROOT "/reading.json?")) == 0) {
        ctx->n_keed_list++;
        snprintf(ctx->last_keed_list_url, sizeof(ctx->last_keed_list_url), "%s", req->url);
        size_t ll = 0;
        char *list = ctx->keed_list_variant ? keed_variant_list(ctx->keed_list_variant, &ll)
                                            : slurp(ctx->fixtures, "keed/reading.json", &ll);
        if (list && ctx->keed_list_version) {
            char vv[16];
            snprintf(vv, sizeof(vv), "\"v\":%d", ctx->keed_list_version);
            char *bumped = replace_once(list, "\"v\":1", vv, &ll);
            free(list);
            list = bumped;
        }
        if (!list) {
            resp->error = xstrdup("夹具读取失败");
            return -1;
        }
        resp->status = 200;
        resp->body = list;
        resp->len = ll;
        return 0;
    } else if (strncmp(req->url, KEED_ROOT "/a/", strlen(KEED_ROOT "/a/")) == 0 &&
               strlen(req->url) > 4 && strcmp(req->url + strlen(req->url) - 4, ".png") == 0) {
        /* keed: 票 14 图片：<站点根>/a/<id>/<N>.png → 夹具 keed/a/<id>/<N>.png（大图文章取运行时生成的目录）；
         * 没有就像 Pages 一样回 404 */
        const char *ifile = req->url + strlen(KEED_ROOT "/a/");
        ctx->n_keed_image++;
        size_t used = strlen(ctx->keed_img_log), il = strlen(ifile) - 4;
        if (used + il + 2 < sizeof(ctx->keed_img_log)) {
            memcpy(ctx->keed_img_log + used, ifile, il);
            ctx->keed_img_log[used + il] = ',';
            ctx->keed_img_log[used + il + 1] = '\0';
        }
        size_t il2 = 0;
        char *idata = NULL;
        if (ctx->tall_dir && strncmp(ifile, KEED_TALL_ID "/", strlen(KEED_TALL_ID "/")) == 0)
            idata = slurp(ctx->tall_dir, ifile + strlen(KEED_TALL_ID "/"), &il2);
        else {
            snprintf(keed_name, sizeof(keed_name), "keed/a/%s", ifile);
            idata = slurp(ctx->fixtures, keed_name, &il2);
        }
        if (!idata) {
            resp->status = 404;
            resp->body = xstrdup("<html><body>404 Not Found</body></html>");
            resp->len = strlen(resp->body);
            return 0;
        }
        resp->status = 200;
        resp->body = idata;
        resp->len = il2;
        return 0;
    } else if (strncmp(req->url, KEED_ROOT "/a/", strlen(KEED_ROOT "/a/")) == 0) {
        /* 全文：<站点根>/a/<id>.json → 夹具 keed/a/<id>.json；没有这篇或要求失败时与 Pages 一样回 404 */
        ctx->n_keed_article++;
        snprintf(ctx->last_keed_article_url, sizeof(ctx->last_keed_article_url), "%s", req->url);
        const char *kfile = req->url + strlen(KEED_ROOT "/a/");
        snprintf(keed_name, sizeof(keed_name), "keed/a/%s", kfile);
        {
            size_t used = strlen(ctx->keed_ids), idl = strcspn(kfile, ".");
            if (used + idl + 2 < sizeof(ctx->keed_ids)) {
                memcpy(ctx->keed_ids + used, kfile, idl);
                ctx->keed_ids[used + idl] = ',';
                ctx->keed_ids[used + idl + 1] = '\0';
            }
        }
        size_t kl = 0;
        char *kdata = NULL;
        if (strcmp(kfile, KEED_NEW_ID ".json") == 0) {
            kdata = xstrdup(KEED_NEW_ARTICLE);
            kl = strlen(kdata);
        } else if (strcmp(kfile, KEED_TALL_ID ".json") == 0) { /* keed: 票 14 */
            kdata = xstrdup(KEED_TALL_ARTICLE);
            kl = strlen(kdata);
        } else {
            kdata = slurp(ctx->fixtures, keed_name, &kl);
        }
        if (!kdata) {
            resp->status = 404;
            resp->body = xstrdup("<html><body>404 Not Found</body></html>");
            resp->len = strlen(resp->body);
            return 0;
        }
        resp->status = 200;
        resp->body = kdata;
        resp->len = kl;
        return 0;
    } else if (strstr(req->url, "r.inews.qq.com/gw/event/hot_ranking_list")) {
        ctx->n_qqrank++;
        snprintf(ctx->last_qqrank_url, sizeof(ctx->last_qqrank_url), "%s", req->url);
        name = "qq_rank.json";
    } else if (strstr(req->url, "i.news.qq.com/web_feed/getHotModuleList") ||
               strstr(req->url, "i.news.qq.com/web_feed/getPCList")) {
        ctx->n_qqch++;
        snprintf(ctx->last_qqch_url, sizeof(ctx->last_qqch_url), "%s", req->url);
        int page = 1;
        const char *fp = strstr(req->body, "\"flush_num\":");
        if (fp) page = atoi(fp + 12);
        name = page > 1 ? "qq_channel_tech_p2.json" : "qq_channel_tech.json";
    } else if (strstr(req->url, "www.toutiao.com/hot-event/hot-board")) {
        ctx->n_tthot++;
        name = "tt_hot.json";
    } else if (strstr(req->url, "i.snssdk.com/api/news/feed/v88")) {
        ctx->n_ttch++;
        name = strstr(req->url, "max_behot_time") ? "tt_channel_finance_p2.json"
                                                 : "tt_channel_finance.json";
    } else if (strstr(req->url, "view.inews.qq.com/k/20261224A04ZSD00")) {
        name = "qq_article.html";
    } else if (strstr(req->url, "view.inews.qq.com/k/")) {
        name = "qq_channel_article.html";
    } else if (strstr(req->url, "m.toutiao.com/article/")) {
        name = "tt_article.html";
    } else if (strstr(req->url, "api/trending/topic/")) {
        name = "tt_topic.json";
    } else if (strstr(req->url, "api/feed/topic_innerflow/")) {
        name = "tt_feed.json";
    }
    if (!name) {
        resp->error = xstrdup("未配置夹具");
        return -1;
    }
    size_t len = 0;
    char *data = slurp(ctx->fixtures, name, &len);
    if (!data) {
        resp->error = xstrdup("夹具读取失败");
        return -1;
    }
    if (strcmp(name, "qq_rank.json") == 0 && ctx->qq_rank_fresh) {
        /* 替换夹具中所有同标题出现处（文章标题、hotEvent.title 等），列表显示 hotEvent.title */
        while (strstr(data, "这一年，世界这样读懂中国式现代化")) {
            char *fresh = replace_once(data, "这一年，世界这样读懂中国式现代化",
                                       "刷新验证：重新请求后的最新热榜标题", &len);
            free(data);
            data = fresh;
        }
    }
    resp->status = 200;
    resp->body = data;
    resp->len = len;
    return 0;
}

/* 记录一帧：局部帧先核对「区域外像素与上一帧完全一致」，再更新上一帧快照并写 PNG */
static void record_frame(PreviewCtx *pc, Canvas *c, int full, int partial, int rx, int ry, int rw,
                         int rh) {
    if (partial) {
        pc->partial_frames++;
        pc->last_px = rx;
        pc->last_py = ry;
        pc->last_pw = rw;
        pc->last_ph = rh;
        if (!pc->first_partial_valid) {
            pc->first_partial_valid = 1;
            pc->first_px = rx;
            pc->first_py = ry;
            pc->first_pw = rw;
            pc->first_ph = rh;
        }
        if (pc->prev_px && pc->prev_w == c->w && pc->prev_h == c->h) {
            int diff_out = 0;
            for (int y = 0; y < c->h && !diff_out; y++) {
                const unsigned char *cur = c->px + (size_t)y * c->w;
                const unsigned char *old = pc->prev_px + (size_t)y * c->w;
                int bad = 0, bx = -1;
                if (y < ry || y >= ry + rh) {
                    for (int x = 0; x < c->w; x++)
                        if (cur[x] != old[x]) { bad = 1; bx = x; break; }
                } else {
                    for (int x = 0; x < rx && !bad; x++)
                        if (cur[x] != old[x]) { bad = 1; bx = x; }
                    for (int x = rx + rw; x < c->w && !bad; x++)
                        if (cur[x] != old[x]) { bad = 1; bx = x; }
                }
                if (bad) {
                    diff_out = 1;
                    fprintf(stderr, "  局部帧区域外变化：label=%s rect=(%d,%d,%d,%d) at (%d,%d) %d->%d\n",
                            pc->label ? pc->label : "screen", rx, ry, rw, rh, bx, y, old[bx], cur[bx]);
                }
            }
            if (diff_out) pc->partial_dirty_outside++;
        }
    }
    if (!pc->prev_px || pc->prev_w != c->w || pc->prev_h != c->h) {
        free(pc->prev_px);
        pc->prev_px = (unsigned char *)malloc((size_t)c->w * (size_t)c->h);
        pc->prev_w = c->w;
        pc->prev_h = c->h;
    }
    if (pc->prev_px) memcpy(pc->prev_px, c->px, (size_t)c->w * (size_t)c->h);
    if (!pc->capture) return;
    pc->frames++;
    char path[1024];
    snprintf(path, sizeof(path), "%s/%02d_%s.png", pc->outdir, ++pc->seq,
             pc->label ? pc->label : "screen");
    canvas_write_png(c, path);
    if (partial) {
        printf("  [frame %02d] %s (partial=%d,%d,%d,%d)\n", pc->seq, path, rx, ry, rw, rh);
    } else {
        printf("  [frame %02d] %s (full=%d)\n", pc->seq, path, full);
    }
}

static void present_hook(void *vctx, Canvas *c, int full) {
    PreviewCtx *pc = (PreviewCtx *)vctx;
    pc->last_full = full;
    if (full) pc->full_frames++;
    log_modal(pc);
    record_frame(pc, c, full, 0, 0, 0, 0, 0);
}

static void present_partial_hook(void *vctx, Canvas *c, int x, int y, int w, int h) {
    PreviewCtx *pc = (PreviewCtx *)vctx;
    log_modal(pc);
    record_frame(pc, c, 0, 1, x, y, w, h);
}

static void tap_u(App *a, PreviewCtx *pc, const char *label, float ux, float uy) {
    pc->label = label;
    int x = (int)lroundf(ux * a->ui.s);
    int y = (int)lroundf(uy * a->ui.s);
    app_tap(a, x, y);
}

static int row_kind(const App *a, int i, const char *kind) {
    return i >= 0 && i < a->items.n && a->items.v[i].kind && strcmp(a->items.v[i].kind, kind) == 0;
}

static int app_hu_of(const App *a) {
    return (int)lroundf((float)a->canvas.h / a->ui.s);
}

/* 目录页每页行数与行心坐标（与 app.c 的布局一致，仅用于测试中定位点击坐标） */
/* keed: 票 16 精读列表多一行「待读 / 已读」标签，列表从 KEED_LIST_TOP 开始 */
#define KEED_LIST_TOP 124
static int list_top_of(const App *a) { return a->feed && a->feed->mode == FEED_KEED ? KEED_LIST_TOP : 66; }

static int list_row_h(const App *a) {
    int row_h = (app_hu_of(a) - 64 - list_top_of(a) - 4) / 10;
    if (row_h < 40) row_h = 40;
    return row_h;
}

static float row_center_y(const App *a, int k) {
    int rh = list_row_h(a);
    return (float)(list_top_of(a) + 2 + k * rh) + (float)rh / 2.0f;
}

/* 统一「字体设置」面板布局（与 app.c draw_settings_* 一致，用于定位点击坐标） */
#define SETTINGS_TABS_DY 64
#define SETTINGS_TABS_H 44
#define SETTINGS_CONTENT_DY 124

static float settings_tab_x(int i) {
    int w = 552;
    int tw = (w - 32) / 3;
    return (float)(24 + 16 + i * tw + tw / 2);
}
static float settings_tab_y(void) { return (float)(68 + SETTINGS_TABS_DY + 22); }

static int settings_avail_h(const App *a, int extra_bottom) {
    int hu = app_hu_of(a);
    int y = 68, h = hu - y - 22;
    if (h < 300) h = 300;
    int ct = y + SETTINGS_CONTENT_DY;
    int avail = y + h - 10 - ct - extra_bottom;
    if (avail < 200) avail = 200;
    return avail;
}

static int picker_row_h(const App *a) {
    int row_h = settings_avail_h(a, 0) / 10;
    if (row_h > 76) row_h = 76;
    return row_h;
}

static float picker_row_cy(const App *a, int idx) {
    int hu = app_hu_of(a);
    int y = 68, h = hu - y - 22;
    if (h < 300) h = 300;
    int ct = y + SETTINGS_CONTENT_DY;
    int avail = settings_avail_h(a, 0);
    int row_h = picker_row_h(a);
    int start = ct + (avail - row_h * 10) / 2;
    return (float)(start + idx * row_h) + (float)row_h / 2.0f;
}

static int weight_row_h(const App *a) {
    int row_h = settings_avail_h(a, 32) / 5;
    if (row_h > 96) row_h = 96;
    return row_h;
}

static float weight_row_cy(const App *a, int idx) {
    int hu = app_hu_of(a);
    int y = 68, h = hu - y - 22;
    if (h < 300) h = 300;
    int ct = y + SETTINGS_CONTENT_DY;
    int avail = settings_avail_h(a, 32);
    int row_h = weight_row_h(a);
    int start = ct + (avail - row_h * 5) / 2;
    return (float)(start + idx * row_h) + (float)row_h / 2.0f;
}

static int preset_index(int pct) { return (pct - 60) / 10; }

/* 阅读页菜单：行心 y（设计单位） */
static float menu_row_cy(int i) { return (float)(66 + 6 + i * 58 + 29); }
#define MENU_FONT_ROW_X 470.0f
#define MENU_FONTFACE_ROW_X 470.0f
#define DOTS_X 540.0f
#define DOTS_Y 31.0f

/* 字体设置面板「字体」标签布局（与 app.c draw_settings_font_tab 一致） */
static int fontface_rows_of(const App *a) {
    int hu = app_hu_of(a);
    int y = 68, h = hu - y - 22;
    if (h < 300) h = 300;
    int list_top = y + SETTINGS_CONTENT_DY;
    int pager_h = 56;
    int avail = y + h - 10 - list_top - pager_h;
    if (avail < 120) avail = 120;
    int rows = avail / 58;
    if (rows > 10) rows = 10;
    if (rows < 4) rows = 4;
    return rows;
}

static float fontface_row_cy(const App *a, int k) {
    int hu = app_hu_of(a);
    int y = 68, h = hu - y - 22;
    if (h < 300) h = 300;
    int list_top = y + SETTINGS_CONTENT_DY;
    int pager_h = 56;
    int avail = y + h - 10 - list_top - pager_h;
    if (avail < 120) avail = 120;
    int rows = fontface_rows_of(a);
    int row_h = avail / rows;
    if (row_h > 78) row_h = 78;
    return (float)(list_top + k * row_h) + (float)row_h / 2.0f;
}

static float fontface_pager_cy(const App *a) {
    int hu = app_hu_of(a);
    int y = 68, h = hu - y - 22;
    if (h < 300) h = 300;
    return (float)(y + h - 56 + 28);
}

static int catalog_find(const App *a, const char *needle) {
    for (int i = 0; i < a->font_catalog.n; i++) {
        if (a->font_catalog.v[i].name && strstr(a->font_catalog.v[i].name, needle)) return i;
    }
    return -1;
}

static int settings_line_count(const char *home, const char *needle) {
    char p[1024];
    size_t sl = 0;
    snprintf(p, sizeof(p), "%s/settings.txt", home);
    char *s = read_file(p, &sl);
    int n = 0;
    if (s) {
        char *save = s;
        for (char *line = strtok(save, "\n"); line; line = strtok(NULL, "\n")) {
            if (strstr(line, needle)) n++;
        }
    }
    free(s);
    return n;
}

/* 取当前正文（非粗体）字号；找不到返回 0 */
static int body_px(const App *a) {
    for (int pg = 0; pg < a->nrpages; pg++)
        for (int i = 0; i < a->rpages[pg].n; i++) {
            RLine *ln = &a->rpages[pg].lines[i];
            if (ln->type == 0 && ln->bold == 0 && ln->text && *ln->text) return ln->px;
        }
    return 0;
}

/* 当前正文行的字重风格码（取文本行里出现最多的风格，正文行数远多于标题/元信息） */
static int body_style(const App *a) {
    int cnt[8];
    memset(cnt, 0, sizeof(cnt));
    for (int pg = 0; pg < a->nrpages; pg++)
        for (int i = 0; i < a->rpages[pg].n; i++) {
            RLine *ln = &a->rpages[pg].lines[i];
            if (ln->type == 0 && ln->text && *ln->text && ln->bold >= 0 && ln->bold < 8)
                cnt[ln->bold]++;
        }
    int best = 0;
    for (int i = 1; i < 8; i++)
        if (cnt[i] > cnt[best]) best = i;
    return best;
}

/* 所有页的排版行都应位于页脚（页码）上方 */
static int text_fits_footer(const App *a) {
    int hu = app_hu_of(a);
    int limit = hu - 46;
    for (int pg = 0; pg < a->nrpages; pg++)
        for (int i = 0; i < a->rpages[pg].n; i++) {
            RLine *ln = &a->rpages[pg].lines[i];
            if (ln->type == 0 && ln->y > limit) return 0;
        }
    return 1;
}

/* 翻开目录到指定条目所在页（不落盘），返回该条目在本页的行号 */
static int goto_row(App *a, PreviewCtx *pc, int idx) {
    int rows = a->list_rows > 0 ? a->list_rows : 10;
    int want = idx / rows;
    int saved = pc->capture;
    pc->capture = 0;
    int guard = 0;
    while (a->list_page < want && guard++ < 40) tap_u(a, pc, "pg_next", 490, 868);
    while (a->list_page > want && guard++ < 80) tap_u(a, pc, "pg_prev", 90, 868);
    pc->capture = saved;
    return idx - a->list_page * rows;
}

/* 阅读页任一页是否有一行文字与 text 完全相同（用于确认段落未被折行逻辑改写） */
static int reader_has_line(const App *a, const char *text) {
    for (int pg = 0; pg < a->nrpages; pg++)
        for (int i = 0; i < a->rpages[pg].n; i++) {
            const RLine *ln = &a->rpages[pg].lines[i];
            if (ln->type == 0 && ln->text && strcmp(ln->text, text) == 0) return 1;
        }
    return 0;
}

/* 阅读页第 pg 页第 k 个文字行 */
static const char *reader_text_line(const App *a, int pg, int k) {
    if (pg < 0 || pg >= a->nrpages) return "";
    for (int i = 0; i < a->rpages[pg].n; i++) {
        const RLine *ln = &a->rpages[pg].lines[i];
        if (ln->type == 0 && ln->text && k-- == 0) return ln->text;
    }
    return "";
}

/* keed: 票 14 阅读页里第 n 张图的排版块（type 3）：返回所在页码，找不到返回 -1 */
static int reader_image_page(const App *a, int n, const RLine **out) {
    for (int pg = 0; pg < a->nrpages; pg++)
        for (int i = 0; i < a->rpages[pg].n; i++) {
            const RLine *ln = &a->rpages[pg].lines[i];
            if (ln->type == 3 && ln->img_n == n) {
                if (out) *out = ln;
                return pg;
            }
        }
    return -1;
}

/* keed: 第 pg 页上有没有完全等于 text 的文字行 */
static int page_has_line(const App *a, int pg, const char *text) {
    if (pg < 0 || pg >= a->nrpages) return 0;
    for (int i = 0; i < a->rpages[pg].n; i++) {
        const RLine *ln = &a->rpages[pg].lines[i];
        if (ln->type == 0 && ln->text && strcmp(ln->text, text) == 0) return 1;
    }
    return 0;
}

/* keed: 第 pg 页上完全等于 text 的文字行有几行 */
static int page_count_line(const App *a, int pg, const char *text) {
    int n = 0;
    if (pg < 0 || pg >= a->nrpages) return 0;
    for (int i = 0; i < a->rpages[pg].n; i++) {
        const RLine *ln = &a->rpages[pg].lines[i];
        if (ln->type == 0 && ln->text && strcmp(ln->text, text) == 0) n++;
    }
    return n;
}

/* keed: 只有 33 字节 PNG 头（签名 + IHDR）、没有像素数据的「图片」 */
static int write_png_head(const char *path, unsigned w, unsigned h) {
    unsigned char b[33] = {0x89, 'P', 'N', 'G', '\r', '\n', 0x1a, '\n', 0, 0, 0, 13, 'I', 'H', 'D', 'R'};
    for (int i = 0; i < 4; i++) {
        b[16 + i] = (unsigned char)(w >> (24 - 8 * i));
        b[20 + i] = (unsigned char)(h >> (24 - 8 * i));
    }
    b[24] = 8;
    return write_file(path, (const char *)b, sizeof(b));
}

/* keed: 第 pg 页上文字行 text 的基线 y（设计单位），没有返回 -1 */
static int page_line_y(const App *a, int pg, const char *text) {
    if (pg < 0 || pg >= a->nrpages) return -1;
    for (int i = 0; i < a->rpages[pg].n; i++) {
        const RLine *ln = &a->rpages[pg].lines[i];
        if (ln->type == 0 && ln->text && strcmp(ln->text, text) == 0) return ln->y;
    }
    return -1;
}

/* keed: 图片块不和任何文字行重叠、不压页脚（文字基线落在图片块的上下沿之间就算重叠） */
static int images_clear_of_text(const App *a) {
    int limit_px = (int)lroundf((float)(app_hu_of(a) - 46) * a->ui.s);
    for (int pg = 0; pg < a->nrpages; pg++)
        for (int i = 0; i < a->rpages[pg].n; i++) {
            const RLine *im = &a->rpages[pg].lines[i];
            if (im->type != 3) continue;
            int top = (int)lroundf((float)im->y * a->ui.s), bottom = top + im->img_dh;
            if (bottom > limit_px) return 0;
            for (int k = 0; k < a->rpages[pg].n; k++) {
                const RLine *t = &a->rpages[pg].lines[k];
                int by = (int)lroundf((float)t->y * a->ui.s);
                if (t->type == 0 && by > top && by - t->px < bottom) return 0;
            }
        }
    return 1;
}

/* keed: 画布上图片块左上角（像素）：水平居中，竖直位置取排版块的 y */
static void image_origin(const App *a, const RLine *ln, int *x0, int *y0) {
    *x0 = (a->canvas.w - ln->img_dw) / 2;
    *y0 = (int)lroundf((float)ln->y * a->ui.s);
}

static int canvas_at(const App *a, int x, int y) { return a->canvas.px[(size_t)y * a->canvas.w + x]; }

/* keed: 画布矩形区域里有没有墨色像素（< 128，文字笔画） */
static int region_has_ink(const App *a, int x, int y, int w, int h) {
    for (int yy = y; yy < y + h; yy++)
        for (int xx = x; xx < x + w; xx++)
            if (xx >= 0 && yy >= 0 && xx < a->canvas.w && yy < a->canvas.h && canvas_at(a, xx, yy) < 128) return 1;
    return 0;
}

/* keed: 解码失败的图片块在画布上画成了「[图]」文字：块顶起一行高的正文左侧有文字笔画、图片中间没有像素 */
static int image_block_drawn_as_text(const App *a, const RLine *ln) {
    int x0 = 0, y0 = 0;
    image_origin(a, ln, &x0, &y0);
    int line_px = (int)lroundf((float)ln->line_h * a->ui.s);
    return region_has_ink(a, 0, y0, x0 > 0 ? x0 : 1, line_px) && canvas_at(a, x0 + ln->img_dw / 2, y0 + ln->img_dh * 3 / 4) == 255;
}

static int hit_overlap(const Hit *p, const Hit *q) {
    return p->x < q->x + q->w && q->x < p->x + p->w && p->y < q->y + q->h && q->y < p->y + p->h;
}

/* keed: 票 16 标签 tab（KeedTab）的点击区（像素）；没有返回 0 */
static int keed_tab_hit(const App *a, KeedTab tab, Hit *out) {
    for (int i = 0; i < a->nhits; i++)
        if (a->hits[i].action == ACT_KEED_TAB && a->hits[i].arg == (int)tab) {
            *out = a->hits[i];
            return 1;
        }
    return 0;
}

/* keed: 点第 tab 个标签 */
static void tap_keed_tab(App *a, PreviewCtx *pc, const char *label, KeedTab tab) {
    Hit h;
    if (!keed_tab_hit(a, tab, &h)) {
        fprintf(stderr, "  找不到精读标签 %d\n", tab);
        return;
    }
    tap_u(a, pc, label, ((float)h.x + (float)h.w / 2.0f) / a->ui.s, ((float)h.y + (float)h.h / 2.0f) / a->ui.s);
}

/* keed: 标签画成「选中」样式（黑粗边：边框顶边往下第 2 行像素仍是墨色）返回 1；灰细边返回 0；没有标签返回 -1 */
static int keed_tab_selected(const App *a, KeedTab tab) {
    Hit h;
    if (!keed_tab_hit(a, tab, &h)) return -1;
    return canvas_at(a, h.x + h.w / 2, h.y + 1) < 128 ? 1 : 0;
}

/* keed: 票 16 精读列表布局：所有点击区不出屏、互不重叠；2 个标签；标签行在「返回 / 更新时间」那一行下面、
 * 列表第一行上面；列表不压翻页栏。返回失败原因（NULL 表示通过） */
static const char *keed_list_layout_problem(const App *a) {
    int tabs = 0, tab_top = 1 << 30, tab_bottom = 0, bar_bottom = 0, rows = 0, row_top = 1 << 30, row_bottom = 0;
    for (int i = 0; i < a->nhits; i++) {
        const Hit *h = &a->hits[i];
        if (h->x < 0 || h->y < 0 || h->x + h->w > a->canvas.w || h->y + h->h > a->canvas.h) return "点击区超出屏幕";
        for (int k = i + 1; k < a->nhits; k++)
            if (hit_overlap(h, &a->hits[k])) return "点击区重叠";
        if (h->action == ACT_KEED_TAB) {
            tabs++;
            if (h->y < tab_top) tab_top = h->y;
            if (h->y + h->h > tab_bottom) tab_bottom = h->y + h->h;
        } else if (h->action == ACT_BACK || h->action == ACT_LIST_REFRESH) {
            if (h->y + h->h > bar_bottom) bar_bottom = h->y + h->h;
        } else if (h->action == ACT_LIST_ROW) {
            rows++;
            if (h->y < row_top) row_top = h->y;
            if (h->y + h->h > row_bottom) row_bottom = h->y + h->h;
        }
    }
    if (tabs != 2) return "应有「待读」「已读」2 个标签";
    if (bar_bottom == 0) return "没有返回 / 更新时间点击区";
    if (tab_top < bar_bottom || tab_top < (int)lroundf(64.0f * a->ui.s)) return "标签行和更新时间那一行重叠";
    if (rows > 0 && row_top < tab_bottom) return "标签行和列表重叠";
    if (rows > 0 && row_bottom > (int)lroundf((float)(app_hu_of(a) - 64) * a->ui.s)) return "列表压到翻页栏";
    return NULL;
}

/* keed: 票 16 直接往缓存里放一篇（可带一个图片目录），用来检查保留规则 */
static void keed_seed_article(const char *home, const char *id, int with_image) {
    keed_cache_save_article(home, id, "{\"v\":1,\"paras\":[\"p\"]}", 22);
    if (!with_image) return;
    char dir[700], f[760];
    snprintf(dir, sizeof(dir), "%s/keed/a/%s", home, id);
    mkdir_p(dir);
    snprintf(f, sizeof(f), "%s/1.png", dir);
    write_file(f, "png", 3);
}

/* keed: 书架布局：所有点击区都在屏幕内且互不重叠；5 张卡片（keed 在最上）；离线区点击区全部在卡片下方。
 * 返回失败原因（NULL 表示通过） */
static const char *home_layout_problem(const App *a, int *n_offline_hits) {
    int cards = 0, card_bottom = 0, first_card_y = 1 << 30, first_card_action = -1;
    int off_top = 1 << 30, noff = 0;
    for (int i = 0; i < a->nhits; i++) {
        const Hit *h = &a->hits[i];
        if (h->x < 0 || h->y < 0 || h->x + h->w > a->canvas.w || h->y + h->h > a->canvas.h)
            return "点击区超出屏幕";
        for (int k = i + 1; k < a->nhits; k++)
            if (hit_overlap(h, &a->hits[k])) return "点击区重叠";
        if (h->action == ACT_OPEN_KEED || h->action == ACT_OPEN_FEED ||
            h->action == ACT_OPEN_CHANNELS) {
            cards++;
            if (h->y + h->h > card_bottom) card_bottom = h->y + h->h;
            if (h->y < first_card_y) {
                first_card_y = h->y;
                first_card_action = h->action;
            }
        } else if (h->action == ACT_OPEN_OFFLINE || h->action == ACT_OFFLINE_ALL) {
            noff++;
            if (h->y < off_top) off_top = h->y;
        }
    }
    if (n_offline_hits) *n_offline_hits = noff;
    if (cards != 5) return "书架应有 5 张卡片";
    if (first_card_action != ACT_OPEN_KEED) return "keed 卡片应在最上方";
    if (noff > 0 && off_top < card_bottom) return "离线文章区与卡片重叠";
    return NULL;
}

static int open_reader_menu(App *a, PreviewCtx *pc) {
    tap_u(a, pc, "reader_menu", DOTS_X, DOTS_Y);
    return a->reader_panel;
}

static int settings_has(const char *home, const char *needle) {
    char p[1024];
    size_t sl = 0;
    snprintf(p, sizeof(p), "%s/settings.txt", home);
    char *s = read_file(p, &sl);
    int ok = s && strstr(s, needle) != NULL;
    free(s);
    return ok;
}

int main(int argc, char **argv) {
    const char *fixtures = argc > 1 ? argv[1] : "tests/fixtures";
    const char *fonts = argc > 2 ? argv[2] : "fonts/noto";
    const char *outdir = argc > 3 ? argv[3] : "preview";
    char home_tmpl[256];
    snprintf(home_tmpl, sizeof(home_tmpl), "/tmp/nr-preview-home-%ld-%ld", (long)getpid(),
             (long)time(NULL));
    mkdir_p(home_tmpl);
    const char *home = home_tmpl;
    char reg[1024], bold[1024];
    snprintf(reg, sizeof(reg), "%s/NotoSansSC-Regular.otf", fonts);
    snprintf(bold, sizeof(bold), "%s/NotoSansSC-Bold.otf", fonts);
    Font *font = font_load(reg, bold);
    if (!font_ready(font)) {
        fprintf(stderr, "字体加载失败：%s\n", reg);
        return 1;
    }

    /* 测试用字体文件夹（NEWSREADER_FONT_DIRS）：SampleSong（Regular/Bold 同族配对）、
     * SampleFont1..9（用于字体列表翻页）；macOS 上有冬青黑体则一并软链，截图更真实 */
    {
        char fdir[1200], absreg[PATH_MAX], absbold[PATH_MAX], dst[1400], src[PATH_MAX];
        snprintf(fdir, sizeof(fdir), "%s/userfonts", home);
        mkdir_p(fdir);
        if (realpath(reg, absreg) && realpath(bold, absbold)) {
            snprintf(dst, sizeof(dst), "%s/SampleSong-Regular.otf", fdir);
            if (symlink(absreg, dst) != 0) { /* 已存在则忽略 */ }
            snprintf(dst, sizeof(dst), "%s/SampleSong-Bold.otf", fdir);
            if (symlink(absbold, dst) != 0) { }
            for (int i = 1; i <= 9; i++) {
                snprintf(dst, sizeof(dst), "%s/SampleFont%d-Regular.otf", fdir, i);
                if (symlink(absreg, dst) != 0) { }
            }
        }
        if (access("/System/Library/Fonts/Hiragino Sans GB.ttc", R_OK) == 0) {
            snprintf(dst, sizeof(dst), "%s/Hiragino Sans GB.ttc", fdir);
            if (symlink("/System/Library/Fonts/Hiragino Sans GB.ttc", dst) != 0) { }
        }
        (void)src;
        setenv("NEWSREADER_FONT_DIRS", fdir, 1);
    }

    unsetenv("NEWSREADER_KEED_SITE"); /* 回放按默认站点根路由 */

    FakeCtx fake;
    memset(&fake, 0, sizeof(fake));
    fake.fixtures = fixtures;
    PreviewCtx pc;
    memset(&pc, 0, sizeof(pc));
    pc.outdir = outdir;
    pc.label = "home";
    pc.capture = 1;

    DisplayHooks hooks;
    memset(&hooks, 0, sizeof(hooks));
    hooks.present = present_hook;
    hooks.present_partial = present_partial_hook;
    hooks.ctx = &pc;

    App app;
    app_init(&app, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, hooks);
    pc.app = &app;
    app_start(&app);
    CHECK(app.screen == SCREEN_HOME, "启动进入书架");
    CHECK(app.offline.n == 0, "初始无离线文章");
    CHECK(pc.frames == 1, "启动渲染一帧");
    CHECK(pc.full_frames == 0 && pc.last_full == 0, "启动首帧不做整屏带闪刷新");
    CHECK(app.items.n == 0 && app.list_title == NULL && app.feed == NULL,
          "启动时列表缓存为空（进入热榜/板块必重新请求）");
    CHECK(fake.requests == 0, "启动不预取网络，进入热榜/板块时请求");
    CHECK(app.font_name && strcmp(app.font_name, "思源黑体") == 0, "默认字体为内置思源黑体");

    /* 1. 腾讯新闻热榜 -> 目录（每页 10 条）-> 第 10 条 -> 返回 -> 第一篇 */
    tap_u(&app, &pc, "list_qq_hot", 300, HOME_CARD_CY(1));
    CHECK(app.screen == SCREEN_LIST, "热榜进入目录");
    CHECK(pc.last_full == 0 && pc.full_frames == 0, "应用内进入目录不触发整屏带闪刷新");
    CHECK(pc.partial_frames == 1, "进入热榜的加载遮罩只做 1 次局部刷新");
    CHECK(pc.first_px == 91 && pc.first_py == 498 && pc.first_pw == 617 && pc.first_ph == 204,
          "加载遮罩局部刷新区域为居中提示框（预览屏 91,498,617,204）");
    CHECK(pc.partial_dirty_outside == 0, "加载遮罩局部刷新区域外像素与上一帧一致");
    CHECK(fake.n_qqrank == 1 && fake.n_qqch == 0, "进入腾讯热榜发起 1 次热榜请求");
    CHECK(app.items.n == 50, "热榜 50 条");
    CHECK(app.has_more == 0, "热榜无更多");
    CHECK(app.list_title && strcmp(app.list_title, "腾讯新闻 · 热榜") == 0, "目录标题");
    CHECK(app.list_rows == 10, "目录每页 10 条");
    CHECK(app.list_pages == 5, "热榜 50 条分 5 页");
    CHECK(list_row_h(&app) == 76, "预览屏目录行高 76 单位");
    /* 一页内第 10 条可点开（证明 10 条都在本页可点区） */
    tap_u(&app, &pc, "reader_qq_10", 300, row_center_y(&app, 9));
    CHECK(app.screen == SCREEN_READER && app.reader_index == 9, "点击第 10 条打开第 10 篇");
    CHECK(pc.last_full == 0 && pc.full_frames == 0, "打开文章及加载弹层不触发整屏带闪刷新");
    CHECK(app.rdoc.nparas > 0, "第 10 篇正文有内容");
    tap_u(&app, &pc, "list_back_from_10", 80, 30);
    CHECK(app.screen == SCREEN_LIST && app.list_page == 0, "返回目录仍在第 1 页");
    CHECK(app.items.n == 50, "返回目录条目仍在");

    tap_u(&app, &pc, "reader_qq_1", 300, row_center_y(&app, 0));
    CHECK(app.screen == SCREEN_READER, "打开第一篇");
    CHECK(app.reader_index == 0 && app.nrpages >= 1 && app.rdoc.nparas > 0, "正文与分页");
    CHECK(app.reader_saved == 0, "未保存标记");
    CHECK(app.rpages[0].n > 0, "首页有排版行");
    CHECK(text_fits_footer(&app), "正文排版不压页脚页码");

    /* 2. 统一字体设置面板：⋯ → 字体设置 → 字号标签（80% / 60% / 150% / 100%） */
    {
        int nr100 = app.nrpages;
        int px100 = body_px(&app);
        CHECK(app.font_pct == 100, "默认阅读字号 100%");
        CHECK(app.font_weight == FONT_WEIGHT_DEFAULT, "默认阅读粗细 常规");
        CHECK(px100 > 0, "正文有实际像素字号");

        /* ⋯ 打开菜单，点外面关闭且不翻页 */
        pc.capture = 0;
        CHECK(open_reader_menu(&app, &pc) == 1, "⋯ 打开阅读菜单");
        CHECK(app.screen == SCREEN_READER, "打开菜单不离开阅读页");
        tap_u(&app, &pc, "menu_outside", 100, 500);
        CHECK(app.reader_panel == 0 && app.reader_page == 0 && app.screen == SCREEN_READER,
              "点菜单外关闭菜单且不翻页");
        /* 返回键先关闭菜单 */
        open_reader_menu(&app, &pc);
        pc.label = "menu_back_key";
        app_key(&app, APP_KEY_BACK);
        CHECK(app.reader_panel == 0 && app.screen == SCREEN_READER, "返回键先关闭浮层");
        /* 菜单只剩 4 项：上一篇 / 下一篇 / 保存离线 / 字体设置；打开统一面板并返回 */
        pc.capture = 0;
        tap_u(&app, &pc, "menu_to_settings", DOTS_X, DOTS_Y);
        tap_u(&app, &pc, "settings_cancel", MENU_FONT_ROW_X, menu_row_cy(3));
        CHECK(app.reader_panel == 2 && app.settings_tab == 0, "菜单「字体设置」进入统一设置面板（字号标签）");
        pc.capture = 1;
        tap_u(&app, &pc, "settings_cancel", 80, 96);
        CHECK(app.reader_panel == 0 && app.font_pct == 100 && app.screen == SCREEN_READER,
              "设置面板返回不改变字号");

        /* 打开统一面板，在面板内连续选 80% / 60% / 150% / 100%，选完不用退出面板 */
        pc.capture = 1;
        tap_u(&app, &pc, "reader_menu_open", DOTS_X, DOTS_Y);
        tap_u(&app, &pc, "settings_size_tab", MENU_FONT_ROW_X, menu_row_cy(3));
        CHECK(app.reader_panel == 2 && app.settings_tab == 0, "再次进入统一设置面板");
        tap_u(&app, &pc, "reader_font_80", 300, picker_row_cy(&app, preset_index(80)));
        CHECK(app.reader_panel == 2 && app.settings_tab == 0, "选字号后留在统一设置面板");
        CHECK(app.screen == SCREEN_READER, "字号面板覆盖在阅读页上");
        CHECK(app.font_pct == 80, "选择 80% 字号");
        int px80 = body_px(&app);
        CHECK(px80 > 0 && px80 < px100, "80% 正文字号小于 100%");
        CHECK(app.nrpages <= nr100, "字号缩小页数不增加");
        CHECK(app.reader_page >= 0 && app.reader_page < app.nrpages, "选字号后页码有效");
        CHECK(settings_has(home, "reader_font=80"), "字号 80% 写入 settings.txt");

        tap_u(&app, &pc, "reader_font_60", 300, picker_row_cy(&app, preset_index(60)));
        CHECK(app.font_pct == 60 && app.reader_panel == 2, "面板内继续选更小字号 60%");
        int px60 = body_px(&app);
        CHECK(px60 > 0 && px60 < px80, "60% 正文比 80% 更小");
        CHECK(app.nrpages <= nr100 && app.reader_page >= 0 && app.reader_page < app.nrpages,
              "60% 分页有效");
        CHECK(settings_has(home, "reader_font=60"), "字号 60% 写入 settings.txt");

        tap_u(&app, &pc, "reader_font_150", 300, picker_row_cy(&app, preset_index(150)));
        CHECK(app.font_pct == 150 && app.reader_panel == 2, "面板内选上限 150%");
        int px150 = body_px(&app);
        CHECK(px150 > px100, "150% 正文比 100% 更大");
        CHECK(app.nrpages >= nr100 && app.reader_page >= 0 && app.reader_page < app.nrpages,
              "150% 分页有效");
        CHECK(text_fits_footer(&app), "150% 正文不压页脚");

        tap_u(&app, &pc, "reader_font_100", 300, picker_row_cy(&app, preset_index(100)));
        CHECK(app.font_pct == 100 && app.nrpages == nr100 && app.reader_panel == 2,
              "面板内选回 100% 页数还原");
        CHECK(app.reader_page >= 0 && app.reader_page < app.nrpages, "恢复 100% 页码有效");
        CHECK(settings_has(home, "reader_font=100"), "字号 100% 写入 settings.txt");
        pc.capture = 0;
        tap_u(&app, &pc, "settings_close_after_size", 80, 96);
        CHECK(app.reader_panel == 0 && app.screen == SCREEN_READER, "关闭设置面板回到阅读页");
    }

    /* 2b. 字体标签：⋯ → 字体设置 → 字体 → 扫描内置 + 字体文件夹 → 翻页 → 切换字体并持久化 */
    {
        int pages_before_font = app.nrpages;
        pc.capture = 0;
        CHECK(open_reader_menu(&app, &pc) == 1, "打开菜单准备选字体");
        tap_u(&app, &pc, "settings_open_for_font", MENU_FONT_ROW_X, menu_row_cy(3));
        CHECK(app.reader_panel == 2 && app.settings_tab == 0, "打开统一面板准备切到字体标签");
        tap_u(&app, &pc, "settings_font_tab", settings_tab_x(2), settings_tab_y());
        CHECK(app.reader_panel == 2 && app.settings_tab == 2, "面板内切到「字体」标签");
        CHECK(app.font_catalog.n >= 11, "字体列表含内置与字体文件夹字体");
        CHECK(app.fontface_rows == 10, "预览屏字体标签每页 10 行");
        int builtin_idx = catalog_find(&app, "思源黑体");
        int ss_idx = catalog_find(&app, "SampleSong");
        CHECK(builtin_idx == 0, "内置思源黑体排在字体列表第一位");
        CHECK(ss_idx >= 0, "字体列表含字体文件夹里的 SampleSong");
        int bold_listed = 0, src_folder = 0, src_builtin = 0;
        for (int i = 0; i < app.font_catalog.n; i++) {
            FontEntry *e = &app.font_catalog.v[i];
            if (strstr(e->path, "SampleSong-Bold") || strstr(e->name, "Bold")) bold_listed++;
            if (strcmp(e->source, "字体文件夹") == 0) src_folder++;
            if (strcmp(e->source, "内置") == 0) src_builtin++;
        }
        CHECK(bold_listed == 0, "Bold 变体不单独列在字体列表中");
        CHECK(src_builtin == 1 && src_folder >= 10, "字体来源标记为 内置 / 字体文件夹");
        int pages = (app.font_catalog.n + app.fontface_rows - 1) / app.fontface_rows;
        CHECK(pages >= 2 && ss_idx >= app.fontface_rows, "SampleSong 位于第 2 页（验证翻页）");
        pc.capture = 1;
        pc.label = "fontface_panel";
        app_render(&app);
        /* 下一页 / 上一页 */
        pc.label = "fontface_page2";
        tap_u(&app, &pc, "fontface_next", 470, fontface_pager_cy(&app));
        CHECK(app.fontface_page == 1, "字体列表翻到第 2 页");
        pc.capture = 0;
        tap_u(&app, &pc, "fontface_prev", 90, fontface_pager_cy(&app));
        CHECK(app.fontface_page == 0, "字体列表翻回第 1 页");
        tap_u(&app, &pc, "fontface_next_again", 470, fontface_pager_cy(&app));
        CHECK(app.fontface_page == 1, "再次翻到第 2 页准备选择 SampleSong");
        int row = ss_idx - app.fontface_page * app.fontface_rows;
        CHECK(row >= 0 && row < app.fontface_rows, "SampleSong 在本页行范围内");
        tap_u(&app, &pc, "reader_font_SampleSong", 300, fontface_row_cy(&app, row));
        CHECK(app.reader_panel == 2 && app.settings_tab == 2 && app.screen == SCREEN_READER,
              "选字体后留在统一设置面板的字体标签");
        CHECK(app.font_path && strstr(app.font_path, "SampleSong-Regular.otf") != NULL,
              "当前字体切换为 SampleSong-Regular");
        CHECK(app.font_name && strcmp(app.font_name, "SampleSong") == 0, "字体显示名去掉 -Regular 后缀");
        CHECK(app.font_owned && app.font == app.font_owned, "新字体由 App 加载并持有");
        CHECK(app.nrpages >= 1 && app.reader_page >= 0 && app.reader_page < app.nrpages &&
                  text_fits_footer(&app),
              "换字体后重新分页且页码有效、不压页脚");
        CHECK(settings_line_count(home, "reader_font_path=") == 1 &&
                  settings_has(home, "SampleSong-Regular.otf"),
              "字体路径写入 settings.txt（仅一行）");
        CHECK(app.font_pct == 100 && settings_has(home, "reader_font=100"), "换字体不影响字号设置");
        pc.capture = 1;
        pc.label = "fontface_selected";
        app_render(&app);
        pc.capture = 0;
        tap_u(&app, &pc, "close_settings_after_font", 80, 96);
        CHECK(app.reader_panel == 0 && app.screen == SCREEN_READER, "关闭设置面板回到阅读页（新字体）");
        pc.capture = 1;
        pc.label = "reader_font_SampleSong";
        app_render(&app);
        /* 再切回内置思源黑体：字体路径从 settings.txt 移除、页数还原 */
        pc.capture = 0;
        open_reader_menu(&app, &pc);
        tap_u(&app, &pc, "settings_open_for_builtin", MENU_FONT_ROW_X, menu_row_cy(3));
        tap_u(&app, &pc, "settings_font_tab_again", settings_tab_x(2), settings_tab_y());
        CHECK(app.reader_panel == 2 && app.settings_tab == 2 && app.fontface_page == 0,
              "再次打开字体标签从第 1 页开始（列表已缓存）");
        pc.capture = 1;
        tap_u(&app, &pc, "reader_font_builtin", 300, fontface_row_cy(&app, builtin_idx));
        CHECK(app.reader_panel == 2 && app.font_name && strcmp(app.font_name, "思源黑体") == 0,
              "切回内置思源黑体（面板保持打开）");
        CHECK(app.font_path && strstr(app.font_path, "NotoSansSC-Regular.otf") != NULL,
              "当前字体文件回到内置 NotoSansSC-Regular.otf");
        CHECK(settings_line_count(home, "reader_font_path=") == 0, "切回内置字体后 settings.txt 不再记录字体路径");
        CHECK(app.nrpages == pages_before_font && app.reader_page == 0, "切回内置字体后页数还原");
        CHECK(app.font_pct == 100, "字体切换不改变字号");
        pc.capture = 0;
        tap_u(&app, &pc, "close_settings_after_builtin", 80, 96);
        CHECK(app.reader_panel == 0, "关闭设置面板");
    }

    /* 2c. 粗细标签：细 / 常规 / 中粗 / 粗 / 特粗，五档即时生效、重排保位置并持久化 */
    {
        int nr_default = app.nrpages;
        pc.capture = 0;
        open_reader_menu(&app, &pc);
        tap_u(&app, &pc, "settings_open_for_weight", MENU_FONT_ROW_X, menu_row_cy(3));
        tap_u(&app, &pc, "settings_weight_tab", settings_tab_x(1), settings_tab_y());
        CHECK(app.reader_panel == 2 && app.settings_tab == 1, "面板内切到「粗细」标签");
        CHECK(app.font_weight == FONT_WEIGHT_DEFAULT && body_style(&app) == FONT_STYLE_REGULAR,
              "默认粗细为常规，正文使用常规字形");
        pc.capture = 1;
        pc.label = "settings_weight_panel";
        app_render(&app);

        tap_u(&app, &pc, "weight_thin", 300, weight_row_cy(&app, 0));
        CHECK(app.font_weight == 0 && app.settings_tab == 1, "选择「细」");
        CHECK(body_style(&app) == FONT_STYLE_THIN, "正文切换为细体字形");
        CHECK(app.nrpages >= 1 && app.reader_page >= 0 && app.reader_page < app.nrpages &&
                  text_fits_footer(&app),
              "细体重新分页且页码有效");
        CHECK(settings_has(home, "reader_weight=0"), "粗细 0 写入 settings.txt");

        tap_u(&app, &pc, "weight_medium", 300, weight_row_cy(&app, 2));
        CHECK(app.font_weight == 2 && body_style(&app) == FONT_STYLE_MEDIUM, "选择「中粗」使用中粗字形");
        CHECK(settings_has(home, "reader_weight=2"), "粗细 2 写入 settings.txt");
        CHECK(settings_has(home, "reader_font=100"), "调粗细不影响字号设置");

        tap_u(&app, &pc, "weight_bold", 300, weight_row_cy(&app, 3));
        CHECK(app.font_weight == 3 && body_style(&app) == FONT_STYLE_BOLD, "选择「粗」使用粗体字形");
        CHECK(app.nrpages >= 1 && app.reader_page >= 0 && app.reader_page < app.nrpages,
              "粗体分页有效");
        CHECK(settings_has(home, "reader_weight=3"), "粗细 3 写入 settings.txt");

        tap_u(&app, &pc, "weight_heavy", 300, weight_row_cy(&app, 4));
        CHECK(app.font_weight == 4 && body_style(&app) == FONT_STYLE_HEAVY, "选择「特粗」使用特粗字形");
        CHECK(settings_has(home, "reader_weight=4"), "粗细 4 写入 settings.txt");
        CHECK(app.nrpages >= 1 && app.reader_page >= 0 && app.reader_page < app.nrpages &&
                  text_fits_footer(&app),
              "特粗分页有效且不压页脚");

        /* 关闭面板看特粗正文实际排版，再进面板选回常规 */
        pc.capture = 1;
        pc.label = "reader_weight_heavy";
        app_key(&app, APP_KEY_BACK);
        CHECK(app.reader_panel == 0 && app.screen == SCREEN_READER, "特粗状态下关闭面板看正文");
        CHECK(app.font_weight == 4, "关闭面板不改变已选粗细");
        pc.capture = 0;
        open_reader_menu(&app, &pc);
        tap_u(&app, &pc, "settings_open_for_normal", MENU_FONT_ROW_X, menu_row_cy(3));
        tap_u(&app, &pc, "settings_weight_tab_again", settings_tab_x(1), settings_tab_y());
        CHECK(app.reader_panel == 2 && app.settings_tab == 1 && app.font_weight == 4,
              "再次进入粗细标签保留当前特粗标记");
        tap_u(&app, &pc, "weight_normal", 300, weight_row_cy(&app, 1));
        CHECK(app.font_weight == 1 && body_style(&app) == FONT_STYLE_REGULAR, "选回「常规」");
        CHECK(app.nrpages == nr_default, "恢复常规后页数与默认一致");
        CHECK(settings_has(home, "reader_weight=1"), "粗细 1 写入 settings.txt");
        pc.capture = 0;
        tap_u(&app, &pc, "settings_close_after_weight", 80, 96);
        CHECK(app.reader_panel == 0 && app.screen == SCREEN_READER, "关闭设置面板回到阅读页");
    }

    /* 3. 菜单「上一篇/下一篇」切换文章；正文点按、滑动翻页 */
    {
        pc.capture = 0;
        open_reader_menu(&app, &pc);
        tap_u(&app, &pc, "menu_next_article", MENU_FONT_ROW_X, menu_row_cy(1));
        CHECK(app.screen == SCREEN_READER && app.reader_index == 1 && app.reader_page == 0,
              "非末页菜单下一篇直接切到下一篇文章（不翻页）");
        CHECK(app.reader_panel == 0, "切换文章后菜单关闭");
        open_reader_menu(&app, &pc);
        tap_u(&app, &pc, "menu_prev_article", MENU_FONT_ROW_X, menu_row_cy(0));
        CHECK(app.screen == SCREEN_READER && app.reader_index == 0 && app.reader_page == 0,
              "菜单上一篇切回上一篇文章");
        CHECK(app.reader_panel == 0, "上一篇后菜单关闭");
    }
    if (app.nrpages > 1) {
        pc.capture = 1;
        tap_u(&app, &pc, "reader_qq_2", 300, 420);
        CHECK(app.reader_index == 0 && app.reader_page == 1, "点按正文翻到第 2 页");
        pc.label = "reader_prev_swipe";
        app_swipe(&app, 160, 500, 640, 500);
        CHECK(app.reader_index == 0 && app.reader_page == 0, "右滑回上一页");
        pc.label = "reader_next_swipe";
        app_swipe(&app, 640, 500, 160, 500);
        CHECK(app.reader_index == 0 && app.reader_page == 1, "左滑翻下一页");
    }
    /* 翻到本文末页，菜单「下一篇」切到下一篇文章 */
    {
        pc.capture = 0;
        int guard = 0;
        while (app.reader_index == 0 && app.reader_page + 1 < app.nrpages && guard++ < 200)
            tap_u(&app, &pc, "reader_flip", 300, 420);
        pc.capture = 1;
        CHECK(app.reader_index == 0 && app.reader_page == app.nrpages - 1, "翻到本文末页");
        tap_u(&app, &pc, "reader_menu_last", DOTS_X, DOTS_Y);
        tap_u(&app, &pc, "reader_qq_next_article", MENU_FONT_ROW_X, menu_row_cy(1));
        CHECK(app.screen == SCREEN_READER && app.reader_index == 1, "末页菜单下一篇切到下一篇文章");
        CHECK(app.reader_index == 1 && app.reader_page == 0, "新文章从第 1 页开始");
    }

    CHECK(pc.partial_frames >= 4, "进入列表/打开文章/换字体等加载遮罩均走局部刷新");
    CHECK(pc.partial_dirty_outside == 0, "加载遮罩局部帧的刷新区域外像素均未变化");

    /* 4. 菜单「保存离线」 */
    tap_u(&app, &pc, "reader_menu_save", DOTS_X, DOTS_Y);
    tap_u(&app, &pc, "reader_saved", MENU_FONT_ROW_X, menu_row_cy(2));
    CHECK(app.reader_panel == 0, "保存后菜单关闭");
    CHECK(app.reader_saved == 1, "保存离线标记");
    CHECK(app.offline.n == 1, "离线索引刷新");
    {
        char p[1024];
        snprintf(p, sizeof(p), "%s/offline/index.tsv", home);
        CHECK(file_exists(p), "index.tsv 已写出");
        snprintf(p, sizeof(p), "%s/offline/%s.html", home,
                 app.offline.n > 0 ? app.offline.v[0].base : "x");
        CHECK(file_exists(p), "离线 HTML 已写出");
    }

    tap_u(&app, &pc, "list_after_reader", 80, 30);
    CHECK(app.screen == SCREEN_LIST && app.list_offline == 0, "阅读页返回目录");
    tap_u(&app, &pc, "home_with_offline", 80, 30);
    CHECK(app.screen == SCREEN_HOME && app.offline.n == 1, "目录返回书架并显示离线");

    /* 5. 离线文章读取 */
    tap_u(&app, &pc, "reader_offline", 300, HOME_OFFLINE_ROW0_CY);
    CHECK(app.screen == SCREEN_READER && app.reader_saved == 1, "离线文章重开");
    CHECK(app.reader_index == 0 && app.rdoc.nparas > 0, "离线正文恢复");
    tap_u(&app, &pc, "list_offline", 80, 30);
    CHECK(app.screen == SCREEN_LIST && app.list_offline == 1 && app.items.n == 1, "离线列表");
    tap_u(&app, &pc, "home_after_offline", 80, 30);
    CHECK(app.screen == SCREEN_HOME, "离线列表返回书架");

    /* 5b. 刷新机制：从书架重新点进热榜必须重新请求第一页，显示最新内容 */
    {
        int before_rank = fake.n_qqrank;
        int before_req = fake.requests;
        char prev_qqrank_url[512];
        snprintf(prev_qqrank_url, sizeof(prev_qqrank_url), "%s", fake.last_qqrank_url);
        fake.qq_rank_fresh = 1;
        pc.capture = 1;
        tap_u(&app, &pc, "refresh_list_qq_hot", 300, HOME_CARD_CY(1));
        CHECK(app.screen == SCREEN_LIST && app.list_title &&
                  strcmp(app.list_title, "腾讯新闻 · 热榜") == 0,
              "重新点进腾讯热榜进入目录");
        CHECK(fake.n_qqrank == before_rank + 1 && fake.requests > before_req,
              "重新进入热榜重新发起请求");
        CHECK(strstr(fake.last_qqrank_url, "hot_ranking_list") != NULL &&
                  strstr(fake.last_qqrank_url, "_t=") != NULL &&
                  strcmp(fake.last_qqrank_url, prev_qqrank_url) != 0 &&
                  fake.no_cache_seen,
              "热榜请求带唯一 _t 防缓存参数与 Cache-Control: no-cache");
        CHECK(app.list_updated[0] != '\0' && strlen(app.list_updated) == 8 &&
                  app.list_updated[2] == ':' && app.list_updated[5] == ':',
              "目录页记录本次请求时间 HH:MM:SS（本机时区，非 UTC）");
        CHECK(app.list_page == 0 && app.items.n == 50, "重新进入从第 1 页重新加载 50 条");
        CHECK(app.items.n > 0 && app.items.v[0].title && strstr(app.items.v[0].title, "刷新验证") != NULL,
              "目录显示本次请求到的最新标题");
        /* 点目录右上角「更新时间」直接重新请求当前列表 */
        {
            int before_r2 = fake.n_qqrank;
            tap_u(&app, &pc, "refresh_list_topbar", 470, 31);
            CHECK(app.screen == SCREEN_LIST && fake.n_qqrank == before_r2 + 1,
                  "点目录右上角更新时间立即重新请求当前列表");
            CHECK(app.list_updated[0] != '\0' && strlen(app.list_updated) == 8,
                  "刷新后更新时间保留完整 HH:MM:SS");
        }
        /* 停留在目录页不离开：超过 10 分钟由主循环静默自动刷新最新列表 */
        {
            long long base = (long long)time(NULL);
            int before_r3 = fake.n_qqrank;
            app_set_now(&app, base);
            app_tick(&app);
            CHECK(fake.n_qqrank == before_r3, "目录页 10 分钟内不重复自动刷新");
            app_set_now(&app, base + 601);
            app_tick(&app);
            CHECK(fake.n_qqrank == before_r3 + 1 && app.screen == SCREEN_LIST,
                  "目录页停留超过 10 分钟自动重新请求最新列表");
            app_set_now(&app, 0);
        }
        fake.qq_rank_fresh = 0;
        tap_u(&app, &pc, "home_after_refresh", 80, 30);
        CHECK(app.screen == SCREEN_HOME, "刷新测试后返回书架");
    }

    /* 6. 板块页：腾讯 26 个板块（3 页）、头条 25 个板块（3 页），全部可翻到 */
    tap_u(&app, &pc, "channels_qq", 300, HOME_CARD_CY(2));
    CHECK(app.screen == SCREEN_CHANNELS && app.channels_tab == 0, "进入腾讯板块");
    CHECK(app.channels_per == 12, "腾讯板块每页 12 个");
    tap_u(&app, &pc, "channels_qq_p2", 470, 868);
    CHECK(app.channels_page == 1, "腾讯板块第 2 页");
    tap_u(&app, &pc, "channels_qq_p3", 470, 868);
    CHECK(app.channels_page == 2, "腾讯板块第 3 页");
    tap_u(&app, &pc, "channels_qq_p3_end", 470, 868);
    CHECK(app.channels_page == 2, "腾讯板块末页不越界（26 个板块共 3 页）");
    tap_u(&app, &pc, "channels_qq_back_to_p2", 80, 868);
    CHECK(app.channels_page == 1, "腾讯板块回到第 2 页");
    /* 第 2 页最后一格是「历史」（getPCList 板块），点开验证新板块能加载 */
    pc.capture = 1;
    tap_u(&app, &pc, "list_qq_history", 157, 710);
    CHECK(app.screen == SCREEN_LIST && app.list_title &&
              strcmp(app.list_title, "腾讯新闻 · 历史") == 0,
          "腾讯历史板块目录");
    CHECK(app.feed && strcmp(app.feed->key, "qq_history") == 0 && app.items.n > 0,
          "历史板块走 getPCList 加载到条目");
    tap_u(&app, &pc, "home_after_qq_history", 80, 30);
    CHECK(app.screen == SCREEN_HOME, "历史目录返回书架");
    pc.capture = 1;
    tap_u(&app, &pc, "channels_qq_again", 300, HOME_CARD_CY(2));
    CHECK(app.screen == SCREEN_CHANNELS && app.channels_page == 0, "重新进入腾讯板块从第 1 页开始");
    pc.capture = 0;
    tap_u(&app, &pc, "channels_tt", 433, 102);
    CHECK(app.channels_tab == 1 && app.channels_page == 0, "切到头条板块");
    pc.capture = 1;
    tap_u(&app, &pc, "channels_tt_p2", 470, 868);
    CHECK(app.channels_page == 1, "头条板块第 2 页");
    tap_u(&app, &pc, "channels_tt_p3", 470, 868);
    CHECK(app.channels_page == 2, "头条板块第 3 页");
    tap_u(&app, &pc, "channels_tt_p3_end", 470, 868);
    CHECK(app.channels_page == 2, "头条板块末页不越界（25 个板块共 3 页）");
    tap_u(&app, &pc, "channels_tt_p2_back", 80, 868);
    tap_u(&app, &pc, "channels_tt_p1_back", 80, 868);
    CHECK(app.channels_page == 0, "头条板块翻回第 1 页");
    pc.capture = 1;
    tap_u(&app, &pc, "list_tt_finance", 431, 190);
    CHECK(app.screen == SCREEN_LIST && app.list_title &&
              strcmp(app.list_title, "今日头条 · 财经") == 0,
          "头条财经目录");
    int n_fin = app.items.n;
    CHECK(n_fin >= 6 && app.has_more == 1, "头条财经首批条目与 has_more");
    CHECK(app.list_rows == 10, "头条目录每页 10 条");

    /* 7. 加载更多 + 滑动翻页 */
    {
        CHECK(n_fin <= 10, "首批条目不足一页（10 条内）");
        int k = goto_row(&app, &pc, n_fin);
        CHECK(app.list_page == 0 && k == n_fin, "加载更多行位于第 1 页");
        pc.capture = 1;
        tap_u(&app, &pc, "list_tt_finance_more", 300, row_center_y(&app, k));
        CHECK(app.items.n > n_fin, "加载更多追加条目");
        CHECK(app.list_page == n_fin / 10, "加载更多后定位到新内容页");
        int pages_after = app.list_pages;
        CHECK(pages_after >= 2, "加载更多后多于一页");
        if (pages_after >= 2 && app.list_page == 0) {
            pc.label = "list_tt_finance_swipe";
            app_swipe(&app, 720, 600, 240, 610);
            CHECK(app.list_page == 1, "左滑翻到第 2 页");
            pc.label = "list_tt_finance_swipe_back";
            app_swipe(&app, 240, 600, 720, 610);
            CHECK(app.list_page == 0, "右滑回第 1 页");
        }
    }

    /* 8. 微头条：无需网络直接阅读 */
    {
        int found = -1;
        for (int i = 0; i < app.items.n; i++) {
            if (row_kind(&app, i, "tt_micro")) {
                found = i;
                break;
            }
        }
        CHECK(found >= 0, "存在微头条条目");
        if (found >= 0) {
            int k = goto_row(&app, &pc, found);
            CHECK(k >= 0 && k < 10 && app.list_page == found / 10, "微头条定位在目录页内");
            int req_before = fake.requests;
            pc.capture = 1;
            tap_u(&app, &pc, "reader_tt_micro", 300, row_center_y(&app, k));
            CHECK(app.screen == SCREEN_READER && app.rdoc.nparas >= 1, "微头条阅读");
            CHECK(fake.requests == req_before, "微头条不发起网络请求");
            tap_u(&app, &pc, "list_after_micro", 80, 30);
            CHECK(app.screen == SCREEN_LIST, "微头条返回目录");
        }
    }
    pc.capture = 1;
    tap_u(&app, &pc, "home_after_tt", 80, 30);
    CHECK(app.screen == SCREEN_HOME, "回到书架");
    pc.capture = 1;

    /* 9. 今日头条热榜 -> 话题聚合 */
    tap_u(&app, &pc, "list_tt_hot", 300, HOME_CARD_CY(3));
    CHECK(app.screen == SCREEN_LIST && app.items.n == 50, "头条热榜 50 条");
    CHECK(app.list_rows == 10 && app.list_pages == 5, "头条热榜每页 10 条共 5 页");
    {
        int ti = -1;
        for (int i = 0; i < app.items.n; i++) {
            if (row_kind(&app, i, "tt_topic")) {
                ti = i;
                break;
            }
        }
        CHECK(ti >= 0, "热榜含话题条目");
        if (ti >= 0) {
            int k = goto_row(&app, &pc, ti);
            pc.capture = 1;
            tap_u(&app, &pc, "reader_tt_topic", 300, row_center_y(&app, k));
            CHECK(app.screen == SCREEN_READER && app.reader_index == ti, "话题聚合打开");
            CHECK(app.rdoc.nparas >= 1, "话题帖子正文");
            tap_u(&app, &pc, "list_after_topic", 80, 30);
            CHECK(app.screen == SCREEN_LIST, "话题返回目录");
        }
    }
    if (app.screen == SCREEN_LIST) tap_u(&app, &pc, "home_after_topic", 80, 30);
    CHECK(app.screen == SCREEN_HOME, "最终回到书架");

    /* 9b. 板块频道重新进入也重新请求（不复用上次列表） */
    {
        int ch0 = fake.n_qqch;
        char prev_ch_url[512];
        pc.capture = 0;
        tap_u(&app, &pc, "channels_qq_refresh", 300, HOME_CARD_CY(2));
        tap_u(&app, &pc, "chan_qq_top_first", 157, 190);
        CHECK(app.screen == SCREEN_LIST && app.list_title &&
                  strcmp(app.list_title, "腾讯新闻 · 要闻") == 0,
              "进入腾讯要闻板块");
        CHECK(fake.n_qqch == ch0 + 1, "首次进入板块频道发起请求");
        snprintf(prev_ch_url, sizeof(prev_ch_url), "%s", fake.last_qqch_url);
        tap_u(&app, &pc, "home_after_chan1", 80, 30);
        pc.capture = 1;
        tap_u(&app, &pc, "channels_qq_refresh2", 300, HOME_CARD_CY(2));
        tap_u(&app, &pc, "chan_qq_top_again", 157, 190);
        CHECK(app.screen == SCREEN_LIST && app.list_title &&
                  strcmp(app.list_title, "腾讯新闻 · 要闻") == 0,
              "重新进入腾讯要闻板块");
        CHECK(fake.n_qqch == ch0 + 2, "重新点进板块频道重新发起请求");
        CHECK(strstr(fake.last_qqch_url, "_t=") != NULL &&
                  strcmp(fake.last_qqch_url, prev_ch_url) != 0 && fake.no_cache_seen,
              "板块请求带唯一 _t 防缓存参数与 no-cache 头");
        CHECK(app.list_updated[0] != '\0', "板块目录也记录请求时间");
        CHECK(app.list_page == 0, "重新进入频道从第 1 页开始");
        tap_u(&app, &pc, "home_after_chan2", 80, 30);
        CHECK(app.screen == SCREEN_HOME, "板块刷新测试后回到书架");
    }

    /* 10. 错误弹层 */
    fake.fail_all = 1;
    pc.capture = 1;
    tap_u(&app, &pc, "modal_error", 300, HOME_CARD_CY(1));
    CHECK(app.screen == SCREEN_HOME && app.modal == 2, "断网显示错误弹层");
    tap_u(&app, &pc, "home_after_error", 300, 450);
    CHECK(app.modal == 0 && app.screen == SCREEN_HOME, "点按关闭错误弹层");
    fake.fail_all = 0;

    /* keed: 10b. 精读：书架卡片 → 待读列表 → 阅读页（仓库根 tests/fixtures/reading 的跨端样本回放） */
    {
        char sub[128];
        int prob_noff = 0;
        pc.capture = 1;
        pc.label = "home_keed";
        app_render(&app);
        CHECK(home_layout_problem(&app, &prob_noff) == NULL && prob_noff == 2,
              "预览屏书架：5 张卡片 + 离线区标题行与 1 篇离线文章，点击区不重叠、不出屏");
        app_keed_card_sub(&app, sub, sizeof(sub));
        CHECK(strcmp(sub, "个人资讯精读 · 点按同步待读列表") == 0, "keed 卡片未同步时不显示篇数");
        CHECK(fake.n_keed_list == 0 && fake.n_keed_done == 0, "书架不预取待读 / 已读列表");

        pc.modal_log[0] = '\0';
        tap_u(&app, &pc, "keed_sync", 300, HOME_CARD_CY(0));
        CHECK(app.screen == SCREEN_LIST && app.modal == 0, "keed 卡片进入待读列表");
        CHECK(fake.n_keed_list == 1, "进入时拉取 1 次待读列表");
        CHECK(fake.n_keed_article == 4 &&
                  strcmp(fake.keed_ids, KEED_IMG_ID ",ce9ff8e08369,f0526f8c2085,cf2293cd6388,") == 0,
              "第一次进入按列表顺序依次下载全部 4 篇全文");
        CHECK(strstr(pc.modal_log, "同步 0/4|同步 1/4|同步 2/4|同步 3/4|同步 4/4|") != NULL,
              "加载提示依次显示「同步 0/4」→「同步 4/4」，每下载完一篇更新一次");
        CHECK(keed_cache_has_article(home, KEED_IMG_ID) && keed_cache_has_article(home, "ce9ff8e08369") &&
                  keed_cache_has_article(home, "f0526f8c2085") && keed_cache_has_article(home, "cf2293cd6388"),
              "4 篇全文都进了本地缓存");
        CHECK(keed_cache_count(home) == 4, "最新待读列表已保存到本地（4 篇）");
        /* keed: 票 14 全文下载完再下载缺的图片，进度里算上图片 */
        CHECK(fake.n_keed_image == 2 && strcmp(fake.keed_img_log, KEED_IMG_ID "/1," KEED_IMG_ID "/2,") == 0,
              "全文之后按占位顺序下载带图文章的 2 张图");
        CHECK(strstr(pc.modal_log, "同步 4/4|同步图片 0/2|同步图片 1/2|同步图片 2/2|") != NULL,
              "加载提示在全文之后接着显示「同步图片 0/2」→「同步图片 2/2」");
        CHECK(keed_cache_has_image(home, KEED_IMG_ID, 1) && keed_cache_has_image(home, KEED_IMG_ID, 2),
              "2 张图进了本地缓存");
        {
            char off_dir[600];
            snprintf(off_dir, sizeof(off_dir), "%s/offline/ce9ff8e08369.json", home);
            CHECK(!file_exists(off_dir) && app.offline.n == 1, "keed 缓存不写进离线文章目录，离线文章仍是 1 篇");
        }
        CHECK(strncmp(fake.last_keed_list_url, KEED_ROOT "/reading.json?_t=", strlen(KEED_ROOT "/reading.json?_t=")) == 0,
              "待读列表走默认站点根并带 _t 防缓存参数");
        CHECK(app.list_title && strcmp(app.list_title, "keed · 精读") == 0, "待读列表标题 keed · 精读");
        CHECK(app.items.n == 4 && app.has_more == 0 && app.list_pages == 1, "待读列表 4 篇、1 页、没有加载更多");
        CHECK(row_kind(&app, 0, "keed") && row_kind(&app, 1, "keed") && row_kind(&app, 2, "keed") &&
                  row_kind(&app, 3, "keed"),
              "待读列表条目类型为 keed");
        CHECK(app.items.n == 4 && strcmp(app.items.v[0].title, KEED_IMG_TITLE) == 0 &&
                  strcmp(app.items.v[1].title, "Weekly security news roundup") == 0 &&
                  strcmp(app.items.v[2].title, "某 OA 前台反序列化漏洞分析") == 0 &&
                  strcmp(app.items.v[3].title, "Fuzzing the kernel network stack") == 0,
              "待读列表条目与样本一致、顺序不变");
        CHECK(app.items.n == 4 && strcmp(app.items.v[2].source, "安全客博客") == 0 &&
                  strcmp(app.items.v[2].time_text, "12-27 21:15") == 0,
              "待读列表条目带来源与时间");

        /* 第 1 篇是票 13 新增的带图文章（最后从第 2 篇往前翻进去检查），先从第 2 篇开始 */
        tap_u(&app, &pc, "keed_reader_1", 300, row_center_y(&app, 1));
        CHECK(app.screen == SCREEN_READER && app.reader_index == 1 && app.modal == 0, "点第 2 篇进入阅读页");
        CHECK(fake.n_keed_article == 4, "打开文章直接读本地缓存，不再请求全文");
        CHECK(app.rdoc.title && strcmp(app.rdoc.title, "Weekly security news roundup") == 0, "阅读页标题");
        CHECK(app.rdoc.nparas == 7 &&
                  strcmp(app.rdoc.paras[0],
                         "This week a browser zero-day was patched after reports of exploitation in the wild, "
                         "and a new ransomware family started targeting hypervisors. Here is what you need to know.") == 0,
              "阅读页第一段 = 全文 paras[0]");
        {
            static const char *const want_rest[] = {
                "■ Browser 0day",
                "> We are aware of reports that an exploit exists in the wild.",
                "Product | Fixed version",
                "Chrome | 131.0.6778.204",
                "■ Ransomware",
                "The new family encrypts virtual machine disks directly on the host.",
            };
            int same = app.rdoc.nparas == 7;
            for (int i = 1; same && i < 7; i++)
                if (strcmp(app.rdoc.paras[i], want_rest[i - 1]) != 0) same = 0;
            CHECK(same, "阅读页其余段落（小标题、引用、表格行）与全文 paras[1..6] 逐段一致");
        }
        CHECK(strcmp(reader_text_line(&app, 0, 0), "Weekly security news roundup") == 0,
              "阅读页首行排出标题");
        CHECK(text_fits_footer(&app), "keed 正文不压页脚");

        pc.capture = 0;
        tap_u(&app, &pc, "keed_menu", DOTS_X, DOTS_Y);
        pc.capture = 1;
        tap_u(&app, &pc, "keed_reader_2", MENU_FONT_ROW_X, menu_row_cy(1));
        CHECK(app.screen == SCREEN_READER && app.reader_index == 2 && app.rdoc.title &&
                  strcmp(app.rdoc.title, "某 OA 前台反序列化漏洞分析") == 0,
              "菜单「下一篇」切到第 3 篇");
        CHECK(fake.n_keed_article == 4, "下一篇也读缓存");
        CHECK(app.nrpages >= 2 && app.reader_page == 0, "第 3 篇长文分多页、从第 1 页开始");
        tap_u(&app, &pc, "keed_reader_2_p2", 300, 420);
        CHECK(app.reader_page == 1 && app.reader_index == 2, "点按正文翻到下一页");
        pc.label = "keed_reader_2_back";
        pc.capture = 0;
        app_key(&app, APP_KEY_LEFT);
        CHECK(app.reader_page == 0 && app.reader_index == 2, "左键翻回上一页");
        int guard = 0;
        while (app.reader_page + 1 < app.nrpages && guard++ < 50) tap_u(&app, &pc, "keed_flip", 300, 420);
        CHECK(app.reader_page == app.nrpages - 1, "翻到第 3 篇最后一页");
        pc.capture = 1;
        tap_u(&app, &pc, "keed_reader_3", 300, 420);
        CHECK(app.reader_index == 3 && app.reader_page == 0 && app.rdoc.title &&
                  strcmp(app.rdoc.title, "Fuzzing the kernel network stack") == 0,
              "最后一页继续翻页进入下一篇（第 4 篇）");
        CHECK(reader_has_line(&app, "    $ ./syz-manager -config my.cfg") &&
                  reader_has_line(&app, "    starting 8 VMs"),
              "4 空格缩进的代码行原样排版（开头空格未被吃掉）");
        CHECK(reader_has_line(&app, "[图]") && reader_has_line(&app, "■ Setup") &&
                  reader_has_line(&app, "• QEMU with KASAN enabled"),
              "[图]、小标题、列表项原样排版");
        tap_u(&app, &pc, "keed_reader_3_p2", 300, 420);
        CHECK(app.reader_index == 3 && app.reader_page == 1, "第 4 篇翻到第 2 页（代码行与 [图] 所在页）");

        pc.capture = 0;
        tap_u(&app, &pc, "keed_menu_last", DOTS_X, DOTS_Y);
        pc.capture = 1;
        tap_u(&app, &pc, "keed_last_toast", MENU_FONT_ROW_X, menu_row_cy(1));
        CHECK(app.reader_index == 3 && app.toast && strcmp(app.toast, "已经是最后一篇了") == 0,
              "最后一篇再点「下一篇」提示已经是最后一篇");
        CHECK(fake.n_keed_article == 4 && fake.n_keed_list == 1, "到底时不再请求全文或列表");
        pc.capture = 0;
        tap_u(&app, &pc, "keed_menu_prev", DOTS_X, DOTS_Y);
        tap_u(&app, &pc, "keed_prev_article", MENU_FONT_ROW_X, menu_row_cy(0));
        CHECK(app.reader_index == 2 && app.rdoc.title &&
                  strcmp(app.rdoc.title, "某 OA 前台反序列化漏洞分析") == 0,
              "菜单「上一篇」回到第 3 篇");
        pc.label = "keed_prev_key";
        app_key(&app, APP_KEY_LEFT);
        CHECK(app.reader_index == 1 && app.rdoc.title &&
                  strcmp(app.rdoc.title, "Weekly security news roundup") == 0,
              "第 1 页再往前翻进入上一篇");
        /* 票 13 的带图文章（keed: 票 14 起占位排成图片块） */
        while (app.reader_page > 0) app_key(&app, APP_KEY_LEFT);
        pc.capture = 1;
        pc.label = "keed_reader_img";
        app_key(&app, APP_KEY_LEFT);
        CHECK(app.reader_index == 0 && app.rdoc.title && strcmp(app.rdoc.title, KEED_IMG_TITLE) == 0 &&
                  app.rdoc.nparas == 9,
              "再往前进入第 1 篇（带图文章，9 段）");
        /* keed: 票 14 [图:N WxH] 排成图片块：缩到正文宽（682 像素），比正文窄的不放大 */
        CHECK(!reader_has_line(&app, "[图:1 1000x563]") && !reader_has_line(&app, "[图:2 480x320]"),
              "图片占位不再按文字排版");
        {
            const RLine *im1 = NULL, *im2 = NULL;
            int p1 = reader_image_page(&app, 1, &im1), p2 = reader_image_page(&app, 2, &im2);
            CHECK(im1 && im1->img_w == 1000 && im1->img_h == 563 && im1->img_dw == 682 && im1->img_dh == 384,
                  "第 1 张图 1000x563 排成 682x384（正文宽）");
            CHECK(im2 && im2->img_dw == 480 && im2->img_dh == 320, "第 2 张图 480x320 保持原尺寸");
            CHECK(app.nrpages == 5 && p1 == 3 && p2 == 4, "100% 字号：共 5 页，第 1 张图在第 4 页、第 2 张在第 5 页");
            CHECK(page_has_line(&app, 2, "■ 补丁对比") && im1 && im1->y == 88 && app.rpages[3].lines[0].type == 3,
                  "第 1 张图在第 3 页末尾放不下：整块挪到第 4 页顶部（不切开），小标题留在第 3 页");
            CHECK(page_has_line(&app, p1, "[图]") && page_line_y(&app, p1, "[图]") > im1->y &&
                      page_line_y(&app, p1, "[图]") < page_line_y(&app, p1, "■ 复现过程"),
                  "两张图之间下载失败的那张排成「[图]」文字（不占编号，后面那张仍是第 2 张）");
            CHECK(page_has_line(&app, p2 - 1, "■ 复现过程") && im2 && im2->y == 88 && app.rpages[p2].lines[0].type == 3,
                  "第 2 张图在小标题「■ 复现过程」所在页放不下：整块挪到下一页顶部");
            CHECK(images_clear_of_text(&app), "图片块不和文字重叠、不压页脚");
            CHECK(text_fits_footer(&app), "带图文章正文不压页脚");
            /* 翻到第 1 张图所在页渲染：像素来自 PNG（样本白块中心 255、椭圆中心 68、左上角 0） */
            pc.capture = 1;
            pc.label = "keed_img_page";
            while (app.reader_page < p1) app_key(&app, APP_KEY_RIGHT);
            int x0 = 0, y0 = 0;
            if (im1) image_origin(&app, im1, &x0, &y0);
            CHECK(app.reader_page == p1 && im1 && canvas_at(&app, x0 + 1, y0 + 1) == 0 &&
                      canvas_at(&app, x0 + 156, y0 + 87) == 255 && canvas_at(&app, x0 + 511, y0 + 288) == 68,
                  "第 1 张图按 682x384 画在正文区（左上黑、白块 255、椭圆 68）");
            CHECK(im1 && canvas_at(&app, x0 - 2, y0 + 87) == 255 && canvas_at(&app, x0 + 684, y0 + 87) == 255,
                  "图片水平居中，左右页边保持白色");
            pc.label = "keed_img_page2";
            while (app.reader_page < p2) app_key(&app, APP_KEY_RIGHT);
            if (im2) image_origin(&app, im2, &x0, &y0);
            CHECK(app.reader_page == p2 && im2 && x0 == 160 && canvas_at(&app, x0 + 110, y0 + 66) == 255 &&
                      canvas_at(&app, x0 + 360, y0 + 240) == 68,
                  "第 2 张图原尺寸 480x320 居中画出（x=160）");

            /* 改字号重新分页：图片随文字后移，尺寸不变；阅读位置停在原来页首那张图所在的页 */
            pc.capture = 0;
            tap_u(&app, &pc, "keed_img_menu", DOTS_X, DOTS_Y);
            tap_u(&app, &pc, "keed_img_settings", MENU_FONT_ROW_X, menu_row_cy(3));
            pc.capture = 1;
            tap_u(&app, &pc, "keed_img_font150", 300, picker_row_cy(&app, preset_index(150)));
            int q1 = reader_image_page(&app, 1, &im1), q2 = reader_image_page(&app, 2, &im2);
            CHECK(app.font_pct == 150 && app.nrpages == 8 && q1 == 6 && q2 == 7,
                  "150% 字号：共 8 页，第 1 张图从第 4 页移到第 7 页，第 2 张图到第 8 页");
            CHECK(app.reader_page == q2, "改字号后停在第 2 张图所在页（原来这页的页首就是这张图）");
            CHECK(im1 && im1->img_dw == 682 && im1->img_dh == 384 && im2 && im2->img_dw == 480 && im2->img_dh == 320,
                  "改字号不改变图片尺寸");
            CHECK(images_clear_of_text(&app) && text_fits_footer(&app), "150% 下图片不和文字重叠、不压页脚");
            pc.capture = 0;
            tap_u(&app, &pc, "keed_img_font100", 300, picker_row_cy(&app, preset_index(100)));
            CHECK(app.font_pct == 100 && reader_image_page(&app, 1, NULL) == 3 && reader_image_page(&app, 2, NULL) == 4 &&
                      app.reader_page == 4,
                  "改回 100%：两张图回到第 4、5 页，阅读位置跟着第 2 张图回来");
            tap_u(&app, &pc, "keed_img_settings_close", 80, 96);
            CHECK(app.reader_panel == 0, "关闭字号面板");
        }

        tap_u(&app, &pc, "keed_list_back", 80, 30);
        CHECK(app.screen == SCREEN_LIST && app.items.n == 4, "阅读页返回待读列表");

        /* keed: 票 16「待读 / 已读」标签：进入时默认待读；已读只同步列表；切换标签不联网 */
        {
            char tl[64];
            CHECK(app.keed_tab == KEED_TAB_TODO, "进入精读列表默认是「待读」标签");
            CHECK(fake.n_keed_done == 1 && keed_cache_done_count(home) == 2,
                  "进入时同时拉取 1 次已读列表并保存到本地（2 篇）");
            CHECK(!keed_cache_has_article(home, "19ca3c4adbcf") && !keed_cache_has_article(home, "14873bd9ffec"),
                  "已读文章只同步列表，不预下载全文");
            app_keed_tab_label(&app, KEED_TAB_TODO, tl, sizeof(tl));
            CHECK(strcmp(tl, "待读 4") == 0, "待读标签显示篇数「待读 4」");
            app_keed_tab_label(&app, KEED_TAB_DONE, tl, sizeof(tl));
            CHECK(strcmp(tl, "已读 2") == 0, "已读标签显示篇数「已读 2」");
            CHECK(keed_tab_selected(&app, KEED_TAB_TODO) == 1 && keed_tab_selected(&app, KEED_TAB_DONE) == 0,
                  "待读标签是选中样式（黑粗边），已读标签是灰细边");
            int reqs = fake.requests;
            pc.capture = 1;
            tap_keed_tab(&app, &pc, "keed_done_tab", KEED_TAB_DONE);
            CHECK(app.screen == SCREEN_LIST && app.keed_tab == KEED_TAB_DONE && app.items.n == 2 &&
                      strcmp(app.items.v[0].id, "19ca3c4adbcf") == 0 && strcmp(app.items.v[1].id, "14873bd9ffec") == 0,
                  "点「已读」显示已读列表 2 篇（按关闭时间从新到旧）");
            CHECK(app.items.n == 2 && app.items.v[0].label && strcmp(app.items.v[0].label, "12-28 10:45") == 0,
                  "已读条目带关闭时间");
            CHECK(keed_tab_selected(&app, KEED_TAB_DONE) == 1 && keed_tab_selected(&app, KEED_TAB_TODO) == 0, "切换后已读标签变成黑粗边、待读变成灰细边");
            CHECK(fake.requests == reqs, "切换标签不联网");
            CHECK(app_keed_list_hint(&app) == NULL, "已读列表有内容时不显示空列表提示");
            pc.capture = 0;
            tap_keed_tab(&app, &pc, "keed_todo_tab_back", KEED_TAB_TODO);
            CHECK(app.keed_tab == KEED_TAB_TODO && app.items.n == 4 && strcmp(app.items.v[0].id, KEED_IMG_ID) == 0 &&
                      fake.requests == reqs,
                  "切回「待读」显示待读列表 4 篇，不联网");
        }
        pc.capture = 1;
        tap_u(&app, &pc, "home_keed_count", 80, 30);
        CHECK(app.screen == SCREEN_HOME, "待读列表返回书架");
        app_keed_card_sub(&app, sub, sizeof(sub));
        CHECK(strcmp(sub, "待读 4 · 已读 2") == 0, "书架 keed 卡片显示「待读 4 · 已读 2」");

        /* keed: 票 14 断网：待读列表、全文和图片都从本地缓存来，图片照常显示，不发图片请求 */
        {
            fake.fail_all = 1;
            int img_before = fake.n_keed_image;
            pc.capture = 0;
            tap_u(&app, &pc, "keed_img_offline_list", 300, HOME_CARD_CY(0));
            CHECK(app.screen == SCREEN_LIST && app.items.n == 4 && strcmp(app.items.v[0].id, KEED_IMG_ID) == 0,
                  "断网进入待读列表（上次同步的缓存）");
            tap_u(&app, &pc, "keed_img_offline_open", 300, row_center_y(&app, 0));
            const RLine *im1 = NULL;
            int p1 = reader_image_page(&app, 1, &im1);
            CHECK(app.screen == SCREEN_READER && app.reader_index == 0 && p1 == 3, "断网打开带图文章，第 1 张图仍排在第 4 页");
            pc.capture = 1;
            pc.label = "keed_img_offline";
            while (app.reader_page < p1) app_key(&app, APP_KEY_RIGHT);
            int x0 = 0, y0 = 0;
            if (im1) image_origin(&app, im1, &x0, &y0);
            CHECK(im1 && canvas_at(&app, x0 + 156, y0 + 87) == 255 && canvas_at(&app, x0 + 511, y0 + 288) == 68,
                  "断网时显示缓存里的图（白块 255、椭圆 68）");
            CHECK(fake.n_keed_image == img_before, "断网看图没有发图片请求");

            /* 缓存里的图坏了：1.png 换成别的尺寸（和占位 1000x563 不一致）、2.png 截断（头完整、数据不全）
             * → 都退回「[图]」文字，不崩溃 */
            pc.capture = 0;
            tap_u(&app, &pc, "keed_img_broken_back", 80, 30);
            char *ip1 = keed_cache_image_path(home, KEED_IMG_ID, 1);
            char *ip2 = keed_cache_image_path(home, KEED_IMG_ID, 2);
            size_t l2 = 0;
            char *png2 = ip2 ? read_file(ip2, &l2) : NULL;
            CHECK(png2 && l2 > 200, "读出缓存的 2.png");
            if (png2) {
                write_file(ip1, png2, l2); /* 480x320 的 PNG 冒充 1000x563 */
                write_file(ip2, png2, 200);
            }
            free(png2);
            tap_u(&app, &pc, "keed_img_broken_open", 300, row_center_y(&app, 0));
            CHECK(app.screen == SCREEN_READER && app.reader_index == 0 && reader_image_page(&app, 1, NULL) < 0,
                  "1.png 尺寸和占位不一致：不排图片块");
            CHECK(reader_has_line(&app, "[图]") && page_has_line(&app, 2, "[图]"),
                  "尺寸不一致的图退回「[图]」文字（紧跟在小标题后面）");
            const RLine *im2 = NULL;
            int p2 = reader_image_page(&app, 2, &im2);
            CHECK(p2 >= 0, "截断的 2.png 头完整：排版时仍占图片块");
            pc.capture = 1;
            pc.label = "keed_img_broken";
            while (p2 >= 0 && app.reader_page < p2) app_key(&app, APP_KEY_RIGHT);
            CHECK(app.screen == SCREEN_READER && p2 >= 0 && reader_image_page(&app, 2, &im2) == p2 && im2 &&
                      im2->img_dw == 480 && im2->img_dh == 320,
                  "截断的 2.png 渲染时解码失败：不改动排版数据（仍是同一个图片块），不崩溃");
            CHECK(im2 && image_block_drawn_as_text(&app, im2),
                  "解码失败的图片块画成「[图]」文字，没有画出图片像素");
            pc.capture = 0;
            app_key(&app, APP_KEY_LEFT);
            app_key(&app, APP_KEY_RIGHT);
            CHECK(app.reader_page == p2 && reader_image_page(&app, 2, &im2) == p2 && im2 && image_block_drawn_as_text(&app, im2),
                  "翻回来再画仍显示「[图]」文字");
            tap_u(&app, &pc, "keed_img_broken_list", 80, 30);
            tap_u(&app, &pc, "keed_img_broken_home", 80, 30);
            CHECK(app.screen == SCREEN_HOME, "坏图测试后回到书架");
            free(ip1);
            free(ip2);
            fake.fail_all = 0;
        }

        /* 第二次进入：列表里多了 1 篇、少了 1 篇 → 只下载新增的那篇，删掉被移除的缓存 */
        fake.keed_list_variant = 1;
        pc.modal_log[0] = '\0';
        fake.keed_ids[0] = '\0';
        pc.capture = 0;
        tap_u(&app, &pc, "keed_sync_again", 300, HOME_CARD_CY(0));
        CHECK(app.screen == SCREEN_LIST && fake.n_keed_list == 2, "重新进入会重新拉取待读列表");
        CHECK(fake.n_keed_article == 5 && strcmp(fake.keed_ids, KEED_NEW_ID ",") == 0,
              "第二次进入只下载新增的 1 篇");
        CHECK(strstr(pc.modal_log, "同步 0/1|同步 1/1|") != NULL, "第二次同步进度为「同步 1/1」");
        CHECK(!keed_cache_has_article(home, "cf2293cd6388") && !keed_cache_has_article(home, KEED_IMG_ID),
              "列表里移除的文章，本地全文缓存被删除");
        {
            char idir[600];
            snprintf(idir, sizeof(idir), "%s/keed/a/" KEED_IMG_ID, home);
            CHECK(!file_exists(idir) && !keed_cache_has_image(home, KEED_IMG_ID, 1),
                  "列表里移除的带图文章，图片目录 a/<id>/ 一起删除");
            CHECK(fake.n_keed_image == 2, "第二次同步新增的文章没有图，不发图片请求");
        }
        CHECK(keed_cache_has_article(home, KEED_NEW_ID) && keed_cache_has_article(home, "ce9ff8e08369") &&
                  keed_cache_has_article(home, "f0526f8c2085"),
              "新增的与仍在列表里的全文都在缓存里");
        CHECK(app.items.n == 3 && strcmp(app.items.v[0].title, KEED_NEW_TITLE) == 0 &&
                  strcmp(app.items.v[2].id, "f0526f8c2085") == 0,
              "列表换成最新内容（新增在最前，被移除的不再出现）");
        CHECK(keed_cache_count(home) == 3, "最新列表覆盖保存");
        tap_u(&app, &pc, "keed_new_reader", 300, row_center_y(&app, 0));
        CHECK(app.screen == SCREEN_READER && app.rdoc.title && strcmp(app.rdoc.title, KEED_NEW_TITLE) == 0 &&
                  app.rdoc.nparas == 3 && fake.n_keed_article == 5,
              "新增的一篇从缓存打开");
        tap_u(&app, &pc, "keed_new_back", 80, 30);
        tap_u(&app, &pc, "keed_new_home", 80, 30);
        CHECK(app.screen == SCREEN_HOME, "回到书架");

        /* 重启：书架卡片的篇数直接从缓存读，不联网 */
        {
            DisplayHooks noop;
            memset(&noop, 0, sizeof(noop));
            App boot;
            int req_before = fake.requests;
            app_init(&boot, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
            app_start(&boot);
            app_keed_card_sub(&boot, sub, sizeof(sub));
            CHECK(strcmp(sub, "待读 3 · 已读 2") == 0, "启动时书架 keed 卡片从缓存读出「待读 3 · 已读 2」");
            CHECK(fake.requests == req_before, "启动读缓存篇数不发网络请求");
            app_free(&boot);
        }

        /* 断网：显示缓存的列表，能打开缓存里的正文，书架卡片仍是缓存篇数 */
        fake.fail_all = 1;
        int art_before = fake.n_keed_article;
        pc.capture = 1;
        tap_u(&app, &pc, "keed_offline_list", 300, HOME_CARD_CY(0));
        CHECK(app.screen == SCREEN_LIST && app.modal == 0, "断网时仍进入待读列表（用缓存）");
        CHECK(app.items.n == 3 && strcmp(app.items.v[0].title, KEED_NEW_TITLE) == 0 &&
                  row_kind(&app, 0, "keed"),
              "断网时显示上次同步的列表");
        CHECK(app.toast && strstr(app.toast, "上次同步") != NULL, "断网时提示正在显示上次同步的列表");
        tap_u(&app, &pc, "keed_offline_reader", 300, row_center_y(&app, 2));
        CHECK(app.screen == SCREEN_READER && app.rdoc.title &&
                  strcmp(app.rdoc.title, "某 OA 前台反序列化漏洞分析") == 0 && app.rdoc.nparas > 0,
              "断网时能打开缓存里的正文");
        CHECK(fake.n_keed_article == art_before, "断网打开正文没有走网络");
        pc.capture = 0;
        tap_u(&app, &pc, "keed_offline_back", 80, 30);
        tap_u(&app, &pc, "keed_offline_home", 80, 30);
        app_keed_card_sub(&app, sub, sizeof(sub));
        CHECK(app.screen == SCREEN_HOME && strcmp(sub, "待读 3 · 已读 2") == 0,
              "断网回到书架，卡片显示缓存中的篇数「待读 3 · 已读 2」");
        CHECK(keed_cache_count(home) == 3 && keed_cache_has_article(home, KEED_NEW_ID),
              "断网不改动缓存");
        fake.fail_all = 0;

        /* 数据版本不兼容（v:2）：提示升级，不崩溃，不清空缓存 */
        fake.keed_list_version = 2;
        pc.capture = 1;
        art_before = fake.n_keed_article;
        tap_u(&app, &pc, "keed_version", 300, HOME_CARD_CY(0));
        CHECK(app.modal == 2 && app.modal_text && strcmp(app.modal_text, "数据版本不兼容，请升级") == 0,
              "待读列表 v:2 弹出「数据版本不兼容，请升级」");
        CHECK(app.screen == SCREEN_HOME, "版本不兼容时留在书架");
        CHECK(fake.n_keed_article == art_before, "版本不兼容时不下载全文");
        CHECK(keed_cache_count(home) == 3 && keed_cache_has_article(home, KEED_NEW_ID) &&
                  keed_cache_has_article(home, "ce9ff8e08369") && keed_cache_has_article(home, "f0526f8c2085"),
              "版本不兼容时缓存的列表与全文原样保留");
        pc.capture = 0;
        tap_u(&app, &pc, "keed_version_close", 300, 450);
        app_keed_card_sub(&app, sub, sizeof(sub));
        CHECK(app.modal == 0 && app.screen == SCREEN_HOME && strcmp(sub, "待读 3 · 已读 2") == 0,
              "关闭提示后书架正常，卡片篇数不变");
        fake.keed_list_version = 0;

        /* 站点上还没有全文的一篇：同步时跳过并提示，打开时再请求 → 404 弹层；断网 → 断网弹层 */
        fake.keed_list_variant = 2;
        fake.keed_ids[0] = '\0';
        tap_u(&app, &pc, "keed_sync_nofull", 300, HOME_CARD_CY(0));
        CHECK(app.screen == SCREEN_LIST && app.items.n == 4 && strcmp(fake.keed_ids, KEED_NOFULL_ID ",") == 0,
              "同步时只尝试下载缺的那篇");
        CHECK(!keed_cache_has_article(home, KEED_NOFULL_ID) && app.toast && strstr(app.toast, "1 篇") != NULL,
              "下载失败的全文不进缓存，列表上提示 1 篇下载失败");
        pc.capture = 1;
        tap_u(&app, &pc, "keed_article_404", 300, row_center_y(&app, 3));
        CHECK(app.screen == SCREEN_LIST && app.modal == 2 && app.modal_text &&
                  strstr(app.modal_text, "HTTP 404") != NULL,
              "全文 404 显示错误弹层并留在列表");
        tap_u(&app, &pc, "keed_404_close", 300, 450);
        CHECK(app.modal == 0 && app.screen == SCREEN_LIST && app.items.n == 4, "关闭弹层后列表仍在");
        fake.fail_all = 1;
        pc.capture = 0;
        tap_u(&app, &pc, "keed_article_offline", 300, row_center_y(&app, 3));
        CHECK(app.screen == SCREEN_LIST && app.modal == 2 && app.modal_text &&
                  strstr(app.modal_text, "模拟断网") != NULL,
              "全文请求断网显示错误弹层");
        tap_u(&app, &pc, "keed_offline_close", 300, 450);
        fake.fail_all = 0;
        fake.keed_list_variant = 0;
        CHECK(app.modal == 0 && app.screen == SCREEN_LIST, "关闭断网弹层");
        tap_u(&app, &pc, "keed_home_after_errors", 80, 30);
        CHECK(app.screen == SCREEN_HOME, "错误后回到书架");

        /* keed: 票 14 比一页还高的图：按页高缩小、单独占一页；单张图 404 不影响整篇；移除后图片目录被删 */
        {
            char tall_dir[600], tpath[700];
            snprintf(tall_dir, sizeof(tall_dir), "%s-tall", home);
            mkdir_p(tall_dir);
            Canvas tc;
            canvas_init(&tc, 300, 1500);
            canvas_clear(&tc, 255);
            canvas_rect(&tc, 0, 0, 300, 100, 0);     /* 顶部黑条 */
            canvas_rect(&tc, 0, 700, 300, 100, 68);  /* 中间灰条 */
            canvas_rect(&tc, 0, 1400, 300, 100, 0);  /* 底部黑条 */
            snprintf(tpath, sizeof(tpath), "%s/1.png", tall_dir);
            CHECK(canvas_write_png(&tc, tpath) == 0, "生成 300x1500 的大图");
            canvas_free(&tc);
            snprintf(tpath, sizeof(tpath), "%s/3.png", tall_dir);
            int head_ok = write_png_head(tpath, 1000, 9000) == 0;
            snprintf(tpath, sizeof(tpath), "%s/4.png", tall_dir);
            head_ok = head_ok && write_png_head(tpath, 20000, 10) == 0;
            CHECK(head_ok, "生成只有 PNG 头的超限图 3.png（1000x9000）、4.png（20000x10）");
            fake.tall_dir = tall_dir;
            fake.keed_list_variant = 3;
            fake.keed_ids[0] = '\0';
            fake.keed_img_log[0] = '\0';
            pc.modal_log[0] = '\0';
            int img_before = fake.n_keed_image;
            pc.capture = 0;
            tap_u(&app, &pc, "keed_tall_sync", 300, HOME_CARD_CY(0));
            CHECK(app.screen == SCREEN_LIST && app.items.n == 4 && strcmp(fake.keed_ids, KEED_TALL_ID ",") == 0,
                  "同步只下载新增的大图文章");
            CHECK(fake.n_keed_image == img_before + 4 &&
                      strcmp(fake.keed_img_log,
                             KEED_TALL_ID "/1," KEED_TALL_ID "/2," KEED_TALL_ID "/3," KEED_TALL_ID "/4,") == 0,
                  "全文之后依次请求它的 4 张图");
            CHECK(strstr(pc.modal_log, "同步 1/1|同步图片 0/4|同步图片 1/4|同步图片 2/4|同步图片 3/4|同步图片 4/4|") != NULL,
                  "进度：「同步 1/1」之后是「同步图片 0/4」→「同步图片 4/4」");
            CHECK(keed_cache_has_article(home, KEED_TALL_ID) && keed_cache_has_image(home, KEED_TALL_ID, 1) &&
                      !keed_cache_has_image(home, KEED_TALL_ID, 2),
                  "第 2 张图 404：不进缓存；全文和第 1 张图照常保存");
            CHECK(app.toast && strcmp(app.toast, "1 张图片下载失败，下次同步重试") == 0, "列表上提示 1 张图片下载失败");

            tap_u(&app, &pc, "keed_tall_open", 300, row_center_y(&app, 3));
            const RLine *t1 = NULL;
            int tp1 = reader_image_page(&app, 1, &t1);
            CHECK(app.screen == SCREEN_READER && app.reader_index == 3 && app.rdoc.title &&
                      strcmp(app.rdoc.title, "长截图：某云控制台越权") == 0,
                  "打开大图文章");
            CHECK(t1 && t1->img_dw == 201 && t1->img_dh == 1006, "300x1500 比一页高：按页高等比缩到 201x1006");
            CHECK(tp1 == 1 && app.rpages[1].n == 1 && t1 && t1->y == 88, "大图单独占第 2 页（这一页只有这张图，从页顶开始）");
            CHECK(app.nrpages == 3 && page_has_line(&app, 0, "大图前的一段文字。") &&
                      page_has_line(&app, 2, "大图后的一段文字。") && page_has_line(&app, 2, "结尾一段。"),
                  "大图前的文字留在第 1 页，后面的文字从第 3 页开始");
            CHECK(reader_image_page(&app, 2, NULL) < 0 && page_has_line(&app, 2, "[图]"), "没下载到的第 2 张图显示「[图]」");
            CHECK(keed_cache_has_image(home, KEED_TALL_ID, 3) && keed_cache_has_image(home, KEED_TALL_ID, 4) &&
                      reader_image_page(&app, 3, NULL) < 0 && reader_image_page(&app, 4, NULL) < 0 &&
                      page_count_line(&app, 2, "[图]") == 3,
                  "超过 800 万像素、单边超过 16384 的图：排版时按 PNG 头直接排成「[图]」文字，不预留空白页");
            CHECK(images_clear_of_text(&app) && text_fits_footer(&app), "大图不和文字重叠、不压页脚");
            pc.capture = 1;
            pc.label = "keed_tall_page";
            app_key(&app, APP_KEY_RIGHT);
            int x0 = 0, y0 = 0;
            if (t1) image_origin(&app, t1, &x0, &y0);
            CHECK(app.reader_page == 1 && x0 == 299 && canvas_at(&app, x0 + 100, y0 + 10) == 0 &&
                      canvas_at(&app, x0 + 100, y0 + 503) == 68 && canvas_at(&app, x0 + 100, y0 + 1000) == 0 &&
                      canvas_at(&app, x0 + 100, y0 + 300) == 255,
                  "大图缩小后画出：顶部黑条、中间灰条、底部黑条位置按比例");
            CHECK(canvas_at(&app, x0 - 4, y0 + 10) == 255 && canvas_at(&app, x0 + 205, y0 + 10) == 255,
                  "缩小后的大图水平居中，两侧留白");
            pc.label = "keed_tall_after";
            app_key(&app, APP_KEY_RIGHT);
            CHECK(app.reader_page == 2, "翻到大图后面的文字页");
            pc.capture = 0;
            tap_u(&app, &pc, "keed_tall_back", 80, 30);

            /* keed: 打开时全文不在缓存（例如同步时没下载成功）：现场下载全文，接着下载这篇的图片
             * （单张失败不影响），再进入阅读页 */
            {
                char rp[700];
                snprintf(rp, sizeof(rp), "%s/keed/a/" KEED_TALL_ID ".json", home);
                int gone = remove(rp) == 0;
                for (int n = 1; n <= 4; n++) {
                    char *ip = keed_cache_image_path(home, KEED_TALL_ID, n);
                    if (ip) remove(ip);
                    free(ip);
                }
                snprintf(rp, sizeof(rp), "%s/keed/a/" KEED_TALL_ID, home);
                gone = gone && rmdir(rp) == 0;
                CHECK(app.screen == SCREEN_LIST && gone && !keed_cache_has_article(home, KEED_TALL_ID),
                      "回到列表，删掉大图文章的全文和图片缓存");
                int art_before = fake.n_keed_article;
                fake.keed_img_log[0] = '\0';
                tap_u(&app, &pc, "keed_tall_open_fresh", 300, row_center_y(&app, 3));
                CHECK(app.screen == SCREEN_READER && app.rdoc.title &&
                          strcmp(app.rdoc.title, "长截图：某云控制台越权") == 0 && fake.n_keed_article == art_before + 1,
                      "全文不在缓存：打开时现场下载全文");
                CHECK(strcmp(fake.keed_img_log,
                             KEED_TALL_ID "/1," KEED_TALL_ID "/2," KEED_TALL_ID "/3," KEED_TALL_ID "/4,") == 0,
                      "现场下载全文后接着下载这篇的 4 张图（第 2 张 404 也照样进入阅读页）");
                CHECK(keed_cache_has_image(home, KEED_TALL_ID, 1) && reader_image_page(&app, 1, NULL) == 1 &&
                          app.nrpages == 3,
                      "下载到的图直接排进阅读页（大图仍单独占第 2 页）");
                tap_u(&app, &pc, "keed_tall_fresh_back", 80, 30);
            }
            tap_u(&app, &pc, "keed_tall_home", 80, 30);

            /* 大图文章从待读列表移除：全文和整个图片目录一起删 */
            fake.keed_list_variant = 1;
            tap_u(&app, &pc, "keed_tall_prune", 300, HOME_CARD_CY(0));
            char tdir[600];
            snprintf(tdir, sizeof(tdir), "%s/keed/a/" KEED_TALL_ID, home);
            CHECK(app.screen == SCREEN_LIST && app.items.n == 3 && !keed_cache_has_article(home, KEED_TALL_ID) &&
                      !file_exists(tdir),
                  "大图文章移出列表后，全文和图片目录 a/<id>/ 都被删除");
            tap_u(&app, &pc, "keed_tall_prune_home", 80, 30);
            CHECK(app.screen == SCREEN_HOME, "大图测试后回到书架");
            fake.keed_list_variant = 0;
            fake.tall_dir = NULL;
        }
    }

    /* keed: 10c. 600×800 设计单位（缩放 1.0）书架：5 张卡片 + 离线文章区不重叠、不被挤出屏幕 */
    {
        char h2[512];
        snprintf(h2, sizeof(h2), "%s-600x800", home);
        mkdir_p(h2);
        for (int i = 0; i < 4; i++) {
            Item it;
            memset(&it, 0, sizeof(it));
            char id[32], title[64];
            snprintf(id, sizeof(id), "layout%d", i);
            snprintf(title, sizeof(title), "布局检查离线文章 %d", i + 1);
            it.kind = (char *)"qq";
            it.id = id;
            it.title = title;
            it.source = (char *)"腾讯新闻";
            Doc d;
            doc_init(&d);
            d.title = xstrdup(title);
            d.source = xstrdup("腾讯新闻");
            doc_add_para(&d, xstrdup("正文"));
            char *err = NULL;
            store_save_article(h2, &it, &d, NULL, &err);
            free(err);
            doc_free(&d);
        }
        PreviewCtx ps;
        memset(&ps, 0, sizeof(ps));
        ps.outdir = outdir;
        ps.capture = 1;
        ps.seq = 200;
        ps.label = "home_600x800";
        DisplayHooks sh;
        memset(&sh, 0, sizeof(sh));
        sh.present = present_hook;
        sh.ctx = &ps;
        App small;
        app_init(&small, 600, 800, font, h2, fake_fetch, &fake, sh);
        app_start(&small);
        int noff = 0;
        const char *prob = home_layout_problem(&small, &noff);
        if (prob) fprintf(stderr, "  600x800 书架布局：%s\n", prob);
        CHECK(small.offline.n == 4, "600×800 书架有 4 篇离线文章");
        CHECK(prob == NULL, "600×800 书架：5 张卡片与离线区点击区不重叠、不出屏");
        CHECK(noff >= 2, "600×800 书架离线区保留标题行和至少一个入口（条目或「查看全部」）");
        app_free(&small);
        free(ps.prev_px);
    }

    /* keed: 10d. 票 16 已读标签：已读文章第一次打开时下载全文和图片、之后断网可看；done.json 失败 / 版本不兼容
     * 只影响已读标签；缓存保留规则（待读全部 ∪ 已读最新 50 篇，两个列表都从网络拿到最新时才清理）；刷新作用于当前标签；
     * 600×800 下标签行不和列表、更新时间那一行重叠 */
    {
        char h3[512];
        snprintf(h3, sizeof(h3), "%s-done", home);
        mkdir_p(h3);
        PreviewCtx pd;
        memset(&pd, 0, sizeof(pd));
        pd.outdir = outdir;
        pd.seq = 210;
        DisplayHooks dh;
        memset(&dh, 0, sizeof(dh));
        dh.present = present_hook;
        dh.ctx = &pd;
        App kd;
        app_init(&kd, CANVAS_W, CANVAS_H, font, h3, fake_fetch, &fake, dh);
        app_start(&kd);
        char sub[128], tl[64];
        const char *hint;
        fake.keed_list_variant = 0;
        fake.keed_done_variant = DONE_LIST_SAMPLE;

        /* done.json 版本不兼容、本地也没有已读缓存：待读照常；已读标签显示升级提示；不清理缓存 */
        keed_seed_article(h3, "xxxxxxxxxxxx", 1);
        fake.keed_done_version = 2;
        tap_u(&kd, &pd, "done_v2_sync", 300, HOME_CARD_CY(0));
        CHECK(kd.screen == SCREEN_LIST && kd.modal == 0 && kd.keed_tab == KEED_TAB_TODO && kd.items.n == 4 &&
                  keed_cache_has_article(h3, KEED_IMG_ID) && keed_cache_has_image(h3, KEED_IMG_ID, 2),
              "done.json 版本不兼容：待读标签照常同步全文和图片并显示 4 篇");
        CHECK(keed_cache_done_count(h3) == -1, "版本不兼容的已读列表不写进缓存");
        CHECK(keed_cache_has_article(h3, "xxxxxxxxxxxx"), "已读列表拿不到时不清理缓存");
        app_keed_tab_label(&kd, KEED_TAB_DONE, tl, sizeof(tl));
        CHECK(strcmp(tl, "已读 -") == 0, "已读列表不可用时标签显示「已读 -」");
        tap_keed_tab(&kd, &pd, "done_v2_tab", KEED_TAB_DONE);
        hint = app_keed_list_hint(&kd);
        CHECK(kd.keed_tab == KEED_TAB_DONE && kd.items.n == 0 && hint && strcmp(hint, "数据版本不兼容，请升级") == 0,
              "已读标签显示「数据版本不兼容，请升级」");
        tap_keed_tab(&kd, &pd, "done_v2_todo", KEED_TAB_TODO);
        CHECK(kd.keed_tab == KEED_TAB_TODO && kd.items.n == 4 && app_keed_list_hint(&kd) == NULL, "切回待读照常显示 4 篇");
        tap_u(&kd, &pd, "done_v2_home", 80, 30);
        app_keed_card_sub(&kd, sub, sizeof(sub));
        CHECK(kd.screen == SCREEN_HOME && strcmp(sub, "待读 4 · 已读 -") == 0, "书架卡片「待读 4 · 已读 -」");
        fake.keed_done_version = 0;

        /* done.json 拉取失败、没有缓存：已读标签提示加载失败；待读不受影响 */
        fake.keed_done_fail = 1;
        tap_u(&kd, &pd, "done_fail_sync", 300, HOME_CARD_CY(0));
        tap_keed_tab(&kd, &pd, "done_fail_tab", KEED_TAB_DONE);
        hint = app_keed_list_hint(&kd);
        CHECK(kd.screen == SCREEN_LIST && kd.keed_tab == KEED_TAB_DONE && kd.items.n == 0 && hint &&
                  strstr(hint, "已读列表加载失败") == hint && strstr(hint, "模拟断网") != NULL,
              "done.json 拉取失败且没有缓存：已读标签提示加载失败及原因");
        CHECK(kd.keed_other.n == 4 && keed_cache_has_article(h3, "xxxxxxxxxxxx"), "待读不受影响；仍不清理缓存");
        tap_u(&kd, &pd, "done_fail_home", 80, 30);
        fake.keed_done_fail = 0;

        /* 两个列表都拿到：已读列表保存，不在任何列表里的被清理 */
        int done_before = fake.n_keed_done;
        char xdir[600];
        snprintf(xdir, sizeof(xdir), "%s/keed/a/xxxxxxxxxxxx", h3);
        tap_u(&kd, &pd, "done_ok_sync", 300, HOME_CARD_CY(0));
        CHECK(kd.screen == SCREEN_LIST && kd.keed_tab == KEED_TAB_TODO && fake.n_keed_done == done_before + 1 &&
                  keed_cache_done_count(h3) == 2,
              "两个列表都拿到：已读列表保存到本地，进入时停在待读标签");
        CHECK(!keed_cache_has_article(h3, "xxxxxxxxxxxx") && !file_exists(xdir),
              "保留规则：两个列表都拿到后才清理，不在任何列表里的全文和图片目录被删除");

        /* 已读文章第一次打开：现场下载全文，接着下载它的图片；之后读缓存 */
        tap_keed_tab(&kd, &pd, "done_ok_tab", KEED_TAB_DONE);
        int art_before = fake.n_keed_article;
        fake.keed_ids[0] = '\0';
        fake.keed_img_log[0] = '\0';
        tap_u(&kd, &pd, "done_open_first", 300, row_center_y(&kd, 1));
        CHECK(kd.screen == SCREEN_READER && kd.rdoc.title && strcmp(kd.rdoc.title, "某家用路由器固件调试后门分析") == 0 &&
                  fake.n_keed_article == art_before + 1 && strcmp(fake.keed_ids, "14873bd9ffec,") == 0,
              "已读文章第一次打开：现场下载全文");
        CHECK(strcmp(fake.keed_img_log, "14873bd9ffec/1,") == 0 && keed_cache_has_article(h3, "14873bd9ffec") &&
                  keed_cache_has_image(h3, "14873bd9ffec", 1) && reader_image_page(&kd, 1, NULL) >= 0,
              "接着下载这篇的图片并缓存，图排进阅读页");
        tap_u(&kd, &pd, "done_open_back", 80, 30);
        CHECK(kd.screen == SCREEN_LIST && kd.keed_tab == KEED_TAB_DONE && kd.items.n == 2, "阅读页返回仍在已读标签");
        art_before = fake.n_keed_article;
        tap_u(&kd, &pd, "done_open_again", 300, row_center_y(&kd, 1));
        CHECK(kd.screen == SCREEN_READER && fake.n_keed_article == art_before, "再次打开已读文章读缓存，不再请求全文");
        tap_u(&kd, &pd, "done_open_again_back", 80, 30);

        /* 在已读标签点更新时间：35a6018df9b8 读完（从待读移到已读），cf2293cd6388 移出待读且不在已读 */
        fake.keed_list_variant = 1;
        fake.keed_done_variant = DONE_LIST_MOVED;
        int list_before = fake.n_keed_list;
        done_before = fake.n_keed_done;
        tap_u(&kd, &pd, "done_refresh", 470, 31);
        CHECK(kd.screen == SCREEN_LIST && kd.keed_tab == KEED_TAB_DONE && fake.n_keed_list == list_before + 1 &&
                  fake.n_keed_done == done_before + 1 && kd.list_updated[0] != '\0',
              "在已读标签点更新时间：重新同步，仍停在已读标签");
        CHECK(kd.items.n == 3 && strcmp(kd.items.v[0].id, KEED_IMG_ID) == 0 && kd.keed_other.n == 3,
              "已读标签显示最新的已读列表（刚读完的排第一，共 3 篇）");
        CHECK(keed_cache_has_article(h3, KEED_IMG_ID) && keed_cache_has_image(h3, KEED_IMG_ID, 1) &&
                  keed_cache_has_image(h3, KEED_IMG_ID, 2),
              "保留规则：从待读移到已读的文章，全文和图片缓存都还在");
        CHECK(!keed_cache_has_article(h3, "cf2293cd6388"), "保留规则：移出待读、也不在已读里的被删除");
        CHECK(keed_cache_has_article(h3, "14873bd9ffec") && keed_cache_has_image(h3, "14873bd9ffec", 1),
              "打开过的已读文章缓存保留");

        /* 停在已读标签 10 分钟自动刷新：已读变成 52 篇；第 51 篇以后的缓存被删除 */
        keed_seed_article(h3, "d00000000050", 1);
        keed_seed_article(h3, "d00000000051", 1);
        keed_seed_article(h3, "d00000000052", 0);
        fake.keed_done_variant = DONE_LIST_MANY;
        art_before = fake.n_keed_article;
        {
            long long base = (long long)time(NULL);
            app_set_now(&kd, base);
            app_tick(&kd);
            CHECK(kd.items.n == 3, "已读标签 10 分钟内不自动刷新");
            app_set_now(&kd, base + 601);
            app_tick(&kd);
            app_set_now(&kd, 0);
        }
        CHECK(kd.screen == SCREEN_LIST && kd.keed_tab == KEED_TAB_DONE && kd.items.n == 52 &&
                  strcmp(kd.items.v[51].id, "d00000000052") == 0,
              "停在已读标签 10 分钟自动刷新：仍在已读标签，显示最新的 52 篇");
        CHECK(fake.n_keed_article == art_before, "已读列表只同步列表，不预下载已读全文");
        {
            char d51[600];
            snprintf(d51, sizeof(d51), "%s/keed/a/d00000000051", h3);
            CHECK(keed_cache_has_article(h3, "d00000000050") && keed_cache_has_image(h3, "d00000000050", 1),
                  "保留规则：已读第 50 篇的缓存保留");
            CHECK(!keed_cache_has_article(h3, "d00000000051") && !file_exists(d51) &&
                      !keed_cache_has_article(h3, "d00000000052"),
                  "保留规则：已读第 51 篇以后的全文和图片目录被删除");
        }
        app_keed_tab_label(&kd, KEED_TAB_DONE, tl, sizeof(tl));
        CHECK(strcmp(tl, "已读 52") == 0, "自动刷新后已读标签篇数跟着变");
        tap_u(&kd, &pd, "done_tick_home", 80, 30);
        app_keed_card_sub(&kd, sub, sizeof(sub));
        CHECK(strcmp(sub, "待读 3 · 已读 52") == 0, "书架卡片「待读 3 · 已读 52」");

        /* 断网：两个标签都显示缓存；打开过的已读文章断网也能看 */
        fake.fail_all = 1;
        int img_before = fake.n_keed_image;
        art_before = fake.n_keed_article;
        tap_u(&kd, &pd, "done_offline_sync", 300, HOME_CARD_CY(0));
        CHECK(kd.screen == SCREEN_LIST && kd.keed_tab == KEED_TAB_TODO && kd.items.n == 3, "断网进入：待读显示缓存的 3 篇");
        pd.capture = 1;
        tap_keed_tab(&kd, &pd, "keed_done_offline", KEED_TAB_DONE);
        pd.capture = 0;
        CHECK(kd.keed_tab == KEED_TAB_DONE && kd.items.n == 52 && strcmp(kd.items.v[0].id, KEED_IMG_ID) == 0 && kd.toast &&
                  strcmp(kd.toast, "未能更新，显示上次同步的已读列表") == 0,
              "断网切到已读：显示缓存的 52 篇，并提示是上次同步的列表");
        tap_u(&kd, &pd, "done_offline_open", 300, row_center_y(&kd, 2));
        CHECK(kd.screen == SCREEN_READER && kd.rdoc.title && strcmp(kd.rdoc.title, "某家用路由器固件调试后门分析") == 0 &&
                  reader_image_page(&kd, 1, NULL) >= 0,
              "断网再次打开已读文章：全文和图片都从缓存来");
        tap_u(&kd, &pd, "done_offline_back", 80, 30);
        tap_u(&kd, &pd, "done_offline_moved", 300, row_center_y(&kd, 0));
        CHECK(kd.screen == SCREEN_READER && kd.rdoc.title && strcmp(kd.rdoc.title, KEED_IMG_TITLE) == 0 &&
                  reader_image_page(&kd, 1, NULL) >= 0,
              "断网打开刚从待读移到已读的文章：用的是它当待读时的缓存");
        CHECK(fake.n_keed_article == art_before && fake.n_keed_image == img_before, "断网看已读文章不发全文和图片请求");
        CHECK(keed_cache_has_article(h3, "d00000000050") && keed_cache_has_article(h3, "14873bd9ffec"),
              "断网（两个列表都来自缓存）不误删缓存");
        tap_u(&kd, &pd, "done_offline_list", 80, 30);
        tap_u(&kd, &pd, "done_offline_home", 80, 30);
        fake.fail_all = 0;

        /* 只有 done.json 拉取失败、待读拿到最新：已读显示缓存，不清理 */
        keed_seed_article(h3, "yyyyyyyyyyyy", 0);
        fake.keed_done_fail = 1;
        fake.keed_list_variant = 0;
        tap_u(&kd, &pd, "done_fail2_sync", 300, HOME_CARD_CY(0));
        CHECK(kd.screen == SCREEN_LIST && kd.keed_tab == KEED_TAB_TODO && kd.items.n == 4 && kd.list_updated[0] != '\0',
              "只有 done.json 失败：待读照常显示最新的 4 篇");
        CHECK(keed_cache_has_article(h3, "yyyyyyyyyyyy") && keed_cache_has_article(h3, "d00000000050"),
              "只有已读列表拉取失败：不清理缓存（避免误删）");
        tap_keed_tab(&kd, &pd, "done_fail2_tab", KEED_TAB_DONE);
        CHECK(kd.keed_tab == KEED_TAB_DONE && kd.items.n == 52 && kd.toast && strcmp(kd.toast, "未能更新，显示上次同步的已读列表") == 0,
              "已读标签显示缓存的 52 篇并提示");
        tap_u(&kd, &pd, "done_fail2_home", 80, 30);
        fake.keed_done_fail = 0;

        /* done.json 版本不兼容、有缓存：已读显示缓存并提示升级 */
        fake.keed_done_version = 2;
        tap_u(&kd, &pd, "done_v2b_sync", 300, HOME_CARD_CY(0));
        tap_keed_tab(&kd, &pd, "done_v2b_tab", KEED_TAB_DONE);
        CHECK(kd.screen == SCREEN_LIST && kd.keed_tab == KEED_TAB_DONE && kd.items.n == 52 && kd.toast &&
                  strstr(kd.toast, "数据版本不兼容") != NULL,
              "done.json 版本不兼容但有缓存：已读显示缓存的列表并提示升级");
        tap_u(&kd, &pd, "done_v2b_home", 80, 30);
        fake.keed_done_version = 0;

        /* 已读列表是空的：提示「还没有读完的文章」 */
        fake.keed_done_variant = DONE_LIST_EMPTY;
        tap_u(&kd, &pd, "done_empty_sync", 300, HOME_CARD_CY(0));
        tap_keed_tab(&kd, &pd, "done_empty_tab", KEED_TAB_DONE);
        hint = app_keed_list_hint(&kd);
        app_keed_tab_label(&kd, KEED_TAB_DONE, tl, sizeof(tl));
        CHECK(kd.keed_tab == KEED_TAB_DONE && kd.items.n == 0 && hint && strcmp(hint, "还没有读完的文章") == 0 &&
                  strcmp(tl, "已读 0") == 0,
              "已读列表为空：标签「已读 0」，列表处提示「还没有读完的文章」");
        tap_u(&kd, &pd, "done_empty_home", 80, 30);

        /* 600×800 设计单位（缩放 1.0）：标签行不和列表、更新时间那一行重叠 */
        fake.keed_done_variant = DONE_LIST_MANY;
        {
            PreviewCtx ps;
            memset(&ps, 0, sizeof(ps));
            ps.outdir = outdir;
            DisplayHooks sh;
            memset(&sh, 0, sizeof(sh));
            sh.present = present_hook;
            sh.ctx = &ps;
            App small;
            app_init(&small, 600, 800, font, h3, fake_fetch, &fake, sh);
            app_start(&small);
            tap_u(&small, &ps, "keed_list_600x800", 300, HOME_CARD_CY(0));
            const char *prob = keed_list_layout_problem(&small);
            if (prob) fprintf(stderr, "  600x800 精读列表布局：%s\n", prob);
            int rows = 0;
            for (int i = 0; i < small.nhits; i++) rows += small.hits[i].action == ACT_LIST_ROW;
            tap_keed_tab(&small, &ps, "keed_done_600x800", KEED_TAB_DONE);
            const char *prob2 = keed_list_layout_problem(&small);
            if (prob2) fprintf(stderr, "  600x800 已读列表布局：%s\n", prob2);
            int rows2 = 0;
            for (int i = 0; i < small.nhits; i++) rows2 += small.hits[i].action == ACT_LIST_ROW;
            CHECK(small.screen == SCREEN_LIST && prob == NULL && prob2 == NULL && rows == 4 && rows2 == 10,
                  "600×800：标签行在返回 / 更新时间那一行和列表之间，点击区不重叠、不出屏，已读满页 10 行不压翻页栏");
            app_free(&small);
            free(ps.prev_px);
        }
        fake.keed_done_variant = DONE_LIST_SAMPLE;
        fake.keed_list_variant = 0;
        app_free(&kd);
        free(pd.prev_px);
    }

    /* keed: 10e. 缓存误删回放：只有待读和已读两个列表都从网络拿到最新时才清理，只要有一个来自缓存就不清理。
     * 第一次同步成功（X 在待读）→ 第二次待读里已经没有 X、已读拉取失败 → 第三次断网进入：X 的全文和图片都还在；
     * 之后已读里出现 X，断网能从已读标签打开 */
    {
        char h4[512];
        snprintf(h4, sizeof(h4), "%s-prune", home);
        mkdir_p(h4);
        PreviewCtx pp;
        memset(&pp, 0, sizeof(pp));
        pp.outdir = outdir;
        pp.seq = 260;
        DisplayHooks ph;
        memset(&ph, 0, sizeof(ph));
        ph.present = present_hook;
        ph.ctx = &pp;
        App kp;
        app_init(&kp, CANVAS_W, CANVAS_H, font, h4, fake_fetch, &fake, ph);
        app_start(&kp);
        fake.keed_list_variant = 0;
        fake.keed_done_variant = DONE_LIST_SAMPLE;
        tap_u(&kp, &pp, "prune_sync1", 300, HOME_CARD_CY(0));
        CHECK(kp.screen == SCREEN_LIST && kp.items.n == 4 && strcmp(kp.items.v[0].id, KEED_IMG_ID) == 0 &&
                  keed_cache_has_article(h4, KEED_IMG_ID) && keed_cache_has_image(h4, KEED_IMG_ID, 1) &&
                  keed_cache_has_image(h4, KEED_IMG_ID, 2),
              "误删回放 1：第一次同步成功，X 在待读里，全文和图片已缓存");
        tap_u(&kp, &pp, "prune_sync1_home", 80, 30);

        fake.keed_list_variant = 1;
        fake.keed_done_fail = 1;
        tap_u(&kp, &pp, "prune_sync2", 300, HOME_CARD_CY(0));
        CHECK(kp.screen == SCREEN_LIST && kp.items.n == 3 && keed_cache_has_article(h4, KEED_IMG_ID),
              "误删回放 2：待读已经没有 X、已读拉取失败：不清理");
        tap_u(&kp, &pp, "prune_sync2_home", 80, 30);
        fake.keed_done_fail = 0;

        fake.fail_all = 1;
        tap_u(&kp, &pp, "prune_offline", 300, HOME_CARD_CY(0));
        CHECK(kp.screen == SCREEN_LIST && kp.items.n == 3, "误删回放 3：断网进入，待读显示缓存的 3 篇");
        CHECK(keed_cache_has_article(h4, KEED_IMG_ID) && keed_cache_has_image(h4, KEED_IMG_ID, 1) &&
                  keed_cache_has_image(h4, KEED_IMG_ID, 2),
              "误删回放 3：两个列表都来自缓存时不清理，X 不在缓存的任何列表里，全文和图片也都还在");
        tap_u(&kp, &pp, "prune_offline_home", 80, 30);
        fake.fail_all = 0;

        /* 联网后已读列表里出现 X（两个列表都最新，正常清理，X 在已读前 50 篇里保留），再断网从已读打开 */
        fake.keed_done_variant = DONE_LIST_MOVED;
        tap_u(&kp, &pp, "prune_sync4", 300, HOME_CARD_CY(0));
        tap_u(&kp, &pp, "prune_sync4_home", 80, 30);
        fake.fail_all = 1;
        int art_before = fake.n_keed_article, img_before = fake.n_keed_image;
        tap_u(&kp, &pp, "prune_offline2", 300, HOME_CARD_CY(0));
        tap_keed_tab(&kp, &pp, "prune_offline2_done", KEED_TAB_DONE);
        CHECK(kp.keed_tab == KEED_TAB_DONE && kp.items.n == 3 && strcmp(kp.items.v[0].id, KEED_IMG_ID) == 0,
              "误删回放 4：断网切到已读，X 排第一");
        tap_u(&kp, &pp, "prune_offline2_open", 300, row_center_y(&kp, 0));
        CHECK(kp.screen == SCREEN_READER && kp.rdoc.title && strcmp(kp.rdoc.title, KEED_IMG_TITLE) == 0 &&
                  reader_image_page(&kp, 1, NULL) >= 0 && fake.n_keed_article == art_before &&
                  fake.n_keed_image == img_before,
              "误删回放 4：断网从已读打开 X，全文和图片都来自它当待读时的缓存");
        fake.fail_all = 0;
        fake.keed_done_variant = DONE_LIST_SAMPLE;
        fake.keed_list_variant = 0;
        app_free(&kp);
        free(pp.prev_px);
    }

    CHECK(pc.full_frames == 0 && pc.last_full == 0,
          "启动及全部应用内跳转/翻页/设置面板/弹层均不触发整屏带闪刷新");

    /* 11. 字号设置持久化：新实例读取同一 home 下的 settings.txt（越界/非档位值取最近预设档） */
    {
        char p[1024];
        DisplayHooks noop;
        memset(&noop, 0, sizeof(noop));
        App app2;
        snprintf(p, sizeof(p), "%s/settings.txt", home);
        write_file(p, "reader_font=130\n", strlen("reader_font=130\n"));
        app_init(&app2, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
        CHECK(app2.font_pct == 130, "启动时读取已保存字号 130%");
        app_start(&app2);
        CHECK(app2.screen == SCREEN_HOME && app2.font_pct == 130, "新实例启动正常并保留字号");
        app_free(&app2);
        write_file(p, "reader_font=999\n", strlen("reader_font=999\n"));
        app_init(&app2, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
        CHECK(app2.font_pct == 150, "settings.txt 越界上限钳制到 150%");
        app_free(&app2);
        write_file(p, "reader_font=10\n", strlen("reader_font=10\n"));
        app_init(&app2, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
        CHECK(app2.font_pct == 60, "settings.txt 越界下限钳制到 60%");
        app_free(&app2);
        write_file(p, "reader_font=85\n", strlen("reader_font=85\n"));
        app_init(&app2, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
        CHECK(app2.font_pct == 80, "settings.txt 非档位值 85% 取最近档 80%");
        app_free(&app2);
        write_file(p, "reader_font=110\n", strlen("reader_font=110\n"));
        app_init(&app2, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
        CHECK(app2.font_pct == 110, "settings.txt 110% 保持");
        CHECK(app2.font_weight == FONT_WEIGHT_DEFAULT, "未设置粗细时默认常规");
        app_free(&app2);
        /* 字体粗细持久化：合法值读取，越界钳制 */
        write_file(p, "reader_font=110\nreader_weight=3\n",
                   strlen("reader_font=110\nreader_weight=3\n"));
        app_init(&app2, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
        CHECK(app2.font_weight == 3, "启动读取 settings.txt 中的字体粗细（粗）");
        app_free(&app2);
        write_file(p, "reader_weight=99\n", strlen("reader_weight=99\n"));
        app_init(&app2, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
        CHECK(app2.font_weight == 4, "粗细越界上限钳制到 4 特粗");
        app_free(&app2);
        write_file(p, "reader_weight=-5\n", strlen("reader_weight=-5\n"));
        app_init(&app2, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
        CHECK(app2.font_weight == 0, "粗细越界下限钳制到 0 细");
        app_free(&app2);
    }

    /* 11a. 自定义字体持久化：新实例读取 settings.txt 的 reader_font_path；文件丢失则回退内置字体 */
    {
        char p[1024], fp[1200], content[1600];
        DisplayHooks noop;
        memset(&noop, 0, sizeof(noop));
        App app2;
        snprintf(fp, sizeof(fp), "%s/userfonts/SampleSong-Regular.otf", home);
        snprintf(p, sizeof(p), "%s/settings.txt", home);
        snprintf(content, sizeof(content), "reader_font=90\nreader_font_path=%s\n", fp);
        write_file(p, content, strlen(content));
        app_init(&app2, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
        CHECK(app2.font_pct == 90 && app2.font_name && strcmp(app2.font_name, "SampleSong") == 0,
              "启动读取 settings.txt 中的自定义字体与字号");
        CHECK(app2.font_path && strcmp(app2.font_path, fp) == 0 && app2.font_owned != NULL,
              "自定义字体加载成功并由 App 持有");
        CHECK(font_regular_path(app2.font) && strcmp(font_regular_path(app2.font), fp) == 0,
              "当前生效字体即设置里保存的字体文件");
        app_free(&app2);
        write_file(p, "reader_font=90\nreader_font_path=/nonexistent/missing-font.otf\n",
                   strlen("reader_font=90\nreader_font_path=/nonexistent/missing-font.otf\n"));
        app_init(&app2, CANVAS_W, CANVAS_H, font, home, fake_fetch, &fake, noop);
        CHECK(app2.font_pct == 90 && app2.font_name && strcmp(app2.font_name, "思源黑体") == 0 &&
                  app2.font_owned == NULL,
              "保存的字体文件不存在时回退内置思源黑体");
        app_free(&app2);
    }

    /* 11b. 待机唤醒：阅读中（且打开菜单）醒来 → 回到书架、清空缓存并整屏刷新 */
    {
        pc.capture = 0;
        tap_u(&app, &pc, "resume_open_hot", 300, HOME_CARD_CY(1));
        CHECK(app.screen == SCREEN_LIST && app.items.n == 50, "唤醒前进入热榜");
        tap_u(&app, &pc, "resume_open_article", 300, row_center_y(&app, 0));
        CHECK(app.screen == SCREEN_READER && app.reader_index == 0, "唤醒前进入阅读页");
        open_reader_menu(&app, &pc);
        CHECK(app.reader_panel == 1, "唤醒前打开阅读菜单");
        int rank_before_resume = fake.n_qqrank;
        int full_before = pc.full_frames;
        int frames_before = pc.frames;
        pc.capture = 1;
        pc.label = "home_after_resume";
        app_on_resume(&app);
        CHECK(app.screen == SCREEN_HOME, "待机唤醒后回到书架");
        CHECK(app.reader_panel == 0 && app.reader_index == -1 && app.items.n == 0 && app.feed == NULL,
              "唤醒清空阅读页与列表缓存");
        CHECK(app.modal == 0 && app.toast == NULL, "唤醒关闭弹层与提示");
        CHECK(app.offline.n == 1, "唤醒后离线文章仍在书架");
        CHECK(pc.last_full == 1 && pc.full_frames > full_before, "唤醒后触发整屏带闪刷新（full=1）");
        CHECK(pc.frames == frames_before + 1, "唤醒重绘一帧书架");
        CHECK(fake.n_qqrank == rank_before_resume, "唤醒本身不发起网络请求");
        /* 唤醒回书架后重新点进热榜：重新请求最新资源 */
        pc.capture = 0;
        tap_u(&app, &pc, "resume_reenter_hot", 300, HOME_CARD_CY(1));
        CHECK(app.screen == SCREEN_LIST && fake.n_qqrank == rank_before_resume + 1,
              "唤醒回书架后重新点进热榜会重新请求");
        pc.capture = 1;
        tap_u(&app, &pc, "home_before_quit", 80, 30);
        CHECK(app.screen == SCREEN_HOME, "回到书架准备退出");
    }

    CHECK(pc.partial_frames >= 12, "全流程 12 处以上加载遮罩均为局部刷新（不整屏重绘）");
    CHECK(pc.partial_dirty_outside == 0, "全流程所有局部刷新帧的区域外像素均与上一帧完全一致");

    /* 12. 返回键退出 */
    pc.label = "quit";
    app_key(&app, APP_KEY_BACK);
    CHECK(app.quit == 1, "书架按返回键退出");

    app_free(&app);
    font_free(font);
    free(pc.prev_px);
    printf("frames: %d, checks: %d passed, %d failed\n", pc.frames, g_pass, g_fail);
    return g_fail ? 1 : 0;
}
