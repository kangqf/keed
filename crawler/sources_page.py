"""订阅源管理页（票 18）：docs/sources.json + docs/sources.html。

列出全部 OPML 里的订阅源（包括被屏蔽的），带近 7 天篇数、精读次数、最近一次抓取状态和屏蔽状态。
屏蔽列表文件（票 17 约定，机器维护）：config/blocked_feeds.txt、config/blocked_groups.txt，每行一条，
`#` 后面是注释，行尾 `# #<issue>` 表示是哪个 issue 屏蔽的；文件不存在当作空列表。
keed.yml 的 exclude_groups（只按分组名，不分合集）、exclude_feeds（URL 子串）也算屏蔽，issue 为 null。
这里只读 OPML 和屏蔽列表，不改它们；去重规则与 sources.load_feeds 一致（被屏蔽的不占位，规范化 URL 相同的取先出现的）。
"""
from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

from .fetch import FeedResult
from .site import SCHEMA_VERSION, dump_json, feed_issue_base, html_page, load_json
from .sources import parse_opml
from .util import normalize_url

BLOCKED_FEEDS_FILE = "config/blocked_feeds.txt"
BLOCKED_GROUPS_FILE = "config/blocked_groups.txt"
WEEK_FILES = 7    # 近 7 天 = 最近 7 份 docs/feed/<日期>.json（含今天）
READ_LOOKUP_DAYS = 30
BATCH = 100       # 页面每批渲染多少行（1600 个源在手机上也不卡）


def read_block_list(path: Path) -> list[tuple[str, int | None]]:
    """[(值, issue 编号或 None)]。`#` 开头的整行、空行跳过；值后面空白 + `#` 起是注释，注释里第一个 `#数字` 是 issue。"""
    out = []
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return out
    for line in lines:
        m = re.match(r"^(.*?)(?:(?:^|\s)#(.*))?$", line)
        value = m.group(1).strip()
        if not value:
            continue
        issue = re.search(r"#(\d+)", m.group(2) or "")
        out.append((value, int(issue.group(1)) if issue else None))
    return out


def _pins(text: str) -> dict[str, str]:
    """OPML 里 outline 的 keedCategory 属性（票 17 固定分类）：{规范化 URL: 分类 id}。"""
    pins = {}
    for node in ET.fromstring(text.lstrip("\ufeff").encode("utf-8")).iter("outline"):
        url = (node.get("xmlUrl") or node.get("xmlurl") or "").strip()
        if url and node.get("keedCategory"):
            pins[normalize_url(url)] = node.get("keedCategory").strip()
    return pins


def _feed_counts(docs: Path, today: date) -> tuple[dict[str, int], dict[str, str], str]:
    """返回 (近 7 天每个 feed 的篇数, 30 天内 id → feed, 近 7 天的起始日期)。feed 都按规范化 URL。"""
    files = sorted((docs / "feed").glob("*.json"))
    cutoff = (today - timedelta(days=READ_LOOKUP_DAYS)).isoformat()
    week_files = files[-WEEK_FILES:]
    week: dict[str, int] = {}
    id_feed: dict[str, str] = {}
    for p in files:
        if p.stem < cutoff:
            continue
        for it in (load_json(p, {}) or {}).get("items", []):
            key = normalize_url(it.get("feed") or "")
            if not key:
                continue
            id_feed.setdefault(it.get("id", ""), key)
            if p in week_files:
                week[key] = week.get(key, 0) + 1
    return week, id_feed, (week_files[0].stem if week_files else today.isoformat())


def _read_counts(docs: Path, id_feed: dict[str, str]) -> dict[str, int]:
    """待读 + 已读里每个 feed 的篇数：id 先在 30 天内的列表里查，查不到再看全文 JSON 的 feed 字段。"""
    ids = []
    for name in ("reading.json", "done.json"):
        ids += [it.get("id", "") for it in (load_json(docs / name, {}) or {}).get("items", [])]
    counts: dict[str, int] = {}
    for aid in dict.fromkeys(i for i in ids if i):
        feed = id_feed.get(aid)
        if not feed and re.fullmatch(r"[0-9a-f]{12}", aid):
            feed = normalize_url((load_json(docs / "a" / f"{aid}.json", {}) or {}).get("feed") or "")
        if feed:
            counts[feed] = counts.get(feed, 0) + 1
    return counts


