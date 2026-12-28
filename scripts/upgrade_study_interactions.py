#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""把既有 Study Pages 的学习交互层升级到当前模板版本。

只替换受控区域：阅读进度 CSS/节点/JS、学习标记 CSS、批注 LaTeX 阅览运行时、
学习标记 JS、课程级记录运行时。正文、目录、公式、图片与 data-project/data-page
均保持原样。脚本可重复运行。

标记存在浏览器里,不在 HTML 里:data-project/data-page 不动,升级后的页面第一次打开时
自己把旧存储里本页的标记合并过来(templates/base.html 的 takeOld)。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lang import of_html, ui  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "base.html"
RECORDS_RUNTIME = ROOT / "templates" / "learning-records-runtime.js"
MEMO_LATEX_RUNTIME = ROOT / "templates" / "memo-latex-runtime.html"
STAMP = "<!-- MTSN_STUDY_INTERACTIONS_V14 -->"
OLD_STAMPS = ("<!-- MTSN_STUDY_INTERACTIONS_V1 -->", "<!-- MTSN_STUDY_INTERACTIONS_V2 -->",
              "<!-- MTSN_STUDY_INTERACTIONS_V3 -->", "<!-- MTSN_STUDY_INTERACTIONS_V4 -->",
              "<!-- MTSN_STUDY_INTERACTIONS_V5 -->", "<!-- MTSN_STUDY_INTERACTIONS_V6 -->",
              "<!-- MTSN_STUDY_INTERACTIONS_V7 -->", "<!-- MTSN_STUDY_INTERACTIONS_V8 -->",
              "<!-- MTSN_STUDY_INTERACTIONS_V9 -->", "<!-- MTSN_STUDY_INTERACTIONS_V10 -->",
              "<!-- MTSN_STUDY_INTERACTIONS_V11 -->", "<!-- MTSN_STUDY_INTERACTIONS_V12 -->",
              "<!-- MTSN_STUDY_INTERACTIONS_V13 -->", STAMP)
CSS_START = "  /* ============ 没搞懂 / 批注"
CSS_END = "  /* ============ 常驻「← 总览」"
JS_START = "  /* ================= 没搞懂 / 批注（块级标记） ================="
SCRIPT_END = "\n})();\n</script>"
PROGRESS_CSS_START = "  /* ---------- 进度条 ---------- */"
PROGRESS_CSS_END = "  /* ---------- 顶部条（移动端目录开关） ---------- */"
PROGRESS_JS_START = "  /* ---------- 阅读进度条 ---------- */"
PROGRESS_JS_END = "  /* 程序化滚动（点击目录跳转）期间"
PROGRESS_NODES = re.compile(
    r'<div id="progress"></div>(?:\s*<div id="progressLabel"[^>]*>.*?</div>)?',
    flags=re.S,
)

RECORDS_SCRIPT = re.compile(
    r'<script>\s*\(function \(\) \{\s*"use strict";\s*'
    r'var PROJ = document\.body\.dataset\.project \|\| "notes";\s*'
    r'var PAGE = document\.body\.dataset\.page \|\| "page";\s*'
    r'if \(PAGE === "index"\) return;.*?</script>',
    flags=re.S,
)
MEMO_LATEX_SCRIPT = re.compile(
    r'<script>\s*/\* Temml 0\.13\.4 .*?window\.mtsnTemmlReady\s*=\s*\(function \(\) \{.*?</script>',
    flags=re.S,
)


def between(text: str, start: str, end: str, label: str) -> str:
    if text.count(start) != 1:
        raise ValueError(f"{label} 起点应恰好出现一次，实际 {text.count(start)} 次")
    i = text.index(start)
    j = text.find(end, i)
    if j < 0:
        raise ValueError(f"找不到 {label} 终点")
    return text[i:j]


def template_parts() -> tuple[str, str, str, str, str, str, str]:
    base = TEMPLATE.read_text(encoding="utf-8")
    css = between(base, CSS_START, CSS_END, "模板标记 CSS")
    js = between(base, JS_START, SCRIPT_END, "模板标记 JS")
    progress_css = between(base, PROGRESS_CSS_START, PROGRESS_CSS_END, "模板进度 CSS")
    progress_js = between(base, PROGRESS_JS_START, PROGRESS_JS_END, "模板进度 JS")
    progress_match = PROGRESS_NODES.search(base)
    if not progress_match or 'id="progressLabel"' not in progress_match.group(0):
        raise ValueError("模板阅读进度节点不完整")
    progress_nodes = progress_match.group(0)
    memo_latex = MEMO_LATEX_RUNTIME.read_text(encoding="utf-8").strip()
    runtime = RECORDS_RUNTIME.read_text(encoding="utf-8").rstrip()
    if "MTSN_MEMO_LATEX_RUNTIME_VERSION" not in memo_latex or "mtsnTemmlReady" not in memo_latex:
        raise ValueError("批注 LaTeX 阅览运行时不完整")
    if "highlight_added" not in runtime or "highlights:" not in runtime:
        raise ValueError("学习记录运行时尚未包含荧光重点合同")
    return css, js, memo_latex, runtime, progress_css, progress_js, progress_nodes


