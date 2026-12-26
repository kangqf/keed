# 05: launchd 安装与本机常驻运行

**What to build:** 在用户的 Mac（仓库位于 `~/code/keed`，Python 3.14）上，用一条 `install` 命令完成本机部署：生成 launchd 配置（每 15 分钟运行一次，加载时也运行一次），日志写到本机文件，然后加载。另外提供卸载和查看状态的方法，并在 README 里写明 env 文件的位置和字段。

**Blocked by:** 04

**Status:** done（真机加载和 SeaTalk 实际显示留到 11 验收）

- [x] `install` 生成的 plist 里，路径、Python 解释器、日志位置都正确；重复执行不会产生重复任务
- [x] 有卸载命令，以及查看最近一次运行结果的方法
- [x] README 写明 env 文件（webhook、站点地址、仓库名、消息格式、每类篇数）和状态文件的位置
- [x] 在沙箱里验证生成的 plist 能通过 plutil 或 XML 校验；真机加载留到 11 验收

## Comments

- 2026-12-27 实现在 `pusher/launchd.py`，入口 `python3 -m pusher install | uninstall | status`；测试 `tests/test_pusher_launchd.py`。接缝仍是 `pusher.cli.main`，新增注入 `launchctl=`（`launchctl(args) -> (退出码, 输出)`）、`home=`（LaunchAgents 和日志都在它下面）、`python=`、`repo_root=`、`uid=`；测试里不调用真的 launchctl。
- plist：Label `io.github.kangqf.keed.pusher`，`ProgramArguments` = [执行 install 时 `sys.executable` 的绝对路径（`os.path.abspath`，**不解析符号链接**，免得 brew 升级后指向被删的 Cellar 目录）, `-m`, `pusher`, `run`]，`WorkingDirectory` = 仓库根，`StartInterval` 900，`RunAtLoad` true，stdout/stderr → `~/Library/Logs/keed/pusher.log`，`EnvironmentVariables` 只有 `KEED_ENV`（env 文件绝对路径）。沙箱没有 plutil，用 plistlib 读回逐字段比对，另外 `xmllint --noout` 通过。
- install 顺序：检查 env 文件存在且有 webhook（缺了打印模板、退出码 2、不写 plist 不调 launchctl；权限不是 600 只提醒）→ `bootout gui/<uid>/<label>`（失败忽略）→ 写 plist → `enable` → `bootstrap gui/<uid> <plist>`。enable 放在 bootstrap 前面：任务被 `launchctl disable` 过时 bootstrap 会失败。bootstrap 失败时打印 launchctl 输出、退出码 1，提示稍等再 install（bootout 偶尔是异步的）。
- uninstall：`bootout` + 删除 plist，不执行 `disable`（避免在 launchd 的覆盖数据库里留下记录），env、状态文件和日志保留。
- status：plist 是否存在；`launchctl print` 里的 path/state/pid/runs/last exit code/run interval；日志最后 20 行；状态文件原文。已加载退出码 0，否则 1。
- 日志截断：每次 `run` 开始时日志超过 1MB 就**原地**截断到最后 200KB（从整行开始）。原地改写是因为 launchd 以追加方式打开日志并作为本进程的 stdout，换新文件会让本次输出写进已删除的旧文件。`run` 每次先打一行 `[YYYY-MM-DD HH:MM] run`，日志里能看出每次运行的时间。
- 非 macOS 上执行 install/uninstall/status 直接报错退出（没有注入 launchctl 时）。
- 待 11 真机确认：`launchctl print` 的字段名在用户的 macOS 版本上是否一致；列表项两格缩进续行、`m.html#<id>` 锚点、URL 里 `__biz` 下划线在 SeaTalk 手机端的显示（票 04 遗留）。
