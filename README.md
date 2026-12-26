# keed

安全资讯聚合：GitHub Actions 抓取 RSS → GitHub Pages（https://kangqingfei.cn/keed/）→ 本地推送 SeaTalk 摘要 → 标记精读 → Kindle 阅读。

设计见 `.scratch/keed/spec.md`，任务拆分见 `.scratch/keed/issues/`。

## 目录

- `crawler/`：抓取端（Python 3.10+）。入口 `python -m crawler daily --data <data 分支检出目录>`
- `config/keed.yml`：订阅源、排除规则、分类映射、关键词、highlight 等全部配置
- `config/rss/*.opml`：订阅源合集的本地副本（CustomRSS 是自己的源，最先加载；其余 4 个由每周工作流从上游更新）
- `.github/workflows/daily.yml`：每天北京时间 07:30 抓取（也可手动触发），结果提交到 `data` 分支
- `.github/workflows/refresh-opml.yml`：每周一北京时间 09:00 从上游更新 OPML，有变化就开（或更新）`bot/refresh-opml` 分支的 PR；上游源数量少于 10 个时视为异常并跳过
- `tests/`：pytest。`tests/fixtures/site/` 是跨端 JSON 样本（站点索引 + 周六/周日/周一三天列表），推送端和阅读器的测试直接使用；由 `tests/test_fixtures_contract.py` 生成并校验，抓取端输出格式有意变化后用 `KEED_UPDATE_FIXTURES=1 python -m pytest tests/test_fixtures_contract.py` 重新生成
- `kindle/`：Kindle 阅读器，`git subtree --squash` 引入的 [koukanana/kindle-news-reader](https://github.com/koukanana/kindle-news-reader)。合入上游、发布（推送 `kindle-v*` tag → Release）、PW3 基线测试见 `kindle/README.md` 顶部的 keed 说明和 `kindle/PW3-BASELINE.md`。
- `.github/workflows/kindle-release.yml`：推送 `kindle-v*` tag 时构建并发布 Kindle 包

**工作流约定**：`kindle/` 下的改动不能触发其他工作流。kindle 发布只由 `kindle-v*` tag 触发；其他任何带 `push`/`pull_request` 触发的工作流都必须加 `paths-ignore: ['kindle/**']`。

## 分支

- `main`：代码
- `data`：机器人维护的数据分支。`docs/` 由 GitHub Pages 发布（`index.json`、`feed/<日期>.json`、`day/<日期>.html`、`health.json`，以及推送消息里 📖 短链接 `m.html#<id>` 的跳转页 `m.html`），`state/seen.tsv` 是去重记录

## 需要在 GitHub 上手动开启的设置

- **Settings → Pages**：Source 选 `Deploy from a branch`，分支 `data`，目录 `/docs`
- **Settings → Actions → General → Workflow permissions**：勾选 **Allow GitHub Actions to create and approve pull requests**。每周 OPML 更新工作流用 `GITHUB_TOKEN` 执行 `gh pr create`，不勾选会报 403

## 每日抓取的数据

- `docs/health.json`：本次运行抓取失败的源和原因（HTTP 状态码、超时、`返回的是 HTML 页面` 表示源已失效或被 WAF 拦截等），定期据此清理 `exclude_feeds`
- 降噪规则（排除分组/源/关键词、单源每天 10 篇上限）、分组映射、关键词分类规则、highlight 词都在 `config/keed.yml`

## 本地运行

```sh
pip install -r requirements-dev.txt
python -m pytest                                  # 抓取端测试
python -m crawler daily --data /tmp/keed-data     # 真实抓取，输出写到 /tmp/keed-data
cd kindle && make test                            # Kindle 阅读器测试
```

## 许可

MIT
