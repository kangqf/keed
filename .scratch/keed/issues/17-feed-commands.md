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

**Status:** ready-for-agent

- [ ] 工作流：在 issue 被打开或重新打开时触发，也可以手动触发并填写 issue 编号。只处理 owner 创建、标题以 `feed+:` / `feed-:` / `group-:` 开头的 issue（工作流 `if` 和 Python 各检查一次）；只把 issue 编号传给 shell；并发组按 issue 区分；提交到 main 时用"拉取 → rebase → 重新应用 → 推送"的重试循环
- [ ] `feed+`：先试抓。成功时回复源标题、最近 5 篇标题和每篇会被分到的类，再写入 CustomRSS，然后关闭 issue。以下情况只回复原因、不改配置、issue 保持打开：已经订阅过（任何合集里有同样的规范化 URL）、返回 HTML 而且发现不了 RSS、超时、解析失败、分类id 无效。如果该源之前被屏蔽过，添加时顺便解除屏蔽
- [ ] `feed-` 和 `group-`：写入屏蔽列表，回复这个源或分组近 7 天被收录了多少篇（从 docs/feed 统计），然后关闭 issue。已经屏蔽过的回复"无需操作"并关闭
- [ ] 撤销：对已经生效的命令 issue 重新打开 = 撤销（删掉对应的 OPML 行或屏蔽行），回复后再关闭。只撤销这个 issue 自己写入的那一条（按 keedIssue 或行尾的 #编号定位）
- [ ] 读取 OPML 时支持 `keedCategory`；分类器尊重它；加载时合并屏蔽列表
- [ ] 测试接缝：命令处理入口，GitHub 客户端和 HTTP 获取函数用假的注入，在临时仓库目录上断言文件改动和评论；覆盖每条命令的成功、失败、撤销，以及 RSS 自动发现
- [ ] README 写明命令用法；spec 补上这一节
