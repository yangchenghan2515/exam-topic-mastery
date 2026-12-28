#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""3C 写作 worker 的确定性证据包:按 plan.json 把一个任务要用的证据一次摘录成一个文件。

为什么:课程 E(v0.37.7)33 个 section writer 中位 77 轮、68 次 Bash、Bash 输出 116k 字符——
每个 worker 都在临时 grep 转录稿时间戳、用 python 逐题取真题、grep 前序节要点。这些全由
plan.json 的 anchors / transcript / tests / visuals 决定,是确定性工作;每多一轮就把 ~200k
上下文重发一遍。judge 层早就这样做(page_audit_packet),写作层补上同一件事。

只摘录、不改写:页证据 = postwrite 判官按原图核过的 notes.md 页节原文(只把页节自带的标题降两级,
代码块内不动);没摄取的 PDF 源(作业、习题课这类闭包源)印该页 `pdftotext -layout` 文字层,标明没经判官核过;转录稿 = 时间窗内的 cue 原文(SRT / VTT 时间轴,或「[H:MM:SS] 段落」一行一段;单段过粗的窗在包首警告);真题 = questions.json 原条目,题面、大题公共设定、选项与官方解答原文照印(分别标题面页与解答页),answer / key_steps / trap 另起一行标「题库批注,非官方原文」。源材料里找不到的进
「缺失」清单,不静默丢;plan 本身写错(类型不对、页码 0 或倒序、时间窗倒序或分秒越界)拒绝生成。
视觉段另附「近似图提示」:同一节里字节相同的源图单列一行;不同源页的图比图内 PDF 文字层的词袋重合
(没有文字层的退回 16×16 差分哈希),每张只列与它最像的一张。只是提示——writer Read 原图后决定要不要
按 writer_spec_digest F 折叠。

用法:
  section_packet.py --project <项目根> --unit U3 --sections s13,s14 [-o <out.md>]
      [--exam-map <考点图谱.json>] [--questions "work/exam/*_questions.json"] [--focus]
