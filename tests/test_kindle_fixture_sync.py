"""跨端样本同步检查：kindle/tests/fixtures/keed 必须与 tests/fixtures/reading 逐字节一致。

阅读器的 test_core / preview 回放使用 kindle/ 下的副本；抓取端重新生成样本后
（KEED_UPDATE_FIXTURES=1 pytest ...），在 kindle/ 下运行 `make keed-fixtures` 同步。
"""
import filecmp
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "tests" / "fixtures" / "reading"
DST = ROOT / "kindle" / "tests" / "fixtures" / "keed"


def _files(base: Path) -> set:
    return {p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()}


def test_kindle_keed_fixtures_match_reading_fixtures():
    src, dst = _files(SRC), _files(DST)
    assert src, "tests/fixtures/reading 为空"
    assert src == dst, f"文件列表不一致（在 kindle/ 下运行 make keed-fixtures）：{sorted(src ^ dst)}"
    stale = [n for n in sorted(src) if not filecmp.cmp(SRC / n, DST / n, shallow=False)]
    assert not stale, f"内容不一致（在 kindle/ 下运行 make keed-fixtures）：{stale}"
