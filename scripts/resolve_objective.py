#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""解析目标模式(mastery / exam / both)并扫描历年真题证据。

规则的**唯一定义**在 references/objective-profiles.md §5;本脚本是它的可执行实现。
之所以要有脚本:模式解析必须**确定性**且可回归 —— 靠模型每次现判,同一个目录今天
出 mastery、明天出 exam,而"为什么"无从对账。

用法:
    resolve_objective.py --dir <材料目录> [--intent auto|mastery|exam|both|dont-ask]
                         [--config course.json] [--course-code EX2026] [--selftest]

优先级:① 用户明确意图 → ② 已锁定的 objective_profile → ③ 材料扫描 → ④ 确定性兜底。
退出码:0 = 正常(结果看 stdout 的 JSON);2 = 目录读不到。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import zipfile

PROFILES = ("mastery", "exam", "both")
INTENTS = ("auto", "mastery", "exam", "both", "dont-ask")

# --- 内容信号(objective-profiles §5.3)。判据是**内容**,不是文件名 ---------------
# 全部用非捕获组 —— findall 要拿整段匹配,有捕获组会只返回组内容。
SIG = {
    "year": re.compile(
        r"\b(?:19|20)\d{2}\b|\b[HF]S\s?\d{2,4}\b"
        r"|\b(?:Spring|Fall|Autumn|Winter|Summer|January|August)\s+(?:19|20)\d{2}\b"),
    "qnum": re.compile(
        r"\bQ\s?\d{1,2}\b|\bQuestion\s+\d{1,2}\b|\bProblem\s+\d{1,2}\b"
        r"|\bAufgabe\s+\d{1,2}\b|第\s*\d{1,2}\s*题", re.I),
    "marks": re.compile(
        r"\[\s*\d{1,3}\s*(?:marks?|points?|pts|Punkte)\s*\]"
        r"|[(（]\s*\d{1,3}\s*分\s*[)）]|共\s*\d{1,3}\s*分"
        r"|\bTotal\s*[:：]\s*\d{1,3}\b|\b\d{1,3}\s*(?:marks|Punkte)\b", re.I),
    "exam": re.compile(
        r"\bexam(?:ination)?\b|\bmidterm\b|\bpast\s+paper\b|\bklausur\b|\bpr[üu]fung\b"
        r"|考试|试卷|期末|期中|真题|历年", re.I),
    "solution": re.compile(
        r"\bsolutions?\b|\bmarking\s+scheme\b|\bmodel\s+answers?\b|\bl[öo]sung(?:en)?\b"
        r"|参考答案|标准答案|评分标准|评分细则", re.I),
}
# 一份真卷有好几道题。只出现一两个题号的多半是讲义里的例题编号 —— 这个下界是
# `papers` 与"讲义里恰好写了 Problem 1"之间唯一可靠的分界。
QNUM_MIN_PAPER, QNUM_MIN_SOLUTION = 3, 2
# 名字像真题但读不出文本(扫描件 / 缺 pdftotext)→ 进 unreadable 报给人,**不按文件名判定**
NAME_HINT = re.compile(r"exam|klausur|pr[üu]fung|past.?paper|midterm|final"
                       r"|考试|试卷|期末|期中|真题|历年", re.I)
TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".srt", ".vtt", ".tex", ".rst"}
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "figures", "fragments"}
MAX_BYTES = 30 * 1024 * 1024      # 超过就不读了(不是材料,是数据集/媒体)
MAX_TEXT = 2 * 1024 * 1024        # 抽出来的文本只看前 2MB,信号早就够了


def strip_tags(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))


def extract(path):
    """(text, readable)。读不出文本的返回 ('', False) —— **不猜**。"""
    ext = os.path.splitext(path)[1].lower()
    try:
        if os.path.getsize(path) > MAX_BYTES:
            return "", False
        if ext in TEXT_EXT:
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read(MAX_TEXT), True
        if ext in (".html", ".htm", ".xhtml"):
            with open(path, encoding="utf-8", errors="replace") as f:
                return strip_tags(f.read(MAX_TEXT)), True
        if ext == ".pdf":
            r = subprocess.run(["pdftotext", "-layout", "-q", path, "-"],
                               capture_output=True, timeout=120)
            if r.returncode != 0 or not r.stdout.strip():
                return "", False
            return r.stdout.decode("utf-8", "replace")[:MAX_TEXT], True
        if ext == ".docx":
            with zipfile.ZipFile(path) as z:
                xml = z.read("word/document.xml").decode("utf-8", "replace")
            return strip_tags(xml)[:MAX_TEXT], True
    except (OSError, ValueError, subprocess.SubprocessError, KeyError, zipfile.BadZipFile):
        return "", False
    return "", False                                   # 图片 / 音视频:不是文本材料


def signal_counts(text):
    c = {k: len(rx.findall(text)) for k, rx in SIG.items()}
    c["qnum_distinct"] = len({m.lower() for m in SIG["qnum"].findall(text)})
    return c


