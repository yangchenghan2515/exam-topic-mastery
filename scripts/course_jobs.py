#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""课程模式的任务书生成器:本讲计划一份、写作两份,都不经模型(见 course-bilingual-mode「流水线」末段)。

为什么存在:以前每讲由 Agent 子代理写计划,再用散文把要点重写成几千字的任务书,占一讲花费的
三分之一到一半。现在计划只写 plan.json,任务书由本脚本切;实测两讲的花费降到原来的约四分之一。

  plan  备料并写计划任务书 work/jobs/<讲次>-plan.md:
        字幕(.srt / .vtt)并成每行约 30 秒、行首带时间的 raw/captions/<名>.timed.txt;
        从学习规格切出本讲要的段 → work/notes/<讲次>-规格摘录.md;没有 work/course-rules.md 就照模板建一份。
        规格里认不出本讲的理解目标就 rc=2(写错讲次、规格没按「### L05 …」分讲)。一行都没切到的段会列出来,看一眼。
  write 先核 plan.json,再切写作任务书 work/jobs/<讲次>-1.md、-2.md(按要点数和机制数对半,页首与附录放最后一份)。
        不合格 rc=1,逐条打印,不写任务书:每个理解目标都要有一节主讲它,带 mechanism(每条至少 2 步)、terms、apply
        四项;节 id 和文件名不重复;图文件在。

用法:
  course_jobs.py plan  --project <课程根> --unit L05 --spec output/X_学习规格.md --source raw/captions/L05.en.srt
        [--source raw/web/L05-x.md] [--extra raw/web/W1.md] [--frames raw/frames/L05]
  writing_tasks.py emit --project <课程根> --jobs work/jobs/L05-plan.md --model opus --no-slot-check --receipt work/jobs/receipt_plan.json
        → 派子代理做 TASK 行,交回后 writing_tasks.py settle --project <课程根> --receipt work/jobs/receipt_plan.json work/jobs/L05-plan.md
  course_jobs.py write --project <课程根> --unit L05 [--parts 2]
目标模式读 course.json 的 objective_profile(没有 = mastery)。both 的备考版两条命令都加 --manifest course-备考.json,
草稿、任务书、图的名字带后缀(raw/drafts/L05-exam/、work/jobs/L05-exam-1.md),不盖掉学习版。
重跑会按输入重写任务书,手改的不留:要调档用 --effort,要改内容改 plan.json 或 work/course-rules.md。
备考版要把考点和真题原文做成一份文字,用 --extra 给。
退出码 0 成功;1 plan.json 不合格;2 参数或规格不对。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_learning_spec import EU_LINE  # noqa: E402  理解目标行格式只有一处定义
from clean_srt import TAG_RE  # noqa: E402
from lang import T, LangError, of_project  # noqa: E402
from verify_html import EXAM_ACTIONS, section_range  # noqa: E402

SKILL = Path(__file__).resolve().parent.parent
APPLY = {"mastery": ("map", "needs", "check", "unknown"), "exam": ("signal", "do", "breaks", "trap")}
# 英文写法只认标题开头:中文规格里也会有「3.2 和 baseline 比」这样的标题
SHARED = re.compile(r"迁移目标|基线|画像|(?i:^#+[\W\d①-⑳]*(?:transfer goals?|baseline|reader profile)\b)")            # 每讲都要的共用段
RECORD = re.compile(r"审查|复审|处理记录|编号对照|(?i:^#+[\W\d①-⑳]*(?:review log|id mapping)\b)")   # 过程记录和旧版编号,不给计划作者
IMG = (".jpg", ".jpeg", ".png", ".webp")
EXAM = re.compile(r"[\w-]+\.(?:" + "|".join(sorted(EXAM_ACTIONS)) + ")")
CUE = re.compile(r"(?:(\d+):)?(\d+):(\d+)[.,]\S*\s*-->")   # 毫秒不核:有的 VTT 会写出负毫秒,如 00:00:00.-204


# 英文项目的计划、写作任务书和写作包(section_packet)开头各加这一行;中文项目的任务书一个字不变:写作收据按任务书的 sha256 认
WRITE_EN = f"> 页面正文写英文；先读 `{SKILL}/references/english-output.md`，和别的规则冲突时以它为准；汇报用用户的语言。"


class Bad(Exception):
    pass


def timed(text: str, step: int = 30) -> str:
    """字幕 → 每行约 step 秒,行首 [时:分:秒]。逐行扫,不按空行切块:时间行后空一行再跟文字的 cue 很常见(原声识别轨)。
    和上一行完全相同的只留一次(滚动字幕每行重复两三遍);真的连说两遍的短句会少一遍。"""
    out, buf, start, last, t = [], [], None, "", None
    lines = [l.strip() for l in text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    for i, l in enumerate(lines):
        if (m := CUE.match(l)):
            t = int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3])
            continue
        if t is None or (l.isdigit() and i + 1 < len(lines) and CUE.match(lines[i + 1])):
            continue                              # 文件头、cue 序号
        l = TAG_RE.sub("", l).replace(r"\h", " ").strip()
        if not l or l == last:
            continue
        last = l
        if start is None or not 0 <= t - start < step:
            if buf:
                out.append((start, " ".join(buf)))
            start, buf = t, []
        buf.append(l)
    if buf:
        out.append((start, " ".join(buf)))
    return "".join(f"[{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}] {x}\n" for s, x in out)


