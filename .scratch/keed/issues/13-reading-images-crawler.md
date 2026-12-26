# 13: 精读全文保留图片（抓取端）

**What to build:** 处理精读 issue 时，把正文里的图片下载下来，转成适合墨水屏的灰度 PNG，跟全文一起发布。网页版精读列表也能看到这些图。Kindle 端在票 14 处理。

数据约定（在 v1 上只做新增，旧版 Kindle 程序把占位当普通文字显示，不会出问题，所以不升版本号）：
- 段落里的图片用 `[图:N WxH]` 占位，N 从 1 开始编号，W 和 H 是保存后 PNG 的像素宽高。下载或转换失败的图片仍然写成 `[图]`。
- 图片地址：`<site>/a/<id>/<N>.png`。
- 全文 JSON 新增 `images` 字段：`[{"n":1,"w":800,"h":450}, …]`，顺序和正文里出现的顺序一致。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] 从 feed 全文和原网页两种来源都能取出图片地址：支持 `src`、`data-src`（公众号）、`data-original`、`srcset` 里最大的那张；相对地址按文章 URL 补全；跳过 SVG、data: URI 和小于 64×64 的图（图标、表情）
- [ ] 下载时设超时；原图大于 5MB 的跳过；Content-Type 必须是 image/*；公众号图片（mmbiz.qpic.cn 等）带 `Referer: https://mp.weixin.qq.com/`
- [ ] 转换：灰度，宽度超过 1000 就等比缩到 1000，量化成 16 级灰，输出优化过的 PNG；GIF 只取第一帧
- [ ] 每篇最多 20 张，超出部分保留 `[图]` 并说明"图片过多，见原文"；全部图片永久保留
- [ ] reading.html 里在对应位置显示 `<img>`，失败的仍然显示 [图]
- [ ] 成功评论里写明图片保存了几张、失败了几张
- [ ] 跨端样本：tests/fixtures/reading 下至少有一篇带 2 张图的文章（JSON 加 PNG 文件），票 14 的 Kindle 回放测试会用到
- [ ] 测试接缝沿用 handle_issue，图片下载函数可以注入，测试里用 Pillow 生成测试图片；覆盖以上每一条规则
- [ ] 用真实网络各测一篇：一篇带图的博客、一篇带图的公众号（feed 自带全文），结果记到 Comments 里
