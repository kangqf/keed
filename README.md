# keed

安全资讯聚合：GitHub Actions 抓取 RSS → GitHub Pages（https://kangqingfei.cn/keed/）→ 本地推送 SeaTalk 摘要 → 标记精读 → Kindle 阅读。

设计见 `.scratch/keed/spec.md`，任务拆分见 `.scratch/keed/issues/`。

## 目录

- `crawler/`：抓取端（Python 3.10+）。入口 `python -m crawler daily --data <data 分支检出目录>`
- `config/keed.yml`：订阅源、排除规则、分类映射、关键词、highlight 等全部配置
- `config/rss/*.opml`：订阅源合集的本地副本；`enabled: false` 的合集暂不抓取
- `.github/workflows/daily.yml`：每天北京时间 07:30 抓取（也可手动触发），结果提交到 `data` 分支
- `tests/`：pytest
- `kindle/`：Kindle 阅读器，`git subtree --squash` 引入的 [koukanana/kindle-news-reader](https://github.com/koukanana/kindle-news-reader)。合入上游、发布（推送 `kindle-v*` tag → Release）、PW3 基线测试见 `kindle/README.md` 顶部的 keed 说明和 `kindle/PW3-BASELINE.md`。
- `.github/workflows/kindle-release.yml`：推送 `kindle-v*` tag 时构建并发布 Kindle 包

**工作流约定**：`kindle/` 下的改动不能触发其他工作流。kindle 发布只由 `kindle-v*` tag 触发；其他任何带 `push`/`pull_request` 触发的工作流都必须加 `paths-ignore: ['kindle/**']`。

## 分支

- `main`：代码
- `data`：机器人维护的数据分支。`docs/` 由 GitHub Pages 发布（`index.json`、`feed/<日期>.json`、`day/<日期>.html`、`health.json`），`state/seen.tsv` 是去重记录

## 本地运行

```sh
pip install -r requirements-dev.txt
python -m pytest                                  # 抓取端测试
python -m crawler daily --data /tmp/keed-data     # 真实抓取，输出写到 /tmp/keed-data
cd kindle && make test                            # Kindle 阅读器测试
```

## 许可

MIT
