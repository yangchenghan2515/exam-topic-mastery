#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""逐题 JSON(Step 0E 提取产物)对原卷 PDF 文字层的机检:解答页写对没有、题干 / 设定 / 选项 / 官方解答是不是照抄。

为什么存在:提取任务书写了「照抄」,worker 照样会概括、把看图描述混进题干、把勾选页当解答页,都不报错。
课程 A v3(2026-12-22)394 题里解答页错 27 道、题干不是原句 390 道,摄取、图谱校验、写作前验收全绿。
证据包把 stem 标成「题卷原文」、解答页写进官方解答锚,错了会一路带进正文和 critic。

用法:
    python3 scripts/check_exam_json.py <项目根> [--questions "work/exam/*_questions.json"] [--exam-map <考点图谱.json>]

PDF 从哪来:逐题 JSON 顶层的 `file`、`official_solution`(相对项目根);没写就取考点图谱 papers[] 同 id 的那条;
没有 official_solution 时解答卷就用 file(题解合一的卷)。两处都没有 → rc=2。

「硬错」(一定要改):题号缺失或重复、page / solution_page 不是整数或越界、没有题干、没有官方解答却没标 cross_ref / inferred、
  答案字母不在选项里、选择题没有 options、PDF 与考点图谱记的不是同一份。
「待看」(对着页图逐条定):
  解答页  官方解答的词对在别的页明显更多(差 > 0.1)。解答框跨页时记开始页,会落在这里,属正常
  题干 / 设定 / 选项 / 官方解答  与文字层的词对重合低于阈值 → 像是概括或混了看图描述;公式多、文字层乱码的也会落在这里
  解答页比不了  官方解答的词太少(只有公式或一两个词),页码没有结论,要人看
  题干太短又没有设定  多半漏了 setup。有 setup 的短题干不报(它是不是照抄,这里没核)
rc:0 干净;1 有硬错或待看;2 有输入读不了(读得了的卷照核)。看完剩下的都是误报就照常往下走,把条数和理由记进项目日志。
  答案认不出是哪个选项 / 答案写了字母、选项没有字母  answer 和 options 对不起来
