# keed

个人资讯聚合：GitHub Actions 抓取 RSS → GitHub Pages（https://kangqingfei.cn/keed/）→ 本地推送 SeaTalk 摘要 → 标记精读 → Kindle 阅读。

设计见 `.scratch/keed/spec.md`，任务拆分见 `.scratch/keed/issues/`。

## 目录

- `crawler/`：抓取端（Python 3.10+）。入口 `python -m crawler daily --data <data 分支检出目录>`
- `config/keed.yml`：大类（sections）、订阅源、排除规则、分类映射、关键词、highlight 等全部配置
- `config/rss/*.opml`：订阅源合集，按大类组织（见下面「大类」）。上游的 4 个由每周工作流从上游更新，其余是自己的
- `config/pruned_feeds.txt`、`config/feed_moves.txt`：源梳理的删除清单和换地址（旧地址 → 新地址），读取 OPML 时应用，上游副本不改
- `.github/workflows/daily.yml`：每天北京时间 07:30 抓取（也可手动触发），结果提交到 `data` 分支
- `config/blocked_feeds.txt`、`config/blocked_groups.txt`：屏蔽列表（由 `feed-:` / `group-:` issue 命令维护，也可手工编辑），加载时和 keed.yml 的 `exclude_feeds` / `exclude_groups` 合并
- `config/categories_extra.txt`：`feed+:` 新建的分类（属于大类「个人资讯」）；`config/feed_effects.json`：每个命令 issue 做过的改动（撤销时用），都是机器维护
- `.github/workflows/feed.yml`：订阅源 issue 命令（见下面的「用 issue 管理订阅源」），改完配置提交到 `main`
- `.github/workflows/refresh-opml.yml`：每周一北京时间 09:00 从上游更新 OPML，有变化就开（或更新）`bot/refresh-opml` 分支的 PR；上游源数量少于 10 个时视为异常并跳过
- `tests/`：pytest。`tests/fixtures/site/` 是跨端 JSON 样本（站点索引 + 周六/周日/周一三天列表），推送端和阅读器的测试直接使用；由 `tests/test_fixtures_contract.py` 生成并校验，抓取端输出格式有意变化后用 `KEED_UPDATE_FIXTURES=1 python -m pytest tests/test_fixtures_contract.py` 重新生成
- `pusher/`：本机推送端（只用标准库），部署见下面的「本机推送部署」
- `kindle/`：Kindle 阅读器，`git subtree --squash` 引入的 [koukanana/kindle-news-reader](https://github.com/koukanana/kindle-news-reader)。合入上游、发布（推送 `kindle-v*` tag → Release）、PW3 基线测试见 `kindle/README.md` 顶部的 keed 说明和 `kindle/PW3-BASELINE.md`。
- `.github/workflows/kindle-release.yml`：推送 `kindle-v*` tag 时构建并发布 Kindle 包

**工作流约定**：`kindle/` 下的改动不能触发其他工作流。kindle 发布只由 `kindle-v*` tag 触发；其他任何带 `push`/`pull_request` 触发的工作流都必须加 `paths-ignore: ['kindle/**']`。

## 分支

- `main`：代码
- `data`：机器人维护的数据分支。`docs/` 由 GitHub Pages 发布（`index.json`、`feed/<日期>.json`、`day/<日期>.html`、`health.json` 和 `health.html`，以及推送消息里 📖 短链接 `m.html#<id>` 的跳转页 `m.html`），`state/seen.tsv` 是去重记录

## 需要在 GitHub 上手动开启的设置

- **Settings → Pages**：Source 选 `Deploy from a branch`，分支 `data`，目录 `/docs`
- **Settings → Actions → General → Workflow permissions**：勾选 **Allow GitHub Actions to create and approve pull requests**。每周 OPML 更新工作流用 `GITHUB_TOKEN` 执行 `gh pr create`，不勾选会报 403

## 每日抓取的数据

- `docs/health.json`、`docs/health.html`（首页「抓取健康」链接）：本次运行成功和失败的源数，以及抓取失败的源和原因（HTTP 状态码、超时、`返回的是 HTML 页面` 表示源已失效或被 WAF 拦截等），定期据此清理 `exclude_feeds`
- 降噪规则（排除分组/源/关键词、单源每天 10 篇上限、每个大类的上限）、分组映射、关键词分类规则、highlight 词都在 `config/keed.yml`

## 大类

`config/keed.yml` 的 `sections` 是大类，顺序就是页面和推送的顺序。每个大类有自己的 OPML 合集和分类、自己的每日上限：

| 大类 | 合集 | 分类 | 每天上限 |
| --- | --- | --- | --- |
| 安全资讯（`security`） | CyberSecurityRSS、Chinese-Security-RSS、awesome-security-feed、wechat2rss（上游），SecurityExtra（自己补充的安全源） | 漏洞与利用 … 综合 8 类，按分组映射和关键词规则分 | 每类最多 10 篇，总数 max(50, 各类保底之和)：先每类取前 10，合计不到 50 再按排序补到 50 |
| 大模型与 Agent（`llm`） | LLM（`config/rss/LLM.opml`，33 个源；`priority: 1` 先加载，上游安全合集里也有的 OpenAI、DeepMind、Hugging Face、Simon Willison、Lilian Weng、Sebastian Raschka 归到这里） | 厂商动态、Agent 工程、个人博客、中文（在 OPML 里用 `keedCategory` 固定） | 50 篇 |
| 个人资讯（`personal`） | CustomRSS（手动添加，`feed+` 写入） | 个人资讯（`feed+` 新建的分类也在这里） | 50 篇 |
| feedly（`feedly`） | Feedly（`config/rss/feedly.opml`，从 Feedly 导出后梳理过） | feedly（默认）、影视书籍（BBTTBA、WOW! eBook，在 OPML 里用 `keedCategory="media"` 固定） | 50 篇 |

- 超过上限时按 highlight → 内容较长 → 发布时间新 排序取前面的，去掉的文章不会再出现。
- **加大类**：在 `sections` 里加一项（`id`、`name`、`max_items`，可选 `per_category`、`rules`、`categories`），`sources` 里列它的 OPML 文件；**给大类加 OPML**：把文件放进 `config/rss/`，在对应大类的 `sources` 里加一行。字段说明见 keed.yml 里的注释。
- 所有大类的合集按顺序加载（`priority` 大的大类先加载），规范化 URL 相同的源只保留先加载的那个。
- **推送白名单**：keed.yml 的 `push` 决定哪些文章推送到 SeaTalk。每项是「大类」（整个大类，包括以后新增的分类）或「大类/分类」，id 或名称都可以，例如 `security`、`feedly/feedly`、`安全资讯/漏洞与利用`。现在推送安全资讯、大模型与 Agent、个人资讯全部和 feedly 的默认分类，不推「影视书籍」。不在白名单里的文章照常收录、网页上能看到。抓取端把白名单解析成分类 id 写进每天的列表 JSON（`push` 字段），推送端只推这些分类；没写 `push` 就全部推送。写错的项会在抓取日志里打印警告并忽略。
- **源梳理**（2026-12-27）：删除近 30 天日均超过 5 篇、抓取失败且找不到新地址、2 年以上没更新的源（`config/pruned_feeds.txt`，每行带原因）；旧地址失效但找到新地址、或者会重定向的源换成新地址（`config/feed_moves.txt`）。恢复某个源：删掉删除清单里那一行。CustomRSS 不受删除清单影响。

## 用 issue 管理订阅源

用法和 📖 精读一样：自己（owner）开一个 issue，标题写命令，打上 `feed` 标签（不打也会处理，标签只是方便筛选）。`feed` 工作流校验后改 `config/` 并以 github-actions[bot] 身份提交到 `main`（提交信息如「订阅源：feed+ #12 Example Blog」），在 issue 下回复结果。改动从**第二天的每日抓取**开始生效。

| 标题 | 作用 |
| --- | --- |
| `feed+: <url> [分类]` | 添加订阅源。`<url>` 可以是 RSS/Atom 地址，也可以是网站首页（自动从 `<link rel="alternate" type="application/rss+xml\|atom+xml">` 发现，有多个时优先 RSS，再按出现顺序，其他候选列在回复里）。源写进 CustomRSS，属于大类「个人资讯」；不填分类就归入「个人资讯」。分类可选，填了就把这个源固定到该分类（文章进那个分类所在的大类）：可以写现有分类的 id（`vuln` `web` `redteam` `binary` `mobile` `threat` `cloud` `misc`）或名称（如 `Web 安全`，忽略空格和大小写）；都不是就在「个人资讯」里**新建一个分类**，名称就是 URL 后面的整段文字（可以有空格），例如 `feed+: https://example.com/feed 供应链安全` |
| `feed-: <url>` | 屏蔽一个订阅源（按规范化 URL 精确匹配，不是子串） |
| `group-: <合集名>/<分组名>` | 屏蔽整个 OPML 分组，例如 `group-: CyberSecurityRSS/Dev`（合集名是 keed.yml 里 sources 的 name，大小写不限） |

- 解析是宽松的：多余空格、用 `<>` 包起来的 URL、大写的分类id 都可以，例如 `feed+:  <https://example.com/>  WEB`。
- `feed+` 会先试抓：成功时回复源标题、最近 5 篇标题和每篇会被分到的类，写入 CustomRSS 合集的 OPML（keed.yml 里 `CustomRSS` 那一项的 file；outline 带 `keedCategory`、`keedIssue` 属性），新建分类时写进 `config/categories_extra.txt` 并在回复里写明「新建了分类 X（id）」，然后关闭 issue。已经订阅过（任何合集里有同样的规范化 URL）、返回 HTML 且发现不了 RSS、超时、解析失败时，只回复原因、不改配置、issue 保持打开（改标题后关闭再重新打开即可重试）。这个源之前被 `feed-` 屏蔽过的，添加时顺便解除屏蔽；它所在的分组被整组屏蔽，或者命中 keed.yml 的 `exclude_feeds` 时不添加，回复里会说是哪个 issue 屏蔽的（撤销那个 issue 即可）或需要手动编辑 keed.yml。
- `feed-` / `group-` 写入 `config/blocked_feeds.txt` / `config/blocked_groups.txt`（行尾 `# #<issue>`），回复这个源或分组近 7 天被收录了多少篇，然后关闭 issue；已经屏蔽过的回复「无需操作」并关闭。
- **撤销**：每个命令实际做过的改动都记在 `config/feed_effects.json`。重新打开一个已经生效的命令 issue = 撤销：按记录把这个 issue 自己的改动逐条反做（删掉它添加的 OPML 行、屏蔽行和没人再用的新分类，恢复它删掉的屏蔽行），打上 `undone` 标签后关闭。带 `undone` 标签的 issue 再重新打开 = 重新执行命令（成功后去掉 `undone`）。例如 #1 `feed-` X、#2 `feed+` X：撤销 #2，X 恢复为被 #1 屏蔽；撤销 #1，X 保持不屏蔽（以后撤销 #2 也不会再恢复 #1 的屏蔽）。完整规则见 spec。
- 只处理 owner 开的 issue（工作流 `if` 和 Python 各检查一次）。也可以到 Actions → feed → Run workflow 填 issue 编号重试。

## 本机推送部署

推送端 `pusher/` 只用 Python 标准库（3.10+），在 Mac 上由 launchd 每 15 分钟运行一次 `python3 -m pusher run`（加载时也先运行一次），自己判断该不该发：周末和 9 点前不发，合并上次推送之后的日期，12 点后今天还没数据就提醒一次。

**1. 写 env 文件** `~/.config/keed/keed.env`（webhook 只放这里，不进仓库、不进 plist）。模板只有一份，由 install 输出：在仓库根目录先执行一次 `python3 -m pusher install`，env 文件不存在或没有配置 webhook 时它不会安装，而是把模板打印到 stderr（模板定义在 `pusher/launchd.py` 的 `ENV_TEMPLATE`）。照着模板写好文件、把 `<token>` 换成真实值，然后：

```sh
python3 -m pusher install 2>&1 | less   # 看模板
mkdir -p ~/.config/keed                # 按模板写好 ~/.config/keed/keed.env
chmod 600 ~/.config/keed/keed.env
```

| 字段 | 含义 |
| --- | --- |
| `KEED_SEATALK_WEBHOOK` | SeaTalk 群系统账号的 webhook 地址（必填，`<token>` 换成真实值） |
| `KEED_SITE` | 站点地址，读取 `index.json` 和 `feed/<日期>.json` |
| `KEED_REPO` | 仓库名，提醒消息里的 Actions 链接用 |
| `KEED_FORMAT` | `markdown`（SeaTalk `format:1`）或 `text`（`format:2`） |
| `KEED_PER_CAT` | 每类最多几篇；3 条消息放不下时会自动减少 |

env 文件放在别处时，执行 install 前设好 `KEED_ENV=<路径>`，install 会把这个绝对路径写进 plist。

**2. 安装、查看、卸载**（在仓库根目录 `~/code/keed` 下执行；plist 里记录的是执行 install 时的解释器绝对路径和仓库目录，换了 Python 或移动了仓库要重新 install）：

```sh
cd ~/code/keed
python3 -m pusher install     # 生成 ~/Library/LaunchAgents/io.github.kangqf.keed.pusher.plist 并加载；可重复执行
python3 -m pusher status      # plist 是否存在、launchctl print 的关键状态、日志最后 20 行、状态文件
python3 -m pusher uninstall   # 卸载并删除 plist；env 文件、状态文件、日志保留
```

install 会先检查 env 文件和 webhook，缺了就打印 env 模板并退出，不加载任务。重复 install 会先 `launchctl bootout` 旧任务再重新加载，不会产生重复任务。

**3. 文件位置**

- 日志：`~/Library/Logs/keed/pusher.log`（stdout 和 stderr 都在这里，每次运行先打一行 `[时间] run`；每次 run 开始时超过 1MB 就截断到最后 200KB）
- 状态文件：`~/.config/keed/state.json`，`{"last_pushed": "YYYY-MM-DD", "last_reminded": "YYYY-MM-DD"}`，只有 `run` 会写；删掉它等于第一次运行（只推当天）。一份摘要分多条发送、中途失败时，还会多一项 `"partial": {"key": <日期范围的哈希>, "sent": <已发条数>}`：下次运行日期范围没变就从失败的那一条接着发，变了就整份重发；发完后删除。连续发送时每两条之间至少隔 1 秒
- launchd 配置：`~/Library/LaunchAgents/io.github.kangqf.keed.pusher.plist`

**4. 手动操作**（都不读写状态文件）

```sh
python3 -m pusher preview             # 只打印不发送：今天的摘要（今天还没数据就用最新一天）
python3 -m pusher preview 2026-12-28  # 只打印某一天
python3 -m pusher resend 2026-12-28   # 把某一天重发到群里
python3 -m pusher test                # 发一条格式测试消息
```

## 本地运行

```sh
pip install -r requirements-dev.txt
python -m pytest                                  # 抓取端测试
python -m crawler daily --data /tmp/keed-data     # 真实抓取，输出写到 /tmp/keed-data
GITHUB_TOKEN=… python -m crawler feed --issue 12  # 处理订阅源命令 issue（不加 --push 只改本地文件、不提交）
cd kindle && make test                            # Kindle 阅读器测试
```

## 许可

MIT
