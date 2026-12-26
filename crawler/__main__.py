"""keed crawler CLI.

    python -m crawler daily --data <data 分支检出目录>
    python -m crawler refresh-opml
    python -m crawler mark --data <dir> --issue <N>      # 精读：抓全文
    python -m crawler reading --data <dir>               # 重建 reading.json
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
    r = sub.add_parser("reading", help="重建 reading.json")
    r.add_argument("--data", required=True)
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
        from .reading import handle_issue
        return handle_issue(Path(args.data), cfg, args.issue)
    if args.cmd == "reading":
        from .reading import rebuild_reading
        rebuild_reading(Path(args.data), cfg)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