def build_sources(docs: Path, cfg: dict, results: list[FeedResult], today: date, updated: str) -> dict:
    root = Path(cfg["_root"])
    blocked_feeds = {normalize_url(v): n for v, n in read_block_list(root / BLOCKED_FEEDS_FILE)}
    blocked_groups = {}
    for v, n in read_block_list(root / BLOCKED_GROUPS_FILE):
        coll, _, grp = v.partition("/")
        blocked_groups[(coll.strip().lower(), grp.strip().lower())] = n
    cfg_groups = {x.lower() for x in cfg.get("exclude_groups", [])}
    cfg_feeds = [x.lower() for x in cfg.get("exclude_feeds", [])]
    status = {normalize_url(r.feed.url): ("ok" if r.ok else (r.error or "失败")) for r in results}
    week, id_feed, week_from = _feed_counts(docs, today)
    reads = _read_counts(docs, id_feed)

    def block_of(f) -> dict | None:
        key = normalize_url(f.url)
        if key in blocked_feeds:
            return {"by": "feed", "issue": blocked_feeds[key]}
        if any(x in f.url.lower() for x in cfg_feeds):
            return {"by": "feed", "issue": None}
        gk = (f.collection.lower(), f.group.lower())
        if f.group and gk in blocked_groups:
            return {"by": "group", "issue": blocked_groups[gk]}
        if f.group.lower() in cfg_groups:
            return {"by": "group", "issue": None}
        return None

    # 和 load_feeds 一样：没被屏蔽的先占位；只有屏蔽状态的 URL 才用它第一次出现的位置
    picked: dict[str, tuple[int, object, dict | None, str]] = {}
    order = 0
    for src in cfg.get("sources", []):
        if src.get("enabled", True) is False:
            continue
        path = root / src["file"]
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            feeds, pins = parse_opml(text, src["name"]), _pins(text)
        except (FileNotFoundError, ET.ParseError):
            continue   # load_feeds 已经打印过原因
        for f in feeds:
            key = normalize_url(f.url)
            blk = block_of(f)
            prev = picked.get(key)
            if prev is None or (prev[2] is not None and blk is None):
                picked[key] = (order, f, blk, pins.get(key, ""))
            order += 1

    # 同一合集同一分组排在一起（按第一次出现的顺序），方便页面画分组标题
    rows = sorted(picked.items(), key=lambda kv: kv[1][0])
    group_pos: dict[tuple[str, str], int] = {}
    for _, (_, f, _, _) in rows:
        group_pos.setdefault((f.collection, f.group), len(group_pos))
    rows.sort(key=lambda kv: group_pos[(kv[1][1].collection, kv[1][1].group)])

    out_feeds, groups = [], {}
    for key, (_, f, blk, pin) in rows:
        e = {"url": f.url, "title": f.title, "collection": f.collection, "group": f.group}
        if pin:
            e["pin"] = pin
        e.update({"week": week.get(key, 0), "read": reads.get(key, 0), "status": status.get(key), "blocked": blk})
        out_feeds.append(e)
        if blk and blk["by"] == "group":
            gk = (f.collection, f.group)
            groups.setdefault(gk, {"collection": f.collection, "group": f.group, "issue": blk["issue"], "feeds": 0})
            groups[gk]["feeds"] += 1
    return {"v": SCHEMA_VERSION, "updated": updated, "week_from": week_from, "feeds": out_feeds,
            "blocked_groups": list(groups.values())}


def write_sources(docs: Path, cfg: dict, results: list[FeedResult], today: date, updated: str) -> dict:
    obj = build_sources(docs, cfg, results, today, updated)
    dump_json(docs / "sources.json", obj)
    _write_sources_html(docs, cfg)
    return obj


def _js(v) -> str:
    return json.dumps(v, ensure_ascii=False).replace("<", "\\u003c")


