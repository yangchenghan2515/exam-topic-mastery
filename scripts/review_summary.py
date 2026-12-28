#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""critic 里不用模型的部分(critic-protocol「汇总与处置」):只读结果 JSON,不读源。

aggregate:
- 守恒:每节合并前条数 = 合并后条数 + 被并掉的条数(按 members 数)。不等就列出节、rc=1(汇总代码自己丢条目时报出来)。
- 双读者合并(D9):kind 相同、引文 8 字符(英文 4 个词)片段重合度 ≥ 0.5(分母取较短引文)才合并,一对一贪心;合并前后条数都报。
- 覆盖核对(coverage,aggregate 与 issues 共用):第一轮每节结果份数等于范围表 faith、cold、xcold 列;第二轮(round.json 记了
  上一轮)冷读对上一轮 fail 的节。多了少了 aggregate rc=1,issues rc=2 不出清单。
- 节级结论:合并后还有发现即 content,否则 clean。冷读、异源冷读:有承重即 fail。
结果写 `work/critic/<run>/summary.json`,人读的摘要打印到终端并写 `summary.md`。

issues(处置清单,D6 / 设计备忘 5.1–5.2):
- 进清单:忠实性合并后的全部发现;冷读、异源冷读的承重卡点(终端只计数);备考检查:闭卷答不出(不是前页依赖)
  或判分不一致 / 部分、判分写「疑 key 有误」、盲做报了缺条件或自己默认的条件、变体照抄、action_ok=false、冲突裁错或正文不一致。
- 冲突项的 file 取冲突维输出的 where;where 是「未找到」或解析不出文件时,取这个考点映射的第一个正文节(r2 修订 A2),
  用了这条退回规则的逐项打印出来。
  每一项的 file 必须是文件,不是就 rc=2。
- 清单点到的每个文件拷进 work/critic/<run>/fix/snap/<相对路径>(已存在不覆盖:重跑时文件可能已改了一半),md5_before 从快照算;
  按 templates/critic_fix_brief.md 每单元写一份任务书 fix/brief_<单元>.md。
reconcile(不用模型的对账,代替模型复查;用户 2026-12-24 定):先校验整份处置记录的结构(数组、每条对象、id 是非空字符串;不对 rc=2);
  每项在 dispositions_<单元>.json 里恰好一条;action 是 fixed / rejected、note 是非空字符串;fixed 的文件 md5 必须变过。
  清单外的 id 只警告。null 不算填了。忠实性条目标了 fixed、原句却还在文件里的,逐条打印给编排看(U1 实测 41 条里 4 条,都是在旁边
  补了前提,所以不算不过)。全部通过才写 fix/reconciled.json:点名的每一节处置前后的版本,verify_html 按它数「查过几节」。

用法:
  review_summary.py aggregate|issues|reconcile --project P --run round1
结果文件、处置记录读进来都先过结构校验:结果用 review_tasks.check_result(身份 + 各维最小 schema),处置记录用 dispositions()。
退出码:0 通过;1 守恒、份数或对账不过;2 参数错误,结果文件坏(读不了、身份对不上、不过 schema),处置记录结构不对,
清单项的 file 不是文件。
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from review_tasks import (SKILL, Project, UsageError, blind_pages, check_result, load, nonempty,  # noqa: E402
                        round_from, scope_load, write_json)
from course_jobs import WRITE_EN  # noqa: E402
from lang import LangError  # noqa: E402
from note_sections import sections

def results(d: Path) -> tuple[dict[str, dict[str, dict]], list[str]]:
    """<维>/<页>-<节>.<读者>.json → {节键: {读者: 结果}}。读不了的、文件名里的节键或读者与文件里的 item、reader 对不上的
    (改名或复制出来的文件冒充另一个读者,Codex S1)、不过本维 schema 的(validate,Codex C1)列进坏文件,不计入。
    两样都经 review_tasks.check_result,与续跑 done() 同一个入口。"""
    out: dict[str, dict[str, dict]] = collections.defaultdict(dict)
    bad = []
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            r = load(f)
        except (OSError, ValueError):
            bad.append(f"{d.name}/{f.name}(读不了)")
            continue
        if (why := check_result(d.name, f, r)):   # 身份 + schema,与续跑 done() 同一个入口
            bad.append(f"{d.name}/{f.name}({why[0]})")
            continue
        out[r["item"]][r["reader"]] = r
    return out, bad


