"""两层分类：OPML 分组映射 → 标题/摘要关键词规则 → misc。另判断 highlight。"""
from __future__ import annotations

from .util import KeywordMatcher


class Classifier:
    def __init__(self, cfg: dict):
        self.cat_ids = [c["id"] for c in cfg.get("categories", [])]
        self.group_map = {k.lower(): v for k, v in (cfg.get("group_map") or {}).items()}
        self.rules = [(r["cat"], KeywordMatcher(r.get("kw", []))) for r in cfg.get("keyword_rules", [])]
        self.highlight = KeywordMatcher(cfg.get("highlight", []))
        self.exclude = KeywordMatcher(cfg.get("exclude_keywords", []))
        self.fallback = "misc" if "misc" in self.cat_ids else (self.cat_ids[-1] if self.cat_ids else "misc")

    def category(self, group: str, title: str, abstract: str = "") -> str:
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
