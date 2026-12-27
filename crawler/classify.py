"""两层分类：OPML 分组映射 → 标题/摘要关键词规则 → misc。另判断 highlight。
源在 OPML 里用 keedCategory 固定了分类（feed+ 命令）时，直接用它。"""
from __future__ import annotations

from .util import KeywordMatcher


def _expand_years(keywords, year: int | None):
    """highlight 词里的 {year}/{last_year} 换成运行当天的年份和上一年（"新年份 CVE"）。"""
    out = []
    for kw in keywords or []:
        if "{year}" in kw or "{last_year}" in kw:
            if year is None:
                continue
            kw = kw.replace("{year}", str(year)).replace("{last_year}", str(year - 1))
        out.append(kw)
    return out


class Classifier:
    def __init__(self, cfg: dict, year: int | None = None):
        self.cat_ids = [c["id"] for c in cfg.get("categories", [])]
        self.group_map = {k.lower(): v for k, v in (cfg.get("group_map") or {}).items()}
        self.rules = [(r["cat"], KeywordMatcher(r.get("kw", []))) for r in cfg.get("keyword_rules", [])]
        self.highlight = KeywordMatcher(_expand_years(cfg.get("highlight", []), year))
        self.exclude = KeywordMatcher(cfg.get("exclude_keywords", []))
        self.fallback = "misc" if "misc" in self.cat_ids else (self.cat_ids[-1] if self.cat_ids else "misc")

    def category(self, group: str, title: str, abstract: str = "", pinned: str = "") -> str:
        if pinned and pinned in self.cat_ids:
            return pinned
        mapped = self.group_map.get((group or "").lower())
        if mapped and mapped != "auto" and mapped in self.cat_ids:
            return mapped
        for text in (title, (abstract or "")[:200]):
            for cat, m in self.rules:
                if m.find(text):
                    return cat
        return self.fallback

    def hot(self, title: str) -> str | None:
        return self.highlight.find(title)

    def excluded(self, title: str) -> bool:
        return self.exclude.find(title) is not None
