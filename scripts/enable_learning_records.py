#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""给既有 Study Pages 补上课程级 learning-records 运行时。

新页面应由 build_html.py 直接生成；本脚本只用于不重建正文的存量页面迁移。
它插入模板中的记录面板，再接上 upgrade_study_interactions.py 的升级：记录运行时和页面的
标记脚本必须是同一版，不然运行时读不到标记，记录文件会一直记成空的，也不报错。不改学习内容。
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import upgrade_study_interactions as interactions
from lang import of_html, ui

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "base.html"


def template_parts() -> tuple[str, str]:
    base = TEMPLATE.read_text(encoding="utf-8")
    css_match = re.search(
        r"(  /\* 课程级学习记录:.*?)(?=\n\n  section\.block \{)",
        base,
        flags=re.S,
    )
    dock_match = re.search(r'(<div id="recordFileDock">.*?</div>)', base)
    if not css_match or not dock_match:
        raise SystemExit("ERROR: base.html 中找不到 learning-records 模板片段")
    return css_match.group(1), dock_match.group(1)


def migrate(path: Path, css: str, dock: str, parts: tuple[str, ...]) -> str:
    text = path.read_text(encoding="utf-8")
    if 'id="recordFileDock"' in text:
        return "already-enabled"
    if not re.search(r'<body\b[^>]*\bdata-project="[^"]+"[^>]*\bdata-page="[^"]+"', text):
        raise ValueError("body 缺 data-project/data-page，不能安全迁移")

    style_anchor = "\n\n  section.block {"
    scrim_anchor = '<div id="scrim"></div>'
    for name, anchor in (("CSS", style_anchor), ("scrim", scrim_anchor)):
        if text.count(anchor) != 1:
            raise ValueError(f"{name} 锚点应恰好出现一次，实际 {text.count(anchor)} 次")

    css, dock = (ui(x, of_html(text)) for x in (css, dock))
    text = text.replace(style_anchor, "\n\n" + css + style_anchor, 1)
    text = text.replace(scrim_anchor, scrim_anchor + "\n" + dock, 1)
    path.write_text(interactions.upgrade_text(text, *parts), encoding="utf-8")
    return "enabled"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html", nargs="+", type=Path, help="要迁移的 Study Page HTML")
    args = parser.parse_args()
    css, dock = template_parts()
    parts = interactions.template_parts()
    failed = False
    for path in args.html:
        try:
            print(f"{path}: {migrate(path, css, dock, parts)}")
        except (OSError, ValueError) as exc:
            failed = True
            print(f"{path}: ERROR: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
