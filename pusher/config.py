"""本机配置：KEY=VALUE 格式的 env 文件。默认 ~/.config/keed/keed.env，可用环境变量 KEED_ENV 指定。

webhook 只从这个文件读取，不读进程环境变量，也不进入仓库。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_ENV = "~/.config/keed/keed.env"
FORMATS = ("markdown", "text")


class ConfigError(Exception):
    pass


@dataclass
class Config:
    webhook: str = ""
    site: str = "https://kangqingfei.cn/keed"
    repo: str = "kangqf/keed"
    fmt: str = "markdown"
    per_cat: int = 5
    path: str = ""


def parse_env(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, val = line.split("=", 1)
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        out[key.strip()] = val
    return out


def load_config(environ: dict[str, str] | None = None) -> Config:
    environ = os.environ if environ is None else environ
    path = Path(os.path.expanduser(environ.get("KEED_ENV") or DEFAULT_ENV))
    try:
        values = parse_env(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        values = {}
    cfg = Config(path=str(path))
    cfg.webhook = values.get("KEED_SEATALK_WEBHOOK", "")
    cfg.site = (values.get("KEED_SITE") or cfg.site).rstrip("/")
    cfg.repo = values.get("KEED_REPO") or cfg.repo
    if values.get("KEED_FORMAT"):
        cfg.fmt = values["KEED_FORMAT"].strip().lower()
    if cfg.fmt not in FORMATS:
        raise ConfigError(f"KEED_FORMAT 只能是 {' 或 '.join(FORMATS)}，现在是 {cfg.fmt!r}（{path}）")
    if values.get("KEED_PER_CAT"):
        try:
            cfg.per_cat = int(values["KEED_PER_CAT"])
        except ValueError:
            cfg.per_cat = 0
        if cfg.per_cat < 1:
            raise ConfigError(f"KEED_PER_CAT 应为正整数，现在是 {values['KEED_PER_CAT']!r}（{path}）")
    return cfg
