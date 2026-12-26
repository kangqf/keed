/* keed: 本文件整个是 keed 新增，接口说明见 keed_image.h */
#include "keed_image.h"

#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* keed: stb_image 只编进 PNG 解码，并关掉用不到的部分：
 *   STBI_NO_STDIO        不要 FILE* 接口，只从内存解码（文件由我们自己 read_file 读进来）
 *   STBI_NO_LINEAR/HDR   不要浮点 / HDR 接口
 *   STBI_NO_THREAD_LOCALS 单线程程序，错误原因用普通全局变量（静态 musl 下不引入 TLS）
 *   STBI_MAX_DIMENSIONS  单边上限 KEED_IMAGE_MAX_SIDE（另有 KEED_IMAGE_MAX_PIXELS 总像素上限）
 * 第三方代码的告警不在我们这边处理，编译时临时关掉。 */
#define STBI_ONLY_PNG
#define STBI_NO_STDIO
#define STBI_NO_LINEAR
#define STBI_NO_HDR
#define STBI_NO_THREAD_LOCALS
#define STBI_MAX_DIMENSIONS KEED_IMAGE_MAX_SIDE
#define STB_IMAGE_IMPLEMENTATION
#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-function"
#pragma GCC diagnostic ignored "-Wunused-parameter"
#pragma GCC diagnostic ignored "-Wsign-compare"
#pragma GCC diagnostic ignored "-Wimplicit-fallthrough"
#pragma GCC diagnostic ignored "-Wmissing-field-initializers"
#endif
#include "../vendor/stb_image.h"
#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic pop
#endif

/* 解析一个十进制正整数（不允许前导符号、空格，最多 6 位），成功返回指向数字后面的位置 */
static const char *parse_pos(const char *s, int *out) {
    int v = 0, k = 0;
    while (s[k] >= '0' && s[k] <= '9') {
        if (k >= 6) return NULL;
        v = v * 10 + (s[k] - '0');
        k++;
    }
    if (k == 0 || v <= 0) return NULL;
    *out = v;
    return s + k;
}

int keed_image_placeholder(const char *para, int *n, int *w, int *h) {
    static const char head[] = "[\xE5\x9B\xBE:"; /* "[图:" */
    if (!para || strncmp(para, head, sizeof(head) - 1) != 0) return 0;
    int nn, ww, hh;
    const char *p = parse_pos(para + sizeof(head) - 1, &nn);
    if (!p || *p != ' ') return 0;
    p = parse_pos(p + 1, &ww);
    if (!p || *p != 'x') return 0;
    p = parse_pos(p + 1, &hh);
    if (!p || p[0] != ']' || p[1] != '\0') return 0;
    if (n) *n = nn;
    if (w) *w = ww;
    if (h) *h = hh;
    return 1;
}

int keed_image_collect(char *const *paras, int nparas, KeedImage *out, int cap) {
    int k = 0;
    for (int i = 0; paras && i < nparas && k < cap; i++) {
        KeedImage im;
        if (keed_image_placeholder(paras[i], &im.n, &im.w, &im.h)) out[k++] = im;
    }
    return k;
}

/* a*b/c 四舍五入（全是正数，用 64 位避免溢出） */
static int muldiv_round(int a, int b, int c) {
    long long v = ((long long)a * b * 2 + c) / ((long long)c * 2);
    return v < 1 ? 1 : (int)v;
}

int keed_image_fit(int sw, int sh, int max_w, int max_h, int *dw, int *dh) {
    if (sw < 1) sw = 1;
    if (sh < 1) sh = 1;
    if (max_w < 1) max_w = 1;
    if (max_h < 1) max_h = 1;
    int w = sw, h = sh, tall = 0;
    if (w > max_w) {
        h = muldiv_round(sh, max_w, sw);
        w = max_w;
    }
    if (h > max_h) {
        w = muldiv_round(sw, max_h, sh);
        if (w > max_w) w = max_w;
        h = max_h;
        tall = 1;
    }
    *dw = w;
    *dh = h;
    return tall;
}

int keed_image_info(const unsigned char *data, size_t len, int *w, int *h) {
    static const unsigned char head[16] = {0x89, 'P', 'N', 'G', '\r', '\n', 0x1a, '\n', 0, 0, 0, 13, 'I', 'H', 'D', 'R'};
    if (!data || len < KEED_PNG_HEAD_LEN || memcmp(data, head, sizeof(head)) != 0) return -1;
    unsigned long ww = 0, hh = 0;
    for (int i = 0; i < 4; i++) {
        ww = (ww << 8) | data[16 + i];
        hh = (hh << 8) | data[20 + i];
    }
    if (ww == 0 || hh == 0 || ww > INT_MAX || hh > INT_MAX) return -1;
    *w = (int)ww;
    *h = (int)hh;
    return 0;
}

int keed_image_file_info(const char *path, int *w, int *h) {
    if (!path) return -1;
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    unsigned char buf[KEED_PNG_HEAD_LEN];
    size_t got = fread(buf, 1, sizeof(buf), f);
    fclose(f);
    return keed_image_info(buf, got, w, h);
}

int keed_image_size_ok(int w, int h) {
    return w > 0 && h > 0 && w <= KEED_IMAGE_MAX_SIDE && h <= KEED_IMAGE_MAX_SIDE &&
           (long long)w * h <= KEED_IMAGE_MAX_PIXELS;
}

unsigned char *keed_image_decode_gray(const unsigned char *data, size_t len, int *w, int *h) {
    int ww = 0, hh = 0;
    if (len > INT_MAX || keed_image_info(data, len, &ww, &hh) != 0 || !keed_image_size_ok(ww, hh)) return NULL;
    int comp = 0;
    unsigned char *px = stbi_load_from_memory(data, (int)len, &ww, &hh, &comp, 1);
    if (!px) return NULL;
    *w = ww;
    *h = hh;
    return px;
}

void keed_image_free(unsigned char *px) {
    if (px) stbi_image_free(px);
}

void keed_image_blit(Canvas *c, int x, int y, int dw, int dh, const unsigned char *src, int sw, int sh) {
    if (!c || !c->px || !src || dw <= 0 || dh <= 0 || sw <= 0 || sh <= 0) return;
    for (int dy = 0; dy < dh; dy++) {
        int cy = y + dy;
        if (cy < 0 || cy >= c->h) continue;
        int sy0 = (int)((long long)dy * sh / dh);
        int sy1 = (int)((long long)(dy + 1) * sh / dh);
        if (sy1 <= sy0) sy1 = sy0 + 1;
        if (sy1 > sh) sy1 = sh;
        unsigned char *row = c->px + (size_t)cy * (size_t)c->w;
        for (int dx = 0; dx < dw; dx++) {
            int cx = x + dx;
            if (cx < 0 || cx >= c->w) continue;
            int sx0 = (int)((long long)dx * sw / dw);
            int sx1 = (int)((long long)(dx + 1) * sw / dw);
            if (sx1 <= sx0) sx1 = sx0 + 1;
            if (sx1 > sw) sx1 = sw;
            /* 64 位累加：PW3 上 unsigned long 只有 32 位，大图缩成很小时一个目标像素覆盖的源像素很多 */
            unsigned long long sum = 0, cnt = 0;
            for (int sy = sy0; sy < sy1; sy++) {
                const unsigned char *s = src + (size_t)sy * (size_t)sw;
                for (int sx = sx0; sx < sx1; sx++) sum += s[sx];
                cnt += (unsigned long long)(sx1 - sx0);
            }
            row[cx] = (unsigned char)(sum / cnt);
        }
    }
}
