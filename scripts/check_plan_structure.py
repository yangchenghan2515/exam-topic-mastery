#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""3B plan.json 的结构检查:plan 写完、派 3C 之前跑,和 check_plan_coverage.py(消费闭合)互补。

为什么存在:3B 以前只有消费闭合检查,plan 的结构错要到 3C 写完、整页 verify 才暴露。课程 B U1 初稿里
T1 节的困难信号写在 `order_rationale`,
写作 worker 看不到(证据包只带本节条目);课程 A 四个单元的 `revisit` 都写成补零的 `#s07`。两个项目各写了
一份检查脚本(课程 B `tmp/3B/check_plan.py`),本脚本只收两边共有、skill 规格里有出处的规则。

FAIL:
  - plan 顶层有已停用的 tag_blocks 键
  - section_packet.py 拒收(类型错);正文节字段类型不对(字符串字段 / 字符串数组字段,见 FIELD_TYPES);节 id / file 重复;辅助节缺 id / file / role
  - 正文节(有 unit_type 的节)缺 id / title / file / unit_type / tier / compress / anchors / why;
    标题空或含行内公式;unit_type、tier、compress 取值不在规格内
  - goal 不在 plan.goals(goal 可空);plan.goals 里的目标没有正文节;prereq 不是它前面的正文节
  - T2 超过 min(3, max(1, ⌈正文节数/8⌉)) 或放在最后一个正文节;revisit 不是 `#sN`(N 是它后面某个正文节的
    序号;md-note-spec:锚不补零,节 id 是 s07 也写 `#s7`)
  - why 为空;T1 节的 why 不含「信号」或「T1 判据」(granularity §1 的困难信号要写进本节 why,写作 worker
    只看得到本节条目)
  - anchors 没有可解析的「源 id p.N」,源 id 不在源集合里,页码超过源集合记的页数;有 anchors / 转录窗却找不到源集合
  - transcript 里有解析不了的时间(残缺的窗、格式不对;只写「无转录窗」类说明不算);窗的源不是 transcript;转录文件不存在、窗倒序或窗内没有字幕
  - visuals 有视觉台账里没有的 id;同一个 id 分给两节;台账里 embedded / redrawn 的视觉没分给任何节;分了视觉却找不到台账
  - 给了 --draft(3A 草稿):草稿本身过不了 check_learning_spec 的行格式;正文节 eu 不在草稿 EU 里;草稿 EU 没有正文节承接;plan.eu 与草稿 EU 不一致;
    misconceptions 不在草稿 M 里
  - 给了 --exam-map:tests 有图谱里没有的考点;图谱 assigned_pages 含本单元的考点没有正文节的 tests 含它
  - plan 写了 schema_version 2(0.43.0 起的新计划):plan.eu 的每个理解目标都要有一节带 mechanism / terms / apply
    (字段见 templates/plan_fields.md;apply 按 objective_profile 选一种);写了 mechanism 的节三个字段都要填全
WARN:旧计划(schema_version 1)没有这三个字段,只提醒,不拦;T2 没有 revisit(granularity 定为警告);时间窗落在粗粒度转录段里(单段超过 10 分钟且窗外部分超过 5 分钟,与证据包同一判据)。
不查:自测题数(各项目 quiz 字段不同,verify 照常警告)、exam_ledger 与人读台账(项目自定)。

默认路径与 section_packet / slot_check 同口径:项目根 = plan 所在目录往上两级;源集合取项目根全部
`*_source_set.json`;视觉台账 `<项目根>/<unit>_视觉台账.json`。
用法:
  check_plan_structure.py modules/U2/plan.json [--draft work/3A/U2_3A草稿.md] [--exam-map output/X_考点图谱.json]
退出码 0 = 全过,1 = 有 FAIL,2 = 输入读不到或结构类型不对(plan / 源集合 / 台账 / 图谱)。
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_learning_spec import parse_draft  # noqa: E402
from course_jobs import APPLY, field_errors  # noqa: E402
from section_packet import (WINDOW, PlanError, anchor_pages, check_plan, coarse_spans, cues, parse_windows,  # noqa: E402
                            secs, window_text)

