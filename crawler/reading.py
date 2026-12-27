"""精读处理：issue → 全文 JSON（docs/a/<id>.json）→ 待读 / 已读列表（docs/reading.json、done.json / reading.html）。

入口：
    handle_issue(data_dir, cfg, number, gh=..., getter=..., page_getter=..., repo=...)
        # issues 事件（opened / closed / reopened）或手动重试；repo 不为空时推送 data 分支（publish）
    rebuild_reading(data_dir, cfg, gh=...)                    # 只重建待读 / 已读列表（workflow_dispatch）

只处理 owner 创建、标题以 `read:` 开头的 issue（工作流 if 条件里也检查一次）。
全文来源：文章所在 feed 自带的 content:encoded（纯文本超过 500 字才用）→ issue 正文里补的地址 →
文章原网页（trafilatura 提取；微信域名跳过）→ 都失败时在 issue 下回复原因和补地址重试的方法，issue 保持打开。
正文里的图片（票 13）按出现顺序下载、转成灰度 PNG 存到 docs/a/<id>/<N>.png，段落里写 `[图:N WxH]`，
全文 JSON 加 images 字段；下载或转换失败的保留 `[图]`。每篇最多 20 张。
"""
from __future__ import annotations

import html
import os
import random
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .fetch import IMAGE_MAX_BYTES, Getter, ImageGetter, http_get, http_get_image, http_get_page, parse_feed
from .images import ImageError, to_png
from .paras import (IMAGE_MAX_COUNT, IMG, IMG_MARK, TOO_MANY_IMAGES, ImageRef, html_to_paras, img_placeholder,
                    is_tiny)
from .site import SCHEMA_VERSION, dump_json, html_page, load_json
from .util import clip, html_to_text, make_id, normalize_url, now_local, tz

READ_PREFIX = "read:"
FULLTEXT_MIN_CHARS = 500   # feed 自带正文的纯文本超过这个长度才算全文
PAGE_MIN_CHARS = 200       # 原网页提取出的正文少于这个长度视为失败（挑战页、登录页等）
WECHAT_HOSTS = ("mp.weixin.qq.com", "weixin.qq.com")
_ID_RE = re.compile(r"^read:\s*([0-9a-f]{12})(?![0-9a-f])")


# ---------------------------------------------------------------- GitHub 客户端

class GitHubClient:
    """GitHub REST API 的最小封装（requests）。token 来自环境变量 GITHUB_TOKEN。"""

    API = "https://api.github.com"

    def __init__(self, repo: str, token: str, session: requests.Session | None = None):
        self.repo = repo
        self.s = session or requests.Session()
        self.s.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "keed-reading",
        })

    @classmethod
    def from_env(cls, repo: str) -> "GitHubClient":
        token = os.environ.get("GITHUB_TOKEN", "")
        if not token:
            raise SystemExit("缺少环境变量 GITHUB_TOKEN")
        return cls(repo, token)

    def _req(self, method: str, path: str, **kw):
        r = self.s.request(method, f"{self.API}/repos/{self.repo}{path}", timeout=20, **kw)
        r.raise_for_status()
        return r

    def get_issue(self, number: int) -> dict:
        return self._req("GET", f"/issues/{number}").json()

    def list_open_read_issues(self, creator: str) -> list[dict]:
        """creator 创建的、打开的、标题以 read: 开头的 issue（不含 PR），按创建时间倒序。"""
        return self._list_read_issues("open", creator)

    def list_closed_read_issues(self, creator: str) -> list[dict]:
        """creator 创建的、已关闭的、标题以 read: 开头的 issue（不含 PR），按创建时间倒序（不是关闭时间）。"""
        return self._list_read_issues("closed", creator)

    def _list_read_issues(self, state: str, creator: str) -> list[dict]:
        """GET /repos/{repo}/issues?state=..&creator=..，每页 100 条翻到最后一页；接口会混入 PR，这里排除。"""
        out: list[dict] = []
        page = 1
        while True:
            batch = self._req("GET", "/issues", params={
                "state": state, "creator": creator, "per_page": 100, "page": page,
                "sort": "created", "direction": "desc",
            }).json()
            for it in batch:
                if "pull_request" in it:
                    continue
                if (it.get("title") or "").startswith(READ_PREFIX):
                    out.append(it)
            if len(batch) < 100:
                return out
            page += 1

    def set_title(self, number: int, title: str) -> None:
        self._req("PATCH", f"/issues/{number}", json={"title": title})

    def comment(self, number: int, body: str) -> None:
        self._req("POST", f"/issues/{number}/comments", json={"body": body})


