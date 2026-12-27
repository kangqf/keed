/* 腾讯新闻 / 今日头条 公开接口的请求构造与列表解析 */
#ifndef NR_SOURCES_H
#define NR_SOURCES_H

#include <stddef.h>

typedef struct {
    char *kind;     /* "qq" | "tt_topic" | "tt_article" | "tt_micro" | "offline" | "keed"（keed: 精读条目） */
    char *id;
    char *title;
    char *source;
    char *time_text;
    char *abstract;
    char *text;     /* tt_micro 全文 / 离线正文 */
    char *url;
    char *cluster;  /* tt_topic */
    char *group_id; /* tt_article */
    char *label;    /* 热 / 新 */
    char *offline_base; /* offline: 离线文件名前缀 */
    long long hot;
    long long timestamp;
    int rank;
} Item;

typedef struct {
    Item *v;
    int n, cap;
} ItemList;

typedef struct {
    int valid;
    int page;
    long long max_behot_time;
} Cursor;

typedef enum {
    FEED_QQ_HOT = 0,
    FEED_QQ_CHANNEL,   /* POST getHotModuleList（要闻/科技/财经…） */
    FEED_QQ_PC,        /* POST getPCList（历史/育儿/理财/电视剧/北京/上海） */
    FEED_TT_HOT,
    FEED_TT_CHANNEL,
    FEED_OFFLINE,
    FEED_KEED          /* keed: 精读：待读列表 reading.json，条目 kind="keed" */
} FeedMode;

typedef struct {
    const char *key;
    const char *provider;
    const char *name;
    const char *title;
    FeedMode mode;
    const char *channel;
} Feed;

typedef struct {
    char method[8];
    char url[1024];
    char body[768];
    const char *headers[8];
    int nheaders;
} HttpRequest;

void item_free(Item *it);
void itemlist_init(ItemList *list);
void itemlist_push(ItemList *list, Item item);
void itemlist_free(ItemList *list);
int itemlist_has_id(const ItemList *list, const char *id);

const Feed *sources_qq_feeds(int *n);
const Feed *sources_tt_feeds(int *n);
const Feed *sources_qq_sections(int *n);
const Feed *sources_tt_sections(int *n);
const Feed *sources_find(const char *key);

void sources_build_request(const Feed *feed, const Cursor *cur, HttpRequest *req);

/* 正文相关请求 */
void sources_build_qq_article_request(const Item *item, HttpRequest *req);
void sources_build_tt_article_request(const Item *item, HttpRequest *req);
void sources_build_topic_requests(const Item *item, HttpRequest *header_req, HttpRequest *feed_req);

const char *sources_qq_article_url(const char *id, char *buf, size_t cap);
const char *sources_toutiao_article_url(const char *gid, char *buf, size_t cap);
const char *sources_toutiao_topic_url(const char *cluster, char *buf, size_t cap);
const char *sources_toutiao_feed_url(const char *cluster, char *buf, size_t cap);

int sources_parse_qq_rank(const char *body, size_t len, ItemList *out, char **err);
int sources_parse_qq_channel(const char *body, size_t len, ItemList *out, int *has_more, char **err);
int sources_parse_toutiao_hot(const char *body, size_t len, ItemList *out, char **err);
int sources_parse_toutiao_channel(const char *body, size_t len, ItemList *out, Cursor *next,
                                  int *has_more, char **err);

/* keed: 精读站点根：运行时 NEWSREADER_KEED_SITE > 编译期 KEED_SITE_DEFAULT（-D 可改），不带末尾斜杠 */
#ifndef KEED_SITE_DEFAULT
#define KEED_SITE_DEFAULT "https://kangqingfei.cn/keed"
#endif
const char *sources_keed_site(void);
const Feed *sources_keed_feed(void);
/* 待读列表：GET <站点根>/reading.json?_t=…（防缓存）；全文：GET <站点根>/a/<id>.json */
void sources_build_keed_list_request(HttpRequest *req);
void sources_build_keed_article_request(const Item *item, HttpRequest *req);
/* keed: 票 14 图片：GET <站点根>/a/<id>/<N>.png（图片发布后不会再变，不带防缓存参数）；
 * id 不合法或 N<1 时 req->url 为空并返回 -1 */
int sources_build_keed_image_request(const char *id, int n, HttpRequest *req);
/* 待读列表与全文 JSON 的数据版本：本程序只认 v=1；不是 1（含缺失）时解析函数返回
 * KEED_ERR_VERSION，*err 为 KEED_MSG_VERSION（与普通格式错误 -1 区分开，调用方提示升级） */
#define KEED_DATA_VERSION 1
#define KEED_ERR_VERSION (-2)
#define KEED_MSG_VERSION "数据版本不兼容，请升级"
/* keed: 待读列表与全文共用的解析样板：解析 JSON → 校验 v==KEED_DATA_VERSION → 检查 field 是数组。
 * 成功返回根对象（调用者 json_free），*arr 指向 field 数组，*rc=0；
 * 版本不对（含缺 v）返回 NULL、*rc=KEED_ERR_VERSION、*err=KEED_MSG_VERSION；
 * 不是 JSON 对象或 field 不是数组返回 NULL、*rc=-1、*err=bad_msg */
struct JVal;
struct JVal *sources_keed_parse_root(const char *body, size_t len, const char *field, const char *bad_msg,
                                     const struct JVal **arr, int *rc, char **err);
/* id 白名单：字母、数字、- 和 _，最长 64（id 会拼进全文地址，也直接作本地缓存文件名） */
int sources_keed_id_ok(const char *id);
/* 解析待读列表，条目 kind="keed"（id/title/source/time/url）；格式不对返回 -1，版本不对返回 KEED_ERR_VERSION */
int sources_parse_keed_list(const char *body, size_t len, ItemList *out, char **err);
/* keed: 票 16 已读列表：GET <站点根>/done.json?_t=…（防缓存）；解析规则同待读列表（共用 sources_keed_parse_root），
 * 条目多一个关闭时间 closed（MM-DD HH:MM，放在 Item.label）；顺序保持 done.json 的（按关闭时间从新到旧） */
void sources_build_keed_done_request(HttpRequest *req);
int sources_parse_keed_done(const char *body, size_t len, ItemList *out, char **err);

int sources_parse_page(const Feed *feed, const char *body, size_t len, const Cursor *cur,
                       ItemList *out, Cursor *next, int *has_more, char **err);

#endif