def excerpt(spec: str, unit: str, src_ids: tuple[str, ...] = ()) -> tuple[str, list[str], list[str]]:
    """(本讲摘录, 理解目标编号, 一行都没进摘录的一二级标题)。
    只有以讲次编号开头的标题(「### L05 …」)归那一讲,连同它下面的小标题:本讲的整段留,别讲的不要。
    其余标题不猜归属:共用段整段留;点名本讲的标题整段留;别的段只留点名本讲、本讲目标或本讲源编号的行,连同它下面缩进的说明和表头。
    2026-12-24 前两版从标题里任意位置认讲次,范围、双讲、「和 L04 的衔接」各漏一种;宁可多带几行。"""
    head_unit = re.compile(r"#+\s*[*【\[]*(" + re.sub(r"\d+[a-z]?$", r"\\d+[a-z]?", unit) + r")(?![0-9A-Za-z])(?!\s*(?:[-–—~～、,，/和与]|至|到))")
    word = re.compile(rf"(?<![A-Za-z0-9-]){re.escape(unit)}(?![0-9A-Za-z])")
    blocks, stack, fence = [], [], None          # (级, 标题, 祖先标题, 正文行)
    for line in spec.splitlines():
        if (f := re.match(r"\s*(```|~~~)", line)) and fence in (None, f[1]):
            fence = None if fence else f[1]
        elif not fence and (m := re.match(r"(#{1,6})\s", line)):
            stack = [h for h in stack if h[0] < len(m[1])] + [(len(m[1]), line)]
            blocks.append((len(m[1]), line, [h[1] for h in stack[:-1]], []))
            continue
        if blocks:
            blocks[-1][3].append(line)
    owner = lambda b: next((m[1] for h in (*b[2], b[1]) if (m := head_unit.match(h))), None)
    goals = [m[1] for b in blocks if owner(b) == unit for l in b[3] if (m := EU_LINE.match(l)) and m[1]]
    if not goals:
        raise Bad(f"学习规格里没有认出 {unit} 的理解目标:要有以「{unit}」开头的标题(如「### {unit} …」),下面写「**<ID>** 读者将理解：…」")
    if (dup := sorted({g for g in goals if goals.count(g) > 1})):
        raise Bad(f"学习规格里 {unit} 的理解目标编号重复:{dup}")
    ids = re.compile("|".join(rf"(?<![\w-]){re.escape(x)}(?![\w-])" for x in [*goals, *src_ids]))
    hit = lambda l: bool(word.search(l) or ids.search(l))
    out, printed, dropped = [f"# {unit} 学习规格摘录（脚本从学习规格切出，原文未改）"], set(), []
    for lv, head, up, body in blocks:
        heads, own = [*up, head], owner((lv, head, up, body))
        if own:
            keep = body if own == unit else []
        elif any(RECORD.search(h) for h in heads):
            keep = []
        elif any(SHARED.search(h) or word.search(h) for h in heads):
            keep = body
        else:
            keep, under = [], None                # under:刚留下的条目的缩进;它下面缩进更深的行跟着留
            for l, after in zip(body, body[1:] + [""]):
                ind = len(l) - len(l.lstrip())
                if hit(l):
                    keep.append(l)
                    under = ind
                elif under is not None and l.strip() and ind > under:
                    keep.append(l)
                else:
                    under = None
                    if l.startswith("|") and re.fullmatch(r"\|[\s:|-]+\|?", after.strip()):
                        keep += [l, after]        # 表头
            if not any(map(hit, keep)):
                keep = []
        if not any(l.strip() for l in keep):
            if (not own or any(SHARED.search(h) for h in heads)) and not any(RECORD.search(h) for h in heads) and any(l.strip(" -") for l in body):
                dropped.append((lv, head, heads))
            continue
        for k in range(len(heads)):
            if (path := tuple(heads[:k + 1])) not in printed:      # 同名小标题挂在不同上级下,各印一次
                printed.add(path)
                out.append(heads[k])
        out.append("\n".join(keep).strip())
    return "\n\n".join(out) + "\n", goals, [h.lstrip("# ") for lv, h, hs in dropped if lv > 1]