# ---------------------------------------------------------------- 入口

def is_read_issue(issue: dict, owner: str) -> bool:
    login = ((issue.get("user") or {}).get("login") or "")
    return (bool(owner) and login == owner and "pull_request" not in issue
            and (issue.get("title") or "").startswith(READ_PREFIX))


def parse_issue_id(title: str) -> str | None:
    m = _ID_RE.match(title or "")
    return m.group(1) if m else None


def handle_issue(data_dir: Path, cfg: dict, number: int, gh=None, getter: Getter = http_get,
                 page_getter: Getter = http_get_page, now=None, repo=None,
                 image_getter: ImageGetter | None = None) -> int:
    """处理一个 issue 事件。repo（GitRepo 或同接口的对象）不为空时，处理完把 data 分支推送上去（见 publish）。
    image_getter 是图片下载函数（签名同 fetch.http_get_image），默认真实下载。"""
    image_getter = image_getter or http_get_image   # 运行时取默认值（测试里统一替换成不联网的假实现）
    data_dir = Path(data_dir)
    gh = gh or GitHubClient.from_env(cfg["repo"])
    now = now or now_local(cfg["timezone_offset"])
    iss = gh.get_issue(number)
    if not is_read_issue(iss, cfg.get("owner", "")):
        print(f"[i] #{number} 不是 owner 创建的 read: issue，忽略")
        return 0
    if iss.get("state") == "open":
        _mark(data_dir, cfg, iss, gh, getter, page_getter, image_getter)
    rebuild_reading(data_dir, cfg, gh=gh, now=now)
    if repo is not None:
        publish(data_dir, cfg, gh, repo, f"data: 精读 #{number}", now=now)
    return 0


PUBLISH_ATTEMPTS = 5


def publish(data_dir: Path, cfg: dict, gh, repo, message: str, now=None, attempts: int = PUBLISH_ATTEMPTS) -> None:
    """把本次运行写的文件推送到 data 分支。

    精读运行按 issue 各自一个并发组，可能和别的精读运行、每日抓取同时写 data 分支。每次尝试：
    拉取并 rebase 到远端最新版本 → 在 rebase 后的内容上，用 GitHub API 的打开 issue 和分支上现有的全文文件
    重新生成 reading.json / done.json / reading.html → 提交 → 推送；远端在这期间又前进了就重来，最多 attempts 次。
    待读列表永远不取本次运行的局部结果，所以无论运行之间怎样交错，最后一次成功推送的列表都是完整的。
    """
    repo.save(message)
    for attempt in range(1, attempts + 1):
        repo.sync()
        rebuild_reading(data_dir, cfg, gh=gh, now=now)
        repo.save(message)
        if repo.push():
            print(f"[+] 已推送 data 分支（第 {attempt} 次尝试）")
            return
        print(f"[!] 推送被拒绝（远端有新提交），第 {attempt} 次，稍后重试")
        if attempt < attempts:
            repo.wait(attempt)
    raise RuntimeError(f"推送 data 分支失败：重试 {attempts} 次后远端仍在变化")


