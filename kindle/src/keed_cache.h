/* keed: 本文件整个是 keed 新增。精读本地缓存：<home>/keed/reading.json（最近一次拉到的待读列表原文）
 * 与 <home>/keed/a/<id>.json（全文原文）。与原有「离线文章」（<home>/offline）完全分开。
 * 写文件一律先写同目录 .tmp 再 rename，断电不会留下写了一半的缓存。
 * id 直接作文件名，只接受 sources_keed_id_ok 白名单（字母、数字、- 和 _，最长 64）。 */
#ifndef NR_KEED_CACHE_H
#define NR_KEED_CACHE_H

#include <stddef.h>

#include "keed_image.h"
#include "sources.h"

/* 待读列表：保存成功返回 0；读取不到返回 NULL（调用者 free） */
int keed_cache_save_list(const char *home, const char *body, size_t len);
char *keed_cache_load_list(const char *home, size_t *len);
/* 缓存列表的篇数（启动时给书架卡片用）；没有缓存、格式不对或版本不兼容返回 -1 */
int keed_cache_count(const char *home);
/* keed: 票 16 已读列表缓存 <home>/keed/done.json（最近一次拉到的 done.json 原文），接口同待读列表 */
int keed_cache_save_done_list(const char *home, const char *body, size_t len);
char *keed_cache_load_done_list(const char *home, size_t *len);
int keed_cache_done_count(const char *home);

/* 全文：id 不合法时一律失败 / 不存在 */
int keed_cache_has_article(const char *home, const char *id);
int keed_cache_save_article(const char *home, const char *id, const char *body, size_t len);
char *keed_cache_load_article(const char *home, const char *id, size_t *len);
/* 删除 keep 里没有的全文缓存和它的图片目录 <id>/（以及残留的临时文件），返回删掉的篇数 */
int keed_cache_prune(const char *home, const ItemList *keep);
/* keed: 票 16 缓存保留规则：保留「todo 全部 ∪ done 的前 KEED_DONE_CACHE_MAX 篇」的全文和图片目录，其余删掉
 * （done.json 已按关闭时间从新到旧排好，前 N 篇就是最新的 N 篇）。返回删掉的篇数。
 * 调用方只在两个列表都可信时才调用（见 app.c keed_load），避免某个列表拉取失败时误删。 */
#define KEED_DONE_CACHE_MAX 50
int keed_cache_prune_lists(const char *home, const ItemList *todo, const ItemList *done);

/* keed: 票 14 图片缓存：<home>/keed/a/<id>/<N>.png（和站点上的 a/<id>/<N>.png 对应） */
/* 图片缓存路径（调用者 free）；id 不合法或 n<1 返回 NULL */
char *keed_cache_image_path(const char *home, const char *id, int n);
int keed_cache_has_image(const char *home, const char *id, int n);
/* 保存下载到的第 im->n 张图：必须是 PNG 且宽高和占位 im->w×im->h 一致才写（先写 .tmp 再改名），否则返回 -1 不落盘 */
int keed_cache_save_image(const char *home, const char *id, const KeedImage *im, const char *data, size_t len);
/* 缓存的全文里有占位、本地还没有的图片（按占位顺序，最多 cap 张），返回张数；全文没缓存返回 0 */
int keed_cache_missing_images(const char *home, const char *id, KeedImage *out, int cap);

#endif