def shingles(q: str, lang: str) -> set[str]:
    """中文按 8 个字符一片,英文按 4 个词一片:8 个字母才一个半词,两句意思不同的英文也会重合过半。"""
    if lang == "zh":
        s, n = re.sub(r"\s+", "", q), 8
        return {s[i:i + n] for i in range(len(s) - n + 1)} or {s}
    w, n = re.findall(r"\w+", q.lower()), 4
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)} or {" ".join(w) or q}


def overlap(a: str, b: str, lang: str) -> float:
    """片段的重合度,分母取较短的引文(设计稿 D9 规则 1,R4 定)。"""
    A, B = shingles(a, lang), shingles(b, lang)
    return len(A & B) / min(len(A), len(B))


def union(a: str, b: str, lang: str) -> str:
    """两条引文的并集:包含取长的;一条的尾巴与另一条的开头重合至少 8 个字符(英文 20 个)就拼起来;都不是,用「 … 」连起来。"""
    if a in b:
        return b
    if b in a:
        return a
    for k in range(min(len(a), len(b)) - 1, 7 if lang == "zh" else 19, -1):
        if a.endswith(b[:k]):
            return a + b[k:]
        if b.endswith(a[:k]):
            return b + a[k:]
    return f"{a} … {b}"


def merge(key: str, graded: dict[str, list[dict]], lang: str) -> list[dict]:
    """两个读者的发现按句子位置去重(D9):只在不同读者之间合并;kind 相同且重合度 ≥ 0.5 才是候选
    (kind 不同一律不合并:会无声丢掉发现);按重合度从高到低一对一贪心配对。合并后引文取并集,why / fix / source 不合并,原条目整条放进 members。只实现两两配对(范围表 faith ≤ 2,r2 修订可删项 1)。"""
    page, sid = key.split(":", 1)
    rds = sorted(graded)
    A = graded[rds[0]] if rds else []
    B = graded[rds[1]] if len(rds) > 1 else []
    cand = sorted(((ov, i, j) for i, x in enumerate(A) for j, y in enumerate(B)
                   if x.get("kind") == y.get("kind") and (ov := overlap(str(x.get("quote", "")), str(y.get("quote", "")), lang)) >= 0.5),
                  key=lambda c: (-c[0], c[1], c[2]))
    pair_a, used_b = {}, set()
    for _, i, j in cand:
        if i not in pair_a and j not in used_b:
            pair_a[i] = j
            used_b.add(j)
    clusters = [[x, B[pair_a[i]]] if i in pair_a else [x] for i, x in enumerate(A)] + \
        [[y] for j, y in enumerate(B) if j not in used_b]
    out = []
    for c in clusters:
        quote = str(c[0].get("quote", ""))
        for m in c[1:]:
            quote = union(quote, str(m.get("quote", "")), lang)
        out.append({"id": f"faith:{page}:{sid}#{len(out) + 1}", "kind": c[0].get("kind"),
                    "quote": quote, "members": c})
    return out


def exam_outs(P: Project, run: str) -> tuple[dict[str, dict], list[str]]:
    """work/critic/<run>/exam/out/*.json → ({任务名: 合格结果}, 坏文件)。aggregate、issues、覆盖核对共用,都经 review_exam_tasks.load_out。"""
    import review_exam_tasks  # noqa: PLC0415  备考检查结果的题号集合
    outs, bad = {}, []
    for f in sorted((P.run_dir(run) / "exam" / "out").glob("*.json")):
        res, why = review_exam_tasks.load_out(P, run, f)
        if why:
            bad.append(f"exam/{f.name}({why[0]})")
        else:
            outs[f.stem] = res
    return outs, bad