class GitRepo:
    """data 分支检出目录的 git 操作（publish 用）。推送凭据来自 actions/checkout 写入的配置。"""

    def __init__(self, path: Path, remote: str = "origin", branch: str = "data"):
        self.path, self.remote, self.branch = Path(path), remote, branch
        self._msg = "data: 更新"

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        r = subprocess.run(["git", *args], cwd=self.path, capture_output=True, text=True)
        if check and r.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} 失败：{r.stderr.strip()[:500]}")
        return r

    def save(self, message: str) -> None:
        self._msg = message
        self._git("add", "-A")
        if self._git("diff", "--cached", "--quiet", check=False).returncode != 0:
            self._git("commit", "-q", "-m", message)

    def sync(self) -> None:
        upstream = f"{self.remote}/{self.branch}"
        self._git("fetch", "-q", self.remote, f"+refs/heads/{self.branch}:refs/remotes/{upstream}")
        base = self._git("merge-base", "HEAD", upstream).stdout.strip()
        if int(self._git("rev-list", "--count", f"{base}..HEAD").stdout.strip() or 0) > 1:
            # 之前的尝试留下了多个本地提交：压成一个再 rebase
            self._git("reset", "-q", "--soft", base)
            self._git("commit", "-q", "-m", self._msg)
        # -X theirs：rebase 里 theirs 指正在重放的本地提交。只可能在 reading.json / done.json / reading.html 上冲突，
        # 反正马上会在 rebase 后的内容上重新生成，所以取哪一边都无所谓，只要不中断。
        r = self._git("rebase", "-q", "-X", "theirs", upstream, check=False)
        if r.returncode != 0:
            self._git("rebase", "--abort", check=False)
            raise RuntimeError(f"rebase 失败：{r.stderr.strip()[:500]}")

    def push(self) -> bool:
        r = self._git("push", "-q", self.remote, f"HEAD:refs/heads/{self.branch}", check=False)
        if r.returncode != 0:
            print(f"[!] git push：{r.stderr.strip()[:300]}")
        return r.returncode == 0

    def wait(self, attempt: int) -> None:
        time.sleep(attempt * 3 + random.uniform(0, 2))


def rebuild_reading(data_dir: Path, cfg: dict, gh=None, now=None) -> dict:
    """重建待读列表 reading.json、已读列表 done.json 和精读网页 reading.html（三者总是一起生成）。
    待读 = 打开的 read issue；已读 = 已关闭的 read issue，按关闭时间从新到旧。两者都只收全文文件已存在的，
    同一篇只出现一次：有打开的 issue 就算待读，否则取最近关闭的那个 issue 算已读。返回待读列表。"""
    docs = Path(data_dir) / "docs"
    gh = gh or GitHubClient.from_env(cfg["repo"])
    now = now or now_local(cfg["timezone_offset"])
    off = cfg["timezone_offset"]
    owner = cfg.get("owner", "")
    updated = now.strftime("%Y-%m-%d %H:%M")

    def entry(iss: dict, aid: str, art: dict) -> dict:
        return {"id": aid, "title": art.get("title", ""), "source": art.get("source", ""),
                "time": art.get("time", ""), "url": art.get("url", ""),
                "issue": int(iss["number"]), "marked": _fmt_iso(iss.get("created_at") or "", off)}

    seen: set[str] = set()

    def collect(issues: list[dict]) -> list[tuple[dict, str, dict]]:
        out = []
        for iss in issues:
            aid = parse_issue_id(iss.get("title", ""))
            if not aid or aid in seen:
                continue
            art = load_json(docs / "a" / f"{aid}.json")
            if not art:  # 还没有全文（抓取失败等），不进列表
                continue
            seen.add(aid)
            out.append((iss, aid, art))
        return out

    opened = [i for i in gh.list_open_read_issues(owner) if i.get("state") == "open" and is_read_issue(i, owner)]
    items = [entry(*x) for x in collect(sorted(opened, key=lambda i: -int(i["number"])))]
    closed = [i for i in gh.list_closed_read_issues(owner) if i.get("state") == "closed" and is_read_issue(i, owner)]
    # 关闭时间新→旧（ISO 8601 UTC 字符串可以直接比较）；同一时间按编号大的在前
    closed.sort(key=lambda i: (i.get("closed_at") or "", int(i["number"])), reverse=True)
    done = [{**entry(iss, aid, art), "closed": _fmt_iso(iss.get("closed_at") or "", off)}
            for iss, aid, art in collect(closed)]

    obj = {"v": SCHEMA_VERSION, "updated": updated, "items": items}
    done_obj = {"v": SCHEMA_VERSION, "updated": updated, "items": done}
    dump_json(docs / "reading.json", obj)
    dump_json(docs / "done.json", done_obj)
    _write_reading_html(docs, obj, done_obj, cfg)
    print(f"[+] reading.json：{len(items)} 篇待读；done.json：{len(done)} 篇已读")
    return obj