这是一张网,不是证明。看不见的:公式抄错(正负号、上下标);题面页 page 写错一页(只查了越界);题干抄成了同卷另一题的原句;
没有空格分词的语言(中文、日文)几乎都落进「比不了」或「太短」。这几样要对页图抽查。
"""
import argparse
import collections
import glob
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from body_quote_check import pdf_text  # noqa: E402

MIN_PAIRS = 4                                                     # 词对少于这个数就不下结论
FLOOR = {"stem": .8, "setup": .8, "options": .7, "official_answer": .6}
NAME = {"stem": "题干", "setup": "设定", "options": "选项", "official_answer": "官方解答"}
OPTION = re.compile(r"[(\[]?([A-Ha-h])[)\].:]")                  # 选项开头的字母记号:「(A)」「A.」「a)」
# 答案开头的选项字母,有没有 options 都用这一套读:「C」「(C) 0.5」「A, C」「A or D」「Both A and D」「AD」。
# 一个字母后面紧跟 = [ ( 或字母数字的是公式记号(H = …、E[X]、H(X)),不算
_X = r"(?:\([A-Ha-h]\)|[A-Ha-h](?![\w\[(]|\s*=))"
LEAD = re.compile(rf"(?:[Bb]oth\s+)?({_X}(?:(?:\s*[,;]?\s*\b(?:and|or)\s+|\s*[,;/&+、]\s*|\s+|(?=\()){_X})*|[A-H]{{2,8}}(?=\s*$|\s*[.,:;]|\s+\())"
                  r"(\s*$|\s*[.,:;]|\s+\()?")
# 提取者按惯例加的前缀和占位,不算原文
ADDED = re.compile(r"(?i)\bcheck ?marks? on:?[^.]*\.|\bsolution:|\[(?:\.\.\.|…)\]|\[[^\]]*\bp\.\s*\d+[^\]]*\]")


class UsageError(Exception):
    pass


def words(t):
    t = unicodedata.normalize("NFKC", str(t))
    t = re.sub(r"\$\$.*?\$\$|\$[^$]*\$|\\\(.*?\\\)|\\\[.*?\\\]", " ", t, flags=re.S)   # 公式不比:文字层里是乱的
    t = re.sub(r"\\[A-Za-z]+", " ", ADDED.sub(" ", t))
    t = re.sub(r"(\w)[-‐‑]\s*\n\s*(\w)", r"\1\2", t)
    return re.findall(r"[^\W\d_]{2,}", t.lower())


def pairs(t):
    w = words(t)
    return list(zip(w, w[1:]))


def hit(text, pool):
    """text 的相邻词对有多大比例在 pool 里;词对太少返回 None(没有结论,不当通过)。"""
    p = pairs(text)
    return sum(x in pool for x in p) / len(p) if len(p) >= MIN_PAIRS else None


def as_text(v):
    return "\n".join(map(str, v)) if isinstance(v, list) else str(v or "")


def answer_letters(ans):
    """(答案开头的选项字母集合, 是不是明确选了)。字母后面是结尾、标点、括号,或字母自己带括号 → 明确;后面直接跟单词
    (「B is larger than C」「A short list」)→ 不确定,只拿来和 options 核对。读不出返回空集。"""
    m = LEAD.match(str(ans or "").strip())
    if not m:
        return set(), False
    return set(re.findall(r"[A-H]", re.sub(r"\b(?:and|or)\b", " ", m.group(1)).upper())), m.group(2) is not None or m.group(1)[0] == "("


def check_paper(questions, exam, sol, seen):
    """exam / sol:逐页词对集合的列表。返回 (硬错 [str], 待看 {类别: [str]})。"""
    hard, look = [], collections.defaultdict(list)
    whole_exam, whole_sol = frozenset().union(*exam), frozenset().union(*sol)
    for i, q in enumerate(questions, 1):
        ref = q.get("ref")
        if not ref:
            hard.append(f"第 {i} 条没有 ref")
            continue
        if ref in seen:
            hard.append(f"{ref} 题号重复")
        seen.add(ref)
        page = q.get("page", q.get("exam_page"))
        for k, v, n in (("page", page, len(exam)), ("solution_page", q.get("solution_page"), len(sol))):
            if k == "solution_page" and v is None and not q.get("official_answer"):
                if q.get("answer_basis") not in ("cross_ref", "inferred"):
                    hard.append(f"{ref} 没有 official_answer,answer_basis 却是 {q.get('answer_basis')!r}")
                continue
            if type(v) is not int or not 1 <= v <= n:
                hard.append(f"{ref} {k}={v!r},应是 1–{n} 的整数")
        if not str(q.get("stem") or "").strip():
            hard.append(f"{ref} 没有 stem")

        for k, pool in (("stem", whole_exam), ("setup", whole_exam), ("options", whole_exam), ("official_answer", whole_sol)):
            if not q.get(k):
                continue
            h = hit(as_text(q[k]), pool)
            if h is None:
                if k == "stem" and not q.get("setup"):            # 问句短、设定另有字段的是正常写法,不报
                    look["题干太短又没有设定"].append(ref)
            elif h < FLOOR[k]:
                look[f"{NAME[k]}不像原文"].append(f"{ref}({h:.2f})")

        check_answer(q, ref, hard, look)
        sp = q.get("solution_page")
        if type(sp) is int and 1 <= sp <= len(sol):
            scores = [hit(q.get("official_answer") or "", p) for p in sol]
            if scores[0] is None:
                look["解答页比不了"].append(ref)
            else:
                best = max(range(len(sol)), key=scores.__getitem__)
                if scores[best] - scores[sp - 1] > .1:
                    look["解答页疑错"].append(f"{ref}(p.{sp}→p.{best + 1}?)")
    return hard, look


def check_answer(q, ref, hard, look):
    # 只看 answer(整理后的结论)。official_answer 是解答原文,开头的字母可能是题里的记号(如「Y. The first…」)
    opts, ans = q.get("options") or [], str(q.get("answer") or "").strip()
    got, sure = answer_letters(ans)
    if not opts:
        if q.get("observable_action") == "select" or sure:
            hard.append(f"{ref} 是选择题,没有 options")
        return
    if re.match(r"(?i)true\b|false\b|(not |un)?(selected|ticked)\b", ans):
        return                                                    # 判断题,或拆成子项的多选(判的是本条陈述)
    have = {m.group(1).upper() for o in opts if (m := OPTION.match(str(o).strip()))}
    if not have:                                                  # 卷面选项是圆圈的,answer 也不该写字母
        if sure:
            look["答案写了字母、选项没有字母"].append(ref)
    elif got - have:
        hard.append(f"{ref} 答案 {'、'.join(sorted(got - have))} 不在 options 里")
    elif not got:
        look["答案认不出是哪个选项"].append(ref)


def load_pages(path):
    if not path.is_file():
        raise UsageError(f"找不到 PDF:{path}")
    # 行尾连字符两种都收:断词(con-⏎verges)接起来,复合词(length-⏎scale)分开
    pages = [frozenset(pairs(p)) | frozenset(pairs(re.sub(r"[-‐‑]\s*\n", " ", p))) for p in pdf_text(path).split("\f")[:-1]]
    if not any(pages):
        raise UsageError(f"{path} 没有可用的文字层(扫描件?),本脚本核不了,这套卷要全部对页图")
    return pages


def check_file(f, root, papers, seen):
    """一套卷:返回 (卷号, 题数, 硬错, 待看);读不了就抛 UsageError。"""
    d = json.loads(Path(f).read_text(encoding="utf-8"))
    pid = d.get("paper") if isinstance(d, dict) else None
    if not isinstance(pid, str) or not pid:
        raise UsageError("顶层 paper 应是卷号字符串(review_tasks 按它对图谱 papers[].id)")
    qs = d.get("questions")
    if not isinstance(qs, list) or not qs or not all(isinstance(q, dict) for q in qs):
        raise UsageError("顶层 questions 应是非空的对象数组")
    src, known = (d if d.get("file") else papers.get(pid) or {}), papers.get(pid) or {}
    if not src.get("file"):
        raise UsageError("逐题 JSON 顶层没写 file,考点图谱 papers[] 里也没有这套卷")
    exam_pdf, sol_pdf = root / src["file"], root / (src.get("official_solution") or src["file"])
    hard, look = check_paper(qs, load_pages(exam_pdf), load_pages(sol_pdf), seen)
    if known.get("file"):                                         # review_exam_tasks、body_quote_check 读的是图谱那份
        for k, mine, theirs in (("file", exam_pdf, known["file"]),
                                ("official_solution", sol_pdf, known.get("official_solution") or known["file"])):
            if mine.resolve() != (root / theirs).resolve():
                hard.append(f"{k} 与考点图谱 papers[] 不是同一份:图谱是 {theirs}")
    return pid, len(qs), hard, look


def main(argv=None):
    ap = argparse.ArgumentParser(description="逐题 JSON 对原卷 PDF 文字层的机检")
    ap.add_argument("project", type=Path)
    ap.add_argument("--questions", default="work/exam/*_questions.json")
    ap.add_argument("--exam-map", type=Path)
    a = ap.parse_args(argv)
    root = a.project.resolve()
    files = sorted(glob.glob(str(root / a.questions)))
    try:
        if not files:
            raise UsageError(f"没有逐题 JSON:{root / a.questions}")
        maps = [a.exam_map] if a.exam_map else sorted(root.glob("*_考点图谱.json"))
        papers = {p["id"]: p for m in maps for p in json.loads(Path(m).read_text(encoding="utf-8")).get("papers", [])}
    except (UsageError, OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"⛔ {type(e).__name__}:{e}", file=sys.stderr)
        return 2
    seen, unread, bad, total = set(), [], 0, 0
    for f in files:
        name = Path(f).name
        try:
            pid, n, hard, look = check_file(f, root, papers, seen)
        except (UsageError, OSError, ValueError, KeyError, TypeError, AttributeError) as e:   # 这套核不了,别的照核,最后退 2
            print(f"⛔ {name}:{type(e).__name__}:{e}", file=sys.stderr)
            unread.append(name)
            continue
        n_look = sum(map(len, look.values()))
        total, bad = total + n, bad + len(hard) + n_look
        print(f"{pid}:{n} 题,硬错 {len(hard)},待看 {n_look}")
        for e in hard:
            print(f"  ✗ {e}")
        for k, v in sorted(look.items()):
            print(f"  ? {k} {len(v)}:{' '.join(v)}")
    print(f"{'⚠' if bad or unread else '✅'} 核了 {len(files) - len(unread)} / {len(files)} 套卷、{total} 题,硬错与待看共 {bad} 条"
          + (":对着页图逐条定" if bad else "") + (f";没核 {'、'.join(unread)}" if unread else ""))
    return 2 if unread else 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