def coverage(P: Project, run: str) -> list[str]:
    """每一列要的份数 vs 实有的合格结果(D9 规则 4;读审应改 1,Codex B1、B2)。aggregate 与 issues 共用,不看本轮有没有结果。
    第一轮:范围表 faith、cold、xcold 三列,读者 r1…rN;范围表 exam 写了的备考检查任务各 1 份,有闭卷结果的页再要判分(读审复审建议 1)。
    第二轮(round.json 记了上一轮):跳过 faith 与备考检查;冷读、异源冷读对范围表该列里
    上一轮 fail 的节。少了(没跑完、.err、被停派)、多了(r3、表外的节)都列出来;备考检查只查少了(--qids 建的 -new 任务是合法的多)。"""
    sc = scope_load(P)
    frm = round_from(P, run)
    fails = cold_fails(P, frm) if frm else None
    want = {dim: {r["key"]: r[dim] for r in sc["rows"] if r.get(dim, 0) > 0 and (fails is None or r["key"] in fails)}
            for dim in ("faith", "cold", "xcold") if not (frm and dim == "faith")}
    bad = []
    for dim, w in want.items():
        have = {k: sorted(v) for k, v in results(P.run_dir(run) / dim)[0].items()}
        for key in sorted(set(w) | set(have)):
            exp = [f"r{i}" for i in range(1, w.get(key, 0) + 1)]
            if have.get(key, []) != exp:
                bad.append(f"{dim} {key}:要 {len(exp)} 份 {exp},实有 {len(have.get(key, []))} 份 {have.get(key, [])}")
    ex = sc.get("exam") or {}
    if ex and not frm:
        outs = exam_outs(P, run)[0]
        names = [f"closed-{p}" for p in ex.get("closed") or []] + [f"blind-{p}" for p in blind_pages(P, sc)] + \
            [f"variant-{p}" for p in ex.get("variant") or []] + \
            [k for k in ("depth", "extract", "conflict") if ex.get(k)] + \
            [f"grade-{n[len('closed-'):]}" for n in outs if n.startswith("closed-")]
        bad += [f"exam {n}:要 1 份,实有 0 份" for n in dict.fromkeys(names) if n not in outs]
    return bad


def faith_sections(P: Project, run: str) -> tuple[dict, list[str], list[str]]:
    """→ ({节键: 汇总}, 守恒不过的节, 坏文件)。"""
    res, bad = results(P.run_dir(run) / "faith")
    secs, cons = {}, []
    for key in sorted(res, key=lambda k: list(P.by_key).index(k) if k in P.by_key else 10 ** 6):
        page, sid = key.split(":", 1)
        graded = {}
        for rd, r in sorted(res[key].items()):
            fs = r["findings"]
            graded[rd] = [dict(f, id=f"faith:{page}:{sid}#{rd}.{n}", reader=rd) for n, f in enumerate(fs, 1)]
        merged = merge(key, graded, P.lang)
        before = sum(len(g) for g in graded.values())
        away = sum(len(c["members"]) - 1 for c in merged)   # 读审建议 9:按 members 数,不再是 before − after 的恒等式
        if before != len(merged) + away:
            cons.append(f"{key}:合并前 {before} 条 ≠ 合并后 {len(merged)} + 被并掉 {away}(合并丢了条目)")
        secs[key] = {"readers": sorted(graded), "before": before, "after": len(merged), "merged_away": away,
                     "verdict": "content" if merged else "clean", "findings": merged}
    return secs, cons, bad


def bearing_sections(P: Project, run: str, dim: str) -> tuple[dict, list[str]]:
    res, bad = results(P.run_dir(run) / dim)
    out = {}
    for key, by in res.items():
        fs = [dict(f, id=f"{dim}:{key}#{rd}.{n}", reader=rd) for rd, r in sorted(by.items())
              for n, f in enumerate(r.get("findings") or [], 1) if isinstance(f, dict)]
        bear = [f for f in fs if f.get("bearing") == "承重"]
        out[key] = {"fail": bool(bear), "bearing": len(bear), "terminal": len(fs) - len(bear), "findings": fs}
    return out, bad


def cold_fails(P: Project, run: str) -> set[str]:
    """冷读 fail 的节:这一轮冷读或异源冷读有一条承重卡点(由脚本推出,不读模型自报的 verdict)。"""
    return {k for dim in ("cold", "xcold") for k, v in bearing_sections(P, run, dim)[0].items() if v["fail"]}