# ---------------------------------------------------------------- 打开 issue：抓全文

def _mark(data_dir: Path, cfg: dict, iss: dict, gh, getter: Getter, page_getter: Getter,
          image_getter: ImageGetter) -> None:
    docs = data_dir / "docs"
    number = int(iss["number"])
    site = cfg.get("site_url", "").rstrip("/")
    aid = parse_issue_id(iss.get("title", ""))
    if not aid:
        gh.comment(number, "⚠️ 标题里没有找到文章 ID，标题应为 `read: <12 位 ID>`（从每日列表的 📖 链接打开即可）。")
        return
    art_path = docs / "a" / f"{aid}.json"
    art = load_json(art_path)
    if art:  # 重新打开 / 重复触发：全文已存在，只回到待读列表
        _complete_title(gh, iss, aid, art.get("title", ""))
        return

    item = find_item(docs, aid)
    body_url = issue_body_url(iss.get("body") or "")
    tried: list[str] = []
    paras: list[str] = []
    how = ""
    page_meta: dict = {}

    # 1) feed 自带全文（纯文本超过 500 字才算）
    if item:
        entry, feed_err = _find_entry(item, cfg, getter)
        content = entry.content_html if entry else ""
        if len(html_to_text(content)) > FULLTEXT_MIN_CHARS:
            paras = html_to_paras(content, base_url=entry.link or item.get("url", ""))
            how = "feed 自带全文"
        elif feed_err:
            tried.append(f"feed：抓取失败（{feed_err}）")
        elif not entry:
            tried.append("feed：里面已经没有这篇文章")
        else:
            tried.append("feed：只有摘要，没有全文")
    else:
        tried.append(f"列表：最近 30 天的列表里找不到文章 {aid}")

    # 2) 原网页：issue 正文里补的地址优先，然后是文章原地址；微信域名跳过
    if not paras:
        candidates = []
        if body_url:
            candidates.append(("issue 正文里的地址", body_url))
        if item and item.get("url") and item["url"] != body_url:
            candidates.append(("原网页", item["url"]))
        if not candidates:
            tried.append("原网页：没有可用的地址（issue 正文里也没有）")
        for label, url in candidates:
            paras, page_meta, err = _from_page(url, cfg, page_getter)
            if paras:
                how = "原网页" if label == "原网页" else f"{label}（`{url.replace('`', '')}`）"
                break
            tried.append(f"{label}：{err}")

    if not paras:
        gh.comment(number, _failure_comment(number, tried))
        return

    if item:
        meta = {k: item.get(k, "") for k in ("title", "source", "time", "url", "abstract")}
    else:  # 列表里没有：用 issue 正文里的地址和网页元数据
        meta = {"title": page_meta.get("title", ""), "source": page_meta.get("source", ""),
                "time": page_meta.get("time", ""), "url": body_url,
                "abstract": clip(next((p for p in paras if isinstance(p, str)), ""), 160)}
    if meta["title"] and paras[0] == f"■ {meta['title']}":  # 正文开头重复的大标题
        paras = paras[1:] or paras
    paras, images, img_report = _save_images(paras, docs / "a" / aid, meta["url"], cfg, image_getter)
    art = {"v": SCHEMA_VERSION, "id": aid, **{k: meta[k] for k in ("title", "source", "time", "url", "abstract")}}
    if item and item.get("feed"):   # 来源 feed（订阅源页统计精读次数用；只靠 issue 正文地址抓到的文章没有）
        art["feed"] = item["feed"]
    art["paras"] = paras
    if images:
        art["images"] = images
    art_path.parent.mkdir(parents=True, exist_ok=True)
    dump_json(art_path, art)
    _complete_title(gh, iss, aid, art["title"])
    # 评论里不放文章标题等外部文本，避免 feed 里的 @提及 之类被 GitHub 解析
    gh.comment(number, f"✅ 已抓取全文（来源：{how}，{len(paras)} 段）。\n\n"
                       f"- {_images_line(images, img_report)}\n"
                       f"- 全文：{site}/a/{aid}.json\n- 待读列表：{site}/reading.html\n\n"
                       "关闭这个 issue 即视为读完，文章会从待读移到已读（全文保留）。")


