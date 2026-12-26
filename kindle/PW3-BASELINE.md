# PW3 基线测试说明（keed）

目的：在给阅读器加 keed 功能（票 09/10）之前，先确认**原版**阅读器能在你的 Kindle Paperwhite 3
（固件 5.16.2.1.1）上正常运行。上游只在 PW4 上做过真机验证，PW3 的帧缓冲、刷新波形、触摸轴方向
都可能不同，这一轮测试的结果决定后续是否需要做机型适配。

> 这份说明只写"keed 需要你做哪些事、看什么、回传什么"。越狱、KUAL、屏蔽 OTA 的具体操作
> **以下面链接的原始文档为准**，这里不重复步骤，避免过时或写错。

## 0. 准备

- 设备：Kindle Paperwhite 3（7th Gen），**设置 → 设备选项 → 设备信息** 里固件版本是 `5.16.2.1.1`
  （LanguageBreak 支持的最高版本；更高版本无法越狱，**不要**联网让它自动升级）。
- 全程保持**飞行模式**，直到第 3 步屏蔽 OTA 完成。
- LanguageBreak 会**清空设备上的全部内容**，先备份书和笔记。

## 1. 越狱（LanguageBreak）

按下面任一份文档操作，并按文档完成 hotfix：

- LanguageBreak 仓库：<https://github.com/notmarek/LanguageBreak>（README 里的 Installation / Applying the Hotfix）
- KindleModding 的 LanguageBreak 页面：<https://kindlemodding.org/jailbreaking/Legacy/LanguageBreak.html>
- MobileRead 讨论帖：<https://www.mobileread.com/forums/showthread.php?t=356872>

完成标志以 LanguageBreak 文档的 FAQ 为准（例如搜索栏输入 `;log` 后右上角出现日志文字）。

## 2. 安装 KUAL（和 MRPI）

- KindleModding：<https://kindlemodding.org/jailbreaking/Legacy/post-jailbreak/installing-kual-mrpi/>
- 上游阅读器的安装前提也要求 KUAL：<https://github.com/koukanana/kindle-news-reader#安装预编译包>

## 3. 先屏蔽 OTA，再开 Wi-Fi

**顺序不能反**：屏蔽 OTA 完成之前，不要关闭飞行模式、不要连 Wi-Fi，否则设备可能自动升级到
LanguageBreak 不支持的固件，越狱失效且无法再越狱。

- KindleModding · Disabling OTA Updates：<https://kindlemodding.org/jailbreaking/Legacy/post-jailbreak/disable-ota.html>
- KindleModding · Prevent Automatic Updates：<https://kindlemodding.org/jailbreaking/prevent-auto-update/>

确认按文档完成（并且根目录已经没有 `update*.bin`、`update.bin.tmp.partial` 这类待安装更新）后，
再关闭飞行模式、连接 Wi-Fi。

## 4. 安装原版阅读器

二选一（功能相同，keed 的 Release 只多带了许可文件和一处内存越界读的修复）：

- keed Release：<https://github.com/kangqf/keed/releases> 里最新的 `newsreader-kindle-*.zip`
  （由 `kindle-v*` tag 触发 `.github/workflows/kindle-release.yml` 编译，软浮点 arm-linux-musleabi）
- 上游 Release：<https://github.com/koukanana/kindle-news-reader/releases> 里的 `newsreader-kindle-v1.1.12.zip`

USB 连接后把 zip 解压出来的三样东西拷到 Kindle 根目录（`/mnt/us`）：

```
newsreader/                → /mnt/us/newsreader/
extensions/newsreader/     → /mnt/us/extensions/newsreader/
documents/新闻.sh          → /mnt/us/documents/
```

启动：**KUAL → 新闻 · 启动**（或书库里打开《新闻》）。停止：**KUAL → 新闻 · 停止**。
细节见上游 README 的「安装（预编译包）」一节。

## 5. 测试项

每一项记录"正常 / 异常 + 现象"，异常的拍照。

| # | 项目 | 怎么测 | 正常的样子 |
|---|---|---|---|
| 1 | 启动与显示 | KUAL 启动 | 几秒内出现书架：标题、4 张入口卡片（腾讯热榜/板块、头条热榜/板块）和离线文章区域，铺满整屏、不偏移、不缺边、字清晰无乱码 |
| 2 | 列表与正文 | 打开腾讯新闻 · 热榜，点第 1 条 | 目录每页 10 条，右上角显示 `HH:MM:SS 更新 · N 条` 且是本地时间；正文能分页显示，页脚有页码 |
| 3 | 刷新 | 在目录/正文里翻页、打开 `⋯` 菜单、进出几次 | 应用内跳转和翻页**不整屏闪黑**，没有明显残影；「加载中」提示框只局部刷新 |
| 4 | 待机唤醒 | 在正文页按电源键待机，等 10 秒再唤醒 | 回到书架并整屏（带闪）刷新，不是白屏或花屏 |
| 5 | 触摸方向 | 点书架上**左上、右下**两个不同的卡片；在正文里**左滑、右滑**；点正文左侧/右侧 | 点哪里打开哪里；左滑 = 下一页，右滑 = 上一页。如果点的位置和响应的位置像是镜像或旋转了，记下具体现象（例如"点左上打开的是右下"） |
| 6 | 物理按键 | PW3 没有翻页键，跳过；只确认 Home/电源键行为 | 电源键能正常待机唤醒 |
| 7 | 退出 | KUAL → 新闻 · 停止 | 回到 Kindle 原生界面，屏幕正常 |

触摸方向不对时，上游提供了 `NEWSREADER_TOUCH_SWAP=1`、`NEWSREADER_TOUCH_INV_X=1`、
`NEWSREADER_TOUCH_INV_Y=1`（见上游 README「环境变量」），可以先不改，把现象回传给我判断。

## 6. 回传什么

1. **日志**：`/mnt/us/newsreader/data/run.log`（USB 连接后就是 `newsreader/data/run.log`）。
   测完立即拷出，不要先删再测；日志里有屏幕规格、fbink 路径、触摸设备、每次请求的结果。
2. **照片**：书架、目录页、正文页各一张；以及第 5 节中每个"异常"项的照片（尽量正对屏幕、能看清残影）。
3. **测试结果**：第 5 节表格逐项"正常/异常 + 现象"。
4. 设备信息页的照片（型号、固件版本），确认是 PW3 + 5.16.2.1.1。
5. 可选（如果你开了 USBNetwork/SSH）：执行 `sh /mnt/us/newsreader/diag.sh` 后拷出
   `/mnt/us/newsreader/data/diag.log`（只读诊断：系统、输入设备、网络、fbink、nr-probe）。

这些材料是票 12（Kindle 真机验收）和后续 PW3 适配的输入。
