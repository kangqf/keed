/* keed: 本文件整个是 keed 新增。精读图片（票 14）：
 *   - 段落占位 `[图:N WxH]`（整段就是占位，N 从 1 开始，W/H 是站点上 PNG 的像素宽高）
 *   - PNG 解码（vendor/stb_image.h，只打开 PNG、只从内存解码），一律转成 8 位灰度
 *   - 排版尺寸：缩到正文宽度（不放大），比一页还高时按页高等比缩小
 *   - 画到 8 位灰度画布：面积平均缩放
 * 解码出的像素只在渲染一页时临时存在，画完立即 keed_image_free，不常驻内存。 */
#ifndef NR_KEED_IMAGE_H
#define NR_KEED_IMAGE_H

#include <stddef.h>

#include "canvas.h"

/* 单张图的上限：单边像素 / 总像素（宽×高）。超出的图排版时直接排成「[图]」文字，也不解码，
 * 防止超长图在 PW3 上吃光内存。抓取端（crawler/images.py MAX_HEIGHT / MAX_PIXELS）按同样的上限缩图，
 * 取值统一在 spec「数据约定」里说明，根目录 tests/test_reading_images.py 校验两边一致。 */
#define KEED_IMAGE_MAX_SIDE 16384
#define KEED_IMAGE_MAX_PIXELS 8000000
/* 图片缺失、超限或解码失败时显示的文字（排版和渲染共用） */
#define KEED_IMAGE_TEXT "[\xE5\x9B\xBE]" /* [图] */
/* 读 PNG 宽高只需要文件开头这么多字节：8 字节签名 + IHDR 块（4 长度 + 4 类型 + 13 数据 + 4 CRC） */
#define KEED_PNG_HEAD_LEN 33
/* 一篇文章最多处理的图片数（抓取端每篇最多 20 张，这里留余量） */
#define KEED_IMAGE_MAX 64

typedef struct {
    int n, w, h;
} KeedImage;

/* 段落是不是图片占位 `[图:N WxH]`（整段完全匹配，N/W/H 都是正整数）；是返回 1 并填 n/w/h */
int keed_image_placeholder(const char *para, int *n, int *w, int *h);
/* 按出现顺序收集段落里的图片占位，最多 cap 个，返回个数 */
int keed_image_collect(char *const *paras, int nparas, KeedImage *out, int cap);

/* 排版尺寸：sw×sh 的图放进 max_w 宽的正文、max_h 高的页面。宽度超出时缩到 max_w（比正文窄保持原尺寸，不放大）；
 * 缩完仍比 max_h 高时按 max_h 等比缩小。返回 1 表示按页高缩小过（这张图要单独占一页），否则 0 */
int keed_image_fit(int sw, int sh, int max_w, int max_h, int *dw, int *dh);

/* 只读 PNG 头（前 KEED_PNG_HEAD_LEN 字节的签名 + IHDR）拿宽高，不解码像素：是可识别的 PNG 返回 0 */
int keed_image_info(const unsigned char *data, size_t len, int *w, int *h);
/* 同上，但只从文件里读前 KEED_PNG_HEAD_LEN 字节（排版时用，不把整张图读进内存） */
int keed_image_file_info(const char *path, int *w, int *h);
/* w×h 在单边上限 KEED_IMAGE_MAX_SIDE 和总像素上限 KEED_IMAGE_MAX_PIXELS 之内（都是正数）返回 1 */
int keed_image_size_ok(int w, int h);
/* 解码成 8 位灰度（0 黑 255 白），失败或超过上限（keed_image_size_ok）返回 NULL；用 keed_image_free 释放 */
unsigned char *keed_image_decode_gray(const unsigned char *data, size_t len, int *w, int *h);
void keed_image_free(unsigned char *px);

/* 把 sw×sh 的灰度图面积平均缩放成 dw×dh，左上角放在画布 (x, y)，超出画布的部分裁掉 */
void keed_image_blit(Canvas *c, int x, int y, int dw, int dh, const unsigned char *src, int sw, int sh);

#endif
