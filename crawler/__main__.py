"""keed crawler CLI.

    python -m crawler daily --data <data 分支检出目录>
    python -m crawler refresh-opml
    python -m crawler mark --data <dir> --issue <N> [--push]   # 精读：抓全文（--push：提交并推送 data 分支）
    python -m crawler reading --data <dir> [--push]            # 重建 reading.json / done.json
    python -m crawler feed --issue <N> [--action opened|reopened] [--data <dir>] [--push]
                                                               # 订阅源命令 issue（--push：提交并推送 main）
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="crawler")
    ap.add_argument("--config", help="config/keed.yml 路径")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("daily", help="每日抓取")
    d.add_argument("--data", required=True)
    ro = sub.add_parser("refresh-opml", help="从上游更新 OPML 副本")
    ro.add_argument("--summary", help="把变化摘要（markdown，用作 PR 正文）写到这个文件")
    m = sub.add_parser("mark", help="处理精读 issue")
    m.add_argument("--data", required=True)
    m.add_argument("--issue", type=int, required=True)
    m.add_argument("--push", action="store_true", help="处理完提交并推送 data 分支（带重试）")
    r = sub.add_parser("reading", help="重建 reading.json / done.json")
    r.add_argument("--data", required=True)
    r.add_argument("--push", action="store_true", help="重建后提交并推送 data 分支（带重试）")
    fc = sub.add_parser("feed", help="处理订阅源命令 issue（feed+ / feed- / group-）")
    fc.add_argument("--issue", type=int, required=True)
    fc.add_argument("--action", default="opened", help="issues 事件的 action；reopened 且已生效 = 撤销")
    fc.add_argument("--data", help="data 分支检出目录（统计近 7 天收录篇数）")
    fc.add_argument("--push", action="store_true", help="改完提交并推送 main（带重试）")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)

    if args.cmd == "daily":
        from .daily import run_daily
        run_daily(Path(args.data), cfg)
        return 0
    if args.cmd == "refresh-opml":
        from .opml_refresh import refresh
        return refresh(cfg, args.summary)
    if args.cmd == "mark":
        from .reading import DataRepo, handle_issue
        repo = DataRepo(Path(args.data)) if args.push else None
        return handle_issue(Path(args.data), cfg, args.issue, repo=repo)
    if args.cmd == "reading":
        from .gh import GitHubClient
        from .reading import DataRepo, publish, rebuild_reading
        gh = GitHubClient.from_env(cfg["repo"])
        rebuild_reading(Path(args.data), cfg, gh=gh)
        if args.push:
            publish(Path(args.data), cfg, gh, DataRepo(Path(args.data)), "data: 重建待读和已读列表")
        return 0
    if args.cmd == "feed":
        from .feedcmd import MainRepo, handle_feed_issue
        root = Path(cfg["_root"])
        return handle_feed_issue(root, cfg, args.issue, data_dir=Path(args.data) if args.data else None,
                                 action=args.action, repo=MainRepo(root, cfg) if args.push else None)
    return 1


if __name__ == "__main__":
    sys.exit(main())