def fields(part: str, profile: str) -> str:
    """templates/plan_fields.md 的一节,去掉另一种模式的 apply 条目。"""
    text = (SKILL / "templates" / "plan_fields.md").read_text(encoding="utf-8")
    m = re.search(rf"(?ms)^## {part}\n(.*?)(?=^## |\Z)", text)
    if not m:
        raise Bad(f"templates/plan_fields.md 没有「## {part}」")
    drop = re.compile(r"^\s*- (?:备考版：|备考版的 `apply`)" if profile == "mastery" else r"^\s*- (?:学习版：|学习版的 `apply`)")
    return "\n".join(l for l in m[1].strip().splitlines() if not drop.match(l))


def fill(name: str, lang: str, **kw) -> str:
    text = (SKILL / "templates" / name).read_text(encoding="utf-8")
    left = set(re.findall(r"\{\{(\w+)\}\}", text)) ^ set(kw)
    if left:
        raise Bad(f"templates/{name} 的占位符和脚本对不上:{sorted(left)}")
    text = re.sub(r"\{\{(\w+)\}\}", lambda m: kw[m[1]], text)     # 一次替换,填进去的内容不再展开
    return text if lang == "zh" else text.replace("\n", f"\n\n{WRITE_EN}\n", 1)       # 标题行下面


def course_rules(lang: str) -> str:
    """work/course-rules.md 的初稿。英文项目换掉写着「正文用简体中文」的第一条;模板改了、找不到这一条就停,不然写作者照它写中文。"""
    text = (SKILL / "templates" / "course_rules.md").read_text(encoding="utf-8")
    if lang == "zh":
        return text
    text, n = re.subn(r"(?m)^- 正文用简体中文.*$", lambda m: f"- 正文用英文，术语写法照 `{SKILL}/references/english-output.md` 第 5 节；"
                      "本文件里的中文固定说法（「补充：」「编者按」〔图源〕，转述用「」）换成它第 3、5 节的英文写法。不标哪句话是谁说的。", text)
    if n != 1:
        raise Bad(f"templates/course_rules.md 里「正文用简体中文」这一条有 {n} 处,应恰好一处:换不成英文项目的规则")
    return text


