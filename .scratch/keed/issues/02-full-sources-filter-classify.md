# 02: 全量订阅源、降噪、分类排序与 OPML 周更

**What to build:** 接入全部 5 个 OPML 合集（约 2400 个源），每天的列表做到干净、分好类、按价值排序：
- 降噪：排除分组、排除单个源、排除关键词、单源上限、规范化 URL 去除跟踪参数、同标题去重、单篇坏数据只跳过这一篇、72 小时窗口加补抓
- 分类排序：先按 OPML 分组映射、再按关键词规则分到 8 类，命中 highlight 标 🔥，按"highlight → 内容长度 → 时间"排序
- 网页：当天网页按分类分组显示，每篇带 📖 精读链接
- 运维：输出健康报告；列表保留 30 天、去重记录保留 90 天
- 每周工作流从上游更新 OPML，有变化就开 PR

另外生成一套跨端共用的 JSON 样本并提交，供推送端和阅读器的测试使用。

**Blocked by:** 01

**Status:** in-review（分支 t/02-full-sources）

- [x] 加载 5 个 OPML，按规范化 URL 去重，排除 Italiano 和 reddit 两组；源数量打印到日志
- [x] 带 utm 参数和微信分享参数的同一篇文章算出相同的 ID；同一天内标题相同的文章只保留一篇
- [x] 某个源里有缺日期或坏条目时，只丢掉这几篇，这个源的其他文章照常收录；没有日期但没见过的文章会被收录；发布时间在未来的按当前时间处理
- [x] 抓取漏跑一天后，下一次运行能补上 72 小时窗口内没见过的文章
- [x] 分类：按映射表分到对应的类；Misc 组、无分组的源、公众号合集走关键词规则；英文词按单词边界匹配，词尾 `*` 表示前缀匹配；都不命中的归入综合
- [x] highlight 和排序符合 spec；当天网页按 8 类分组，空的类不显示，每篇带 📖 新建 issue 链接
- [x] health.json 列出抓取失败的源和失败原因；超过 30 天的列表和网页、超过 90 天的去重记录会被清理
- [x] 跨端 JSON 样本（站点索引、当天列表）已提交，并由测试生成或校验，保证和代码输出一致
- [ ] 在 Actions 上完整跑通一次全量抓取（沙箱真实网络已跑通，见 Comments；Actions 上由编排者合并后验证），耗时和各分类篇数记到这张票的 Comments 里
- [x] 每周 OPML 更新工作流：上游有变化就开 PR，上游源数量异常（少于 10 个）时跳过；需要用户开启的仓库设置写进 README

## Comments

### 2026-12-27 实现者：沙箱真实网络全量抓取（t/02-full-sources 最终代码）

- 环境：沙箱 Python 3.10、48 线程、连接超时 8s / 读超时 15s / 单源总时长 60s、单源上限 20MB；`now` 为真实时间，data 目录为空（首跑）
- 源数量：5 个 OPML 合计 2362 条 → 排除分组 35（Italiano 26 + reddit 9）→ 按规范化 URL 去重后 **1600 个源**
  - CustomRSS 6、CyberSecurityRSS 1224（重复 16）、Chinese-Security-RSS 166（重复 341）、awesome-security-feed 204（重复 44）、wechat2rss 0（326 个全部已在前两个合集里：CyberSecurityRSS 的 Misc 组 203 个、Chinese-Security-RSS 123 个，都走关键词分类，结果不受影响）
