#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""把几份 md 里的自绘图(<svg>)拼成一张 HTML 总览,交付前逐张看有没有画坏。
每张图单独放进 iframe:图里的 <style> 只管自己(直接拼在一页会互相改样式,看着像画坏)。
用法: svg_sheet.py <总览.html> <节.md> [<节.md> …]   没有自绘图时不写文件、退出 1。"""
import html
import re
import sys
from pathlib import Path


def svgs(text: str) -> list[str]:
    """最外层的 <svg>:多格图里每格是一个子 <svg>,整张算一张。"""
    out, depth, start = [], 0, 0
    for m in re.finditer(r"<svg\b|</svg>", text):
        if m[0] == "</svg>":
            depth -= 1
            if depth == 0:
                out.append(text[start:m.end()])
            depth = max(depth, 0)
        else:
            start = m.start() if depth == 0 else start
            depth += 1
    if depth:
        raise ValueError("有 <svg> 没闭合")
    return out


def sheet(files: list[Path]) -> tuple[str, int, int]:
    """→ (HTML, 张数, 一行三张时整页大约多高)"""
    out, heights = [], []
    for f in files:
        try:
            found = svgs(f.read_text(encoding="utf-8"))
        except ValueError as e:
            raise SystemExit(f"{f}:{e}") from None
        for svg in found:
            box = re.search(r'viewBox="\s*([-\d.]+)[\s,]+([-\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)', svg)
            h = round(600 * float(box[4]) / float(box[3])) + 20 if box else 400
            doc = "<style>body{margin:0;font-family:sans-serif}body>svg{width:600px;height:auto}</style>" + svg
            out.append(f'<div style="display:inline-block;margin:6px;border:1px solid #ccc;vertical-align:top"><b>{html.escape(f.name)} #{len(out) + 1}</b><br>'
                       f'<iframe style="border:0;width:610px;height:{h}px" srcdoc="{html.escape(doc, quote=True)}"></iframe></div>')
            heights.append(h + 50)
    tall = sum(max(heights[i:i + 3]) for i in range(0, len(heights), 3)) + 50
    return '<!DOCTYPE html><meta charset="utf-8"><title>自绘图总览</title>\n' + "\n".join(out), len(out), tall


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    page, n, tall = sheet([Path(a) for a in sys.argv[2:]])
    if not n:
        raise SystemExit("没有自绘图")
    Path(sys.argv[1]).write_text(page, encoding="utf-8")
    print(f"{n} 张自绘图 → {sys.argv[1]};截图窗口取 1960,{tall}")
