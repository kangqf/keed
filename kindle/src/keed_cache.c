/* keed: 本文件整个是 keed 新增，接口说明见 keed_cache.h */
#define _POSIX_C_SOURCE 200809L /* keed: 票 14 清理图片目录用 lstat */
#include "keed_cache.h"
#include "text.h"
#include "util.h"

#include <dirent.h>
#include <sys/stat.h>
#include <unistd.h>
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

static int is_dir(const char *path) {
    struct stat st;
    return lstat(path, &st) == 0 && S_ISDIR(st.st_mode);
}

static int has_suffix(const char *name, const char *suf) {
    size_t n = strlen(name), k = strlen(suf);
    return n > k && strcmp(name + n - k, suf) == 0;
}

/* keed: 票 14 清理一个图片目录：drop_all 时删掉全部文件并删目录（文章已从列表移除），
 * 否则只删残留的 .tmp（写到一半断电） */
static void prune_image_dir(const char *dir, int drop_all) {
    DIR *d = opendir(dir);
    if (!d) return;
    char **doomed = NULL;
    int nd = 0, cap = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        const char *name = de->d_name;
        if (strcmp(name, ".") == 0 || strcmp(name, "..") == 0) continue;
        if (!drop_all && !has_suffix(name, ".tmp")) continue;
        if (nd == cap) {
            cap = cap ? cap * 2 : 8;
            doomed = xrealloc(doomed, (size_t)cap * sizeof(char *));
        }
        doomed[nd++] = path_join(dir, name);
    }
    closedir(d);
    for (int i = 0; i < nd; i++) {
        if (remove(doomed[i]) != 0) fprintf(stderr, "newsreader: 删除精读图片缓存失败 %s\n", doomed[i]);
        free(doomed[i]);
    }
    free(doomed);
    if (drop_all && rmdir(dir) != 0) fprintf(stderr, "newsreader: 删除精读图片目录失败 %s\n", dir);
}

int keed_cache_prune(const char *home, const ItemList *keep) {
    char *dir = article_dir(home);
    DIR *d = opendir(dir);
    if (!d) {
        free(dir);
        return 0;
    }
    /* 先收集再删除，避免边遍历边改目录；图片目录（keed: 票 14）单独收集 */
    char **doomed = NULL, **dirs = NULL;
    int nd = 0, cap = 0, ndir = 0, dcap = 0, removed = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        const char *name = de->d_name;
        if (name[0] == '.') continue;
        size_t n = strlen(name);
        char *full = path_join(dir, name);
        if (is_dir(full)) {
            if (ndir == dcap) {
                dcap = dcap ? dcap * 2 : 8;
                dirs = xrealloc(dirs, (size_t)dcap * sizeof(char *));
            }
            dirs[ndir++] = full;
            continue;
        }
        int is_tmp = has_suffix(name, ".tmp");
        int is_json = has_suffix(name, ".json");
        int drop = is_tmp || (is_json && !keep_has(keep, name, n - 5));
        if (!drop) {
            free(full);
            continue;
        }
        if (nd == cap) {
            cap = cap ? cap * 2 : 8;
            doomed = xrealloc(doomed, (size_t)cap * sizeof(char *));
        }
        doomed[nd++] = full;
    }
    closedir(d);
    for (int i = 0; i < nd; i++) {
        int is_json = has_suffix(doomed[i], ".json");
        if (remove(doomed[i]) != 0) fprintf(stderr, "newsreader: 删除精读缓存失败 %s\n", doomed[i]);
        else if (is_json) removed++;
        free(doomed[i]);
    }
    free(doomed);
    for (int i = 0; i < ndir; i++) {
        const char *name = strrchr(dirs[i], '/');
        name = name ? name + 1 : dirs[i];
        prune_image_dir(dirs[i], !keep_has(keep, name, strlen(name)));
        free(dirs[i]);
    }
    free(dirs);
    free(dir);
    return removed;
}

/* ------------------------------------------------------------------ */
/* keed: 票 14 图片缓存 <home>/keed/a/<id>/<N>.png                        */
/* ------------------------------------------------------------------ */

static char *image_dir(const char *home, const char *id) {
    char *dir = article_dir(home);
    char *p = path_join(dir, id);
    free(dir);
    return p;
}

char *keed_cache_image_path(const char *home, const char *id, int n) {
    if (!sources_keed_id_ok(id) || n < 1) return NULL;
    char *dir = image_dir(home, id);
    Buf b;
    buf_init(&b);
    buf_printf(&b, "%s/%d.png", dir, n);
    free(dir);
    return buf_detach(&b);
}

int keed_cache_has_image(const char *home, const char *id, int n) {
    char *p = keed_cache_image_path(home, id, n);
    int ok = p && file_exists(p);
    free(p);
    return ok;
}

int keed_cache_save_image(const char *home, const char *id, int n, int w, int h, const char *data, size_t len) {
    char *p = keed_cache_image_path(home, id, n);
    if (!p) return -1;
    int iw = 0, ih = 0;
    if (keed_image_info((const unsigned char *)data, len, &iw, &ih) != 0 || iw != w || ih != h) {
        free(p);
        return -1;
    }
    char *dir = image_dir(home, id);
    int rc = mkdir_p(dir);
    free(dir);
    if (rc == 0) rc = write_file_atomic(p, data, len);
    free(p);
    return rc;
}

int keed_cache_missing_images(const char *home, const char *id, KeedImage *out, int cap) {
    size_t len = 0;
    char *body = keed_cache_load_article(home, id, &len);
    if (!body) return 0;
    Item it;
    memset(&it, 0, sizeof(it));
    it.kind = (char *)"keed";
    it.id = (char *)id;
    Doc doc;
    char *err = NULL;
    int k = 0;
    if (text_parse_keed_article(body, len, &it, &doc, &err) == 0) {
        KeedImage all[KEED_IMAGE_MAX];
        int na = keed_image_collect(doc.paras, doc.nparas, all, KEED_IMAGE_MAX);
        for (int i = 0; i < na && k < cap; i++)
            if (!keed_cache_has_image(home, id, all[i].n)) out[k++] = all[i];
        doc_free(&doc);
    }
    free(err);
    free(body);
    return k;
}
