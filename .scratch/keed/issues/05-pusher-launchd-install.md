# 05: launchd 安装与本机常驻运行

**What to build:** 在用户的 Mac（仓库位于 `~/code/keed`，Python 3.14）上，用一条 `install` 命令完成本机部署：生成 launchd 配置（每 15 分钟运行一次，加载时也运行一次），日志写到本机文件，然后加载。另外提供卸载和查看状态的方法，并在 README 里写明 env 文件的位置和字段。

**Blocked by:** 04

**Status:** ready-for-agent

- [ ] `install` 生成的 plist 里，路径、Python 解释器、日志位置都正确；重复执行不会产生重复任务
- [ ] 有卸载命令，以及查看最近一次运行结果的方法
- [ ] README 写明 env 文件（webhook、站点地址、仓库名、消息格式、每类篇数）和状态文件的位置
- [ ] 在沙箱里验证生成的 plist 能通过 plutil 或 XML 校验；真机加载留到 11 验收
