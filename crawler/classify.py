"""分类：源在 OPML 里用 keedCategory 固定了分类（feed+ 命令）时直接用它；否则在源所属大类里分：
rules 大类（安全资讯）走两层规则 OPML 分组映射 → 标题/摘要关键词规则 → 大类的 misc，
其他大类都进这个大类的第一个分类。另判断 highlight。大类见 config.py 的说明。"""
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
        cats = cfg.get("categories", [])
        self.cat_ids = [c["id"] for c in cats]
        sections = cfg.get("sections") or [{"id": "", "rules": True, "categories": list(self.cat_ids)}]
        first = sections[0]["id"]
        # 分类 → 大类：以 categories 上的 section 为准（包含 feed+ 新建的分类），没有的属于第一个大类
        self.cat_section = {c["id"]: c.get("section", first) for c in cats}
        self.sections: dict[str, dict] = {}
        for s in sections:
            ids = [cid for cid in self.cat_ids if self.cat_section.get(cid) == s["id"]]
            fallback = ("misc" if "misc" in ids else ids[-1]) if s.get("rules") else ids[0] if ids else ""
            self.sections[s["id"]] = {"rules": bool(s.get("rules")), "cats": set(ids),
                                      "fallback": fallback or (self.cat_ids[-1] if self.cat_ids else "misc")}
        self.first = first
        self.group_map = {k.lower(): v for k, v in (cfg.get("group_map") or {}).items()}
        self.rules = [(r["cat"], KeywordMatcher(r.get("kw", []))) for r in cfg.get("keyword_rules", [])]
        self.highlight = KeywordMatcher(_expand_years(cfg.get("highlight", []), year))
        self.exclude = KeywordMatcher(cfg.get("exclude_keywords", []))
        self.fallback = self.sections[first]["fallback"]

    def category(self, group: str, title: str, abstract: str = "", pinned: str = "",
                 section: str | None = None) -> str:
        """section：源所属大类（None 表示第一个大类）。"""
        if pinned and pinned in self.cat_ids:
            return pinned
        sec = self.sections.get(self.first if section is None else section) or self.sections[self.first]
        if not sec["rules"]:
            return sec["fallback"]
        mapped = self.group_map.get((group or "").lower())
        if mapped and mapped != "auto" and mapped in sec["cats"]:
            return mapped
        for text in (title, (abstract or "")[:200]):
            for cat, m in self.rules:
                if cat in sec["cats"] and m.find(text):
                    return cat
        return sec["fallback"]

    def section_of(self, cat_id: str) -> str:
        """分类所属的大类 id。"""
        return self.cat_section.get(cat_id, self.first)

    def hot(self, title: str) -> str | None:
        return self.highlight.find(title)

    def excluded(self, title: str) -> bool:
        return self.exclude.find(title) is not None