WECHAT_REFERER = "https://mp.weixin.qq.com/"
_WECHAT_IMG_HOSTS = ("qpic.cn", "qlogo.cn")   # mmbiz.qpic.cn、mmecoa.qpic.cn、wx.qlogo.cn 等


def _image_headers(url: str, article_url: str) -> dict:
    """公众号图床要求 Referer 是 mp.weixin.qq.com，否则返回"此图片来自微信公众平台"的占位图；
    其他图片带文章地址作 Referer（和浏览器一致，减少防盗链拦截）。"""
    host = (urlsplit(url).hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in _WECHAT_IMG_HOSTS) or is_wechat(article_url):
        return {"Referer": WECHAT_REFERER}
    return {"Referer": article_url} if article_url.startswith(("http://", "https://")) else {}


def _fetch_image(url: str, article_url: str, cfg: dict, image_getter: ImageGetter):
    """下载并转换一张图。返回 ("ok", (png, w, h)) / ("skip", None) / ("fail", 原因)。"""
    try:
        ctype, raw = image_getter(url, cfg, _image_headers(url, article_url), IMAGE_MAX_BYTES)
    except requests.HTTPError as e:
        code = getattr(getattr(e, "response", None), "status_code", None)
        return "fail", f"HTTP {code}" if code else clip(str(e).split(" for url")[0], 80)
    except Exception as e:  # noqa: BLE001  超时、连接失败等
        return "fail", type(e).__name__
    ctype = (ctype or "").split(";")[0].strip().lower()
    if "svg" in ctype:
        return "skip", None            # SVG（地址没有 .svg 后缀、下载后才知道）
    if not ctype.startswith("image/"):
        return "fail", f"Content-Type 不是图片（{clip(ctype, 40) or '空'}）"
    if len(raw) > IMAGE_MAX_BYTES:
        return "fail", f"原图超过 {IMAGE_MAX_BYTES // (1024 * 1024)}MB"
    try:
        data, w, h = to_png(raw)
    except ImageError as e:
        return "fail", str(e)
    if is_tiny(w, h):
        return "skip", None            # 图标、表情、装饰线
    return "ok", (data, w, h)


def _save_images(paras: "list[str | ImageRef]", img_dir: Path, article_url: str, cfg: dict, image_getter: ImageGetter):
    """按出现顺序下载图片段落（ImageRef），转成灰度 PNG 存到 img_dir/<N>.png。
    成功的段落换成 `[图:N WxH]`（N 按成功的顺序从 1 编号），失败的保留 `[图]`，跳过的（SVG、小图）删掉。
    每篇最多保存 IMAGE_MAX_COUNT 张。返回 (段落, images, {"failed": 失败原因列表, "overflow": 超出上限的张数})。"""
    out: list[str] = []
    images: list[dict] = []
    failed: list[str] = []
    overflow = 0
    for p in paras:
        if not isinstance(p, ImageRef):
            out.append(p)
            continue
        if len(images) >= IMAGE_MAX_COUNT:   # 超出上限：不下载，保留 [图]，第一张后面说明一次
            out.append(IMG)
            if not overflow:
                out.append(TOO_MANY_IMAGES)
            overflow += 1
            continue
        status, res = _fetch_image(p.url, article_url, cfg, image_getter)
        if status == "skip":
            continue
        if status == "fail":
            failed.append(res)
            out.append(IMG)
            continue
        data, w, h = res
        n = len(images) + 1
        img_dir.mkdir(parents=True, exist_ok=True)
        (img_dir / f"{n}.png").write_bytes(data)
        images.append({"n": n, "w": w, "h": h})
        out.append(img_placeholder(n, w, h))
    return out, images, {"failed": failed, "overflow": overflow}


def _images_line(images: list[dict], report: dict) -> str:
    failed = report["failed"]
    line = f"图片保存 {len(images)} 张、失败 {len(failed)} 张"
    if failed:
        shown = "；".join(failed[:5])
        line += f"（`{shown.replace('`', '')}`{' 等' if len(failed) > 5 else ''}）"
    if report["overflow"]:
        line += f"；另有 {report['overflow']} 张超过每篇 {IMAGE_MAX_COUNT} 张的上限没有保存（图片过多，见原文）"
    return line


