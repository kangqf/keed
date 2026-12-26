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

## Comments

**2026-12-27 实现（t/13-images）真实网络测试**：沙箱里用真实 feed、真实图片下载跑 `handle_issue`，GitHub 客户端换成只记录、不写入的假客户端（不改真实 issue），每日列表用线上 `feed/2026-12-27.json`。

| 文章 | 来源 | 正文里的图 | 保存 | 失败 | PNG 总大小 | 耗时 |
|---|---|---|---|---|---|---|
| 美团技术团队「从代码生成到可信交付：美团 AIDE 数据研发 Agent 实践」（1cd70ebf9d8e） | 博客，feed 自带全文 | 11 | 11（都是 1000 宽，高 390–515） | 0 | 354,723 字节（约 346KB，单张 20–42KB） | 2.8 秒 |
| 公众号「CVE-2025-54068 实战：打穿 Livewire 站点并落地 WebShell」（4d69e448c59e） | wechat2rss，feed 自带全文 | 17 | 17（最小 220x220） | 0 | 299,496 字节（约 292KB，单张 2–60KB） | 3.6 秒 |

- 两篇都没有失败的图，所以没有失败原因可记。成功评论分别是「图片保存 11 张、失败 0 张」和「图片保存 17 张、失败 0 张」。
- 美团图床的地址后缀是 .png，但因为请求头 Accept 里带了 image/webp，服务器实际返回的是 `image/webp`（单张 33–111KB），Pillow 能正常解码。
- wechat2rss 全文里的图片地址不是 mmbiz.qpic.cn，而是 `wechat2rss.xlab.app/img-proxy/?k=…&u=<mmbiz 地址>`，地址在 `data-src`/`src` 里。文章本身是微信域名，所以照样带 `Referer: https://mp.weixin.qq.com/`。
- Referer 规则的实测（直接请求 mmbiz.qpic.cn 上的同一张 PNG）：带 `Referer: https://mp.weixin.qq.com/` 返回 image/png 214,762 字节（1000x649）；不带 Referer 结果一样；带别的站点做 Referer，返回的是 140x140 的 JPEG 占位图（「此图片来自微信公众平台」）。所以公众号图片绝对不能带文章以外站点的 Referer。
- 同一篇公众号里有一张分隔线 GIF 出现了 3 次，每次都单独下载、单独编号保存（13–15.png，每张 3,945 字节）。同一张图在一篇文章里没有去重，这是有意的：N 严格按出现顺序递增。