- **耗时 226 秒**（抓取阶段 225 秒），峰值内存（maxrss）约 1.07GB
- **成功 1271，失败 329**：ConnectionError 116、HTTP 521 37、ConnectTimeout 35、HTTP 404 32、返回 HTML 页面 31、HTTP 403 23、SSLError 16、HTTP 503 11、ReadTimeout 8、其他 HTTP 状态 19、不是 RSS/Atom 2、XML 解析失败 1、总时长超时 1。失败清单和原因见 `docs/health.json`
- **当天收录 602 篇**：综合 191（31.7%）、云与 AI 安全 120、威胁情报与恶意软件 98、漏洞与利用 73、二进制与逆向 35、Web 安全 30、移动与 IoT 28、红队与渗透 27
- **highlight 命中 47 篇**：CVE-2026- 28、RCE 4、远程代码执行 4、zero-day 4、供应链 2、0day 2、CVE-2025- 1、在野 1、supply chain 1
- 缺日期的文章 119 篇（首跑时没见过的都会收录，例如 paulgraham.com、Objective-See 等整源无日期；之后进去重记录不再出现），所以首跑的篇数和综合占比会比日常略高

### 分类调整（综合占比 43.7% → 31.7%）

初版关键词规则在同一批数据上综合占 43.7%（256/586）。抽样看综合类，主要是数据泄露/攻击事件新闻、勒索软件泄露站条目（"X — claimed by …"）、HackerOne 报告、工具发布等没被规则覆盖。调整（都在 `config/keed.yml` 的 `keyword_rules`）：
- threat：加入 数据泄露/信息泄露/泄露/泄漏、data breach/breach/breached/data leak、暗网/dark web、claimed by、网络攻击/遭攻击/遭入侵/被黑/cyberattack*/hacked、黑客/hacker/hackers、skimmer/Magecart、窃取、诈骗/fraud/scam*、网络犯罪/cybercrime*、间谍/espionage/spyware、投毒、DDoS、IOC、TTP、情报 等
- vuln：加入 高危、未授权、越权、unauthenticated、unpatched、CVSS、flaw(s)、安全更新/security update*、绕过/bypass*、逃逸；兜底规则加 exploits/exploited/patched/HackerOne
- mobile：加入 Wi-Fi、Zigbee、工控/ICS/SCADA/PLC、卫星、无人机
- cloud：加入 SaaS、Microsoft 365、Entra、Okta、零信任、DevSecOps、CI/CD、GitHub Actions、agents/agentic、深度学习、deepfake
- binary：fuzz/fuzzing 改为 `fuzz*`；加入 shellcode、反调试、反编译、decompil*、disassembl*、调试、驱动、hypervisor、虚拟化
- web：加入 WordPress、命令注入、路径/目录遍历、OWASP、浏览器/browser
- redteam：加入 域控、Kali、OSINT、recon、靶场、后渗透、Mimikatz、BloodHound、Sliver、隧道/tunnel*
- highlight：`CVE-202*` 改为 `CVE-{year}-`、`CVE-{last_year}-`（运行时替换为当年和上一年），旧年份 CVE 不再标 🔥

剩下的综合类大多是通用科技媒体和个人博客（The Verge、Wired、Ars Technica、TechCrunch、爱范儿、少数派、极客公园、Product Hunt、Solidot、HackerNoon、paulgraham.com 等，都在 CyberSecurityRSS 的 Misc 组）。它们本身不是安全内容，关键词规则不该硬分；如果想进一步降噪，建议把这些源加进 `exclude_feeds`（没有替用户做这个决定）。另外"云与 AI 安全"里有不少泛 AI 新闻（规则里的 `AI` 命中），属于预期内。

### FreeBuf 解析失败的原因

不是非法 XML 字符。FreeBuf 前面是阿里云 WAF，会按 TLS 指纹拦截 Python（requests/urllib）默认的 TLS 1.3 握手，返回 200 的 JS 挑战页（HTML），feedparser 解析 HTML 才报 SAXParseException；curl 或者把 TLS 最高版本限制在 1.2 就能拿到正常 RSS。处理：
- `http_get` 拿到 HTML 时用 TLS 1.2 重试一次（只影响返回 HTML 的约 30 个源），FreeBuf 现在正常收录（本次 10 篇）
- 全量里其余 31 个"SAXParseException"都是源已失效、被重定向到首页的 HTML 页面，现在健康报告里写"返回的是 HTML 页面，不是 RSS/Atom"，不再是看不懂的 SAX 异常；只有 1 个源（0x27.me）是 XML 里有 git 冲突标记，属于源本身坏了
- 非法控制字符：本次全量没有遇到；feedparser 宽松模式本来就能解析出条目，只是会把控制字符留在标题里，现在 `html_to_text` 会把它们清掉
- 另有 5 个公众号/博客 feed 解压后超过 5MB（带全文），上限调到 20MB；单篇只保留摘要前 400 字，不保留全文，避免 1600 个源同时驻留内存

