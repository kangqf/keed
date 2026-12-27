/* 新闻 · 原生 Kindle 应用 —— 基础工具 */
#ifndef NR_UTIL_H
#define NR_UTIL_H

#include <stddef.h>
#include <stdarg.h>

typedef struct {
    char *s;
    size_t len, cap;
} Buf;

void buf_init(Buf *b);
void buf_free(Buf *b);
void buf_putn(Buf *b, const char *s, size_t n);
void buf_puts(Buf *b, const char *s);
void buf_putc(Buf *b, char c);
void buf_printf(Buf *b, const char *fmt, ...);
char *buf_detach(Buf *b);

void *xmalloc(size_t n);
void *xcalloc(size_t n, size_t sz);
void *xrealloc(void *p, size_t n);
/* keed: 动态数组扩容：容量 *cap 放不下 need 个元素时按 2 倍扩（空数组从 first 起），返回新指针并更新 *cap */
void *xgrow(void *p, int *cap, int need, size_t elem, int first);
char *xstrdup(const char *s);
char *xstrndup(const char *s, size_t n);

/* UTF-8: 返回消耗字节数；串尾返回 0；非法字节返回 1 且 *cp = 0xFFFD */
int utf8_decode(const char *s, int *cp);
int utf8_encode(int cp, char *out);
int utf8_count(const char *s, size_t len);

char *trim_dup(const char *s);
char *collapse_ws(const char *s);
const char *ci_strstr(const char *hay, const char *needle);
const char *ci_strstr_from(const char *hay, const char *needle, const char *from);

void format_hot(long long n, char *out, size_t cap);
void format_time_epoch(long long ts, char *out, size_t cap);
void format_datetime_prefix(const char *s, char *out, size_t cap);
/* keed: 目录页「更新时间」统一按固定偏移（默认东八区）显示，不依赖设备时区。
   display_tz_offset_min：spec 为 NULL 或格式不对（不是 [+-]HH:MM、超出 ±14:00）时返回 DISPLAY_TZ_DEFAULT_MIN；
   format_clock_at：把时间戳按 offset_min 分钟偏移格式化成 HH:MM:SS（纯函数，只用 gmtime_r）；
   format_display_clock：偏移取环境变量 NEWSREADER_TZ_OFFSET（同上规则）。 */
#define DISPLAY_TZ_DEFAULT_MIN 480
#define DISPLAY_TZ_ENV "NEWSREADER_TZ_OFFSET"
int display_tz_offset_min(const char *spec);
void format_clock_at(long long ts, int offset_min, char *out, size_t cap);
void format_display_clock(long long ts, char *out, size_t cap);

char *read_file(const char *path, size_t *len_out);
int write_file(const char *path, const char *data, size_t len);
/* keed: 先写 <path>.tmp 再 rename 覆盖 path：断电时 path 要么是旧内容、要么是新内容，不会只写一半 */
int write_file_atomic(const char *path, const char *data, size_t len);
int file_exists(const char *path);
int mkdir_p(const char *path);
char *path_join(const char *a, const char *b);
char *dir_name(const char *path);

/* 待机唤醒判定：db/dm/dr 分别为 BOOTTIME / MONOTONIC / REALTIME 的递增毫秒数。
 * 真待机时 BOOTTIME 与 REALTIME 都比 MONOTONIC 多走几乎相同的时长（>2s）；
 * 单个时钟异常跳变不算，避免误判导致闪回书架。 */
int wake_from_suspend(long long db, long long dm, long long dr);

#endif
