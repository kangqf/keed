# 17: 用 issue 命令管理订阅源

**What to build:** 用 issue 增删订阅源，用法和 📖 精读一致：owner 开一个带命令标题的 issue，Action 校验通过后改配置、提交到 main，并在评论里回复结果。第二天抓取时生效。

命令约定（票 18 的页面按钮会生成这些标题，两张票必须一致）：
- `feed+: <url> [分类id]`：添加订阅源。`<url>` 可以是 RSS 地址，也可以是网站首页（自动从 `<link rel="alternate" type="application/rss+xml|atom+xml">` 发现 RSS）。分类id 可选，取值是 config 里 categories 的 id（vuln/web/redteam/binary/mobile/threat/cloud/misc），填了就把这个源固定到该分类。
- `feed-: <url>`：屏蔽一个订阅源（按规范化 URL 精确匹配，不是子串）。
- `group-: <合集名>/<分组名>`：屏蔽整个 OPML 分组。
- 所有命令 issue 都打上 `feed` 标签。

存储（机器维护，和人工编辑的文件分开，避免改写 YAML 时把注释弄丢）：
- 添加：追加到 `config/rss/CustomRSS.opml`，outline 上加自定义属性 `keedCategory="<id>"` 来固定分类（读取 OPML 时支持这个属性，优先级高于分组映射和关键词规则），同时记录 `keedIssue="<编号>"`。
- 屏蔽：`config/blocked_feeds.txt` 和 `config/blocked_groups.txt`，每行一条，行尾用 `# #<issue>` 注明来源；加载时和 keed.yml 里的 exclude_feeds、exclude_groups 合并。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent（实现在 t/17-feed-commands，等编排者合并和真实 issue 验证）

- [x] 工作流：在 issue 被打开或重新打开时触发，也可以手动触发并填写 issue 编号。只处理 owner 创建、标题以 `feed+:` / `feed-:` / `group-:` 开头的 issue（工作流 `if` 和 Python 各检查一次）；只把 issue 编号传给 shell；并发组按 issue 区分；提交到 main 时用"拉取 → rebase → 重新应用 → 推送"的重试循环
- [x] `feed+`：先试抓。成功时回复源标题、最近 5 篇标题和每篇会被分到的类，再写入 CustomRSS，然后关闭 issue。以下情况只回复原因、不改配置、issue 保持打开：已经订阅过（任何合集里有同样的规范化 URL）、返回 HTML 而且发现不了 RSS、超时、解析失败、分类id 无效。如果该源之前被屏蔽过，添加时顺便解除屏蔽
- [x] `feed-` 和 `group-`：写入屏蔽列表，回复这个源或分组近 7 天被收录了多少篇（从 docs/feed 统计），然后关闭 issue。已经屏蔽过的回复"无需操作"并关闭
- [x] 撤销：对已经生效的命令 issue 重新打开 = 撤销（删掉对应的 OPML 行或屏蔽行），回复后再关闭。只撤销这个 issue 自己写入的那一条（按 keedIssue 或行尾的 #编号定位）
- [x] 读取 OPML 时支持 `keedCategory`；分类器尊重它；加载时合并屏蔽列表
- [x] 测试接缝：命令处理入口，GitHub 客户端和 HTTP 获取函数用假的注入，在临时仓库目录上断言文件改动和评论；覆盖每条命令的成功、失败、撤销，以及 RSS 自动发现
- [x] README 写明命令用法；spec 补上这一节

## Comments

### 2026-12-27 实现者：实现说明（t/17-feed-commands）

