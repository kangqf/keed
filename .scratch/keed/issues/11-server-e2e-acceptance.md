# 11: 服务端端到端验收

**What to build:** 在真实环境里走通服务端的完整流程：Actions 每日抓取 → Pages 发布 → 本机 launchd 在工作日推送 SeaTalk 摘要 → 点 📖 → 全文生成 → 在手机上关闭 issue → 文章从待读列表移除。

**Blocked by:** 05, 07

**Status:** ready-for-human

- [ ] 连续 3 个工作日（包含一个周一）都按时收到摘要，周一的摘要合并了周末的内容
- [ ] Mac 合盖或关机后再开机，会自动补推，并且没有重复推送
- [ ] 在 SeaTalk 和网页上各点一次 📖，大约 1 分钟内待读列表里出现这篇文章
- [ ] 关闭 issue 后，大约 10 分钟内（考虑 Cloudflare 和 Pages 的缓存）这篇文章从待读列表消失
- [ ] 项目跑通后，更换本次对话里出现过的 PAT 和 SeaTalk webhook