### 2026-12-27 合并者：Actions 全量运行（main 40606f4，票 02 + 06 合入后）

- 运行：workflow_dispatch（ref=main）→ run 51989924217，**success**；Python 3.12.16、ubuntu runner、48 线程，配置与沙箱相同
- **耗时**：整个运行 8 分 0 秒（18:28:31→18:36:31 UTC）；「抓取」步骤 7 分 42 秒，程序自报 `seconds: 462`（抓取阶段 461 秒），约为沙箱（226 秒）的 2 倍，离 `timeout-minutes: 45` 还有很大余量
- 源数量与沙箱一致：5 个合集去重后 **1600 个源**（CustomRSS 6、CyberSecurityRSS 1224、Chinese-Security-RSS 166、awesome-security-feed 204（排除分组 35）、wechat2rss 0）
- **成功 1290，失败 310**：ConnectionError 97、HTTP 403 44、HTTP 404 35、HTTP 521 34、返回 HTML 页面 27、ConnectTimeout 20、SSLError 19、ReadTimeout 9、HTTP 429 4、XML/内容错误 3、HTTP 530/402 各 3、其他 HTTP 状态和超时 12。和沙箱相比 403 多了一倍（23→44）、出现 429，应该是部分站点拦截了数据中心 IP
- **FreeBuf 在 Actions 上失败**：返回 `HTTP 405 Not Allowed`（沙箱里靠 TLS 1.2 重试能拿到）。看起来阿里云 WAF 直接拦截了 GitHub Actions 的出口 IP，跟 TLS 指纹无关；代码层面暂时没有办法，先记录
- **当天篇数**：本次新增 564 篇，2026-12-27 当天合计 **604 篇**（另外 40 篇来自票 01 之前两次只跑 CustomRSS 的运行）
  - 本次新增按类：综合 188（33.3%）、云与 AI 安全 118、威胁情报 74、漏洞与利用 63、二进制 36、移动与 IoT 30、Web 28、红队 27
  - 当天合计按类：综合 201（33.3%）、云与 AI 安全 124、威胁情报 80、漏洞与利用 73、二进制 36、移动与 IoT 31、Web 31、红队 28；按合集：CyberSecurityRSS 501、awesome 58、CustomRSS 40、Chinese-Security-RSS 5
  - 🔥 45 篇（CVE-2026- 26、RCE 4、远程代码执行 4、zero-day 3、供应链 2、0day 2、CVE-2025- 1、在野 1、supply chain 1，还有 1 篇是票 01 旧规则 `CVE-202*` 标的）；缺日期 119 篇
- **data 分支新提交**：`e5034e2`（github-actions[bot]，"data: 2026-12-27 02:36 每日抓取"，父提交 3818025），改了 6 个文件：docs/day/2026-12-27.html、docs/feed/2026-12-27.json、docs/health.json、docs/index.html、docs/index.json、state/seen.tsv（+582 行）
- **Pages**：`GET /repos/kangqf/keed/pages` 返回 200，status=built，source=data:/docs，build_type=legacy，html_url=http://kangqingfei.cn/keed/（说明用户已经开启了 Pages）。https://kangqingfei.cn/keed/index.json 和 /keed/day/2026-12-27.html 都是 200（经过 Cloudflare，`cf-cache-status: DYNAMIC`），内容就是本次运行的结果（days=[{2026-12-27, 604}]，标题 "keed 2026-12-27"）