def classify(counts):
    """(is_paper, is_solution, is_candidate)。三档判据见 objective-profiles §5.3。

    `is_candidate` 要求至少命中一类**考试专属**信号(题面/分值/答案)——只靠"年份 + 题号"
    的话,每一份写了 `Problem 1` 又带年份的讲义都会被列进存疑清单,清单一噪就没人看了。
    """
    cats = sum(1 for k in SIG if counts[k] > 0)
    is_paper = (counts["qnum_distinct"] >= QNUM_MIN_PAPER and counts["exam"] >= 1
                and (counts["year"] >= 1 or counts["marks"] >= 1))
    is_solution = counts["solution"] >= 1 and counts["qnum_distinct"] >= QNUM_MIN_SOLUTION
    exam_specific = counts["exam"] or counts["marks"] or counts["solution"]
    is_candidate = (not is_paper and not is_solution and cats >= 2 and bool(exam_specific)
                    and counts["qnum_distinct"] >= 1)
    return is_paper, is_solution, is_candidate


def norm_code(s):
    return re.sub(r"[\s_\-]", "", s or "").lower()


def scan(root, course_code=None):
    """扫一个材料目录,四堆分类 + 找已有的考点图谱。"""
    out = {"papers": [], "official_solutions": [], "candidates": [], "unreadable": [],
           "exam_map_md": "", "exam_map_json": "", "scanned": 0}
    code = norm_code(course_code)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            low = name.lower()
            if "考点图谱" in name or "exam-map" in low or "exam_map" in low:
                if low.endswith(".json"):
                    out["exam_map_json"] = out["exam_map_json"] or rel
                elif low.endswith(".md"):
                    out["exam_map_md"] = out["exam_map_md"] or rel
                continue
            out["scanned"] += 1
            text, ok = extract(full)
            if not ok:
                if NAME_HINT.search(name):
                    out["unreadable"].append(
                        {"file": rel, "why": "读不出文本(扫描件?缺 pdftotext?),名字像真题 —— 人工登记"})
                continue
            counts = signal_counts(text)
            is_paper, is_solution, is_candidate = classify(counts)
            hit = {"file": rel, "signals": {k: counts[k] for k in SIG},
                   "questions": counts["qnum_distinct"]}
            if code and (is_paper or is_solution) and code not in norm_code(text):
                hit["why"] = "题面信号齐全但没提到本课课号 —— 可能是别的课的卷子,人工裁一次"
                out["candidates"].append(hit)
                continue
            if is_paper:
                out["papers"].append(hit)
            if is_solution:
                out["official_solutions"].append(hit)
            if is_candidate:
                hit["why"] = (f"命中考试信号但不满足真题全条件"
                              f"(题号 {counts['qnum_distinct']} 个,题面 {counts['exam']}、"
                              f"分值 {counts['marks']}、答案 {counts['solution']})")
                out["candidates"].append(hit)
    return out


def resolve(intent, locked, has_evidence):
    """(profile, reason, ask_user)。判定表见 objective-profiles §5.2。"""
    if intent in PROFILES:
        return intent, "explicit_user", False
    if locked in PROFILES:
        return locked, "locked_project", False
    if has_evidence:
        # 不明确 + 有真题 → 推荐 exam 并**确认一次**;用户说过"别问我"就直接落
        return "exam", "detected_exam_materials", intent != "dont-ask"
    return "mastery", "fallback", False


def read_locked(path):
    """从 course.json / 学习规格里读已锁定的 objective_profile;读不到返回 ''。"""
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return ""
    try:
        data = json.loads(raw)
    except ValueError:
        data = None                                    # 不是 JSON(规格是 md)→ 退到正则
    if isinstance(data, dict):
        # course.json 里既可能写在顶层,也可能写在 course 子对象里
        course = data.get("course")
        for v in (data.get("objective_profile"),
                  course.get("objective_profile") if isinstance(course, dict) else None):
            if isinstance(v, str) and v in PROFILES:
                return v
    m = re.search(r"objective_profile\W{0,4}(mastery|exam|both)", raw)
    return m.group(1) if m else ""


def confirm_line(profile, ev):
    """合并进课程级确认门的那一行(§14:不新增每讲弹窗)。"""
    n, s = len(ev["papers"]), len(ev["official_solutions"])
    bits = [f"{n} 份真题"] + ([f"{s} 份官方答案"] if s else [])
    tail = ""
    if ev["candidates"]:
        tail += f";另有 {len(ev['candidates'])} 份存疑材料待你裁定"
    if ev["unreadable"]:
        tail += f";{len(ev['unreadable'])} 份读不出文本(扫描件?)需人工登记"
    return f"目标模式:建议**备考版**({profile}),理由:检测到 {'、'.join(bits)}{tail}。改学习理解版请直说。"


