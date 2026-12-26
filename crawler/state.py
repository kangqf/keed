"""已处理文章记录：state/seen.tsv，每行 `id<TAB>YYYY-MM-DD`，按日期清理。"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path


class Seen:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.data: dict[str, str] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                parts = line.strip().split("\t")
                if len(parts) >= 2 and parts[0]:
                    self.data[parts[0]] = parts[1]

    def __contains__(self, key: str) -> bool:
        return key in self.data

    def add(self, key: str, day: str) -> None:
        self.data.setdefault(key, day)

    def prune(self, today: date, keep_days: int) -> int:
        cutoff = (today - timedelta(days=keep_days)).isoformat()
        old = [k for k, d in self.data.items() if d < cutoff]
        for k in old:
            del self.data[k]
        return len(old)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rows = sorted(self.data.items(), key=lambda kv: (kv[1], kv[0]))
        self.path.write_text("".join(f"{k}\t{d}\n" for k, d in rows), encoding="utf-8")
