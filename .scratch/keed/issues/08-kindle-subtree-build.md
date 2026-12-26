# 08: Kindle 端引入阅读器并建好编译流水线

**What to build:** 用 git subtree --squash 把 koukanana/kindle-news-reader 引入仓库的 kindle 目录，保留上游的许可和第三方声明。宿主机上的测试和预览都能通过。推送 `kindle-v*` tag 时，Actions 用 zig 编译出 PW3 可用的软浮点安装包，发布到 GitHub Release。这张票不改任何功能，产出的包可以直接用于 PW3 基线测试。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] kindle 目录用 subtree 引入，以后可以用 `git subtree pull` 合入上游更新；README 写明合入的方法
- [ ] 在沙箱或 Actions 上，`make test`（包括 ASan/UBSan 版本）和 `make preview` 都通过
- [ ] 推送 `kindle-v*` tag 后，Release 上出现 `newsreader-kindle-*.zip`，目标是 armel，即 `make kindle`
- [ ] 写好 PW3 基线测试说明：先越狱、屏蔽 OTA，再安装原版，之后需要回传哪些日志
- [ ] kindle 目录里的代码改动不会触发每日抓取工作流
