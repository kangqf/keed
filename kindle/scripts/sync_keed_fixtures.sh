#!/bin/sh
# keed: 本脚本整个是 keed 新增。
# 把仓库根目录的跨端样本 tests/fixtures/reading/ 同步到 kindle/tests/fixtures/keed/，
# 供 test_core 与 preview 的假网络回放使用（样本由票 06 的抓取端测试生成，三端共用）。
#
#   sh scripts/sync_keed_fixtures.sh          同步（复制并删除多余文件）
#   sh scripts/sync_keed_fixtures.sh --check  只校验：两边逐字节一致返回 0，否则列出差异并返回 1
#
# 在 kindle/ 目录或任意目录运行均可。kindle/ 被单独取出（没有上层仓库）时跳过校验。
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
SRC=$HERE/../tests/fixtures/reading
DST=$HERE/tests/fixtures/keed

if [ ! -d "$SRC" ]; then
    echo "keed 样本：找不到 $SRC（kindle/ 不在 keed 仓库内），跳过"
    exit 0
fi

if [ "${1:-}" = "--check" ]; then
    if diff -r "$SRC" "$DST" >/dev/null 2>&1; then
        echo "keed 样本：kindle/tests/fixtures/keed 与 tests/fixtures/reading 一致"
        exit 0
    fi
    echo "keed 样本已过期：kindle/tests/fixtures/keed 与 tests/fixtures/reading 不一致" >&2
    diff -rq "$SRC" "$DST" >&2 || true
    echo "请在 kindle/ 下运行 sh scripts/sync_keed_fixtures.sh 后重新测试" >&2
    exit 1
fi

rm -rf "$DST"
mkdir -p "$DST"
cp -R "$SRC"/. "$DST"/
echo "keed 样本已同步到 $DST"