_URL_RE = re.compile(r"https?://[^\s<>()\[\]`\"']+")


def issue_body_url(body: str) -> str:
    """issue 正文里的第一个 http(s) 地址（用户补的可读地址）。"""
    m = _URL_RE.search(body or "")
    return m.group(0).rstrip(".,;:!?，。；：") if m else ""


def is_wechat(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host in WECHAT_HOSTS or host.endswith(".weixin.qq.com")


def _from_page(url: str, cfg: dict, page_getter: Getter) -> tuple[list[str], dict, str]:
    """抓原网页并用 trafilatura 提取正文。返回 (段落, 网页元数据, 失败原因)。"""
    if is_wechat(url):
        return [], {}, "微信文章不抓原网页（容易触发验证）"
    try:
        raw = page_getter(url, cfg)
    except Exception as e:  # noqa: BLE001
        return [], {}, clip(f"抓取失败（{type(e).__name__}: {e}）", 200)
    paras, meta = extract_page(raw, url)
    if sum(len(p) for p in paras if isinstance(p, str)) < PAGE_MIN_CHARS:
        return [], {}, "网页里没有提取到正文（可能需要登录、被反爬拦截或正文由脚本加载）"
    return paras, meta, ""


def extract_page(raw: bytes, url: str = "") -> tuple[list[str], dict]:
    """trafilatura 提取正文（保留格式、表格、图片）→ 段落；同时返回标题、站点名、日期。"""
    import trafilatura

    out = trafilatura.extract(raw, url=url or None, output_format="html", include_formatting=True,
                              include_tables=True, include_images=True, include_links=False,
                              include_comments=False)
    paras = html_to_paras(out or "", base_url=url)
    meta: dict = {}
    try:
        md = trafilatura.extract_metadata(raw, default_url=url or None)
    except Exception:  # noqa: BLE001
        md = None
    if md is not None:
        meta["title"] = clip((md.title or "").strip(), 300)
        meta["source"] = (md.sitename or "").strip() or (urlsplit(url).hostname or "")
        if md.date and re.match(r"\d{4}-\d{2}-\d{2}", md.date):
            meta["time"] = md.date[5:10]
    return paras, meta


def _failure_comment(number: int, tried: list[str]) -> str:
    lines = "\n".join(f"- `{t.replace('`', '')}`" for t in tried)
    return (
        "⚠️ 没有生成全文，这篇文章暂时不会进入待读列表（issue 保持打开）。\n\n"
        f"尝试过：\n{lines}\n\n"
        "**怎样补地址重试**：编辑这个 issue 的正文，贴一个能直接看到正文的地址（`http://` 或 `https://` 开头，"
        "例如转载页、archive.org 快照；微信文章请找非微信的转载），然后：\n"
        "1. 关闭再重新打开这个 issue；或者\n"
        f"2. 到 Actions → reading → Run workflow，在「issue 编号」里填 `{number}` 手动重试。"
    )


def _complete_title(gh, iss: dict, aid: str, title: str) -> None:
    want = f"{READ_PREFIX} {aid} {clip(title, 200)}".strip()
    if title and iss.get("title") != want:
        gh.set_title(int(iss["number"]), want)


def find_item(docs: Path, aid: str) -> dict | None:
    """在最近 30 天的每日列表（docs/feed/*.json，新→旧）里找文章。"""
    for p in sorted((docs / "feed").glob("*.json"), reverse=True):
        for it in (load_json(p, {}) or {}).get("items", []):
            if it.get("id") == aid:
                return it
    return None


def _find_entry(item: dict, cfg: dict, getter: Getter):
    """重新抓文章所在的 feed，按 ID（规范化 URL）找到对应条目。返回 (entry 或 None, 错误信息)。"""
    feed = item.get("feed")
    if not feed:
        return None, "列表里没有 feed 地址"
    try:
        _, entries = parse_feed(getter(feed, cfg), sanitize=False)   # 保留图片的 data-src / srcset
    except Exception as e:  # noqa: BLE001
        return None, clip(f"{type(e).__name__}: {e}", 160)
    want = normalize_url(item.get("url", ""))
    for e in entries:
        if make_id(e.link) == item["id"] or normalize_url(e.link) == want:
            return e, ""
    return None, ""


def _fmt_iso(s: str, off: int) -> str:
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return dt.astimezone(tz(off)).strftime("%m-%d %H:%M")


# ---------------------------------------------------------------- 精读网页

def _paras_html(paras: list[str], aid: str = "") -> str:
    out: list[str] = []
    code: list[str] = []
    for p in paras:
        if p.startswith("    "):
            code.append(p[4:])
            continue
        if code:
            out.append("<pre>" + html.escape("\n".join(code)) + "</pre>")
            code = []
        if p.startswith("■ "):
            out.append(f"<h3>{html.escape(p[2:])}</h3>")
        elif p.startswith("• "):
            out.append(f'<p class="li">• {html.escape(p[2:])}</p>')
        elif p.startswith("> "):
            out.append(f"<blockquote>{html.escape(p[2:])}</blockquote>")
        elif p == IMG:
            out.append(f'<p class="sub">{IMG}</p>')
        elif aid and (m := IMG_MARK.match(p)):
            n, w, h = m.groups()
            out.append(f'<p><img src="a/{aid}/{n}.png" width="{w}" height="{h}" alt="图 {n}" loading="lazy" '
                       'style="max-width:100%;height:auto"></p>')
        else:
            out.append(f"<p>{html.escape(p)}</p>")
    if code:
        out.append("<pre>" + html.escape("\n".join(code)) + "</pre>")
    return "".join(out)


def _reading_li(docs: Path, it: dict, repo: str, extra: str = "") -> str:
    art = load_json(docs / "a" / f"{it['id']}.json", {}) or {}
    meta = " · ".join(x for x in (it["source"], it["time"], f"标记于 {it['marked']}", extra) if x)
    issue_url = f"https://github.com/{repo}/issues/{it['issue']}"
    return (
        f'<li><a href="{html.escape(it["url"])}" target="_blank" rel="noopener">{html.escape(it["title"])}</a>'
        f'<div class="m">{html.escape(meta)} · <a href="{html.escape(issue_url)}">#{it["issue"]}</a> · '
        f'<a href="a/{it["id"]}.json">全文 JSON</a></div>'
        f'<details><summary class="sub">阅读全文</summary>{_paras_html(art.get("paras", []), it["id"])}</details></li>'
    )


def _write_reading_html(docs: Path, obj: dict, done_obj: dict, cfg: dict) -> None:
    """精读页：「待读 / 已读」两栏（两个 section，顶部是跳到各栏的标签）。已读栏多显示关闭时间。"""
    repo = cfg.get("repo", "")
    todo, done = obj["items"], done_obj["items"]
    parts = [
        '<nav class="sub"><a href="index.html">← 首页</a></nav>',
        "<h1>keed · 精读</h1>",
        f'<div class="sub">更新于 {html.escape(obj["updated"])} · 关闭对应 issue 即视为读完，'
        "重新打开即回到待读</div>",
        f'<nav class="tabs"><a href="#todo">待读 ({len(todo)})</a><a href="#done">已读 ({len(done)})</a></nav>',
        '<section id="todo">',
        f'<h2>待读 <span class="sub">({len(todo)})</span></h2>',
    ]
    if todo:
        parts.append("<ul>" + "".join(_reading_li(docs, it, repo) for it in todo) + "</ul>")
    else:
        parts.append('<p class="sub">暂无待读文章。</p>')
    parts += ["</section>", '<section id="done">', f'<h2>已读 <span class="sub">({len(done)})</span></h2>']
    if done:
        parts.append("<ul>" + "".join(_reading_li(docs, it, repo, f"关闭于 {it['closed']}") for it in done) + "</ul>")
    else:
        parts.append('<p class="sub">还没有读完的文章。</p>')
    parts.append("</section>")
    (docs / "reading.html").write_text(html_page("keed · 精读", "".join(parts)), encoding="utf-8")