def course(P: Path, a) -> tuple[str, str, str]:
    """(目标模式, 产物名, 成品目录)。both 的两份 manifest 共用课程根:非默认那份的草稿、任务书、图都带后缀,不互相覆盖。"""
    manifest = P / rel(P, a.manifest)
    try:
        c = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Bad(f"读不到课程清单 {manifest}:{e}") from None
    c = c if isinstance(c, dict) else {}
    p = c.get("objective_profile", "mastery")
    if not isinstance(p, str) or p not in APPLY:
        raise Bad(f"{manifest.name} 的 objective_profile={p!r} 不是 mastery 或 exam;both 用 --manifest 指定其中一份")
    if not isinstance(c.get("reader"), dict) or c["reader"].get("confirmed") is not True:
        raise Bad(f"{manifest.name} 的 reader.confirmed 不是 true:读者画像没确认,不开跑")
    nd = (c.get("course") or {}).get("notes_dir") or "notes"
    if not (P / nd).resolve().is_relative_to(P):
        raise Bad(f"notes_dir={nd!r} 在课程根外")
    return p, a.unit if manifest.name == "course.json" else f"{a.unit}-{p}", nd


def rel(P: Path, f: Path, *, is_dir=False) -> str:
    q = (f if f.is_absolute() else P / f).resolve()
    if not (q.is_dir() if is_dir else q.is_file()):
        raise Bad(f"找不到 {f}")
    if not q.is_relative_to(P):
        raise Bad(f"{f} 不在课程根里:先复制进 raw/")
    return q.relative_to(P).as_posix()


def cmd_plan(a, P: Path) -> int:
    if not a.spec or not a.source:
        raise Bad("plan 要给 --spec 和至少一个 --source")
    profile, key, notes = course(P, a)
    lang = of_project(P) or "zh"
    srcs, extra, made, last = [rel(P, f) for f in a.source], [rel(P, f) for f in a.extra], {}, 0
    subs = tuple({n for s in srcs if s.lower().endswith((".srt", ".vtt", ".txt"))      # 「V024.en.srt」→ 规格里点名 V024 的行也留
                  and re.fullmatch(r"[A-Za-z][\w-]*\d[\w-]*", n := Path(s).name.split(".")[0])})
    for i, s in enumerate(srcs):
        if s.lower().endswith((".srt", ".vtt")):
            t = timed((P / s).read_text(encoding="utf-8", errors="replace"))
            if not t:
                raise Bad(f"{s} 里没有认出一条带时间的字幕")
            srcs[i] = re.sub(r"\.(srt|vtt)$", ".timed.txt", s, flags=re.I)
            if srcs[i] in made:
                raise Bad(f"两份字幕会写成同一个 {srcs[i]}:同一讲只用一份")
            made[srcs[i]] = t
            last += max(int(h) * 60 + int(m) for h, m in re.findall(r"(?m)^\[(\d+):(\d+):", t))
    text, goals, dropped = excerpt((P / rel(P, a.spec)).read_text(encoding="utf-8"), a.unit, subs)
    ex = f"work/notes/{key}-规格摘录.md"
    made[ex] = text
    reads = ["- `work/course-rules.md`", f"- `{ex}`"] + [f"- 主源 `{s}`" for s in srcs] + [f"- 补充源 `{s}`" for s in extra]
    if a.frames:
        frames = rel(P, a.frames, is_dir=True)
        pics = sorted(f.name for f in (P / frames).iterdir() if f.suffix.lower() in IMG)
        if not pics:
            raise Bad(f"{frames} 里没有图")
        sheets = [f for f in pics if f.startswith("sheet_")]
        reads.append(f"- 候选图在 `{frames}/`" + ("，先看拼图 " + "、".join(f"`{f}`" for f in sheets) if sheets else "，文件：" + "、".join(pics))
                     + (f"，取帧时间见 `{frames}/index.tsv`" if (P / frames / "index.tsv").is_file() else "，文件名里的数字是取帧时间")
                     + "；要用的单图打开确认")
    figdir = f"{notes}/figures/{key}"
    lo_hi = "{}–{} 节（{} 分钟的视频）".format(*section_range(last), last) if last else "5–14 节"
    made[f"work/jobs/{key}-plan.md"] = fill(
        "course_plan_brief.md", lang, UNIT=a.unit, DRAFT=f"raw/drafts/{key}", FIGDIR=figdir, READS="\n".join(reads), GOALS="、".join(goals), COUNT=lo_hi,
        PROFILE={"mastery": "学习版", "exam": "备考版"}[profile],
        EXAMKEY=' "exam": ["E05.calculate"],' if profile == "exam" else "",
        EXAMRULE=("\n- 备考版：补充源里的每个考点的每种动作，都要有一节承接，写进那一节的 `exam`（`考点编号.动作`，动作只用 "
                  + "、".join(sorted(EXAM_ACTIONS)) + "），并在 `points` 里点名一道真题当例题。规格和 `common_traps` 里的易错也要落到某一节。") if profile == "exam" else "",
        FIELDS="\n".join("  " + l for l in fields("计划怎么填", profile).splitlines()[2:]))
    made[f"work/jobs/{key}.inputs.json"] = json.dumps(
        {"goals": goals, "profile": profile, "figdir": figdir, "excerpt": ex, "source": srcs, "extra": extra}, ensure_ascii=False, indent=1) + "\n"
    if not (P / "work/course-rules.md").is_file():
        made["work/course-rules.md"] = course_rules(lang)
        print("新建 work/course-rules.md:照这门课改一遍再派计划(规格里的全课写法规则也搬进去)")
    for d in (f"raw/drafts/{key}", figdir, f"tmp/{key}"):
        (P / d).mkdir(parents=True, exist_ok=True)
    for f, t in made.items():
        (P / f).parent.mkdir(parents=True, exist_ok=True)
        (P / f).write_text(t, encoding="utf-8")
    print(f"{a.unit} 理解目标 {'、'.join(goals)} · 规格摘录 {len(text)} 字符 → work/jobs/{key}-plan.md")
    if dropped:
        print("规格里这些段一行都没进摘录,看一眼有没有本讲要用的:" + "；".join(dropped))
    return 0