def aggregate(P: Project, run: str) -> int:
    lines = [f"# critic 汇总:{run}(只读结果 JSON,不读源)", ""]
    summary = {"run": run}
    rc = 0
    secs, cons, bad = faith_sections(P, run)
    if secs:
        before = sum(s["before"] for s in secs.values())
        after = sum(s["after"] for s in secs.values())
        kinds = collections.Counter(f["kind"] for s in secs.values() for f in s["findings"])
        verdicts = collections.Counter(s["verdict"] for s in secs.values())
        lines += [f"## 忠实性:{len(secs)} 节,{sum(len(s['readers']) for s in secs.values())} 份结果",
                  f"- 合并前 {before} 条 → 合并后 {after} 条,被并掉 {before - after} 条"
                  f"(核对:{before} = {after} + {sum(s['merged_away'] for s in secs.values())})",
                  "- 分类:" + "、".join(f"{k} {n}" for k, n in kinds.most_common()),
                  f"- 节级:content {verdicts['content']}、clean {verdicts['clean']}"]
        summary["faith"] = secs
    if cons:
        rc = 1
        lines += ["", "**守恒不过**(条数对不上,汇总代码丢了条目):"] + [f"- {c}" for c in cons]
    for dim, label in (("cold", "冷读"), ("xcold", "异源冷读")):
        sec, b2 = bearing_sections(P, run, dim)
        bad += b2
        if sec:
            lines += ["", f"## {label}:{len(sec)} 节,fail {sum(v['fail'] for v in sec.values())}"
                          f"(承重 {sum(v['bearing'] for v in sec.values())} 条、终端 {sum(v['terminal'] for v in sec.values())} 条)"]
            lines += [f"- fail:{k}(承重 {v['bearing']})" for k, v in sec.items() if v["fail"]]
            summary[dim] = sec
    outs, b2 = exam_outs(P, run)
    bad += b2
    blind = [x for k, v in sorted(outs.items()) if k.startswith("blind-") for x in v["items"]]
    if blind:
        lines += ["", f"## 盲做:{len(blind)} 题,题面缺条件的 {sum(bool(x['missing']) for x in blind)} 题,"
                      f"读者自己默认了条件的 {sum(bool(x['assumed']) for x in blind)} 题"]
    var = [x for k, v in sorted(outs.items()) if k.startswith("variant-") for x in v["items"]]
    if var:   # 近照抄不进处置清单;不在这里打印就没人看得到(实测因此误报过「没有照抄」)
        n = collections.Counter(str(x.get("verdict")) for x in var)
        lines += ["", f"## 照抄检查:{len(var)} 题," + "、".join(f"{k} {c}" for k, c in n.most_common())]
        lines += [f"- 近照抄:{x['qid']} ← {x.get('closest_ref') or '没写原题'}(不进处置清单,交付时说明)" for x in var if x.get("verdict") == "近照抄"]
    done = [r for dim in ("faith", "cold", "xcold") for by in results(P.run_dir(run) / dim)[0].values() for r in by.values()] + list(outs.values())
    if (n := sum(r.get("isolation") == "prompt-only" for r in done)):
        lines += ["", f"{n} 份核对由子代理完成：目录隔离只靠提示词，读者会看到全局规则和钩子注入"]
    counts = coverage(P, run)
    summary["coverage_missing"] = counts
    if counts:
        rc = 1
        lines += ["", "**份数不对**(第一轮对范围表 faith、cold、xcold、exam;第二轮冷读对上一轮 fail 的节):"] + \
            [f"- {c}" for c in counts]
    if bad:
        rc = 2
        lines += ["", "**结果文件坏**(读不了、身份对不上或不过 schema;未计入。删掉后重跑驱动即重派):"] + \
            [f"- {b}" for b in sorted(set(bad))]
    text = "\n".join(lines) + "\n"
    d = P.run_dir(run)
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / "summary.json", summary)
    (d / "summary.md").write_text(text, encoding="utf-8")
    print(text, end="")
    return rc


def squeeze(s: str) -> str:
    return re.sub(r"\s+", "", s)


