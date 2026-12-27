/* 原生 Kindle 应用状态机与界面渲染：书架 / 板块 / 目录 / 阅读页 */
#ifndef NR_APP_H
#define NR_APP_H

#include "canvas.h"
#include "font.h"
#include "net.h"
#include "sources.h"
#include "store.h"
#include "text.h"
#include "ui.h"

enum {
    SCREEN_HOME = 0,
    SCREEN_CHANNELS,
    SCREEN_LIST,
    SCREEN_READER
};

enum {
    ACT_NONE = 0,
    ACT_OPEN_FEED,        /* arg: provider*100 + feed index (sources_*_feeds 下标) */
    ACT_OPEN_CHANNELS,    /* arg: provider 0/1 */
    ACT_CHANNELS_TAB,     /* arg: provider */
    ACT_CHANNELS_PREV,
    ACT_CHANNELS_NEXT,
    ACT_LIST_ROW,         /* arg: item index */
    ACT_LIST_PREV,
    ACT_LIST_NEXT,
    ACT_LIST_LOADMORE,
    ACT_LIST_REFRESH,      /* 点目录右上角更新时间：立即重新请求当前列表 */
    ACT_BACK,
    ACT_REFRESH,
    ACT_READER_TAP,
    ACT_READER_PREV,
    ACT_READER_NEXT,
    ACT_READER_PREV_ARTICLE, /* 菜单「上一篇」：切换文章（非翻页） */
    ACT_READER_NEXT_ARTICLE, /* 菜单「下一篇」：切换文章（非翻页） */
    ACT_SAVE,
    ACT_READER_MENU,      /* 右上角 ⋯：开关阅读页操作菜单 */
    ACT_READER_PANEL_CLOSE, /* 关闭菜单 / 字体设置面板 */
    ACT_SETTINGS_OPEN,    /* 菜单「字体设置」→ 统一设置面板（字号 / 粗细 / 字体） */
    ACT_SETTINGS_TAB,     /* arg: 切换标签 0 字号，1 粗细，2 字体 */
    ACT_FONT_PICK,        /* arg: 选中的字号百分比 */
    ACT_FONT_WEIGHT_PICK, /* arg: 选中的粗细档位 0 细 … 4 特粗 */
    ACT_FONT_FACE_PICK,   /* arg: 字体在 font_catalog 中的下标 */
    ACT_FONT_FACE_PREV,   /* 字体列表上一页 */
    ACT_FONT_FACE_NEXT,   /* 字体列表下一页 */
    ACT_MODAL_CLOSE,
    ACT_OPEN_OFFLINE,     /* arg: index in offline list */
    ACT_OFFLINE_ALL,
    ACT_OPEN_KEED,        /* keed: 书架最上方「keed · 精读」卡片：拉取待读列表 */
    ACT_KEED_TAB,         /* keed: 票 16 精读列表「待读 / 已读」标签，arg: KeedTab */
    ACT_QUIT
};

enum {
    APP_KEY_BACK = 0,
    APP_KEY_LEFT,
    APP_KEY_RIGHT,
    APP_KEY_OK
};

typedef struct {
    int x, y, w, h; /* 像素坐标 */
    int action;
    int arg;
} Hit;

typedef struct {
    int type; /* 0 文本，1 分隔线，2 占位（可带底色），3 图片（keed: 票 14） */
    char *text;
    int x, y;      /* 设计单位：文本为基线 y，分隔线为 y；x 为左边界 */
    int w;         /* 设计单位：分隔线宽度 / 占位宽度 */
    int px;        /* 文本实际像素字号 */
    int bold, gray, line_h; /* line_h 为设计单位 */
    int bg;
    /* keed: 票 14 图片块（type 3）：text 是缓存里的 PNG 路径，y 是块顶（设计单位）；
     * img_n/img_w/img_h 是占位 [图:N WxH] 里的编号和宽高，img_dw/img_dh 是画到屏幕上的像素尺寸。
     * px/bold/line_h 是正文字号：渲染时解码失败就在块顶按这个字号画「[图]」（不改动排版数据）。 */
    int img_n, img_w, img_h, img_dw, img_dh;
} RLine;

typedef struct {
    RLine *lines;
    int n, cap;
} RPage;

typedef struct {
    void (*present)(void *ctx, Canvas *c, int full);
    /* 可选（v1.1.12）：只把画布上一个矩形区域（像素坐标，左上原点）刷到屏幕。
     * 用于「加载中」遮罩这类仅局部变化的帧；为 NULL 时退回整屏 present。 */
    void (*present_partial)(void *ctx, Canvas *c, int x, int y, int w, int h);
    void *ctx;
} DisplayHooks;


/* keed: 票 16 精读列表的两个标签，同时用作按标签存放的数组下标 */
typedef enum {
    KEED_TAB_TODO = 0, /* 待读 */
    KEED_TAB_DONE = 1, /* 已读 */
    KEED_TAB_N
} KeedTab;

/* keed: 票 16 已读列表在最近一次同步里的状态 */
typedef enum {
    KEED_DONE_FRESH = 0,       /* 拿到最新 */
    KEED_DONE_CACHED = 1,      /* 拉取失败（或版本不兼容），显示缓存 */
    KEED_DONE_UNAVAILABLE = 2  /* 拉取失败且没有缓存 */
} KeedDoneState;

