"""票 19：feed+ 新建的分类保存在 config/categories_extra.txt；加载配置时放进 CustomRSS 所在的大类（个人资讯）。"""
from __future__ import annotations

from crawler.config import load_config


def test_extra_categories_are_loaded_into_custom_section_in_file_order(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/categories_extra.txt").write_text(
        "# 机器维护\n\nai-sec\tAI 安全  # #5\nc-1a2b3c\t供应链 与 开源  # #9\nhw\tHardware\n", encoding="utf-8")
    cfg = load_config(root=tmp_path)
    ids = [c["id"] for c in cfg["categories"]]
    assert ids == ["vuln", "web", "redteam", "binary", "mobile", "threat", "cloud", "misc",
                   "vendor", "agent", "people", "zh", "personal", "ai-sec", "c-1a2b3c", "hw", "feedly", "media"]
    names = {c["id"]: c["name"] for c in cfg["categories"]}
    assert names["c-1a2b3c"] == "供应链 与 开源" and names["hw"] == "Hardware"
    assert {c["id"]: c["section"] for c in cfg["categories"]}["hw"] == "personal"
    assert cfg["_root"] == str(tmp_path)


def test_missing_extra_file_leaves_categories_unchanged(tmp_path):
    cfg = load_config(root=tmp_path)
    assert [c["id"] for c in cfg["categories"]][-4:] == ["zh", "personal", "feedly", "media"]
    assert len(cfg["categories"]) == 15


def test_extras_go_before_misc_when_custom_rss_is_in_a_rules_section(tmp_path):
    """CustomRSS 所在大类有 misc 时（旧配置：只有一个大类），新分类插在 misc 前面。"""
    from crawler.config import ExtraCategory, merge_categories

    base = [{"id": "vuln", "name": "漏洞", "section": "s"}, {"id": "misc", "name": "综合", "section": "s"},
            {"id": "p", "name": "个人", "section": "p"}]
    out = merge_categories(base, [ExtraCategory("x", "X", 1)], "s")
    assert [c["id"] for c in out] == ["vuln", "x", "misc", "p"]
    assert merge_categories(base, [ExtraCategory("x", "X", 1)], "p")[-1] == {"id": "x", "name": "X", "section": "p"}