- 代码：`crawler/feedcmd.py`（入口 `handle_feed_issue(root, cfg, number, gh=, getter=, data_dir=, action=, now=, repo=)`，CLI `python -m crawler feed --issue N --action opened|reopened --data data --push`）；`.github/workflows/feed.yml`；`config/blocked_feeds.txt`、`config/blocked_groups.txt`（只有说明注释）。`crawler/sources.py` 只加了 `Feed.category`（读 `keedCategory`）和屏蔽列表合并（`BLOCKED_FEEDS_FILE`、`BLOCKED_GROUPS_FILE`、`parse_block_line`、`read_blocked_lines`，票 18 读屏蔽列表可以直接用）；`classify.Classifier.category` 多了 `pinned=`；`daily.py` 只改了一行（把 `res.feed.category` 传给分类器），页面输出没动。
- `feed` 标签已经用 API 在仓库里建好（颜色 0e8a16）。
- 撤销的判定：事件是 `reopened`，并且这个 issue 写入的 OPML 行或屏蔽行还在 → 撤销；否则按当前标题重新执行（失败后改标题、关闭再重新打开 = 重试）。手动触发按 `opened` 处理。
- 推送：每次尝试都 fetch → `reset --hard origin/main` → 在最新文件上重新应用命令（重新检查是否已订阅 / 已屏蔽，不再联网）→ 只 `git add` CustomRSS.opml 和两个屏蔽列表 → commit → push，最多 5 次；推送成功后才评论和关闭。没有用 rebase：重新应用对配置文件来说等价，而且不会有冲突。
- spec 之外的决定：
  - `feed-` 的地址不在任何合集里 → 回复原因、不写入、issue 保持打开（写一条匹配不到任何源的屏蔽行没有意义，多半是地址抄错了）。写入的是 OPML 里的原地址（和 item.feed 一致），匹配按规范化 URL。
  - `feed+` 的源本来就在某个合集里、只是被 `feed-` 屏蔽了 → 只删屏蔽行、不追加到 CustomRSS，然后关闭 issue。这种 issue 没有自己写入的行，重新打开不会恢复屏蔽（要恢复就重新打开当初的 `feed-` issue 或再开一个）。
  - 撤销 `feed+` 时不会恢复它顺便解除的屏蔽。
  - `group-` 校验合集和分组必须存在（大小写不限，写入时用 OPML 里的原名），不存在时列出可选项、issue 保持打开。keed.yml 的 exclude_groups 是全合集同名分组，屏蔽列表是 `<合集>/<分组>`，只屏蔽这一个合集里的。
  - `feed+` 多于两个参数、地址不是 http(s) 也算失败；没写协议的（`example.com/feed`）自动补 `https://`。feed 解析成功但一篇都没有的允许添加（回复里写「暂时没有文章」）。
  - 回复里的源标题和文章标题都放在行内代码里（去掉反引号），避免 feed 里的 @提及、#编号被 GitHub 解析。
- 测试：`tests/test_feedcmd.py`（30 条：三种命令的成功 / 失败 / 撤销、自动发现、已订阅、转义和排版、近 7 天统计、keedCategory 进每日分类、屏蔽列表进加载、真实 git 裸仓库上的推送竞争）、`tests/test_feed_workflow.py`（5 条静态约束）。pytest 全部 206 条通过。

### 2026-12-27 实现者：沙箱真实网络试跑

真实 `fetch.http_get` + 只记录不写入的假 GitHub 客户端，在仓库 config/ 的临时副本上跑（`feed-`/`group-` 用 data 分支 docs/feed 的稀疏检出统计，当时只有 12-27 一天）：

| 标题 | 结果 |
| --- | --- |
| `feed+: https://words.filippo.io/`（博客首页） | ✅ 自动发现 `https://words.filippo.io/rss/`，源名 Filippo Valsorda，最近 5 篇分到 云与 AI / 综合 / 漏洞与利用 / 综合 / 综合；追加 outline（带 htmlUrl、keedIssue），关闭 |
| `feed+:  <https://blog.cloudflare.com/rss/>  CLOUD`（直接 RSS + 分类） | ✅ Cloudflare Blog，`keedCategory="cloud"`，5 篇都是「云与 AI 安全」，关闭 |
| `feed+: https://xz.aliyun.com/feed`（已订阅） | ⚠️ 已经订阅过：列出 CustomRSS、CyberSecurityRSS/Misc、Chinese-Security-RSS 三处；不改文件，保持打开，没有联网 |
| `feed+: https://www.troyhunt.com/`（首页，发现的 feed 已订阅） | ⚠️ 自动发现 `/rss/` 后命中 CyberSecurityRSS/Misc 的 troyhunt.com；不改文件，保持打开 |
| `feed+: https://example.com/`（普通网页） | ⚠️ 返回的是 HTML 页面，里面没有找到 RSS/Atom 链接；不改文件，保持打开 |
| `feed-: https://vulners.com/rss.xml` | 🚫 已屏蔽 Vulners.com RSS Feed（CyberSecurityRSS/Misc），近 7 天收录 10 篇，关闭 |
| `group-: cybersecurityrss/dev` | 🚫 已屏蔽 `CyberSecurityRSS/Dev`（27 个源），近 7 天收录 20 篇，关闭 |
| `feed-: https://vulners.com/rss` | ⚠️ 任何合集里都没有这个地址（精确匹配，不是子串），保持打开 |

CustomRSS.opml 的 diff 只有两行新增的 outline（在 `</body>` 前，` />` 结尾，和原有行同样格式），原有注释和其他行逐字节不变。