# 页面脚本（ES5，不依赖库）。添加表单先绑定，sources.json 加载失败也能用。
# 主列表只放没被屏蔽的源：默认按分组（带分组标题和「屏蔽分组」），可按近 7 天篇数 / 精读次数 / 失败排序（相同的保持原顺序）；
# 每批渲染 BATCH 行，「显示更多」按钮（支持 IntersectionObserver 的浏览器滚到底自动加载）。
_SCRIPT = r"""(function(){
var BASE=__BASE__,ISSUES=__ISSUES__,CATS=__CATS__,BATCH=__BATCH__;
function $(id){return document.getElementById(id);}
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){
return {"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c];});}
function issueUrl(t){return BASE+encodeURIComponent(t);}
function link(u,t,cls){if(!/^https?:\/\//i.test(u))u="#";
return '<a'+(cls?' class="'+cls+'"':'')+' href="'+esc(u)+'" target="_blank" rel="noopener">'+t+'</a>';}
function by(issue){return issue?link(ISSUES+issue,"#"+issue):"配置文件";}
$("add").addEventListener("submit",function(e){
e.preventDefault();
var u=String($("addurl").value||"").replace(/^\s+|\s+$/g,""),c=$("addcat").value,m=$("addmsg");
if(!/^https?:\/\/\S+$/i.test(u)){m.textContent="请填写 http:// 或 https:// 开头的地址（RSS 地址或网站首页）。";return;}
var url=issueUrl("feed+: "+u+(c?" "+c:""));
window.open(url,"_blank");
m.innerHTML="已打开 GitHub 新建 issue，提交后由 Action 试抓并写入配置；没有打开就"+link(url,"点这里")+"。";});
var all=[],shown=[],n=0,grouped=true,last=null,gcount={},summary="";
function failed(f){return f.status!=null&&f.status!=="ok";}
function key(f,s){return s==="week"?f.week:s==="read"?f.read:(failed(f)?1:0);}
function gk(f){return f.collection+"\n"+f.group;}
function header(f){
var h='<li class="g"><b>'+esc(f.collection)+(f.group?" / "+esc(f.group):"（未分组）")+'</b> <span class="sub">('+gcount[gk(f)]+')</span>';
if(f.group)h+=" "+link(issueUrl("group-: "+f.collection+"/"+f.group),"屏蔽分组","act");
return h+"</li>";}
function status(f){
if(f.status==="ok")return "✓ 正常";
if(f.status==null)return "未抓取";
return '<span class="bad">✗ '+esc(f.status)+"</span>";}
function row(f){
var meta=(grouped?"":esc(f.collection+(f.group?" / "+f.group:""))+" · ")+"近 7 天 "+f.week+" 篇 · 精读 "+f.read+" · "+status(f);
return '<li data-url="'+esc(f.url)+'">'+link(f.url,esc(f.title||f.url))+
(f.pin?' <span class="sub">固定：'+esc(CATS[f.pin]||f.pin)+"</span>":"")+" "+
link(issueUrl("feed-: "+f.url),"屏蔽","act")+'<div class="m">'+esc(f.url)+'</div><div class="m">'+meta+"</div></li>";}
function more(){
var end=Math.min(n+BATCH,shown.length),h="";
for(;n<end;n++){var f=shown[n];if(grouped&&gk(f)!==last){last=gk(f);h+=header(f);}h+=row(f);}
$("list").insertAdjacentHTML("beforeend",h);
var left=shown.length-n,b=$("more");b.hidden=left<=0;b.textContent="显示更多（还有 "+left+" 个）";}
function render(){
var q=String($("q").value||"").replace(/^\s+|\s+$/g,"").toLowerCase(),s=$("sort").value;
var v=[];for(var i=0;i<all.length;i++){var f=all[i];
if(!f.blocked&&(!q||(f.title+" "+f.url).toLowerCase().indexOf(q)>=0))v.push([f,i]);}
if(s)v.sort(function(a,b){return (key(b[0],s)-key(a[0],s))||(a[1]-b[1]);});
shown=v.map(function(x){return x[0];});grouped=!s;n=0;last=null;$("list").innerHTML="";
if(q)$("msg").textContent="匹配 "+shown.length+" 个源";else $("msg").textContent=summary;
more();}
function blocked(d){
var h="",gs=d.blocked_groups||[];
for(var i=0;i<gs.length;i++){var g=gs[i];
h+="<li><b>"+esc(g.collection+" / "+g.group)+'</b> <span class="sub">（整组 '+g.feeds+" 个源）</span> · "+by(g.issue)+"</li>";}
for(i=0;i<all.length;i++){var f=all[i];if(!f.blocked||f.blocked.by!=="feed")continue;
h+="<li>"+link(f.url,esc(f.title||f.url))+" · "+by(f.blocked.issue)+'<div class="m">'+esc(f.url)+"</div></li>";}
$("blocked").innerHTML=h?"<ul>"+h+"</ul>":'<p class="sub">没有屏蔽的源或分组。</p>';}
$("more").addEventListener("click",more);
$("q").addEventListener("input",render);
$("sort").addEventListener("change",render);
if(typeof IntersectionObserver==="function"){
new IntersectionObserver(function(es){if(es[0].isIntersecting&&n<shown.length)more();}).observe($("more"));}
if(typeof fetch!=="function"){$("msg").textContent="浏览器不支持 fetch，无法加载订阅源列表。";return;}
fetch("sources.json",{cache:"no-store"}).then(function(r){if(!r.ok)throw new Error(r.status);return r.json();})
.then(function(d){all=d.feeds||[];gcount={};var nb=0;
for(var i=0;i<all.length;i++){var f=all[i];if(f.blocked){nb++;continue;}gcount[gk(f)]=(gcount[gk(f)]||0)+1;}
summary="共 "+all.length+" 个源（已屏蔽 "+nb+"）· 近 7 天从 "+d.week_from+" 起 · 更新于 "+d.updated;
render();blocked(d);})
.catch(function(){$("msg").textContent="订阅源列表加载失败，刷新重试。";});
})();"""


