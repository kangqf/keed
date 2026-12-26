# 03: 推送端打通：单日摘要发到 SeaTalk

**What to build:** 本地推送程序（只用 Python 标准库）从 Pages 读取站点索引和某一天的列表，生成这一天的摘要发到 SeaTalk 群：开头写明日期、文章总数和完整列表链接；每类最多 5 篇；每篇带 🔥 标记和 📖 链接；每条消息不超过 4000 字节，最多 3 条，放不下就自动减少每类篇数。提供 `preview`（只打印）、`test`（发格式测试消息）、`resend <日期>` 三个命令。配置从本机 env 文件读取。建立推送端的测试接缝：推送入口可以注入当前时间、站点读取函数、发送函数和状态文件路径。

**Blocked by:** 02

**Status:** done（待用户在群里确认 markdown 显示效果）

- [x] 使用 02 提交的 JSON 样本做测试：每类最多 5 篇、空类不显示、排序与抓取端一致
- [x] 内容超长时自动缩减每类篇数，保证每条不超过 4000 字节、最多 3 条；边界情况有测试覆盖
- [x] 消息格式（markdown 或纯文本）可以配置；用 `test` 向真实群发一条测试消息，确认显示效果和成功返回码，结果记到 Comments 里，并按结果设定默认格式
- [x] 只有返回码表示成功才算发送成功；发送失败时以非 0 退出并打印返回内容
- [x] `preview` 不发送任何消息，`resend` 不修改状态
- [x] webhook 只从本机 env 文件读取，不出现在仓库的任何文件里

## Comments

- 2026-12-27 实现在 `pusher/`（cli 入口 / config / digest / ranking / seatalk / site），测试接缝 `pusher.cli.main(argv, now=, fetch_json=, send=, state_path=, environ=)`，测试 `tests/test_pusher.py`。用法：`python3 -m pusher preview [日期] | resend <日期> | test`。
- **webhook 返回格式（实测结论）**：成功和失败**都是 HTTP 200**，必须看 JSON 里的 `code`：
  - 成功：`{"code":0,"msg":"success (ref:08f040ae95ad106d)","message_id":"u7oi…","not_mentioned":[]}`
  - token 无效：`{"code":1,"msg":"invalid webhook url","rid":"31ad452d6302c16c"}`
  - 判定规则：HTTP 200 且 `code == 0` 才算成功；其余（含网络错误、非 200）都以非 0 退出并把返回内容打到 stderr。
- 真实群共发 3 条：`test`（format=1，markdown）、`test`（format=2，纯文本，同样内容做对照）、`resend 2026-12-27`（线上真实数据，为了不超过 3 条用了 `KEED_PER_CAT=1`，正好 1 条 2443 字节）。三次都是 HTTP 200 + `code:0`。
- 默认格式先定为 `markdown`（`format:1`）。markdown 是否真的渲染（粗体、链接、列表）需要用户看群里那两条测试消息对比确认；如果没渲染，在 env 里设 `KEED_FORMAT=text`（`format:2`，链接改成裸 URL 单独一行）。
- 线上 2026-12-27（604 篇）用默认每类 5 篇时放不下 3 条，自动缩减到每类 4 篇：3 条分别 3977 / 3652 / 945 字节。