def upgrade_text(text: str, css: str, js: str, memo_latex: str, runtime: str,
                 progress_css: str, progress_js: str, progress_nodes: str) -> str:
    if not re.search(r'<body\b[^>]*\bdata-project="[^"]+"[^>]*\bdata-page="[^"]+"', text):
        raise ValueError("body 缺 data-project/data-page，不能安全迁移")
    if 'id="recordFileDock"' not in text:
        raise ValueError("缺学习记录面板；请先运行 enable_learning_records.py")
    # 模板片段是中文界面:先照页面的 <html lang> 换过来,不然英文页升级一次界面就变回中文
    css, js, memo_latex, runtime, progress_css, progress_js, progress_nodes = (
        ui(x, of_html(text)) for x in (css, js, memo_latex, runtime, progress_css, progress_js, progress_nodes))

    old_css = between(text, CSS_START, CSS_END, "页面标记 CSS")
    old_js = between(text, JS_START, SCRIPT_END, "页面标记 JS")
    old_progress_css = between(text, PROGRESS_CSS_START, PROGRESS_CSS_END, "页面进度 CSS")
    old_progress_js = between(text, PROGRESS_JS_START, PROGRESS_JS_END, "页面进度 JS")
    text = (text.replace(old_css, css, 1).replace(old_js, js, 1)
            .replace(old_progress_css, progress_css, 1).replace(old_progress_js, progress_js, 1))
    if len(PROGRESS_NODES.findall(text)) != 1:
        raise ValueError("阅读进度节点应恰好一组")
    text = PROGRESS_NODES.sub(progress_nodes, text, count=1)
    labels = text.count('id="progressLabel"')
    if labels != 1:   # 标签在别处（如 topbar 内）时上一步会再插一份，id 重复
        raise ValueError(f'id="progressLabel" 应恰好一份，实际 {labels} 份；页面的标签不在 #progress 之后，需手工并入')
    text = re.sub(r'#progress(?:,\s*#progressLabel)?,\s*#topbar',
                  '#progress, #progressLabel, #topbar', text, count=1)

    # 有的旧页已有一份未标版本的 Temml loader；其余旧页没有。统一替换或在标记脚本前补一份。
    memo_matches = list(MEMO_LATEX_SCRIPT.finditer(text))
    if len(memo_matches) > 1:
        raise ValueError(f"批注 LaTeX 阅览运行时应至多一份，实际 {len(memo_matches)} 份")
    if memo_matches:
        text = text[: memo_matches[0].start()] + memo_latex + text[memo_matches[0].end() :]
    else:
        js_i = text.index(JS_START)
        script_i = text.rfind("<script", 0, js_i)
        if script_i < 0:
            raise ValueError("找不到学习标记脚本标签，不能插入批注 LaTeX 运行时")
        text = text[:script_i] + memo_latex + "\n\n" + text[script_i:]

    # 有的旧页已有独立运行时；有的早期实验把运行时揉进标记脚本。
    # 前一步统一替换标记脚本后，这里替换已有独立运行时或补上一份。
    runtime_tag = "<script>\n" + runtime + "\n</script>"
    matches = list(RECORDS_SCRIPT.finditer(text))
    if len(matches) > 1:
        raise ValueError(f"学习记录运行时应至多一份，实际 {len(matches)} 份")
    if matches:
        text = text[: matches[0].start()] + runtime_tag + text[matches[0].end() :]
    else:
        if text.count("</body>") != 1:
            raise ValueError("</body> 锚点应恰好出现一次")
        text = text.replace("</body>", runtime_tag + "\n</body>", 1)

    for old_stamp in OLD_STAMPS:
        text = text.replace(old_stamp + "\n", "").replace("\n" + old_stamp, "")
    return text.replace("</head>", STAMP + "\n</head>", 1)


def migrate(path: Path, *parts: str) -> str:
    after = upgrade_text(path.read_text(encoding="utf-8"), *parts).encode("utf-8")
    if path.read_bytes() == after:
        return "already-current"
    path.write_bytes(after)
    return "upgraded"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html", nargs="+", type=Path, help="要升级的 Study Page HTML")
    args = parser.parse_args()
    try:
        parts = template_parts()
    except (OSError, ValueError) as exc:
        raise SystemExit(f"ERROR: {exc}")
    failed = upgraded = False
    for path in args.html:
        try:
            state = migrate(path, *parts)
            upgraded |= state == "upgraded"
            print(f"{path}: {state}")
        except (OSError, ValueError) as exc:
            failed = True
            print(f"{path}: ERROR: {exc}")
    if upgraded:
        print("有总览页的，重跑一次 build_index.py：旧总览页数不到升级后讲页里的标记")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
