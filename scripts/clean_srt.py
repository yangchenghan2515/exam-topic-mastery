#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""Clean a .srt subtitle file into readable transcript prose.

Drops index + timestamp lines, strips known caption tags, removes consecutive
duplicate lines (YouTube rolling-caption artifact), joins cues into prose,
and re-wraps into paragraphs at sentence boundaries.

按 cue 块结构解析,不用泛化正则:
- 只有「紧邻时间轴行之前的纯数字行」才是 SRT 序号 —— 字幕正文里的 "2024" 不能被当序号删掉;
- 只剥已知的字幕标签(<i> <b> <c…> <v…> <00:00:00,000> 等)—— 正文里的比较表达式
  `if x < y > z` 不能被 `<[^>]+>` 一口吞掉。两条都是实测踩过的静默数据丢失。
"""
import sys
import re

# 已知字幕标签 + 逐词时间码;别的尖括号内容一律当正文保留
TAG_RE = re.compile(
    r"</?(?:i|b|u|c|v|font|ruby|rt|lang)(?:[.\s][^>]*)?>|<\d{2}:\d{2}:\d{2}[.,]\d{3}>",
    re.I,
)


def clean_srt(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        raw = f.read()
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    texts = []
    for block in re.split(r"\n\s*\n", raw):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        # cue 序号:纯数字且下一行是时间轴,才丢
        if lines[0].isdigit() and len(lines) > 1 and "-->" in lines[1]:
            lines = lines[1:]
        for s in lines:
            if "-->" in s:                 # 时间轴行
                continue
            s = TAG_RE.sub("", s).strip()
            if s:
                texts.append(s)
    # de-dup consecutive identical lines
    deduped = []
    for t in texts:
        if not deduped or deduped[-1] != t:
            deduped.append(t)
    full = re.sub(r"\s+", " ", " ".join(deduped)).strip()
    # paragraph-wrap: ~4 sentences per paragraph
    sentences = re.split(r"(?<=[.!?])\s+", full)
    paras, buf = [], []
    for sent in sentences:
        buf.append(sent)
        if len(buf) >= 4:
            paras.append(" ".join(buf))
            buf = []
    if buf:
        paras.append(" ".join(buf))
    return full, "\n\n".join(paras)


if __name__ == "__main__":
    inp = sys.argv[1]
    outpath = sys.argv[2] if len(sys.argv) > 2 else inp.rsplit(".", 1)[0] + ".clean.txt"
    full, wrapped = clean_srt(inp)
    print(f"[clean_srt] words={len(full.split())} chars={len(full)}")
    with open(outpath, "w", encoding="utf-8") as f:
        f.write(wrapped + "\n")
    print(f"[clean_srt] wrote {outpath}")