UNIT_TYPES = {"concept", "mechanism", "procedure", "example", "survey"}
TIERS = {"T0", "T1", "T2"}
COMPRESS = {"expanded", "compressed", "appendix"}
FIELD_TYPES = {**dict.fromkeys(("title", "file", "unit_type", "tier", "compress", "anchors", "why", "transcript", "revisit"), str),
               **dict.fromkeys(("goal", "eu", "tests", "prereq", "visuals", "misconceptions"), list)}
BODY_KEYS = ("id", "title", "file", "unit_type", "tier", "compress", "anchors", "why")   # goal 可空:不服务目标的前置节合法
T1_SIGNAL = re.compile(r"信号|T1 判据|(?i:\bsignals?|\bT1 reason)\s*[:：]")   # 课程 B 写「源材料信号：」,课程 A 写「T1 判据：」;英文写法要带冒号


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def check(plan: dict, root: Path, draft: dict | None, exam: list | None) -> tuple[list[str], list[str]]:
    bad, warn = [], []
    try:
        check_plan(plan)
    except PlanError as e:
        return [f"section_packet 拒收 plan:{e}"], warn
    if "tag_blocks" in plan:
        bad.append("plan 顶层的 tag_blocks 这个键已停用,请删掉")
    unit = plan.get("unit") or ""
    secs_ = plan["sections"]
    body = [s for s in secs_ if "unit_type" in s]
    typed = [f"{s['id']}.{k} 须是{'字符串' if t is str else '字符串数组'}:{s[k]!r}"[:120]
             for s in body for k, t in FIELD_TYPES.items() if k in s and s[k] is not None
             and not (isinstance(s[k], str) if t is str else isinstance(s[k], list) and all(isinstance(x, str) for x in s[k]))]
    if typed:   # 字段类型错了,后面的规则读不了它;先只报类型
        return typed, warn
    order = [s["id"] for s in body]
    for k in ("id", "file"):
        vals = [s.get(k) for s in secs_]
        bad += [f"节 {k} 重复:{v}" for v in sorted({v for v in vals if vals.count(v) > 1})]
    bad += [f"辅助节 {s['id']} 缺 file / role" for s in secs_ if "unit_type" not in s and not (s.get("file") and s.get("role"))]

    src = {}
    for f in sorted(glob.glob(str(root / "*_source_set.json"))):
        for s in (load(Path(f)) or {}).get("sources", []):
            src.setdefault(s.get("source_id"), s)
    ledger = {v.get("id"): v.get("action") for v in (load(root / f"{unit}_视觉台账.json") or {}).get("visuals", [])}
    goals = set(plan.get("goals") or [])

    seen, owner, cue_cache = [], {}, {}
    for s in body:
        sid = s["id"]
        if (miss := [k for k in BODY_KEYS if not s.get(k)]):
            bad.append(f"{sid} 缺字段或为空:{miss}")
        title = s.get("title", "")
        if "$" in title or "\\(" in title:
            bad.append(f"{sid} 标题含行内公式")
        for k, ok in (("unit_type", UNIT_TYPES), ("tier", TIERS), ("compress", COMPRESS)):
            if s.get(k) and s[k] not in ok:
                bad.append(f"{sid}.{k}={s[k]!r} 不在 {sorted(ok)} 内" + ("(附录节写 compress:appendix,tier 照常 T0)" if s[k] == "appendix" else ""))
        if "goals" in plan and (extra := sorted(set(s.get("goal") or []) - goals)):
            bad.append(f"{sid}.goal 有 plan.goals 之外的目标:{extra}")
        if (later := sorted(set(s.get("prereq") or []) - set(seen))):
            bad.append(f"{sid}.prereq 必须是它前面的正文节:{later}")
        why = s.get("why") or ""
        if s.get("tier") == "T1" and not T1_SIGNAL.search(why):
            bad.append(f"{sid} 是 T1,why 里没写困难信号(写「源材料信号：…」或「T1 判据：…」;写在 order_rationale 里 writer 看不到)")
        try:
            pages = anchor_pages(s.get("anchors") or "")
        except PlanError as e:
            bad.append(f"{sid}.anchors {e}")
            pages = None
        if pages == []:
            bad.append(f"{sid}.anchors 没有可解析的「源 id p.N」")
        for a, p in sorted(set(pages or [])):
            if src and a not in src:
                bad.append(f"{sid}.anchors 的源 id「{a}」不在源集合里")
            elif type(n := src.get(a, {}).get("pages")) is int and p > n:
                bad.append(f"{sid}.anchors {a} p.{p} 超过页数 {n}")
        tr = s.get("transcript") or ""
        try:
            wins = parse_windows(tr)   # 只写说明(「无转录窗」)不算错;残缺的窗算
        except PlanError as e:
            bad.append(f"{sid}.transcript {e}")
            wins = WINDOW.findall(tr)
        for t, t0, t1, *_ in wins:
            info = src.get(t)
            if src and (not info or info.get("kind") != "transcript"):
                bad.append(f"{sid}.transcript 的源「{t}」不是源集合里的 transcript")
                continue
            try:
                lo, hi = secs(t0), secs(t1)
            except PlanError as e:
                bad.append(f"{sid}.transcript {e}")
                continue
            path = Path(info.get("abs_path") or root / info.get("path", "")) if info else None
            if hi <= lo:
                bad.append(f"{sid}.transcript {t} {t0}-{t1} 窗倒序")
            elif info and not (path and path.is_file()):
                bad.append(f"{sid}.transcript {t} 的转录文件不存在:{path}")
            elif path and path.is_file():
                cs = cue_cache[path] if path in cue_cache else cue_cache.setdefault(path, cues(path))
                if not window_text(cs, lo, hi).strip():
                    bad.append(f"{sid}.transcript {t} {t0}-{t1} 窗内没有字幕")
                elif (big := coarse_spans(cs, lo, hi)):
                    warn.append(f"{sid}.transcript {t} {t0}-{t1} 转录粒度太粗({';'.join(big)}),能换原始 VTT / SRT 就换")
        for v in s.get("visuals") or []:
            if v in owner:
                bad.append(f"视觉 {v} 同时分给了 {owner[v]} 与 {sid}")
            owner.setdefault(v, sid)
        seen.append(sid)

    if not src and any(s.get("anchors") or WINDOW.search(s.get("transcript") or "") for s in body):
        bad.append(f"找不到源集合 {root}/*_source_set.json:anchors 与转录窗无从核对")
    if owner and not ledger:
        bad.append(f"正文节分了视觉,但找不到视觉台账 {root}/{unit}_视觉台账.json")
    if "goals" in plan and (lost := sorted(goals - {g for s in body for g in s.get("goal") or []})):
        bad.append(f"plan.goals 里这些目标没有正文节:{lost}")
    t2 = [s["id"] for s in body if s.get("tier") == "T2"]
    cap = min(3, max(1, math.ceil(len(body) / 8)))
    if len(t2) > cap:
        bad.append(f"T2 {len(t2)} 个,超过上限 {cap}")
    if body and body[-1].get("tier") == "T2":
        bad.append("T2 放在了最后一个正文节")
    for i, s in enumerate(body, 1):   # revisit 锚 `#sN` 指第 N 个正文节(页面锚按标题序号生成),不是 plan 的节 id
        r = s.get("revisit") or ""
        if s.get("tier") == "T2" and not r:
            warn.append(f"{s['id']} 是 T2 但没有 revisit")
        if r and not ((m := re.fullmatch(r"#s([1-9]\d*)", r)) and i < int(m.group(1)) <= len(body)):
            bad.append(f"{s['id']}.revisit={r!r} 必须是 `#sN`,N 是它后面某个正文节的序号(不补零,如 `#s7`)")
    if ledger:
        bad += [f"{owner[v]}.visuals 有视觉台账里没有的 id:{v}" for v in owner if v not in ledger]
        if (need := sorted(i for i, act in ledger.items() if act in ("embedded", "redrawn") and i not in owner)):
            bad.append(f"台账里 embedded / redrawn 的视觉没分给任何节({len(need)} 条):{need[:8]}{' …' if len(need) > 8 else ''}")

    prof = plan.get("objective_profile") or "mastery"
    errs = {s["id"]: field_errors(s, prof) for s in body if s.get("mechanism") or s.get("apply")} if prof in APPLY else {}
    bad += [e for v in errs.values() for e in v]          # 字段写了就要填全,新旧计划一样
    if plan.get("schema_version") == 1 or "schema_version" not in plan:
        if not any(s.get("mechanism") for s in body):
            warn.append("旧格式计划,没有 mechanism / terms / apply 字段;新计划写 schema_version 2(templates/plan_fields.md)")
    elif plan["schema_version"] != 2:
        bad.append(f"schema_version={plan['schema_version']!r} 不认识(1 或 2)")
    elif prof not in APPLY:
        bad.append(f"objective_profile={prof!r} 不是 mastery 或 exam,没法核 apply 字段")
    else:
        if not plan.get("eu"):
            bad.append("schema_version 2 的计划要在 plan.eu 列出本单元的理解目标")
        done = {e for s in body if errs.get(s["id"]) == [] for e in s.get("eu") or []}
        if (lost := [e for e in plan.get("eu") or [] if e not in done]):
            bad.append(f"这些理解目标没有带 mechanism 的主讲节:{lost}")

    if draft is not None:
        if draft["bad"]:
            bad.append("3A 草稿本身不合格(先跑 check_learning_spec.py):" + ";".join(draft["bad"][:3]))
        EU, M = set(draft["eu"]), set(draft["m"])
        used = {e for s in body for e in s.get("eu") or []}
        bad += [f"{s['id']}.eu 有草稿里没有的 EU:{sorted(set(s.get('eu') or []) - EU)}" for s in body if set(s.get("eu") or []) - EU]
        if (lost := sorted(EU - used)):
            bad.append(f"草稿 EU 没有正文节承接:{lost}")
        if "eu" in plan and set(plan["eu"]) != EU:
            bad.append(f"plan.eu 与草稿 EU 不一致:缺 {sorted(EU - set(plan['eu']))} 多 {sorted(set(plan['eu']) - EU)}")
        bad += [f"{s['id']}.misconceptions 有草稿里没有的 M:{sorted(set(s['misconceptions']) - M)}"
                for s in body if set(s.get("misconceptions") or []) - M]
    if exam is not None:
        ids = {t.get("id") for t in exam}
        tested = {x for s in body for x in s.get("tests") or []}
        bad += [f"{s['id']}.tests 有图谱里没有的考点:{sorted(set(s.get('tests') or []) - ids)}"
                for s in body if set(s.get("tests") or []) - ids]
        mine = {t["id"] for t in exam if unit in (t.get("assigned_pages") or [])}
        if (lost := sorted(mine - tested)):
            bad.append(f"图谱指派给 {unit} 的考点没有任何正文节的 tests 含它:{lost}")
    return bad, warn


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("plan", type=Path)
    ap.add_argument("--draft", type=Path, help="本单元 3A 草稿;给了才对 EU / M")
    ap.add_argument("--exam-map", type=Path, help="<course>_考点图谱.json;给了才对 tests 与指派考点")
    a = ap.parse_args(argv)
    try:
        plan = json.loads(a.plan.read_text(encoding="utf-8"))
        draft = parse_draft(a.draft.read_text(encoding="utf-8")) if a.draft else None
        exam = json.loads(a.exam_map.read_text(encoding="utf-8")).get("targets") if a.exam_map else None
        if a.exam_map and not (isinstance(exam, list) and exam and all(isinstance(t, dict) and t.get("id") for t in exam)):
            raise ValueError(f"{a.exam_map} 没有合法的 targets 数组(每条是带 id 的对象)")
        if not isinstance(plan, dict):
            raise ValueError("plan.json 顶层不是对象")
        bad, warn = check(plan, a.plan.resolve().parent.parent.parent, draft, exam)
    except (OSError, ValueError, AttributeError, TypeError, KeyError) as e:   # 类型不对的 plan / 源集合 / 台账:可控拒绝
        print(f"读不到输入或结构不对:{type(e).__name__}: {e}")
        return 2
    allsec = plan["sections"] if isinstance(plan.get("sections"), list) else []
    body = [s for s in allsec if isinstance(s, dict) and "unit_type" in s]
    print(f"{plan.get('unit', a.plan)}: 正文 {len(body)} 节 · 辅助 {len(allsec) - len(body)} 节 · "
          + ("PASS" if not bad else f"FAIL({len(bad)})"))
    print("".join(f"  FAIL {b}\n" for b in bad) + "".join(f"  WARN {w}\n" for w in warn), end="")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