def _write_sources_html(docs: Path, cfg: dict) -> None:
    repo = cfg.get("repo", "")
    cats = [(c["id"], c["name"]) for c in cfg["categories"]]
    script = (_SCRIPT.replace("__BASE__", _js(feed_issue_base(repo)))
              .replace("__ISSUES__", _js(f"https://github.com/{repo}/issues/"))
              .replace("__CATS__", _js(dict(cats))).replace("__BATCH__", str(BATCH)))
    options = '<option value="">自动分类</option>' + "".join(
        f'<option value="{html.escape(i)}">{html.escape(n)}</option>' for i, n in cats)
    body = (
        '<nav class="sub"><a href="index.html">← 全部日期</a></nav>'
        "<h1>keed · 订阅源</h1>"
        '<form id="add" class="add"><h2>添加订阅源</h2>'
        '<input id="addurl" type="url" inputmode="url" placeholder="RSS 地址或网站首页" autocomplete="off">'
        f'<select id="addcat">{options}</select><button type="submit">添加</button>'
        '<p id="addmsg" class="sub">会打开 GitHub 新建 issue（标题 <code>feed+: 地址 [分类]</code>），'
        "提交后由 Action 试抓并写入配置，第二天抓取生效。</p></form>"
        "<noscript><p>这个页面需要 JavaScript：订阅源列表从 sources.json 加载，搜索、排序和按钮都由脚本生成。"
        "没有 JavaScript 时可以直接查看 sources.json，或在 GitHub 新建标题为 "
        "<code>feed+: 地址</code> / <code>feed-: 地址</code> / <code>group-: 合集/分组</code>、标签为 feed 的 issue。"
        "</p></noscript>"
        '<h2>全部订阅源</h2><div class="tools">'
        '<input id="q" type="search" placeholder="搜索源名或地址" autocomplete="off">'
        '<select id="sort"><option value="">按分组</option><option value="week">近 7 天篇数</option>'
        '<option value="read">精读次数</option><option value="fail">失败的在前</option></select></div>'
        '<p id="msg" class="sub">正在加载订阅源列表…</p>'
        '<ul id="list"></ul><button id="more" type="button" hidden>显示更多</button>'
        '<h2>已屏蔽</h2><div id="blocked" class="sub">（加载后显示）</div>'
        f"<script>{script}</script>"
    )
    style = ("<style>.add input,.tools input{width:100%;box-sizing:border-box;margin:4px 0;padding:8px;font-size:16px}"
             ".add select,.tools select,.add button,#more{font-size:16px;padding:6px 10px;margin:4px 6px 4px 0}"
             "#more{width:100%}li.g{border-bottom:none;padding-top:14px}.act{margin-left:8px;font-size:13px}"
             ".bad{color:#d70015}code{font-size:13px}</style>")
    page = html_page("keed · 订阅源", body).replace("</head>", style + "</head>", 1)
    (docs / "sources.html").write_text(page, encoding="utf-8")
