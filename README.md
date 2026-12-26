# keed

安全资讯聚合：GitHub Actions 抓取 RSS → GitHub Pages（https://kangqingfei.cn/keed/）→ 本地推送 SeaTalk 摘要 → 标记精读 → Kindle 阅读。

设计见 `.scratch/keed/spec.md`，任务拆分见 `.scratch/keed/issues/`。

## 目录

- `crawler/`、`config/`：抓取端（Python，GitHub Actions 每日运行）
- `kindle/`：Kindle 阅读器，`git subtree --squash` 引入的 [koukanana/kindle-news-reader](https://github.com/koukanana/kindle-news-reader)。合入上游、发布（推送 `kindle-v*` tag → Release）、PW3 基线测试见 `kindle/README.md` 顶部的 keed 说明和 `kindle/PW3-BASELINE.md`。

**工作流约定**：`kindle/` 下的改动不能触发其他工作流。kindle 发布只由 `kindle-v*` tag 触发；其他任何带 `push`/`pull_request` 触发的工作流都必须加 `paths-ignore: ['kindle/**']`。