def md5(path: Path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def sections_index(P: Project) -> dict[str, dict]:
    """相对项目根的节文件路径 → {page, unit, sid, role, tier, key}(全部 plan 条目,含自测、练习)。"""
    out = {}
    for pg in P.pages:
        for s in pg["secs"]:
            rel = f"modules/{pg['unit']}/{s['file']}"
            out.setdefault(rel, {"page": pg["page"], "unit": pg["unit"], "sid": s["id"], "role": s.get("role"),
                                 "tier": s.get("tier", "aux"), "key": f"{pg['page']}:{s['id']}"})
    return out


def qfile(P: Project, qid: str) -> tuple[str, str, str]:
    """题号 U1a-quiz-03 → (单元, 页, 自测或练习文件的相对路径)。"""
    page, role, _ = qid.rsplit("-", 2)
    pg = next(x for x in P.pages if x["page"] == page)
    s = next(s for s in pg["secs"] if s.get("role") == role)
    return pg["unit"], page, f"modules/{pg['unit']}/{s['file']}"


def conflict_file(P: Project, x: dict) -> tuple[str | None, bool]:
    """冲突项改哪个文件 → (相对路径, 是否用了退回规则):冲突维输出的 where 写的正文文件;没写、「未找到」或定位不到唯一文件时,
    取这个考点映射的第一个正文节(r2 修订 A2)。用了退回规则的由 issues 打印出来(读审建议 6)。"""
    idx = sections_index(P)
    where = str(x.get("where") or "")
    if "未找到" not in where:
        for cand in re.findall(r"[\w./-]+\.md", where):
            hit = [rel for rel in idx if rel.endswith(cand.removeprefix("modules/").lstrip("./"))]
            if len(hit) == 1:
                return hit[0], False
    tids = [t["id"] for t in (P.exam_map or {}).get("targets", []) if x.get("ref") in t.get("question_refs", [])]
    first = next((i for i in P.items if i["tier"] != "aux" and set(i["tests"]) & set(tids)), None)
    return (str(first["file"].relative_to(P.root)) if first else None), True


def build_issues(P: Project, run: str) -> dict[str, list[dict]]:
    by_unit: dict[str, list[dict]] = collections.defaultdict(list)
    secs, cons, bad = faith_sections(P, run)
    bad += [b for dim in ("cold", "xcold") for b in bearing_sections(P, run, dim)[1]]
    outs, b2 = exam_outs(P, run)
    bad += b2
    if bad:
        raise UsageError("结果文件坏(读不了、身份对不上或不过 schema),不出清单:\n" + "\n".join(f"- {b}" for b in bad))
    if cons:
        raise UsageError("忠实性结果守恒不过,先跑 aggregate 看清楚再出清单")
    missing = coverage(P, run)
    if missing:
        raise UsageError("覆盖不全,不出清单(先续跑缺的会话,再跑 aggregate):\n" + "\n".join(f"- {m}" for m in missing))
    rel = lambda it: str(it["file"].relative_to(P.root))  # noqa: E731
    for key, s in secs.items():
        it = P.by_key.get(key)
        if it is None:
            raise UsageError(f"结果里的节 {key} 不在项目里")
        for f in s["findings"]:
            by_unit[it["unit"]].append({"id": f["id"], "kind": "faith", "faith_kind": f["kind"],
                                        "page": it["page"], "file": rel(it), "quote": f["quote"],
                                        "members": [{k: m.get(k) for k in ("id", "reader", "kind", "quote",
                                                                            "source", "why", "fix")} for m in f["members"]]})
    for dim in ("cold", "xcold"):
        for key, v in bearing_sections(P, run, dim)[0].items():
            it = P.by_key[key]
            for f in v["findings"]:
                if f.get("bearing") == "承重":   # 终端「标注即免责」,只计数
                    by_unit[it["unit"]].append(dict(f, kind=dim, page=it["page"], file=rel(it)))
    for stem in sorted(k for k in outs if k.startswith("closed-")):
        name = stem[len("closed-"):]
        grade_ = {x["qid"]: x for x in outs.get(f"grade-{name}", {}).get("items", [])}
        for x in outs[stem]["items"]:
            u, page, qf = qfile(P, x["qid"])
            g = grade_.get(x["qid"], {})
            if not x.get("answerable") and not str(x.get("where", "")).startswith("前页"):
                by_unit[u].append({"id": f"closed:{x['qid']}", "kind": "closed", "page": page, "file": qf, "qid": x["qid"],
                                   "missing": x.get("missing"), "grade": g.get("grade")})
            elif g.get("grade") in ("不一致", "部分"):
                by_unit[u].append({"id": f"closed:{x['qid']}", "kind": "closed", "page": page, "file": qf, "qid": x["qid"],
                                   "reader_answer": x.get("answer"), "where": x.get("where"), "grade": g["grade"], "why": g.get("why")})
            if "疑 key 有误" in str(g.get("why", "")):
                by_unit[u].append({"id": f"key:{x['qid']}", "kind": "key", "page": page, "file": qf, "qid": x["qid"], "why": g["why"]})
    for stem in sorted(k for k in outs if k.startswith("blind-")):
        for x in outs[stem]["items"]:
            if x["missing"] or x["assumed"]:   # knowledge 是读者该会的,不进清单
                u, page, qf = qfile(P, x["qid"])
                by_unit[u].append({"id": f"blind:{x['qid']}", "kind": "blind", "page": page, "file": qf, "qid": x["qid"],
                                   "missing": x["missing"], "assumed": x["assumed"]})
    for stem in sorted(k for k in outs if k.startswith("variant-")):
        for x in outs[stem]["items"]:
            u, page, qf = qfile(P, x["qid"])
            if x.get("verdict") == "照抄":
                by_unit[u].append({"id": f"copy:{x['qid']}", "kind": "copy", "page": page, "file": qf, "qid": x["qid"],
                                   "closest_ref": x.get("closest_ref"), "why": x.get("why")})
            if x.get("action_ok") is False:
                by_unit[u].append({"id": f"action:{x['qid']}", "kind": "action", "page": page, "file": qf, "qid": x["qid"],
                                   "why": x.get("why")})
    idx = sections_index(P)
    fallback = []
    for x in outs.get("conflict", {}).get("items", []):
        if x.get("verdict") == "裁错" or x.get("body") == "不一致":
            qf, fell = conflict_file(P, x)
            if qf is None:
                raise UsageError(f"冲突项 {x.get('ref')} 找不到要改的正文节(where 解析不出,考点也没有映射节)")
            fallback += [f"conflict:{x.get('ref')} → {qf}(where:{str(x.get('where'))[:40]})"] if fell else []
            by_unit[idx[qf]["unit"]].append({"id": f"conflict:{x.get('ref')}", "kind": "conflict", "page": idx[qf]["page"],
                                             "file": qf, "exam_ref": x.get("ref"),
                                             **{k: v for k, v in x.items() if k != "ref"}})
    if fallback:
        print("冲突项的 where 定位不到唯一文件,退回考点映射的第一个正文节:\n" + "\n".join(f"- {f}" for f in fallback))
    for items in by_unit.values():   # 对账按文件 md5;目录或不存在的文件对不了账(r2 修订 N6)
        for it in items:
            if not (P.root / it["file"]).is_file():
                raise UsageError(f"清单项 {it['id']} 的 file 不是文件:{it['file']}")
    return by_unit


def issues(P: Project, run: str) -> int:
    by_unit = build_issues(P, run)
    fix = P.run_dir(run) / "fix"
    fix.mkdir(parents=True, exist_ok=True)
    for old in fix.glob("issues_*.json"):   # 本轮零发现的单元不留旧清单
        if old.stem[len("issues_"):] not in by_unit:
            old.unlink()
    tpl = (SKILL / "templates" / "critic_fix_brief.md").read_text(encoding="utf-8")
    for u, items in sorted(by_unit.items()):
        for it in items:
            snap = fix / "snap" / it["file"]
            if not snap.is_file():   # 已存在不覆盖:重跑 issues 时文件可能已经改了一半
                snap.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(P.root / it["file"], snap)
            it["md5_before"] = md5(snap)
        write_json(fix / f"issues_{u}.json", {"unit": u, "run": run, "items": items})
        brief = tpl
        for k, v in (("project", P.root), ("unit", u), ("run", run), ("issues", fix / f"issues_{u}.json"),
                     ("dispositions", fix / f"dispositions_{u}.json"), ("skill", SKILL)):
            brief = brief.replace(f"<<{k}>>", str(v))
        if P.lang != "zh":      # 处置要改正文:照写作任务书的样子,标题行下面加一行
            brief = brief.replace("\n", f"\n\n{WRITE_EN}\n> 本文件里的中文固定句（「这一步课程材料未给出」「读前须知」「待查清单」）不抄进正文，换成那份文件第 2、3 节的英文写法。\n", 1)
        (fix / f"brief_{u}.md").write_text(brief, encoding="utf-8")
        print(u, len(items), dict(collections.Counter(x["kind"] for x in items)))
    print(f"ISSUES {sum(map(len, by_unit.values()))} 条 → {fix};快照 {fix / 'snap'}")
    return 0


def dispositions(P: Project, run: str) -> dict[str, list[dict]]:
    """处置记录的结构校验(Codex C3),对账先过这一步:每个有清单的单元,dispositions_<单元>.json 是合法 JSON 数组,
    每条是对象、id 是非空字符串;文件不在算空数组。结构不对 rc=2,列出文件与第几条。→ {单元: [记录]}"""
    fix = P.run_dir(run) / "fix"
    out, bad = {}, []
    for f in sorted(fix.glob("issues_*.json")):
        u = f.stem[len("issues_"):]
        dp = fix / f"dispositions_{u}.json"
        try:
            recs = load(dp) if dp.is_file() else []
        except ValueError as e:
            bad.append(f"{dp.name}:不是合法 JSON({e})")
            continue
        if not isinstance(recs, list):
            bad.append(f"{dp.name}:顶层不是数组")
            continue
        bad += [f"{dp.name} 第 {n} 条:不是对象,或 id 不是非空字符串" for n, r in enumerate(recs, 1)
                if not (isinstance(r, dict) and nonempty(r.get("id")))]
        out[u] = recs
    if bad:
        raise UsageError("处置记录结构不对(修好再对账):\n" + "\n".join(f"- {b}" for b in bad))
    return out


def reconcile(P: Project, run: str) -> int:
    fix = P.run_dir(run) / "fix"
    lists = sorted(fix.glob("issues_*.json"))
    if not lists:
        raise UsageError(f"{fix} 里没有处置清单,先跑 issues")
    disp = dispositions(P, run)
    fails, warns, kept, files, n = [], [], [], {}, 0
    for f in lists:
        u = f.stem[len("issues_"):]
        items = load(f)["items"]
        by: dict[str, list] = collections.defaultdict(list)
        for r in disp[u]:
            by[r["id"]].append(r)
        for it in items:
            n += 1
            files.setdefault(it["file"], None)
            rs = by.get(it["id"], [])
            if len(rs) != 1:
                fails.append((u, it["id"], "缺处置记录" if not rs else f"处置记录重复 {len(rs)} 条"))
                continue
            r = rs[0]
            if r.get("action") not in ("fixed", "rejected") or not nonempty(r.get("note")):
                fails.append((u, it["id"], "action 不是 fixed / rejected,或 note 为空"))
            elif r["action"] == "fixed" and md5(P.root / it["file"]) == it["md5_before"]:
                fails.append((u, it["id"], f"标 fixed 但文件没变:{it['file']}"))
            elif r["action"] == "fixed" and it["kind"] == "faith" and squeeze(it["quote"]) in squeeze((P.root / it["file"]).read_text(encoding="utf-8")):
                kept.append((it["id"], it["quote"], r["note"]))
        warns += [(u, i) for i in by if i not in {it["id"] for it in items}]
    print(f"# 对账 {run}:清单 {n} 条,不过 {len(fails)} 条")
    for u, i, why in fails:
        print(f"| {u} | {i} | {why} |")
    for u, i in warns:
        print(f"警告:{u} 的处置记录里有清单外的 id {i}")
    if kept:
        print(f"标了 fixed、原句还在的 {len(kept)} 条(不算不过;编排逐条看一眼是补了前提,还是没改):")
        for i, q, note in kept:
            print(f"- {i}:{q[:60]} → {note[:80]}")
    if fails:
        return 1
    idx, rows = sections_index(P), []
    for rel in files:   # 冷读、备考条目也会改正文,点名的文件都记;自测、练习没有 `### N.` 正文节,sections 是空的,不记
        now, snap = (P.root / rel).read_text(encoding="utf-8"), fix / "snap" / rel
        base = sections(snap.read_text(encoding="utf-8")) if snap.is_file() else []
        if rel in idx and base and (secs := sections(now)):
            rows.append({"item": idx[rel]["key"], "page": idx[rel]["page"], "base": base[0]["version"], "sections": secs})
    write_json(fix / "reconciled.json", rows)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="critic 汇总、处置清单与对账")
    ap.add_argument("cmd", choices=["aggregate", "issues", "reconcile"])
    ap.add_argument("--project", required=True, type=Path)
    ap.add_argument("--run", default="round1")
    a = ap.parse_args(argv)
    try:
        P = Project(a.project)
        return {"aggregate": aggregate, "issues": issues, "reconcile": reconcile}[a.cmd](P, a.run)
    except (UsageError, LangError) as e:
        print(f"错误:{e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