--focus 不印「全目录」「其他节的一行要点」两块(review_tasks 的忠实性包在进程内调 build 时打开)。
默认输出 <项目根>/work/jobs/<unit>-<s13_s14>.packet.md。
退出码:0 已生成(缺失项列在包首);2 参数或 plan 错误(不落包)。
"""
from __future__ import annotations

import argparse
import functools
import glob
import hashlib
import html
import json
import math
import re
import subprocess
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path

from lang import of_project
from prepare_slides import FIGURE_BOX_CLASSES   # 同目录:layout 里哪些类算图块,与裁剪同一份定义
from note_sections import head_title   # 同目录:节标题取节文件首行
from verify_html import map_han   # 同目录:英文项目的图谱里有没有汉字,出页时查的是同一条

# 「源 id + p.」;源 id 至少含一个连字符,避免误吞普通词。页码列表取到下一个「源 id + p.」为止,
# 且只取页码字符(遇到别的字就停,分号、括注都停),免得「p.4、2024-slides p.6」把 2024 吞成页码、括注里的数字被当成页码。
SRC_ID = r"([A-Za-z0-9][\w.]*(?:-[\w.]+)+)"
SRC_P = re.compile(SRC_ID + r"\s+p\.")
PAGE_RUN = re.compile(r"[\d\s,，、\-–—~p.]*")
PAGES = re.compile(r"(\d+)(?:\s*[-–—~]\s*(?:p\.?\s*)?(\d+))?")
TS = r"(\d{1,2}:\d{2}(?::\d{2})?)(?![A-Za-z0-9_:])(?!\.\d)"   # 时间必须停在边界上:「0:02:000」「0:02:00x」「0:02:00.5」都不许截成合法前缀
WINDOW = re.compile(SRC_ID + r"\s+" + TS + r"\s*[-–~]\s*" + TS + r"\s*(?:（([^）]*)）|\(([^)]*)\))?")
CUE = re.compile(r"((?:\d{1,2}:)?\d{2}:\d{2}[.,]\d+)\s*-->\s*((?:\d{1,2}:)?\d{2}:\d{2}[.,]\d+)")  # VTT 小时可省
STAMP = re.compile(r"\[" + TS + r"\]\s*(.*)")   # 「[H:MM:SS] 段落」式逐字稿:一行一段,止于下一段的起点
FENCE = re.compile(r"\s{0,3}(```|~~~)")
WHY_CHARS = 160
COARSE_SECS = 600   # 单段超过 10 分钟算粗粒度;依据见 DEVLOG 2026-10-26「转录时间窗的来源」
WPM = 150           # 末段没有结束时间,按字数折算时长(英文约 150 词 / 分钟,两个汉字算一个词)
NEAR_BITS = 40   # 256 位差分哈希相差 ≤ 40 位算外观近似;阈值依据见 DEVLOG 2026-10-26「近似图提示」
NEAR_TEXT = 0.7  # 图内 PDF 文字词袋重合 ≥ 70% 算近似;阈值依据见 DEVLOG 2026-10-26「近似图提示改比文字层」
SAME_LOOK = 0.7  # same_look 门槛:四门课 71 对人工确认的同图过 65 对,同页其他图 19127 对拒掉 98.7%(2026-12-27,DEVLOG)
MIN_TOKENS = 5
WORD = re.compile(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</word>')


TIME_LIKE = re.compile(r"\d+:\d")


class PlanError(ValueError):
    """plan 本身写错:拒绝生成,rc=2。"""


def secs(t: str) -> float:
    """HH:MM:SS / MM:SS,可带 .mmm 或 ,mmm 毫秒;分、秒越界算 plan 错。"""
    *hm, s = t.replace(",", ".").split(":")
    h, m = ([0] * (2 - len(hm)) + [int(x) for x in hm])[-2:]
    sec = float(s)
    if m > 59 or sec >= 60:
        raise PlanError(f"非法时间 {t}")
    return h * 3600 + m * 60 + sec


def parse_windows(text: str) -> list[tuple]:
    """plan 的 transcript 字段 → WINDOW 匹配列表。没被完整时间窗消费的时间表达(残缺窗、多位数字、字母或小数尾缀)
    抛 PlanError;只写说明文字(「无转录窗」)返回空表。证据包与 check_plan_structure 共用这一处,不各写一套。"""
    if (m := TIME_LIKE.search(WINDOW.sub(" ", text or ""))):
        raise PlanError(f"转录窗有解析不了的时间「…{text[max(0, m.start() - 16):m.end() + 10]}…」"
                        f"(写成「转录 id H:MM:SS-H:MM:SS」)")
    return WINDOW.findall(text or "")


def anchor_spans(text: str) -> list[tuple[str, str, int, int]]:
    """每处「源 id + p.」→ (源 id, 紧跟的页码串, 起, 止)。anchor_pages 从这里取页;slot_check 用起止看标题行里还剩没剩取不到的页码。"""
    ms = list(SRC_P.finditer(text))
    out = []
    for m, nxt in zip(ms, ms[1:] + [None]):
        run = PAGE_RUN.match(text, m.end(), nxt.start() if nxt else len(text))
        out.append((m.group(1), run.group(), m.start(), run.end()))
    return out


def anchor_pages(text: str) -> list[tuple[str, int]]:
    """anchors / 〔〕文本 → [(源 id, 页)]。每个「源 id + p.」只取紧跟的页码串。证据包、check_plan_structure、
    check_plan_coverage 都调这一个函数,不各写一套(两套口径曾经不一:「p.3 和 p.7」覆盖检查记已消费,
    证据包却没给 writer 第 7 页,课程 B 7 第 4 条)。「p.3 和 p.7」这类后接的 p.N 不取:两个项目 8909 条文本里 0 次,
    取了会把「教材 p.200」「补充源… p.9」记到前一个源上(第 2 批读审 Fable N1、Opus N3,删掉续接);
    漏取的页覆盖检查会报悬空,会自己报。"""
    out = []
    for sid, run, _, _ in anchor_spans(text or ""):
        for a, b in PAGES.findall(run):
            lo, hi = int(a), int(b or a)
            if lo < 1 or hi < lo:
                raise PlanError(f"非法页码 {sid} p.{a}{'-' + b if b else ''}")
            out += [(sid, p) for p in range(lo, hi + 1)]
    return out


def toggle_fence(line: str, fence: str | None) -> tuple[bool, str | None]:
    fm = FENCE.match(line)
    if not fm:
        return False, fence
    return True, None if fence == fm.group(1) else (fence or fm.group(1))


def note_blocks(project: Path, sid: str) -> dict[int, str]:
    """postwrite 各窗 notes.md 的 `## p.N` 页节原文(含空白);代码块里的 `## p.N` 不算页界;同页多窗取先出现的。"""
    blocks: dict[int, str] = {}
    for f in sorted(glob.glob(str(project / "work" / "postwrite" / sid / "w*" / "notes.md"))):
        cur, buf, fence = None, [], None
        for line in Path(f).read_text(encoding="utf-8").splitlines(keepends=True) + [None]:
            m = None
            if line is not None:
                is_fence, fence = toggle_fence(line, fence)
                m = None if is_fence or fence else re.match(r"## p\.(\d+)\b", line)
            if line is None or m:
                if cur is not None and cur not in blocks:
                    blocks[cur] = "".join(buf)
                if line is None:
                    break
                cur, buf = int(m.group(1)), []
            if cur is not None:
                buf.append(line)
    return blocks


def demote(block: str) -> str:
    """页节自带标题降两级,免得和包自己的目录层级混在一起;代码块内与正文一字不动。"""
    out, fence = [], None
    for line in block.splitlines(keepends=True):
        is_fence, fence = toggle_fence(line, fence)
        out.append("##" + line if not is_fence and fence is None and re.match(r"#{1,4}\s", line) else line)
    return "".join(out)


def cues(path: Path) -> list[tuple[float, float, list[str]]]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    out, cur = [], None
    for i, line in enumerate(lines):
        m = CUE.search(line)
        if m:
            try:
                cur = (secs(m.group(1)), secs(m.group(2)), [])
            except PlanError:   # 源文件里的坏时间行:跳过这一条,不当 plan 错
                cur = None
                continue
            out.append(cur)
            continue
        st = STAMP.match(line.strip())
        if st:
            try:
                t = secs(st.group(1))
            except PlanError:
                cur = None
                continue
            if out and out[-1][1] == float("inf"):   # 上一段止于本段起点
                out[-1] = (out[-1][0], t, out[-1][2])
            cur = (t, float("inf"), [st.group(2).strip()] if st.group(2).strip() else [])
            out.append(cur)
            continue
        s = line.strip()
        if cur is None or not s:
            continue
        nxt = next((x for x in lines[i + 1:] if x.strip()), "")
        if s.isdigit() and CUE.search(nxt):   # SRT 序号 = 紧挨时间行的纯数字行;正文里的「2024」照留
            continue
        cur[2].append(re.sub(r"<[^>]+>", "", s).strip())
    return out


def window_text(cs, lo: float, hi: float) -> str:
    parts, last_mark, last_line, last_end = [], None, None, None
    for a, b, lines in cs:
        if b <= lo or a >= hi:   # 相交即保留
            continue
        for t in lines:
            if not t:
                continue
            if t == last_line and a - last_end <= 1.0:   # 滚动字幕承接上一条的同一行;隔开的真实复述照留
                last_end = b
                continue
            if last_mark is None or a - last_mark >= 30:
                s = int(a)
                parts.append(f"[{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}]")
                last_mark = a
            parts.append(t)
            last_line, last_end = t, b
    return " ".join(parts)


def coarse_spans(cs, lo: float, hi: float) -> list[str]:
    """与窗相交、单段长于 COARSE_SECS、且段在窗外的部分超过 COARSE_SECS / 2 的段:摘到的是整段,
    大半不在窗内。窗与段本来对齐的(plan 按段写的窗)不报。"""
    out = []
    for a, b, lines in cs:
        if b <= lo or a >= hi:
            continue
        text = " ".join(lines)
        dur = b - a if b != float("inf") else (len(re.findall(r"[A-Za-z0-9]+", text))
                                               + len(re.findall(r"[一-鿿]", text)) / 2) / WPM * 60
        if dur > COARSE_SECS and dur - (min(a + dur, hi) - max(a, lo)) > COARSE_SECS / 2:
            s = int(a)
            out.append(f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d} 起的一段约 {dur / 60:.0f} 分钟"
                       + ("(末段,按字数折算)" if b == float("inf") else ""))
    return out


@functools.cache
def dhash(path: Path) -> int | None:
    """16×16 差分哈希(256 位),只用标准库。读不了(不是 8bit RGB PNG、过大)返回 None,这张图不参与提示。"""
    try:
        from prepare_slides import png_read   # 同目录:contact sheet 用的标准库 PNG 解码
        w, h, rgb = png_read(str(path))
    except Exception:
        return None
    cells = []
    for r in range(16):                       # 每格取 3×3 个采样点的灰度和,17 列比 16 次
        row = []
        for c in range(17):
            s = 0
            for fy in (1, 3, 5):
                y = min(h - 1, int((r + fy / 6) * h / 16))
                for fx in (1, 3, 5):
                    i = (y * w + min(w - 1, int((c + fx / 6) * w / 17))) * 3
                    s += 299 * rgb[i] + 587 * rgb[i + 1] + 114 * rgb[i + 2]
            row.append(s)
        cells.append(row)
    return sum(1 << (r * 16 + c) for r in range(16) for c in range(16) if cells[r][c] > cells[r][c + 1])


def look(path: Path) -> tuple | None:
    """去掉四周空白后缩成 24×24 灰度(减均值、归一),外加宽高比;只用标准库。读不了或整张空白返回 None。
    dhash 不去白边,同一张图多裁几个像素就差几十位;这一份专给「两张是不是同一张图」用(same_look)。"""
    try:
        from prepare_slides import png_read
        w, h, rgb = png_read(str(path))
    except Exception:
        return None
    step = max(1, min(w, h) // 200)           # 一维取 200 来个点就够,原尺寸逐像素太慢
    g = [[(299 * rgb[i] + 587 * rgb[i + 1] + 114 * rgb[i + 2]) // 1000 for i in range(y * w * 3, (y + 1) * w * 3, 3 * step)]
         for y in range(0, h, step)]
    edge = sorted(g[0] + g[-1] + [r[0] for r in g] + [r[-1] for r in g])
    ink = lambda line: any(abs(v - edge[len(edge) // 2]) > 24 for v in line)
    ys, xs = [i for i, r in enumerate(g) if ink(r)], [i for i, c in enumerate(zip(*g)) if ink(c)]
    if not ys or not xs:
        return None
    g = [r[xs[0]:xs[-1] + 1] for r in g[ys[0]:ys[-1] + 1]]
    H, W, n = len(g), len(g[0]), 24
    span = lambda k, size: range(k * size // n, max(k * size // n + 1, (k + 1) * size // n))
    v = [sum(g[y][x] for y in span(i, H) for x in span(j, W)) / len(span(i, H)) / len(span(j, W))
         for i in range(n) for j in range(n)]
    mean = sum(v) / len(v)
    norm = math.sqrt(sum((x - mean) ** 2 for x in v))
    return (tuple((x - mean) / norm for x in v), W / H) if norm else None


def same_look(a: Path, b: Path) -> float | None:
    """两张图的外观相似度(-1 到 1;宽高比差 1.5 倍以上记 0);有一张读不了返回 None。≥ SAME_LOOK 才算对得上。
    只够拦「id 写错、两张明显不同」:只差几个数字的步骤图、同模板换了参数的图也能到 0.95 以上,那种要靠人看。"""
    x, y = look(a), look(b)
    if x is None or y is None:
        return None
    return sum(p * q for p, q in zip(x[0], y[0])) if max(x[1] / y[1], y[1] / x[1]) < 1.5 else 0.0


@functools.cache
def pdf_words(pdf: str, page: int) -> tuple:
    """一页 PDF 文字层的 (中心 x, 中心 y, 词),坐标是 PDF 点,与 layout / crop 收据同一坐标系。没有 poppler 或读不了回空。"""
    try:
        t = subprocess.run(["pdftotext", "-f", str(page), "-l", str(page), "-bbox", pdf, "-"],
                           capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return ()
    return tuple(((float(a) + float(c)) / 2, (float(b) + float(d)) / 2, html.unescape(w))
                 for a, b, c, d, w in WORD.findall(t))


def pdf_page_text(pdf: Path, page: int) -> str:
    """一页 PDF 的 `pdftotext -layout` 文字层;没有 poppler、页码越界或扫描件回空串。"""
    try:
        r = subprocess.run(["pdftotext", "-f", str(page), "-l", str(page), "-layout", str(pdf), "-"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip("\n\f") if r.returncode == 0 else ""


def is_box(box) -> bool:
    """四个有限数值的 [x0, y0, x1, y1];收据或 layout 写坏了就不拿它切词。"""
    return (isinstance(box, (list, tuple)) and len(box) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in box))


def box_words(pdf: str | None, page: int, box) -> Counter | None:
    """框内文字的词袋;不到 MIN_TOKENS 个词(栅格图、没有文字层、框写坏了)回 None,改比外观。"""
    if not pdf or not is_box(box):
        return None
    x0, y0, x1, y1 = box
    c = Counter(w for x, y, w in pdf_words(pdf, page) if x0 <= x <= x1 and y0 <= y <= y1)
    return c if sum(c.values()) >= MIN_TOKENS else None


def crop_of(ev) -> str | None:
    """台账 evidence → 裁剪图相对路径(covers_crop,或 kind=crop 的 path);只有整页图或没有证据回 None。
    视觉台账去重(verify_source_manifest)与拷图(stage_figures)也用这一份。"""
    ev = ev if isinstance(ev, dict) else {}
    return ev.get("covers_crop") or (ev.get("path") if ev.get("kind") == "crop" else None)


def crop_words(ing: Path, pdf: str | None, page: int, crop: str) -> Counter | None:
    """裁剪框内 PDF 文字层的词袋;框取自裁剪收据(裁剪图同名 .json)的 bbox_padded。"""
    box = (load_json(ing / Path(crop).with_suffix(".json")) or {}).get("bbox_padded")
    return box_words(pdf, page, box) if page and box else None


def overlap(a: Counter, b: Counter) -> float:
    """两个词袋的重合度:交 / 并(按词频)。"""
    return sum((a & b).values()) / sum((a | b).values())


def near(ta: Counter | None, pa: Path | None, tb: Counter | None, pb: Path | None) -> tuple[float, str] | None:
    """两张图是否近似:两边都有文字层比词袋重合(≥ NEAR_TEXT),否则比差分哈希(≤ NEAR_BITS);
    近似回 (相似度, 判据说明),否则 None。近似图提示与视觉台账去重共用这一份判据。"""
    if ta and tb:
        s = overlap(ta, tb)
        return (s, f"图内文字重合 {s:.0%}") if s >= NEAR_TEXT else None
    if pa and pb and (ha := dhash(pa)) is not None and (hb := dhash(pb)) is not None:
        d = bin(ha ^ hb).count("1")
        return (1 - d / 256, f"外观哈希差 {d} 位") if d <= NEAR_BITS else None
    return None


def fig_units(P: Path, src_page: str, lst: list) -> list[tuple]:
    """同一源页的 embedded 图 [(视觉 id, 图片路径, 台账条目)] → 比对单元 [(源页, 标签, 词袋|None, 图片路径|None)]。
    有裁剪图的每张一个单元,词袋取裁剪框内的 PDF 文字层。只有整页图的(judge 补登的 -audit-NN 常这样),
    按 layout_lite 的图块切成单元,只比文字:整页图和裁剪图比像素没有意义。都不是的(视频帧等)整张比哈希。"""
    src, _, pg = src_page.partition(" p.")
    ing = P / "work" / "ingest" / src
    pdf = (load_json(ing / "source_manifest.json") or {}).get("abs_path")
    page = int(pg) if pg.isdigit() else 0
    units, whole = [], []
    for vid, img, v in lst:
        crop = crop_of(v.get("evidence"))
        if not crop:
            whole.append((vid, img))
            continue
        units.append((src_page, f"{src_page}({vid})", crop_words(ing, pdf, page, crop), img))
    if units or not whole:
        return units                  # 同页既有裁剪图又有整页图:整页图那几条写作时用 also 认领,不另比
    ids = ", ".join(vid for vid, _ in whole)
    for b in (load_json(ing / "layout_lite" / f"p{page:04d}.json") or {}).get("boxes", []) if page else []:
        if isinstance(b, dict) and str(b.get("class", "")).lower() in FIGURE_BOX_CLASSES and is_box(b.get("bbox")):
            x0, y0, x1, y1 = b["bbox"]
            pad = 0.03 * max(x1 - x0, y1 - y0)   # 与 prepare_slides 的 crop_pad 一致,图边上的标签也算进来
            if toks := box_words(pdf, page, (x0 - pad, y0 - pad, x1 + pad, y1 + pad)):
                units.append((src_page, f"{src_page} 图块#{b.get('index')}(整页图 {ids})", toks, None))
    return units or [(src_page, f"{src_page}({ids})", None, whole[0][1])]


def near_pairs(units: list[tuple]) -> list[str]:
    """不同源页的单元两两比:两边都有文字层比词袋重合(≥ NEAR_TEXT),否则比差分哈希(≤ NEAR_BITS)。
    每个单元只列与它最像的一个,不连成组:同结构不同内容的图(如同一模板换了参数的图)文字也能重合七八成,
    连组会把它们和真同图串在一起;逐步加注的一串图两两全列又是平方级的行数。"""
    best: dict[int, tuple] = {}
    for (i, (ka, la, ta, pa)), (j, (kb, lb, tb, pb)) in combinations(enumerate(units), 2):
        if ka == kb:
            continue
        hit = near(ta, pa, tb, pb)
        for k in (i, j) if hit else ():
            if k not in best or hit[0] > best[k][0]:
                best[k] = (hit[0], tuple(sorted((i, j))), hit[1])
    pairs = {p: (s, why) for s, p, why in best.values()}
    return [f"{units[i][1]} ≈ {units[j][1]}:{why}" for (i, j), (s, why) in sorted(pairs.items(), key=lambda x: -x[1][0])]


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _given(v) -> str:
    """题目 JSON 的字段值转成可印的字符串;空值和提取器写成字符串的 None / [] 都算没给。"""
    if isinstance(v, list):
        v = ";".join(x for x in map(_given, v) if x)
    v = str(v if v is not None else "").strip()
    return "" if v in ("None", "null", "[]", "''") else v


def question_lines(ref: str, q: dict) -> str:
    """原文(题面、官方解答)与题库批注分开印(objective-profiles §7.2)。旧字段 exam_page / trap 照读。
    课程 A 3C 曾把批注写成「官方解答指出」,回源改了 38 句,其中 8 处与解答原文矛盾。"""
    page = _given(q.get("page")) or _given(q.get("exam_page")) or "?"
    basis = _given(q.get("answer_basis"))
    head = f"- **{ref}**(题面 p.{page},{_given(q.get('points')) or '?'} 分)题面:{_given(q.get('stem'))}"
    off = _given(q.get("official_answer"))
    where = _given(q.get("solution_anchor")) or (f"解答 p.{_given(q.get('solution_page'))}" if _given(q.get("solution_page")) else "")
    back = f" —— 要引官方说法回 {where} 核原文" if where else ""
    # 小题共用的大题设定与选择题选项也照印:缺了设定 writer 看不全题(课程 A 2022-B-Q8 等 3 题),
    # 缺了选项正文写「官方答 C」读者不知道 C 是什么(课程 B 改过 16 行;M4、课程 B 2)
    lines = [head] + [f"  {k}(题卷原文):{v}" for k, v in (("大题公共设定", _given(q.get("setup"))),
                                                      ("选项", _given(q.get("options")))) if v]
    if off and basis in ("", "official"):   # 官方解答也印解答页:只印题面页时 writer 把它抄成「官方解答 p.N」(课程 B 改过约 60 处,课程 B 1)
        lines.append(f"  官方解答原文" + (f"({where})" if where else "") + f":{off}")
    elif off:   # cross_ref / inferred:答案是对回选项或自己推出的,不是解答原文
        lines.append(f"  解答(答案依据 {basis},不是官方原文):{off}{back}")
    else:
        lines.append(f"  官方解答原文:(题目 JSON 里没有){back}")
    notes = [f"{k} {v}" for k, v in (("答案", _given(q.get("answer"))), ("关键步骤", _given(q.get("key_steps"))),
                                     ("陷阱", _given(q.get("traps")) or _given(q.get("trap")))) if v]
    if notes:
        lines.append("  题库批注,非官方原文(正文不得写成「官方解答指出」):" + ";".join(notes))
    return "\n".join(lines)


def check_plan(plan) -> None:
    if not isinstance(plan, dict) or not isinstance(plan.get("sections"), list):
        raise PlanError("plan.json 顶层须是对象,且 sections 是数组")
    for i, s in enumerate(plan["sections"]):
        if not isinstance(s, dict) or not isinstance(s.get("id"), str):
            raise PlanError(f"sections[{i}] 须是带字符串 id 的对象")
        for k in ("anchors", "transcript", "title", "file"):
            if k in s and not isinstance(s[k], str):
                raise PlanError(f"{s['id']}.{k} 须是字符串")
        for k in ("tests", "visuals"):
            if k in s and not (isinstance(s[k], list) and all(isinstance(x, str) for x in s[k])):
                raise PlanError(f"{s['id']}.{k} 须是字符串数组")


def build(a) -> tuple[str, str]:
    P = a.project.resolve()
    plan_path = P / "modules" / a.unit / "plan.json"
    if not plan_path.is_file():
        raise PlanError(f"找不到 {plan_path}")
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise PlanError(f"plan.json 不是合法 JSON: {e}") from None
    check_plan(plan)
    by_id = {s["id"]: s for s in plan["sections"]}
    want = [x.strip() for x in a.sections.split(",") if x.strip()]
    unknown = [x for x in want if x not in by_id]
    if not want or unknown:
        raise PlanError(f"节 id 不在 plan 里: {unknown or '(空)'}")
    secs_ = [by_id[x] for x in want]
    M = P / "modules" / a.unit
    lang = of_project(P) or "zh"
    missing: list[str] = []

    paths: dict[str, set[Path]] = {}   # 几份源集合可以重复登记同一个源;同一 id 指向不同文件时不替人挑,用到就报
    for f in glob.glob(str(P / "*_source_set.json")):
        for s in (load_json(Path(f)) or {}).get("sources", []):
            paths.setdefault(s.get("source_id"), set()).add(Path(s.get("abs_path") or (P / s.get("path", ""))).resolve())
    sources = {sid: next(iter(ps)) for sid, ps in paths.items() if len(ps) == 1}
    conflict = {sid: "、".join(sorted(map(str, ps))) for sid, ps in paths.items() if len(ps) > 1}

    out = [f"# 证据包:{a.unit} · {', '.join(want)}",
           "> section_packet.py 从 plan.json 确定性摘录;原文件为准。包里有的不要再去原文件 grep,"
           "缺失清单里的才去原文件找。", "", "{MISSING}", "{WARN}", "", "## 1. 本任务的节(plan 条目)"]
    if lang != "zh" and not getattr(a, "focus", False):       # 核对者(focus)不写正文
        from course_jobs import WRITE_EN
        out[1:1] = [WRITE_EN, ""]
    def title_of(s):   # 标题以节文件首行为准(md-note-spec 硬性要求 3);节文件还没写就用 plan 拟题
        f = M / s.get("file", f"sections/{s['id']}.md")
        return (head_title(f.read_text(encoding="utf-8", errors="replace")) if f.is_file() else None) or s.get("title", "")

    for s in secs_:
        out.append(f"### {s['id']} {title_of(s)}")
        if title_of(s) != s.get("title", title_of(s)):
            out.append(f"> 标题以节文件首行为准;下面 plan 里的 title「{s['title']}」是过时的拟题,不要把标题改回去。")
        out += ["```json", json.dumps(s, ensure_ascii=False, indent=1), "```"]

    if not getattr(a, "focus", False) and any(s.get("mechanism") for s in secs_):
        from course_jobs import APPLY, fields   # 写法只有 templates/plan_fields.md 一处;核对者不看写法
        prof = plan.get("objective_profile") or "mastery"
        out += ["", "### mechanism / terms / apply 怎么写进正文"]
        if prof not in APPLY:
            out.append(f"> plan 的 objective_profile={prof!r} 不是 mastery 或 exam,下面按学习版给。")
            prof = "mastery"
        out.append(fields("正文怎么写", prof))

    # focus:critic 的忠实性包只看本节,不印全目录与别节要点(替换 课程 A 驱动按标题文字正则删块的写法,改标题就静默失效)
    if not getattr(a, "focus", False):
        out += ["", f"## 2. 全目录(why 截前 {WHY_CHARS} 字,全文见 plan.json)", "| id | 标题 | 型/档 | why |", "|---|---|---|---|"]
        for s in plan["sections"]:
            why = re.sub(r"\s+", " ", str(s.get("why", "")))
            why = why[:WHY_CHARS] + ("…" if len(why) > WHY_CHARS else "")
            out.append(f"| {s['id']} | {title_of(s)} | {s.get('unit_type', '')}/{s.get('tier', '')} | {why} |")

        out += ["", "## 3. 其他节的一行要点(已写的节)"]
        for s in plan["sections"]:
            f = M / s.get("file", f"sections/{s['id']}.md")
            if s["id"] in want or not f.is_file():
                continue
            text = f.read_text(encoding="utf-8")
            if lang == "zh":
                gist = next((l.strip() for l in text.splitlines() if "一行要点" in l), "")
            else:   # 不看标签字样:正文节的第一条引用行就是要点;页首、附录(首行不是「### N.」)的引用行不是
                gist = next((l.strip() for l in text.splitlines() if l.startswith(">")), "") if head_title(text) else ""
            if gist:
                out.append(f"- {s['id']}: {gist}")

    out += ["", "## 4. 页证据(postwrite 判官按原图核过的逐页笔记)"]
    seen, n_pages, n_found, n_txt, details = set(), 0, 0, 0, []
    cache: dict[str, dict[int, str]] = {}
    for s in secs_:
        for sid, p in anchor_pages(s.get("anchors", "")):
            if (sid, p) in seen:
                continue
            seen.add((sid, p))
            n_pages += 1
            blk = cache.setdefault(sid, note_blocks(P, sid)).get(p)
            ing = P / "work" / "ingest" / sid
            det = ing / "detail" / f"p{p:04d}.png"
            if det.is_file():
                details.append(det.relative_to(P).as_posix())
            pdf = sources.get(sid)
            if blk:
                n_found += 1
                out += [f"### {sid} p.{p} 〔{s['id']}〕", demote(blk), ""]
            elif ing.is_dir() or (sid not in conflict and (pdf is None or pdf.suffix.lower() != ".pdf")):
                missing.append(f"{sid} p.{p} 没有 postwrite 页节(看 work/ingest/{sid}/page-cards 或 detail 图)")
            elif sid in conflict:
                missing.append(f"{sid} p.{p}:几份源集合里这个 id 指向不同文件({conflict[sid]}),先改源集合")
            elif not pdf.is_file():
                missing.append(f"{sid} p.{p} 没摄取,源集合里的 PDF 不在:{pdf}")
            elif (txt := pdf_page_text(pdf, p)):
                n_found += 1
                n_txt += 1
                fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", txt)), default=0))
                out += [f"### {sid} p.{p} 〔{s['id']}〕 没摄取的源:PDF 文字层原文,没经判官对图核过(公式、图回原 PDF 看)",
                        fence + "text", txt, fence, ""]
            else:
                missing.append(f"{sid} p.{p} 没摄取,PDF 这页读不出文字层(扫描件或页码越界):回原 PDF {pdf} 看")

    out += ["", "## 5. 转录稿时间窗"]
    warns: list[str] = []
    n_win = n_win_found = 0
    cue_cache: dict[str, list] = {}
    for s in secs_:
        for sid, t0, t1, n1, n2 in parse_windows(s.get("transcript", "")):
            lo, hi = secs(t0), secs(t1)
            if hi <= lo:
                raise PlanError(f"非法时间窗 {sid} {t0}-{t1}")
            n_win += 1
            path = sources.get(sid)
            if sid in conflict:
                missing.append(f"{sid} {t0}-{t1}:几份源集合里这个 id 指向不同文件({conflict[sid]}),先改源集合")
                continue
            if path is None or not path.is_file():
                missing.append(f"{sid} {t0}-{t1}:source_set 里找不到转录文件")
                continue
            text = window_text(cue_cache.setdefault(sid, cues(path)), lo, hi)
            if not text:
                missing.append(f"{sid} {t0}-{t1}:时间窗内没有字幕")
                continue
            if (big := coarse_spans(cue_cache[sid], lo, hi)):
                warns.append(f"{sid} {t0}-{t1}〔{s['id']}〕转录粒度太粗:{';'.join(big)},摘到的是整段,"
                             f"不只是窗内;要逐字引语先在段内找准位置。源集合能换成原始 VTT / SRT 就换")
            n_win_found += 1
            note = n1 or n2
            out += [f"### {sid} {t0}–{t1} 〔{s['id']}〕" + (f" plan 注:{note}" if note else ""), text, ""]

    tests: dict[str, list[str]] = {}   # 考点 → 用到它的节;同一考点只摘一次
    for s in secs_:
        for t in s.get("tests", []):
            tests.setdefault(t, []).append(s["id"])
    n_q = n_q_found = 0
    if tests:
        out += ["", "## 6. 考点(tests)与原题"]
        maps = [a.exam_map] if a.exam_map else [Path(f) for f in glob.glob(str(P / "*_考点图谱.json"))]
        targets = {t.get("id"): t for f in maps for t in (load_json(f) or {}).get("targets", [])} if len(maps) == 1 else {}
        if len(maps) != 1:
            missing.append(f"考点图谱需唯一,找到 {len(maps)} 份(用 --exam-map 指定)")
        if (han := map_han(targets.values(), lang)):
            raise PlanError(han)
        qs = {}
        for f in glob.glob(str(P / a.questions)):
            for q in (load_json(Path(f)) or {}).get("questions", []):
                qs[q.get("ref")] = q
        for tid, owners in tests.items():
            t = targets.get(tid)
            if t is None:
                missing.append(f"考点 {tid} 不在考点图谱里")
                continue
            out += [f"### {tid} 〔{', '.join(owners)}〕", "```json", json.dumps(t, ensure_ascii=False, indent=1), "```", "#### 原题"]
            for ref in t.get("question_refs", []):
                n_q += 1
                q = qs.get(ref)
                if q is None:
                    missing.append(f"原题 {ref} 不在 {a.questions}")
                    continue
                n_q_found += 1
                out.append(question_lines(ref, q))
                if re.search(r"(关键步骤|陷阱|key[_ ]steps|traps?)\s*[:：]", str(q.get("official_answer") or ""), re.I):
                    missing.append(f"原题 {ref} 的 official_answer 里混进了批注(关键步骤 / 陷阱),"
                                   f"正文引官方说法前回解答 PDF 核原文")

    out += ["", "## 7. 视觉(plan 分给本任务的图;写图注前必须 Read 原图)"]
    ledger = {v.get("id"): v for v in (load_json(P / f"{a.unit}_视觉台账.json") or {}).get("visuals", [])}
    n_vis = n_vis_found = 0
    pages_of: dict[str, dict[str, list]] = {}   # 节 → 源页 → [(视觉 id, 图片路径, 台账条目)];只收 embedded(redrawn 是重绘,不是截图)
    for s in secs_:
        for vid in s.get("visuals", []):
            n_vis += 1
            v = ledger.get(vid)
            if v is None:
                missing.append(f"视觉 {vid} 不在 {a.unit}_视觉台账.json")
                continue
            fig = M / "figures" / f"{vid}.png"
            ev = (v.get("evidence") or {}).get("path")
            alt = P / "work" / "ingest" / str(v.get("source", "")).split(" ")[0] / str(ev) if ev else None
            img = None
            if fig.is_file():
                where, img = fig.relative_to(P).as_posix(), fig
                n_vis_found += 1
            elif alt is not None and alt.is_file():
                where, img = f"{alt.relative_to(P).as_posix()}(未拷到 figures/,这是原图)", alt
                n_vis_found += 1
            else:
                where = "图片缺失(见包首)"
                missing.append(f"视觉 {vid} 的图片不在 figures/,也找不到原图")
            out.append(f"- `{vid}` 〔{s['id']}〕 {v.get('source', '')} · {v.get('kind', '')}/{v.get('action', '')} · "
                       f"{v.get('note') or ''} → {where}")
            if img is not None and v.get("action") == "embedded":
                pages_of.setdefault(s["id"], {}).setdefault(str(v.get("source", "")), []).append((vid, img, v))
    near = []
    for sid, pages in pages_of.items():
        same: dict[str, list] = {}
        for lst in pages.values():
            for vid, img, _ in lst:
                same.setdefault(hashlib.sha256(img.read_bytes()).hexdigest(), []).append(vid)
        near += [f"- 〔{sid}〕同一个文件:{', '.join(ids)}(只能嵌一次,用 also 认领;同一页的几张小图各讲各的,在回报里点名,由编排切开)"
                 for ids in same.values() if len(ids) > 1]
        units = [u for src, lst in pages.items() for u in fig_units(P, src, lst)]
        near += [f"- 〔{sid}〕{line}" for line in near_pairs(units)]
    if near:
        out += ["", "近似图提示(只是提示,不一定是同一张图;先 Read 原图确认。讲义图与课件图是同一张、或同一张图逐步加注的,"
                "只嵌一张、用 also 认领其余,图注写全出处,规则见 writer_spec_digest F。文字重合高但内容不同的(如同一模板换了参数的图)照常分开放):"] + near

    if details:
        out += ["", "## 8. 锚定页整页图(核公式、看版面时再 Read)"] + [f"- {d}" for d in details]

    out[out.index("{MISSING}")] = ("## 缺失(包里没有,需要时自己查)\n" + "\n".join(f"- {m}" for m in missing)
                                   if missing else "## 缺失:无")
    out[out.index("{WARN}")] = ("\n## 警告(包里有,但要留意)\n" + "\n".join(f"- {w}" for w in warns)) if warns else ""
    text = "\n".join(out) + "\n"
    summary = (f"chars={len(text):,} pages={n_found}/{n_pages}" + (f"(其中 PDF 文字层 {n_txt})" if n_txt else "")
               + f" windows={n_win_found}/{n_win} "
               f"questions={n_q_found}/{n_q} visuals={n_vis_found}/{n_vis} missing={len(missing)}"
               + (f" warnings={len(warns)}" if warns else ""))
    return text, summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True, type=Path)
    ap.add_argument("--unit", required=True)
    ap.add_argument("--sections", required=True, help="逗号分隔的节 id,如 s13,s14")
    ap.add_argument("-o", "--out", type=Path)
    ap.add_argument("--exam-map", type=Path, help="默认取项目根下唯一的 *_考点图谱.json")
    ap.add_argument("--questions", default="work/exam/*_questions.json", help="相对项目根的 glob")
    ap.add_argument("--focus", action="store_true", help="只印本任务的节:不印全目录与别节要点(critic 忠实性包用)")
    a = ap.parse_args()
    try:
        text, summary = build(a)
    except PlanError as e:   # plan 写错:不落包
        print(f"错误:{e}")
        return 2
    want = "_".join(x.strip() for x in a.sections.split(",") if x.strip())
    dest = a.out or (a.project.resolve() / "work" / "jobs" / f"{a.unit}-{want}.packet.md")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    print(f"PACKET {dest} {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
