# 01: 最小抓取链路上线 Pages

**What to build:** 先用 CustomRSS 加几个固定测试源，把整条抓取链路打通：GitHub Actions 定时运行 → 抓取 → 按去重记录排除已处理文章 → 写出当天列表 JSON、站点索引、当天网页 → 提交到 data 分支 → GitHub Pages 发布。完成后在 `https://kangqingfei.cn/keed/` 能看到当天的列表。这张票同时建立仓库骨架、data 分支和抓取端的测试接缝（每日运行入口，HTTP 获取函数和时钟可以注入）。已有的抓取端草稿代码在这张票里补完。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] main 分支有抓取端代码、配置、MIT 许可和 README；data 分支存在，其中 docs 目录下有 `.nojekyll`
- [ ] Pages 从 data 分支的 docs 目录发布，`https://kangqingfei.cn/keed/index.json` 和当天网页可以访问
- [ ] 每日工作流在北京时间 07:30 定时运行，也能手动触发；写 data 分支的工作流共用一个并发组；工作流的 shell 里没有插入任何事件文本
- [ ] 当天列表、站点索引的 JSON 格式和字段与 spec 的数据约定一致（`v:1`）
- [ ] 同一天重复运行时与已有数据按 ID 合并，不覆盖
- [ ] 去重记录写回 data 分支，第二次运行不会重复收录同一篇文章
- [ ] 测试接缝：注入假的 HTTP 获取函数和固定时间，断言 data 目录里的输出；在宿主机上用 pytest 全部通过