typedef struct App {
    Canvas canvas;
    Ui ui;
    Font *font;
    FetchFn fetch;
    void *fetch_ctx;
    DisplayHooks display;
    char *home;

    int screen;
    int modal; /* 0 无，1 加载中，2 消息 */
    int loading_partial; /* modal=1 的这一帧是否只是叠在当前已显示画面上的遮罩（可局部刷新） */
    char *modal_text;
    char *toast;
    /* 上一帧 toast 的像素范围：从有 toast 的画面切到加载遮罩时，把「消失的 toast」并入局部刷新区域 */
    int toast_rect_valid, toast_rect_x, toast_rect_y, toast_rect_w, toast_rect_h;
    /* 上一帧已呈现画布的快照（与 canvas 同尺寸）：局部刷新前逐像素校验遮罩区域外未变，变了就退回整屏无闪刷新 */
    unsigned char *prev_px;
    int prev_valid;
    int quit;
    int need_full;

    Hit *hits;
    int nhits, hits_cap;

    long long now_override;

    OfflineList offline;
    int offline_loaded;

    /* keed: 票 16「待读 / 已读」标签。精读列表页里 items 是当前标签的列表，keed_other 是另一个标签的 */
    int keed_counts[KEED_TAB_N];  /* 按标签下标的篇数（同步结果或启动时读的缓存），-1 表示未知 */
    KeedTab keed_tab;             /* 进入列表时默认 KEED_TAB_TODO */
    ItemList keed_other;
    KeedDoneState keed_done_state;
    char *keed_done_msg;  /* KEED_DONE_CACHED：切到已读标签时的提示；KEED_DONE_UNAVAILABLE：已读空列表处的提示 */

    int channels_tab;
    int channels_page;
    int channels_per; /* 每页频道数，渲染时计算 */

    const Feed *feed;
    int list_offline;
    int list_from; /* 0 首页，1 板块 */
    char *list_title;
    ItemList items;
    Cursor cursor;
    int has_more;
    int list_page;
    int list_rows;  /* 每页行数，渲染时计算 */
    int list_pages; /* 总页数，渲染时计算 */
    char list_updated[16]; /* 本次列表请求成功的本机时间 HH:MM:SS，显示在目录页右上角 */
    long long list_fetched_at; /* 最近一次列表请求成功的时间戳（秒），用于目录页停留时自动刷新 */

    int reader_index;
    Doc rdoc;
    int reader_page;
    RPage *rpages;
    int nrpages, rpages_cap;
    int reader_saved;
    int font_pct;   /* 阅读字号百分比（预设 60–150，默认 100），存 settings.txt */
    int font_weight; /* 阅读字体粗细：0 细 / 1 常规 / 2 中粗 / 3 粗 / 4 特粗，存 settings.txt */
    char *font_path;      /* 当前字体文件（常规体） */
    char *font_dir;       /* 内置字体目录（启动时传入的默认字体所在目录） */
    char *font_name;      /* 当前字体显示名 */
    Font *font_owned;     /* App 自己加载的字体（切字体/读取 settings），app_free 时释放 */
    FontCatalog font_catalog; /* 字体列表（首次打开「选择字体」时扫描并缓存） */
    int font_catalog_loaded;
    int fontface_page;    /* 字体设置面板「字体」标签当前页 */
    int fontface_rows;    /* 字体设置面板「字体」标签每页行数（渲染时计算） */
    int settings_tab;     /* 字体设置面板当前标签：0 字号，1 粗细，2 字体 */
    int reader_panel;     /* 阅读页浮层：0 无，1 操作菜单，2 字体设置面板（字号/粗细/字体） */
    int panel_hit_start;  /* 浮层命中区在 hits 中的起始下标 */
} App;

void app_init(App *a, int w, int h, Font *font, const char *home, FetchFn fetch, void *fetch_ctx,
              DisplayHooks display);
void app_free(App *a);
void app_start(App *a);
void app_render(App *a);
void app_tap(App *a, int x, int y);
void app_swipe(App *a, int x0, int y0, int x1, int y1);
void app_key(App *a, int key);
void app_set_now(App *a, long long epoch);
/* 主循环周期调用：停留在目录页超过 10 分钟时静默重新请求最新列表（失败保留旧内容） */
void app_tick(App *a);
void app_reload_offline(App *a);
/* keed: 书架精读卡片的副标题（两个篇数都未知：提示点按同步；否则「待读 N · 已读 M」，未知的篇数显示 -） */
void app_keed_card_sub(const App *a, char *buf, size_t cap);
/* keed: 票 16 标签文字「待读 N」/「已读 M」（tab 0 / 1，篇数未知显示 -） */
void app_keed_tab_label(const App *a, int tab, char *buf, size_t cap);
/* keed: 票 16 精读列表当前标签是空列表时显示的提示（待读「待读列表是空的」、已读「还没有读完的文章」或
 * 已读列表不可用的原因）；不是精读列表或列表不空返回 NULL */
const char *app_keed_list_hint(const App *a);
/* 待机唤醒：终止当前阅读/列表状态、清空已缓存列表与弹层，回到书架并整屏刷新 */
void app_on_resume(App *a);

#endif
