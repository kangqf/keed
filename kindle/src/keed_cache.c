/* keed: 本文件整个是 keed 新增，接口说明见 keed_cache.h */
#include "keed_cache.h"
#include "util.h"

#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* <home>/keed，与离线文章目录 <home>/offline 分开 */
static char *cache_dir(const char *home) { return path_join(home ? home : ".", "keed"); }

static char *list_path(const char *home) {
    char *dir = cache_dir(home);
    char *p = path_join(dir, "reading.json");
    free(dir);
    return p;
}

int keed_cache_save_list(const char *home, const char *body, size_t len) {
    char *dir = cache_dir(home);
    int rc = mkdir_p(dir);
    free(dir);
    if (rc != 0) return -1;
    char *p = list_path(home);
    rc = write_file_atomic(p, body ? body : "", body ? len : 0);
    free(p);
    return rc;
}

char *keed_cache_load_list(const char *home, size_t *len) {
    char *p = list_path(home);
    char *s = read_file(p, len);
    free(p);
    return s;
}

int keed_cache_count(const char *home) {
    size_t len = 0;
    char *body = keed_cache_load_list(home, &len);
    if (!body) return -1;
    ItemList l;
    itemlist_init(&l);
    char *err = NULL;
    int rc = sources_parse_keed_list(body, len, &l, &err);
    int n = rc == 0 ? l.n : -1;
    itemlist_free(&l);
    free(err);
    free(body);
    return n;
}

/* <home>/keed/a */
static char *article_dir(const char *home) {
    char *dir = cache_dir(home);
    char *p = path_join(dir, "a");
    free(dir);
    return p;
}

/* <home>/keed/a/<id>.json；id 不合法返回 NULL */
static char *article_path(const char *home, const char *id) {
    if (!sources_keed_id_ok(id)) return NULL;
    char *dir = article_dir(home);
    Buf b;
    buf_init(&b);
    buf_printf(&b, "%s/%s.json", dir, id);
    free(dir);
    return buf_detach(&b);
}

int keed_cache_has_article(const char *home, const char *id) {
    char *p = article_path(home, id);
    int ok = p && file_exists(p);
    free(p);
    return ok;
}

int keed_cache_save_article(const char *home, const char *id, const char *body, size_t len) {
    char *p = article_path(home, id);
    if (!p) return -1;
    char *dir = article_dir(home);
    int rc = mkdir_p(dir);
    free(dir);
    if (rc == 0) rc = write_file_atomic(p, body ? body : "", body ? len : 0);
    free(p);
    return rc;
}

char *keed_cache_load_article(const char *home, const char *id, size_t *len) {
    char *p = article_path(home, id);
    if (!p) return NULL;
    char *s = read_file(p, len);
    free(p);
    return s;
}

static int keep_has(const ItemList *keep, const char *name, size_t stem_len) {
    for (int i = 0; keep && i < keep->n; i++) {
        const char *id = keep->v[i].id;
        if (id && strlen(id) == stem_len && strncmp(id, name, stem_len) == 0) return 1;
    }
    return 0;
}

int keed_cache_prune(const char *home, const ItemList *keep) {
    char *dir = article_dir(home);
    DIR *d = opendir(dir);
    if (!d) {
        free(dir);
        return 0;
    }
    /* 先收集再删除，避免边遍历边改目录 */
    char **doomed = NULL;
    int nd = 0, cap = 0, removed = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        const char *name = de->d_name;
        if (name[0] == '.') continue;
        size_t n = strlen(name);
        int is_tmp = n > 4 && strcmp(name + n - 4, ".tmp") == 0;
        int is_json = n > 5 && strcmp(name + n - 5, ".json") == 0;
        int drop = is_tmp || (is_json && !keep_has(keep, name, n - 5));
        if (!drop) continue;
        if (nd == cap) {
            cap = cap ? cap * 2 : 8;
            doomed = xrealloc(doomed, (size_t)cap * sizeof(char *));
        }
        doomed[nd++] = path_join(dir, name);
    }
    closedir(d);
    for (int i = 0; i < nd; i++) {
        size_t n = strlen(doomed[i]);
        int is_json = n > 5 && strcmp(doomed[i] + n - 5, ".json") == 0;
        if (remove(doomed[i]) != 0) fprintf(stderr, "newsreader: 删除精读缓存失败 %s\n", doomed[i]);
        else if (is_json) removed++;
        free(doomed[i]);
    }
    free(doomed);
    free(dir);
    return removed;
}
