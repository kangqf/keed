# 06: 精读流程打通：issue → 全文 → 待读列表

**What to build:** 点 📖 链接并提交 issue（标题为 `read: <id>`，带 read 标签）后，工作流依次完成：
1. 只处理 owner（kangqf）创建、标题以 `read:` 开头的 issue
2. 在最近 30 天的列表里找到这篇文章
3. 用文章所在 feed 里自带的全文生成单篇全文 JSON（`paras` 段落数组）
4. 根据当前打开的 read issue 重建待读列表 `reading.json` 和精读网页
5. 把 issue 标题补全为文章标题，回复一条成功评论

issue 关闭或重新打开时，也重建待读列表。建立精读处理的测试接缝：GitHub 客户端和 HTTP 获取函数可以注入。

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] 仓库里有 read 标签；📖 链接打开的 issue 页面已预先填好标题和标签
- [ ] 非 owner 开的 issue、标题不是 `read:` 开头的 issue 都被忽略，工作流的 `if` 条件和 Python 里各检查一次
- [ ] 全文 JSON 和待读列表的格式与 spec 的数据约定一致（`v:1`），并提交 JSON 样本供阅读器测试使用
- [ ] 关闭 issue 后，这篇文章从待读列表消失，全文文件保留；重新打开后又回到列表
- [ ] 精读网页能访问，站点首页有链接指向它
- [ ] issue 标题、正文、评论没有被插入到 shell 里；工作流与每日抓取共用写 data 分支的并发组
- [ ] 测试覆盖上述行为；用一个真实 issue 在 GitHub 上走通一遍