def goal_ids(s: dict) -> list[str]:
    g = s.get("goal") or ""
    return [x for x in re.split(r"[,，、\s]+", g if isinstance(g, str) else ",".join(map(str, g))) if x and x != "none"]


def field_errors(s: dict, profile: str) -> list[str]:
    """一节的 mechanism / terms / apply 填得全不全(check_plan_structure 的 3B 计划也用它)。"""
    sid, M, ap, bad = s.get("id"), s.get("mechanism"), s.get("apply"), []
    full = lambda v: bool(v.strip()) if isinstance(v, str) else isinstance(v, list) and any(isinstance(x, str) and x.strip() for x in v)
    if not (isinstance(M, list) and M and all(
            isinstance(m, dict) and full(m.get("q")) and full(m.get("example")) and isinstance(m.get("steps"), list)
            and sum(full(x) for x in m["steps"]) >= 2 for m in M)):
        bad.append(f"{sid}.mechanism 每条要有 q、example 和至少 2 步 steps")
    if not isinstance(s.get("terms"), list):
        bad.append(f"{sid} 有 mechanism 却没有 terms 数组(没有新术语写 [])")
    if (miss := [k for k in APPLY[profile] if not (isinstance(ap, dict) and full(ap.get(k)))]):
        bad.append(f"{sid}.apply 缺 {miss}")
    return bad


