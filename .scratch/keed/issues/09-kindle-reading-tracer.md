# 09: Kindle 精读打通：书架卡片 → 列表 → 阅读

**What to build:** 在阅读器书架的最上方增加一张"keed · 精读"卡片，显示待读篇数，原有的入口往下移。进入后拉取 `https://kangqingfei.cn/keed/reading.json`（带防缓存参数）并显示待读列表。点开一篇时，请求这篇的全文 JSON，把 `paras` 直接作为段落排版，沿用原有的阅读页：分页、字体设置、上一篇和下一篇。用 06 提交的 JSON 样本，在 `preview` 的假网络回放里走通这条链路。

**Blocked by:** 08, 06

**Status:** ready-for-agent

- [x] 新增一种数据源和一种条目类型（keed）；打开 keed 条目时不经过 HTML 清洗
- [x] 书架布局正确：卡片、原有 4 个入口、离线文章区域都不重叠；预览帧 PNG 已经人工检查过
- [x] 回放测试断言：卡片上的篇数、列表条目、阅读页的标题和第一段、翻页、上一篇和下一篇
- [x] 全文请求失败时显示错误弹层，不会崩溃
- [x] `make test` 和 ASan/UBSan 版本都通过

## Comments

- 2026-12-27 实现（分支 t/09-kindle-reading）：
  - 数据源 `FEED_KEED`（`sources_keed_feed()` / `sources_find("keed")`），走原有 `open_feed`，所以目录页「点更新时间重新请求」和 10 分钟自动刷新也对待读列表生效。条目 `kind="keed"`。
  - 站点根：编译期 `KEED_SITE_DEFAULT`（默认 `https://kangqingfei.cn/keed`，可 `-D` 覆盖），运行时 `NEWSREADER_KEED_SITE` 覆盖（空串视为未设置，末尾斜杠去掉）。
  - 给票 10 留的独立函数：`sources_build_keed_list_request` / `sources_parse_keed_list`（列表），`sources_build_keed_article_request` / `text_parse_keed_article`（全文），`app.c` 里 `load_keed_article` 只是把两者串起来。
  - 全文 `paras` 一一映射为 `Doc.paras`，不做 HTML 清洗、实体解码、空白折叠；空字符串段落跳过。折行逻辑本来就保留首行开头空格，代码行续行不缩进（与普通段落一致）。
  - 列表里 id 只接受 `[0-9A-Za-z_-]`、最长 64，否则跳过该条（id 会拼进 URL，票 10 还要当缓存文件名）。
  - 书架：卡片高 92→84、间距 104→94，从 y=146 开始 5 张；离线区从 y=614 开始（原 590）。600×800 下离线区放得下 1 条，多于 1 条时只显示「查看全部 N 篇」；PW3（约 600×810）同样 1 条；800×1200 预览屏 3 条（与原来相同）。
  - 「离线文章 N 篇」标题行新增点击区（同「查看全部」），使布局断言能覆盖标题行与卡片不重叠。
  - 卡片篇数：本次运行进入过列表才知道（启动不预取网络，沿用上游约定）；之前显示「安全资讯精读 · 点按同步待读列表」。票 10 有缓存后可以在启动时从缓存取篇数。
  - 跨端样本：`kindle/tests/fixtures/keed/` 是 `tests/fixtures/reading/` 的副本，`make keed-fixtures` 同步；`make test` 第一步 `keed-fixtures-check` 逐字节校验，根目录 `tests/test_kindle_fixture_sync.py` 也做同样检查（抓取端重新生成样本后 pytest 会提醒）。
  - 新增断言：test_core 289→331（+42），preview 221→264（+43）。