def selftest():
    """判定表 8 行 + 信号判据。改规则必须先在这里对账。"""
    # objective-profiles §5.2 的判定表,逐行
    assert resolve("mastery", "", False) == ("mastery", "explicit_user", False)
    assert resolve("mastery", "", True) == ("mastery", "explicit_user", False)
    assert resolve("exam", "", True) == ("exam", "explicit_user", False)
    assert resolve("exam", "", False) == ("exam", "explicit_user", False)
    assert resolve("both", "", True) == ("both", "explicit_user", False)
    assert resolve("auto", "", False) == ("mastery", "fallback", False)
    assert resolve("auto", "", True) == ("exam", "detected_exam_materials", True)
    assert resolve("dont-ask", "", True) == ("exam", "detected_exam_materials", False)
    assert resolve("dont-ask", "", False) == ("mastery", "fallback", False)
    # 锁定优先于扫描,但让位于显式意图
    assert resolve("auto", "mastery", True) == ("mastery", "locked_project", False)
    assert resolve("auto", "exam", False) == ("exam", "locked_project", False)
    assert resolve("exam", "mastery", False)[:2] == ("exam", "explicit_user")
    assert resolve("auto", "auto", False) == ("mastery", "fallback", False)   # auto 不算锁定
    # 信号:真卷 vs 讲义里恰好有个 Problem 1
    paper = "XX2026 Final Exam January 2025\nQ1 ... [5 marks]\nQ2 ...\nQ3 ... (8 分)"
    lecture = "Lecture 4: Sorting, 2025.\nProblem 1 illustrates the merge step."
    assert classify(signal_counts(paper))[0] is True
    assert classify(signal_counts(lecture))[0] is False
    # 讲义里恰好有 `Problem 1` + 年份 —— 既不是真题,也不该噪进存疑清单
    assert classify(signal_counts(lecture)) == (False, False, False)
    sol = "Exam 2025 Solutions\nQ1 answer ...\nQ2 marking scheme: 3 marks for ..."
    assert classify(signal_counts(sol))[1] is True
    assert classify(signal_counts("普通讲义,没有任何题号。")) == (False, False, False)
    # 有题号 + 分值但没写 exam 字样 → 不判真题,但要进存疑清单(不静默丢弃)
    assert classify(signal_counts("Q1 [5 marks]\nQ2 [8 marks]\nQ3 [4 marks]"))[2] is True
    # 中文卷面
    zh = "2025 学年期末考试试卷\n第 1 题(10 分)\n第 2 题(8 分)\n第 3 题(12 分)"
    assert classify(signal_counts(zh))[0] is True
    # "example" 不许误命中 exam
    assert not SIG["exam"].search("For example, examples of examples.")
    assert norm_code("EX-2026") == norm_code("ex 2026")
    print("selftest ✅")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", help="材料目录(递归扫描)")
    ap.add_argument("--intent", choices=INTENTS, default="auto",
                    help="用户明确说了什么。'dont-ask' = 用户说「别问我」,走确定性兜底")
    ap.add_argument("--config", help="course.json 或学习规格,用于读已锁定的 objective_profile")
    ap.add_argument("--course-code", help="本课课号/课名;给了才校验卷子属不属于这门课")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        return selftest()
    if not args.dir:
        ap.error("缺少 --dir(或用 --selftest)")
    if not os.path.isdir(args.dir):
        print(f"读不到目录:{args.dir}", file=sys.stderr)
        return 2

    ev = scan(args.dir, args.course_code)
    locked = read_locked(args.config)
    has_evidence = bool(ev["papers"] or ev["official_solutions"])
    profile, reason, ask = resolve(args.intent, locked, has_evidence)

    notes = []
    if profile in ("exam", "both") and not has_evidence:
        notes.append("没有可追溯的真题:禁止写「高频考点/常考/历年多次出现」这类频率结论,"
                     "深度分配只能依据课程材料自身结构,并在页首写明(objective-profiles §6.4)")
    if ev["candidates"]:
        notes.append(f"{len(ev['candidates'])} 份材料信号不全,已列入 candidates —— "
                     f"确认时一并说出来,别静默当成「没有真题」")
    if ev["unreadable"]:
        notes.append(f"{len(ev['unreadable'])} 份材料名字像真题但读不出文本 —— "
                     f"装 poppler(pdftotext)或人工登记,**不许按文件名当成真题**")
    if locked and locked != profile and args.intent in PROFILES:
        notes.append(f"项目里锁定的是 {locked},本次按用户明确意图改为 {profile} —— "
                     f"改写 objective_profile 前先告诉用户,已有产物不自动覆盖")
    if profile in ("exam", "both") and not ev["exam_map_json"]:
        notes.append("还没有考点图谱:先跑 Step 0E 产出 <course>_考点图谱.json/.md,再进 3A")

    result = {
        "objective_profile": profile,
        "profile_reason": reason,
        "exam_evidence": {
            "papers": [h["file"] for h in ev["papers"]],
            "official_solutions": [h["file"] for h in ev["official_solutions"]],
            "exam_map_md": ev["exam_map_md"],
            "exam_map_json": ev["exam_map_json"],
        },
        "ask_user": ask,
        "confirm_line": confirm_line(profile, ev) if ask else "",
        "candidates": ev["candidates"],
        "unreadable": ev["unreadable"],
        "scanned": ev["scanned"],
        "notes": notes,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