def check(plan, unit: str, goals: list[str], profile: str, P: Path) -> list[str]:
    if not isinstance(plan, dict) or not isinstance(plan.get("sections"), list) or not all(isinstance(s, dict) for s in plan["sections"]):
        return ["plan.json 顶层要是对象,sections 是对象数组"]
    if (typ := [f"{s.get('id')}.{k}" for s in plan["sections"] for k, t in (("goal", (str, list)), ("figures", list), ("points", list), ("exam", list))
                if s.get(k) is not None and not isinstance(s[k], t)]):
        return [f"字段类型不对:{typ}"]
    bad, S = [], plan["sections"]
    if plan.get("unit") != unit:
        bad.append(f"unit 是 {plan.get('unit')!r},不是 {unit}")
    for k in ("id", "file"):
        v = [x.casefold() if isinstance(x := s.get(k), str) else x for s in S]     # 本机文件系统不分大小写
        if (d := sorted({str(x) for x in v if v.count(x) > 1 or not isinstance(x, str) or not x})):
            bad.append(f"节的 {k} 缺失或重复:{d}")
    body = [s for s in S if not s.get("role")]
    if not body:
        bad.append("没有正文节")
    if (miss := [r for r in ("preamble", "quiz") if r not in [s.get("role") for s in S]]):
        bad.append(f"缺辅助节 role={miss}")
    if plan.get("schema_version") != 2:
        bad.append(f"schema_version 是 {plan.get('schema_version')!r},要写 2")
    if (x := [e for s in body for e in s.get("exam") or [] if not (isinstance(e, str) and EXAM.fullmatch(e))]):
        bad.append(f"exam 要写成「考点编号.动作」:{x}")
    if profile == "exam" and not any(s.get("exam") for s in body):
        bad.append("备考版的计划没有一节写 exam")
    taught = set()
    for s in S:
        sid = s.get("id")
        if not re.fullmatch(r"[\w.-]+\.md", str(s.get("file"))):
            bad.append(f"{sid}.file 要是同目录的 .md 文件名(不带路径和空格):{s.get('file')!r}")
        for g in s.get("figures") or []:
            f = g.get("file") if isinstance(g, dict) else None
            if not (isinstance(f, str) and (P / f).is_file()):
                bad.append(f"{sid} 的图不在:{f!r}")
    for s in body:
        sid = s.get("id")
        if not s.get("title") or not s.get("points"):
            bad.append(f"{sid} 缺 title 或 points")
        if (x := sorted(set(goal_ids(s)) - set(goals))):
            bad.append(f"{sid}.goal 不是本讲的理解目标:{x}")
        if not s.get("mechanism"):
            continue
        errs = field_errors(s, profile)
        bad += errs
        if not errs:
            taught |= set(goal_ids(s))
    if (lost := [g for g in goals if g not in taught]):
        bad.append(f"这些理解目标没有带 mechanism 的主讲节:{lost}")
    return bad


