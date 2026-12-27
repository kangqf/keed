"""票 19：feed+ 新建的分类保存在 config/categories_extra.txt，加载配置时排在「综合」(misc) 前面。"""
from __future__ import annotations

from crawler.config import load_config


def test_extra_categories_are_loaded_before_misc_in_file_order(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/categories_extra.txt").write_text(
        "# 机器维护\n\nai-sec\tAI 安全  # #5\nc-1a2b3c\t供应链 与 开源  # #9\nhw\tHardware\n", encoding="utf-8")
    cfg = load_config(root=tmp_path)
    ids = [c["id"] for c in cfg["categories"]]
    assert ids == ["vuln", "web", "redteam", "binary", "mobile", "threat", "cloud", "ai-sec", "c-1a2b3c", "hw", "misc"]
    names = {c["id"]: c["name"] for c in cfg["categories"]}
    assert names["c-1a2b3c"] == "供应链 与 开源" and names["hw"] == "Hardware"
    assert cfg["_root"] == str(tmp_path)


def test_missing_extra_file_leaves_categories_unchanged(tmp_path):
    assert [c["id"] for c in load_config(root=tmp_path)["categories"]][-1] == "misc"
    assert len(load_config(root=tmp_path)["categories"]) == 8
