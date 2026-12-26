/* keed: 本文件整个是 keed 新增。精读本地缓存：<home>/keed/reading.json（最近一次拉到的待读列表原文）
 * 与 <home>/keed/a/<id>.json（全文原文）。与原有「离线文章」（<home>/offline）完全分开。
 * 写文件一律先写同目录 .tmp 再 rename，断电不会留下写了一半的缓存。
 * id 直接作文件名，只接受 sources_keed_id_ok 白名单（字母、数字、- 和 _，最长 64）。 */
#ifndef NR_KEED_CACHE_H
#define NR_KEED_CACHE_H

#include <stddef.h>

#include "sources.h"

/* 待读列表：保存成功返回 0；读取不到返回 NULL（调用者 free） */
int keed_cache_save_list(const char *home, const char *body, size_t len);
char *keed_cache_load_list(const char *home, size_t *len);
/* 缓存列表的篇数（启动时给书架卡片用）；没有缓存、格式不对或版本不兼容返回 -1 */
int keed_cache_count(const char *home);

/* 全文：id 不合法时一律失败 / 不存在 */
int keed_cache_has_article(const char *home, const char *id);
int keed_cache_save_article(const char *home, const char *id, const char *body, size_t len);
char *keed_cache_load_article(const char *home, const char *id, size_t *len);
/* 删除 keep 里没有的全文缓存（以及残留的临时文件），返回删掉的篇数 */
int keed_cache_prune(const char *home, const ItemList *keep);

#endif