def cmd_write(a, P: Path) -> int:
    profile, key, _ = course(P, a)
    lang = of_project(P) or "zh"
    t = T[lang]
    try:
        I = json.loads((P / f"work/jobs/{key}.inputs.json").read_text(encoding="utf-8"))
        plan = json.loads((P / f"raw/drafts/{key}/plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Bad(f"先跑 plan 并派完计划:{e}") from None
    if I["profile"] != profile:
        raise Bad(f"目标模式改成了 {profile},计划是按 {I['profile']} 写的:重跑 plan")
    if (bad := check(plan, a.unit, I["goals"], profile, P)):
        print(f"{a.unit} plan.json 不合格({len(bad)}),没写任务书:\n" + "\n".join(f"  {b}" for b in bad))
        return 1
    body, aux = ([s for s in plan["sections"] if bool(s.get("role")) == r] for r in (False, True))
    n = min(a.parts, len(body))
    weight = [len(s["points"]) + 2 * len(s.get("mechanism") or []) for s in body]
    parts, acc = [[] for _ in range(n)], 0
    for i, (s, w) in enumerate(zip(body, weight)):
        k = min(n - 1, acc * n // sum(weight))
        # 每份至少一节:后面的节数刚好够分时往后推
        k = max(k, n - (len(body) - i))
        parts[k].append(s)
        acc += w
    parts = [p for p in parts if p]
    n = len(parts)
    parts[-1] = parts[-1] + aux
    reads = "\n".join([f"   - 主源 `{s}`" for s in I["source"]] + [f"   - 补充源 `{s}`（讲次正文不用；给「{t.SUPP_SECTION}」小节" + ("、考点、真题" if I["profile"] == "exam" else "") + "和编者按用）" for s in I["extra"]])
    how = fields("正文怎么写", I["profile"])
    tested = sorted({g for s in body for g in goal_ids(s)}, key=I["goals"].index)
    exam_q = "；备考版再加 `exam:<考点编号.动作>`，一题一条" if profile == "exam" else ""   # 单放:3.12 以前 f-string 里不能再嵌同种引号
    for i, p in enumerate(parts, 1):
        last = i == n
        text = fill("course_write_brief.md", lang, UNIT=a.unit, I=str(i), N=str(n), EXCERPT=I["excerpt"], READS=reads, SKILL=str(SKILL), FIELDS=how, FIGDIR=I["figdir"],
                    DRAFT=f"raw/drafts/{key}", EFFORT=f"<!-- effort: {a.effort} -->\n" if a.effort else "",
                    EXAMKEY=" exam:<照 plan 的 exam，只写考点编号，几个用逗号连写；没有就不写这个键>" if profile == "exam" else "",
                    OUTPUTS=" ".join(f"raw/drafts/{key}/{s['file']}" for s in p), IDS="、".join(s["id"] for s in p),
                    SCOPE=("" if i == 1 else "前面的正文节已写好，先读它们再写，术语和说法与它们一致。")
                    + ("页首和附录只转述正文已有的内容，条件不能丢。" if last else "其余由后面的任务书写。"),
                    AUXREAD="，写页首、附录和自测时再读它对应的几节" if last else "",
                    AUX=(f"页首含：来源块、`{t.HEAD_PATH}`、`{t.HEAD_PREREQ}`、`{t.HEAD_CORE}`，最后一行是 `{t.HEAD_BODY}`。"
                         f"自测 4–10 题，每条核心要点至少 1 题，只考正文讲过的内容，每题前写 `<!-- q: tests:<编号> -->`，编号只用 {'、'.join(tested)}{exam_q}。\n") if last else "")
        (P / f"work/jobs/{key}-{i}.md").write_text(text, encoding="utf-8")
        print(f"work/jobs/{key}-{i}.md · {len(p)} 节 · {len(text)} 字符")
    for old in (P / "work/jobs").glob(f"{key}-*.md"):       # 上次切得更多:多出来的旧任务书会重写同一批节
        if (m := re.fullmatch(re.escape(key) + r"-(\d+)\.md", old.name)) and int(m[1]) > n:
            print(f"注意:{old.name} 是上次切的,这次没有这一份,别再派")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("plan", "write"))
    ap.add_argument("--project", type=Path, required=True)
    ap.add_argument("--unit", required=True, help="讲次,如 L05;和学习规格的标题、raw/drafts/ 目录一致")
    ap.add_argument("--spec", type=Path)
    ap.add_argument("--source", type=Path, action="append", default=[], help="主源:字幕(.srt/.vtt)或课件文字,可重复")
    ap.add_argument("--extra", type=Path, action="append", default=[], help="补充源,可重复")
    ap.add_argument("--frames", type=Path, help="抽好的帧目录;有拼图 sheet_*.jpg 和 index.tsv 就先看它们")
    ap.add_argument("--manifest", type=Path, default=Path("course.json"), help="both 的备考版给 course-备考.json,产物名带后缀 -exam")
    ap.add_argument("--effort", choices=("low", "medium", "high", "xhigh", "max"), help="write:写进任务书,疑难讲用 xhigh")
    ap.add_argument("--parts", type=int, default=2)
    a = ap.parse_args(argv)
    P = a.project.resolve()
    try:
        if not P.is_dir():
            raise Bad(f"课程根不在:{P}")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*\d+[a-z]?", a.unit):
            raise Bad(f"--unit 要像 L05:{a.unit!r}")
        if a.parts < 1:
            raise Bad("--parts 至少 1")
        return (cmd_plan if a.cmd == "plan" else cmd_write)(a, P)
    except (Bad, LangError) as e:
        print(f"参数或输入不对:{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
