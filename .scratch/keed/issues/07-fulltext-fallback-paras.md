# 07: 全文提取兜底与段落转换

**What to build:** 让精读全文在各种来源下都能读：
- 来源优先级：feed 里的全文超过 500 字才使用 → 用 trafilatura 抓原网页（微信域名跳过） → 都失败时，在 issue 下回复原因，issue 保持打开
- issue 正文里可以补一个可读地址，重新打开 issue 或手动触发后，用这个地址重试
- HTML 转段落：小标题、列表项、代码块（每行缩进 4 个空格）、图片（`[图]`）、引用、表格（单元格用 ` | ` 连接）；单篇最多 60KB

**Blocked by:** 06

**Status:** ready-for-agent

- [x] 有测试覆盖每一种元素的转换，以及超长内容的截断
- [x] feed 里没有全文时会回退到原网页，微信文章不抓原网页
- [x] 失败时的评论写清原因，并告诉用户怎样补地址重试
- [x] 补了地址之后重试能成功，成功后回复评论
- [x] 用一篇中文博客、一篇英文博客、一篇公众号文章各实测一次，结果记到 Comments 里

## Comments

### 实现（t/07-fulltext）
- 来源顺序：feed 自带全文（纯文本 >500 字）→ issue 正文里的第一个 http(s) 地址 → 列表里的文章原地址；原网页用 trafilatura 提取（保留格式、表格、图片），提取结果不足 200 字算失败（挑战页、登录页）。`mp.weixin.qq.com` / `*.weixin.qq.com` 不抓原网页。
- 票 06 的“摘要兜底”去掉了：按 spec，都失败时不生成全文、不进待读列表，评论里逐条写出每一步失败的原因，并说明补地址后“关闭再重新打开”或“Actions → reading → Run workflow 填 issue 编号”重试。
- 列表里找不到文章时，用正文地址抓网页，标题 / 站点名 / 日期取网页元数据。
- 段落：新增引用（`> `）、表格（标题一段，每行一段，单元格 ` | ` 连接，空单元格保留）；代码块里的 `<br>` 当换行、`&nbsp;` 当空格（公众号代码块）；trafilatura 把行内 `<code>` 输出成段落里的 `<pre>`，单行且前后有文字时当行内文本；单篇 60KB（段落 UTF-8 字节总和），超出时整段保留到放不下、最后一段按字符截短，追加一段截断提示。正文第一段与标题相同的大标题去掉。
- 跨端样本 `tests/fixtures/reading/a/ce9ff8e08369.json`（周报）改为走原网页回退，内容里有引用和表格，样本现在覆盖全部段落形态。格式不变。

### 并发
- 票 06 的风险：GitHub 的并发组只保留一个排队中的运行，daily 和 reading 共用 `keed-data` 时连开几个 read issue 会被取消。
- 现在 reading 的并发组是 `keed-reading-<issue 编号>`（手动不填编号时为 `keed-reading-rebuild`），daily 仍用 `keed-data`。两者写的文件不重叠（daily：feed/ day/ index state；reading：a/ reading.*），daily 原来的 `pull --rebase` 循环不会冲突。
- reading 不再在 shell 里提交，改为 `python -m crawler mark/reading --push`：`publish()` 循环最多 5 次“fetch → rebase（`-X theirs`，多个本地提交先压成一个）→ 用 GitHub API 的打开 issue + 分支上现有的全文文件重新生成 reading.json / reading.html → 提交 → 推送”，被拒绝就等待（3·n 秒 + 抖动）重来，5 次都失败则运行失败。
- 测试：`tests/test_reading_publish.py` 用假的远端（快照 + 非快进拒绝）在 #41 推送前插入 #42 的完整运行，最后列表两篇都在；另一个用例验证别处关闭的 issue 不会被本次运行带回来；另有一个本地裸仓库的真实 git 用例验证 `GitRepo`。

### 真实网络实测（2026-12-27，沙箱，线上 data 分支 docs/feed/2026-12-27.json，GitHub 客户端只记录不写入）
| 文章 | 路径 | 段落 | 备注 |
|---|---|---|---|
| 先知 `118ff02eae49` 调试分析 Struts2 S2-081… | feed 只有摘要 → 原网页 | 466 段（43KB；小标题 28、代码行 147、图 79、表格行 37） | 第一次跑是 1192 段：行内 `<code>` 被拆成代码块，已修 |
| The Hacker News `e0673355fb32` Adminer Fixes Critical Pre-Auth RCE… | feed 只有摘要 → 原网页 | 26 段（5KB；列表 5、图 3） | 正常 |
| BleepingComputer `13da42e35f02` PaperCut NG, MF servers targeted… | feed 只有摘要 → 原网页 | 26 段（3.4KB；小标题 2、图 3） | 末尾混进 3 段网页里的推广块（webinar 报名），trafilatura 没去掉，未处理 |
| 公众号 `4d69e448c59e` CVE-2025-54068 实战…（看雪，wechat2rss） | feed 自带全文，没抓原网页 | 620 段（35KB；小标题 49、列表 39、代码行 352、引用 1、表格行 5） | 第一次跑代码块挤成一行（`<br>` 分行），已修；末尾有 wechat2rss 附加的“阅读原文 / 跳转微信打开”，未处理 |
| 公众号 `071ccccc1878` Anacron 后门…（feed 只有摘要） | feed 只有摘要 → 微信跳过 | 失败 | 评论列出两条原因和补地址重试方法，没有生成全文 |

- 每篇耗时 1–2 秒。先知、THN、BleepingComputer 在沙箱出口都能直接抓到；Actions 出口 IP 可能被 WAF 拦（参考 FreeBuf 在 Actions 上 405），需要合并后用真实 issue 确认。原网页被 4xx 拒绝时会用 TLS 1.2 重试一次。

