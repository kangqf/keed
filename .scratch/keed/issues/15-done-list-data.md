# 15: 已读列表（数据端与网页）

**What to build:** 读完的精读文章可以回看。每次重建待读列表时，同时生成已读列表 `done.json`：列出 owner 创建、标题以 `read:` 开头、**已关闭**、并且全文已经抓到的 issue，按关闭时间从新到旧排序。网页精读页分成「待读 / 已读」两栏。重新打开 issue 后，文章会回到待读列表（这一点现在已经支持）。

数据约定（新文件，`v:1`）：
```jsonc
// /keed/done.json —— 已读（已关闭、有全文的 read issue），按关闭时间从新到旧
{"v":1,"updated":"…","items":[{"id":"…","title":"…","source":"…","time":"…","url":"…",
  "issue":42,"marked":"12-27 10:02","closed":"12-28 21:15"}]}
```

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] GitHub 客户端支持分页列出已关闭的 read issue（按创建者和标题前缀过滤，排除 PR）；数量很多时也能取全
- [ ] `done.json` 的字段和排序符合上面的约定；只收录全文文件已经存在的；同一篇不会同时出现在待读和已读里
- [ ] 待读和已读两个列表总是一起重建，共用现有的"rebase 后重新生成 → 提交 → 推送"重试循环；issue 被关闭、重新打开或手动触发时都会更新
- [ ] reading.html 分成「待读 / 已读」两栏，已读栏显示关闭时间，同样能展开全文和图片；站点首页的入口文字改成「精读」
- [ ] 跨端样本：tests/fixtures/reading/done.json，至少 2 篇（其中一篇带图），由测试生成或校验；同步 kindle 副本
- [ ] spec 的数据约定和精读处理两节补上 done.json
- [ ] 测试接缝沿用 handle_issue / rebuild_reading，覆盖：关闭后从待读移到已读、重新打开后回到待读、没有全文的不进已读、分页
