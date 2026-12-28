#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""v2 spike · 本地事务:校验 candidate.json → 拆成合同产物 → 原子写盘 → 跑 merge_audits → 更新 unit_state 指针。

模型只产 candidate.json;evidence sha256、notes_edits、文件落位、旗子一致性全由这里做。
merge_audits.py 是权威验证器,本脚本不复制它的闸,只把产物摆成它要的样子再调用它。

从早期试验脚本搬进来;`--skill` 默认值从"必填"改成本仓根(脚本自己就在 `scripts/` 下,父目录即
skill 根),调用方不给这个参数时不必再手动拼路径。

2026-08-30 Codex 执行型审查(serial --intent test)命中 8 处缺陷,其中 5 处在本文件,已修复
(编排裁决见各处行内注释),要点:

  - **严重#1 事务顺序**:旧版 merge PASS 后先删快照、再更新 unit_state——state 更新抛异常就是
    "半提交"(arm 已落新产物,receipt/state 却没写,快照也删了,回不了滚)。改成:merge PASS →
    更新 state(整体包在 try/except 里,校验 done_pages/glossary/decisions 的类型,类型不对
    "坏了按空处理"并在收据里记 `state_repaired`,这是修复不是拒绝)→ 只有真正抛异常(state.json
    语法损坏、顶层不是对象、写盘失败……)才与 merge 失败共用同一套"回滚到 .rejected/、arm
    复原"代码路径(`_rollback_and_reject`)→ 都成功才写 committed 收据、删快照。
  - **高#2 `merge_notes` 不替换首节**:旧正则要求标题前必须有换行(`\\n## p\\.N`),notes.md
    **开头**的第一个页节因此永远删不掉,同页重提交会残留旧内容。改成 `(?:^|\\n)## p\\.N\\b…`。
  - **中#5 `.snapshot` 残留**:两条回滚路径(merge 失败 / state 失败)复原 arm 后都显式删
    `.snapshot`,不再残留成事务垃圾。
  - **中#6 `next_page` 跳页**:旧版 `max(done_pages)+1`,遇到断点接力/增量提交形成的
    `done_pages=[1,3]` 会把 next_page 报成 4,跳过真正缺的页 2。改成"从 `min(done_pages)` 起
    第一个不在 `done_pages` 里的页号"。
  - **低#7 顶层非对象 JSON 报 traceback**:`candidate.json` 语法合法但顶层不是对象(如
    `[]`/`null`/数字)时,后面的 `cand.get(...)` 会直接抛 AttributeError。改成解析成功后先判
    `isinstance(cand, dict)`,不是就显式 `COMMIT-REJECT`。

用法:
  page_audit_commit.py --candidate <run>/candidate.json --arm <run>/arm --ingest <abs 摄取目录> \
      --state <run>/unit_state.json [--skill <skill 根,默认本仓根>] --receipt <run>/commit_receipt.json \
      [--attempt-id <id> --packet-sha256 <sha>]
退出码:0 提交并 merge PASS;1 candidate 不合法、merge 失败或 state 更新失败(产物回滚到
.rejected/);2 参数错误(如 --candidate 指向不存在的文件)。
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit_to_pagecards import page_claims  # noqa: E402
from lang import all_english, of_project  # noqa: E402
# 块级公式抽取只有一个口径:与权威验证器 merge_audits 共用(2026-11-02 审计 R1:这里剥了引用前缀、merge 没剥,整批回滚)
from merge_audits import display_formulas  # noqa: E402

PACKET_KEYS = ("page", "evidence", "rows", "additions", "notes_edits")
# 视觉裁决(slides-mode §4 四类):承重→嵌 / 普通结构图→可重绘 / 装饰重复→舍弃。
# 桥只转录不替判 —— 这个字段就是给它转录用的,缺了它下游只能硬编码一个默认值(0.37.1 之前的缺陷)。
VISUAL_ACTIONS = {"embedded", "redrawn", "dropped"}


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def squash(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".tmp-" + path.name)
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


PAGE_HEADING = re.compile(r"(?m)^## p\.(\d+)\b[^\n]*\n?")
# vision-only 公式 ID:图上写着、解析层一条都没抽出来的公式,judge 自己声明的唯一合法 ID 形态。
VISION_ID = re.compile(r"p(\d{4})-vision-\d{3}")
# MinerU 会把线图/表格/图注切成 formula 块(实测有一页的机构线图被切成了公式块)。
# 判官看清了"这块里没有公式"时,唯一合法的出口是声明它实际是什么 —— 枚举是封闭的,
# 没有任何一个取值是"公式"或"看不清",所以它不能当省事通道用(看不清仍走 unresolved)。
NOT_FORMULA_KINDS = {"figure", "table", "caption", "text", "decoration"}
# desc 的下限只挡空串与单字应付("图"/"n/a")。ponytail: 长度是弱判据,真正的防线是
# 声明连同 parser 原文一并进收据与审计包 —— 滥用一 grep 即现形,不值得上语义闸。
MIN_NOT_FORMULA_DESC = 4


def repair_unknown_json_escapes(text: str) -> tuple[str, int]:
    r"""Escape only backslashes that are illegal inside a JSON string.

    A judge occasionally emits LaTeX spacing such as ``\;`` with one JSON layer instead of
    ``\\;``.  Its intended literal value is unique because JSON defines a closed escape set.
    Valid JSON escapes, characters outside strings, and malformed structure are untouched; the
    normal parser still rejects everything else.
    """
    out: list[str] = []
    in_string = False
    repaired = 0
    i = 0
    hexdigits = set("0123456789abcdefABCDEF")
    while i < len(text):
        char = text[i]
        if not in_string:
            out.append(char)
            if char == '"':
                in_string = True
            i += 1
            continue
        if char == '"':
            out.append(char)
            in_string = False
            i += 1
            continue
        if char != "\\" or i + 1 >= len(text):
            out.append(char)
            i += 1
            continue
        nxt = text[i + 1]
        valid = nxt in '\\"/bfnrt' or (
            nxt == "u" and i + 5 < len(text)
            and all(c in hexdigits for c in text[i + 2:i + 6])
        )
        if valid:
            out.extend((char, nxt))
        else:
            out.extend(("\\", "\\", nxt))
            repaired += 1
        i += 2
    return "".join(out), repaired


def note_formulas_by_page(notes_md: str, pages: list[int]) -> tuple[dict[int, list[str]], list[str]]:
    """Parse v3 page sections and return their display formulas without guessing page identity."""
    matches = list(PAGE_HEADING.finditer(notes_md or ""))
    found = [int(m.group(1)) for m in matches]
    errs = []
    if sorted(found) != sorted(pages) or len(found) != len(set(found)):
        errs.append(f"notes_md 页节必须与 batch.pages 一一对应;得到 {found}")
    out = {p: [] for p in pages}
    for i, match in enumerate(matches):
        page = int(match.group(1))
        if page not in out:
            continue
        end = matches[i + 1].start() if i + 1 < len(matches) else len(notes_md)
        section = notes_md[match.end():end]
        # 奇偶闸(2026-09-15 U1a-notes-rot b28-29 实测):散文里一个字面量 `$$` 在本节内配不上对,
        # 朴素正则当它不存在 → 本批放行;下一批追加公式块后整文件配对错位,重判必败。
        if section.count("$$") % 2:
            errs.append(f"p.{page} 节内 $$ 数为奇数,有落单定界符(散文里勿写字面量 $$)")
        out[page].extend(display_formulas(section))
    return out, errs


def materialize_v3(cand: dict, meta: dict) -> tuple[dict, dict]:
    """Expand compact visual decisions into the unchanged v2 downstream contract.

    Every materialized field is copied from packet metadata/notes or derived locally. Missing,
    duplicate, cross-page, or unmatched evidence fails closed before the arm is touched.
    """
    errs: list[str] = []
    batch = cand.get("batch")
    pages = batch.get("pages") if isinstance(batch, dict) else None
    if not (isinstance(pages, list) and pages
            and all(isinstance(p, int) and not isinstance(p, bool) for p in pages)):
        raise ValueError("batch.pages 必须是非空 int 数组")
    if meta.get("pages") != pages:
        raise ValueError(f"packet metadata pages={meta.get('pages')} 与 candidate pages={pages} 不同")
    if "formula_index" in cand:
        errs.append("candidate.v3 不得重复 formula_index")

    notes_md = cand.get("notes_md")
    if not isinstance(notes_md, str):
        raise ValueError("notes_md 必须是字符串")
    formulas, section_errs = note_formulas_by_page(notes_md, pages)
    errs.extend(section_errs)
    audits = cand.get("audits")
    if (not isinstance(audits, list)
            or not all(isinstance(a, dict) and isinstance(a.get("page"), int)
                       and not isinstance(a.get("page"), bool) for a in audits)
            or sorted(a["page"] for a in audits) != sorted(pages)):
        errs.append(f"audits 的页集合必须等于 batch.pages={pages}")
        raise ValueError("; ".join(errs))

    source_pages = meta.get("formula_sources")
    crop_pages = meta.get("crop_registry")
    if not isinstance(source_pages, dict) or not isinstance(crop_pages, dict):
        raise ValueError("packet metadata 缺 formula_sources/crop_registry;不能可靠回填 v3")

    materialized_audits = []
    formula_index = []
    counts = {"formula_decisions": 0, "formula_index": 0, "crop_reads": 0,
              "corrected_diffs_filled": 0, "not_a_formula": 0, "not_a_formula_items": [],
              "confirmed_diff_repeats": 0}
    for audit in audits:
        page = audit["page"]
        if "rows" in audit or "crops" in audit:
            errs.append(f"p.{page} candidate.v3 不得重复 rows/crops")
        sources = source_pages.get(str(page))
        if not isinstance(sources, list):
            errs.append(f"p.{page} packet metadata 缺 formula_sources")
            sources = []
        registry = {}
        for source in sources:
            if not isinstance(source, dict) or not isinstance(source.get("id"), str) or not source["id"]:
                errs.append(f"p.{page} packet formula source 缺稳定 id")
                continue
            if source["id"] in registry:
                errs.append(f"p.{page} packet formula_id 重复:{source['id']}")
            registry[source["id"]] = source

        decisions = audit.get("formula_decisions")
        if not isinstance(decisions, list):
            errs.append(f"p.{page} formula_decisions 必须是数组")
            decisions = []
        rows, by_id, not_formulas = [], {}, []
        for n, decision in enumerate(decisions, start=1):
            if not isinstance(decision, dict):
                errs.append(f"p.{page} formula_decisions[{n}] 不是对象")
                continue
            forbidden = {"parser_latex", "latex_draft", "verdict", "repair_trigger", "suspect"} & set(decision)
            if forbidden:
                errs.append(f"p.{page} formula_decisions[{n}] 重复可推导字段:{sorted(forbidden)}")
            formula_id = decision.get("formula_id")
            if not isinstance(formula_id, str) or not formula_id:
                errs.append(f"p.{page} formula_decisions[{n}] 缺字符串 formula_id")
                continue
            if "not_a_formula" in decision:
                # 误分类块的处置:ID 记为已消费(覆盖闸照旧有效),但不产 row、不产 formula_index
                # 条目、也不要求 notes 里有对应 $$ 块。留痕落在审计包的 not_formulas[] 与收据里。
                kind, why = decision.get("not_a_formula"), decision.get("diff")
                if formula_id not in registry:
                    errs.append(f"p.{page} not_a_formula 只能用于本页 packet 列出的公式 ID:{formula_id!r}"
                                " —— 自造 ID(含 vision-only)没有可撤销的公式义务")
                elif kind not in NOT_FORMULA_KINDS:
                    errs.append(f"p.{page} {formula_id} not_a_formula={kind!r} 必须是 "
                                f"{sorted(NOT_FORMULA_KINDS)} 之一")
                elif "latex_final" in decision:
                    errs.append(f"p.{page} {formula_id} 声明 not_a_formula 就不得再带 latex_final"
                                " —— 不是公式就不进公式台账")
                elif not isinstance(why, str) or len(why.strip()) < MIN_NOT_FORMULA_DESC:
                    errs.append(f"p.{page} {formula_id} not_a_formula 必须在 diff 里写明它实际是什么"
                                f"(≥{MIN_NOT_FORMULA_DESC} 字);空声明等于凭空撤销公式义务")
                else:
                    not_formulas.append({"formula_id": formula_id, "kind": kind, "desc": why.strip(),
                                         "parser_latex": registry[formula_id].get("parser_latex", "")})
                    counts["not_a_formula"] += 1
                    counts["not_a_formula_items"].append({"page": page, "formula_id": formula_id,
                                                          "kind": kind, "desc": why.strip()[:120]})
                continue
            source = registry.get(formula_id)
            if source is None:
                # vision-only 通道:图上写着、解析层一条都没抽出来的公式(实测有的课件页
                # 就是这样)。没有这个通道它们就只能进 notes 正文、永远不进 formula_index,
                # 而公式索引是备考台账 —— 省成本不许降覆盖。**通道是 sanctioned 而非跳过**:
                # ID 必须是 `pNNNN-vision-NNN` 且页号与本页一致,其余自造 ID 照旧拒;
                # 下面的 $$ ↔ decisions 1:1 校验把 vision 行一并计入,闸不因此变松。
                if VISION_ID.fullmatch(formula_id or "") and int(formula_id[1:5]) == page:
                    source = {"parser_latex": "", "vision_only": True}
                else:
                    errs.append(f"p.{page} formula_id 不在本页 packet metadata:{formula_id!r}")
                    continue
            final = decision.get("latex_final")
            if not isinstance(final, str) or not squash(final):
                errs.append(f"p.{page} formula {formula_id} 缺非空 latex_final")
                continue
            unresolved = decision.get("unresolved", False)
            if not isinstance(unresolved, bool):
                errs.append(f"p.{page} formula {formula_id} unresolved 必须是 bool")
                continue
            parser = source.get("parser_latex")
            if not isinstance(parser, str):
                errs.append(f"p.{page} packet formula {formula_id} parser_latex 非字符串")
                continue
            diff = decision.get("diff", "")
            vision_only = bool(source.get("vision_only"))
            verdict = "unresolved" if unresolved else ("confirmed" if squash(parser) == squash(final) else "corrected")
            if vision_only and verdict == "corrected" and (not isinstance(diff, str) or not diff.strip()):
                diff = "[vision-only] 解析层无此公式,judge 自整页/裁剪图转写"
            elif verdict == "corrected" and (not isinstance(diff, str) or not diff.strip()):
                # The visual decision is already present in latex_final; another image-reading
                # judge cannot add evidence, only prose. Preserve the discrepancy explicitly and
                # record the deterministic fill in the receipt instead of paying for a rejudge.
                diff = "[local materialize] visual latex_final differs from packet parser_latex; candidate omitted diff"
                counts["corrected_diffs_filled"] += 1
            elif verdict == "unresolved" and (not isinstance(diff, str) or not diff.strip()):
                errs.append(f"p.{page} formula {formula_id} unresolved 必须写 diff")
            elif verdict == "confirmed" and (not isinstance(diff, str) or not diff.strip()):
                # 2026-09-01 Codex 异源抽检:新链 10 条公式错里 8 条是 confirmed 原样沿用了
                # MinerU 的解析错(latex_final 与 parser_latex 逐字相同)。旧合同让 confirmed 免写
                # diff,于是"照抄 parser"和"对图核过了"在产物里完全无法区分,门槛等于零。
                # 这里不给确定性补全 —— 补了就等于替判官签字,那正是要堵的那件事。
                errs.append(f"p.{page} formula {formula_id} confirmed 必须写一句核对声明(diff):"
                            "沿用 parser 原文也要说明你对图核过粗体、下标归属与上下标方位")
            row = {"parser_latex": parser, "latex_draft": parser, "latex_final": final,
                   "verdict": verdict,
                   "repair_trigger": "unresolved" if unresolved else
                   # vision 行没有 parser 草稿可比对,它是「解析层漏了、看图补上」的覆盖发现,
                   # 不是 formula_verification;这样它也会落进 merge 的 coverage findings。
                   ("coverage_audit" if vision_only else "formula_verification"),
                   "diff": diff if isinstance(diff, str) else ""}
            if vision_only:
                row["provenance"] = "vision-only"
                counts["vision_only_rows"] = counts.get("vision_only_rows", 0) + 1
            rows.append(row)
            by_id.setdefault(formula_id, []).append(row)
            formula_index.append({"latex": final, "page": page, "suspect": unresolved,
                                  "why": f"candidate.v3 visual decision {formula_id}"})

        declared_not_formula = {x["formula_id"] for x in not_formulas}
        missing_source_ids = sorted(set(registry) - set(by_id) - declared_not_formula)
        if missing_source_ids:
            errs.append(f"p.{page} packet 公式证据 ID 未覆盖:{missing_source_ids}")
        if both := sorted(set(by_id) & declared_not_formula):
            errs.append(f"p.{page} 同一 ID 既判成公式又声明 not_a_formula,产物会自相矛盾:{both}")
        # 套话探针:同页多条 confirmed 写一模一样的声明 = 复制粘贴,不是逐条核对。不阻断
        # (短声明本就可能撞车),只记进收据让抽检一眼看见。ponytail: 换个说法就绕开了,
        # 上限就在这里 —— 真闸只有异源抽检。
        confirmed_diffs = [r["diff"].strip() for r in rows if r["verdict"] == "confirmed"]
        counts["confirmed_diff_repeats"] += len(confirmed_diffs) - len(set(confirmed_diffs))

        note_counter = Counter(squash(x) for x in formulas.get(page, []))
        decision_counter = Counter(squash(r["latex_final"]) for r in rows)
        if note_counter != decision_counter:
            errs.append(f"p.{page} $$ 公式与 formula_decisions 必须一一对应;"
                        f"notes={sum(note_counter.values())}, decisions={sum(decision_counter.values())}")

        additions = audit.get("additions", [])
        if not isinstance(additions, list):
            errs.append(f"p.{page} additions 必须是数组")
            additions = []
        materialized_additions = []
        for n, addition in enumerate(additions, start=1):
            if not isinstance(addition, dict):
                errs.append(f"p.{page} additions[{n}] 不是对象")
                continue
            if "latex" in addition:
                errs.append(f"p.{page} additions[{n}] v3 不得重复 latex")
            item = {k: v for k, v in addition.items() if k != "formula_id"}
            if addition.get("kind") == "figure":
                vis = addition.get("visual")
                if vis not in VISUAL_ACTIONS:
                    errs.append(f"p.{page} additions[{n}](kind=figure)缺合法 visual="
                                f"{sorted(VISUAL_ACTIONS)};桥只转录不替判,不写它下游就得替你猜")
                elif vis == "dropped" and len((addition.get("desc") or "").strip()) < 8:
                    errs.append(f"p.{page} additions[{n}] visual=dropped 必须在 desc 里写明舍弃理由")
            if addition.get("kind") == "formula":
                formula_id = addition.get("formula_id")
                if not isinstance(formula_id, str) or formula_id not in by_id:
                    errs.append(f"p.{page} formula addition 必须指向本页 formula_decision:{formula_id!r}")
                elif len(by_id[formula_id]) != 1:
                    errs.append(f"p.{page} formula addition 指向已拆分的 formula_id,无法唯一回填:{formula_id!r}")
                else:
                    item["latex"] = by_id[formula_id][0]["latex_final"]
            materialized_additions.append(item)

        crop_entries = crop_pages.get(str(page))
        if not isinstance(crop_entries, list):
            errs.append(f"p.{page} packet metadata 缺 crop_registry")
            crop_entries = []
        crop_map = {}
        for crop in crop_entries:
            if (not isinstance(crop, dict) or not isinstance(crop.get("block_id"), str)
                    or not crop["block_id"] or not isinstance(crop.get("path"), str) or not crop["path"]):
                errs.append(f"p.{page} packet crop registry 缺 block_id/path")
                continue
            if crop["block_id"] in crop_map:
                errs.append(f"p.{page} packet crop block_id 重复:{crop['block_id']}")
            crop_map[crop["block_id"]] = crop["path"]
        crop_reads = audit.get("crop_reads")
        if not isinstance(crop_reads, list):
            errs.append(f"p.{page} crop_reads 必须是数组")
            crop_reads = []
        returned_ids = []
        for n, crop in enumerate(crop_reads, start=1):
            if not isinstance(crop, dict) or not isinstance(crop.get("block_id"), str) or not crop["block_id"]:
                errs.append(f"p.{page} crop_reads[{n}] 缺字符串 block_id")
            else:
                returned_ids.append(crop["block_id"])
        if Counter(returned_ids) != Counter(crop_map.keys()):
            errs.append(f"p.{page} crop_reads 必须与 packet crop 义务一一对应;"
                        f"expected={sorted(crop_map)}, got={sorted(str(x) for x in returned_ids)}")
        crops = []
        for n, crop in enumerate(crop_reads, start=1):
            if not isinstance(crop, dict):
                errs.append(f"p.{page} crop_reads[{n}] 不是对象")
                continue
            if "crop" in crop:
                errs.append(f"p.{page} crop_reads[{n}] v3 不得重复 crop 路径")
            vis = crop.get("visual")
            if vis not in VISUAL_ACTIONS:
                errs.append(f"p.{page} crop_reads[{n}] 缺合法 visual={sorted(VISUAL_ACTIONS)}")
            elif vis == "dropped" and len((crop.get("desc") or "").strip()) < 8:
                errs.append(f"p.{page} crop_reads[{n}] visual=dropped 必须在 desc 里写明舍弃理由")
            if crop.get("block_id") in crop_map:
                crops.append({"crop": crop_map[crop["block_id"]], "read": crop.get("read"),
                              "desc": crop.get("desc", ""),
                              **({"visual": vis} if vis in VISUAL_ACTIONS else {})})

        materialized_audits.append({"page": page, "rows": rows, "additions": materialized_additions,
                                    "crops": crops, "page_role": audit.get("page_role", {}),
                                    **({"not_formulas": not_formulas} if not_formulas else {})})
        counts["formula_decisions"] += len(decisions)
        counts["crop_reads"] += len(crop_reads)

    if errs:
        raise ValueError("; ".join(errs))
    counts["formula_index"] = len(formula_index)
    materialized = {"batch": cand["batch"], "notes_md": notes_md,
                    "formula_index": formula_index, "audits": materialized_audits,
                    "state_delta": cand.get("state_delta", {})}
    return materialized, counts


def source_form(ingest: Path) -> str:
    try:
        return json.loads((ingest / "source_manifest.json").read_text(encoding="utf-8"))["config"]["source_form"]
    except (OSError, ValueError, KeyError, TypeError):
        return "slides"   # 读不到合同时沿用旧行为(四值),桥与页卡闸仍会兜底


def legal_relations(ingest: Path) -> set[str]:
    return ({"visual-evidence", "content-delta", "redundant", "admin-decorative"}
            if source_form(ingest) == "slides" else {"source-content", "admin-decorative"})


def validate(cand: dict, ingest: Path) -> list[str]:
    """轻校验:只查「拆得开、落得下」,语义闸交给 merge_audits。"""
    errs = []
    pages = cand.get("batch", {}).get("pages")
    if not (isinstance(pages, list) and pages and all(isinstance(p, int) for p in pages)):
        errs.append("batch.pages 必须是非空 int 数组")
        return errs
    if not (cand.get("notes_md") or "").strip():
        errs.append("notes_md 为空")
    audits = cand.get("audits")
    if not isinstance(audits, list) or sorted(a.get("page") for a in audits if isinstance(a, dict)) != sorted(pages):
        errs.append(f"audits 的页集合必须等于 batch.pages={pages}")
        return errs
    legal = legal_relations(ingest)
    for a in audits:
        p = a["page"]
        img = ingest / "detail" / f"p{p:04d}.png"
        if not img.is_file():
            errs.append(f"p.{p} 缺 detail 图 {img}")
        for k in ("rows", "additions", "crops"):
            if not isinstance(a.get(k, []), list):
                errs.append(f"p.{p} {k} 必须是数组")
        if "page_role" in a and not isinstance(a["page_role"], dict):
            errs.append(f"p.{p} page_role 必须是对象")
        # 枚举按源形态收窄(与 audit_to_pagecards / verify_source_manifest 同口径)。原先只在收窗过桥时
        # 才查,那时批已提交,runner 的「拒判 → 带拒因重判」用不上(课程 A 2026-10-25:作业源 p.10 判
        # content-delta,整窗 BRIDGE-STOP)。在这里拒,judge 当批就能改。
        rel = a["page_role"].get("coverage_relation") if isinstance(a.get("page_role"), dict) else None
        if rel is not None and rel not in legal:
            errs.append(f"p.{p} page_role.coverage_relation={rel!r} 不在本源({source_form(ingest)})可用枚举 "
                        f"{sorted(legal)} 内 —— 非 slides 源的本源内容写 source-content,课务/装饰页写 admin-decorative")
    fi = cand.get("formula_index")
    if not isinstance(fi, list):
        errs.append("formula_index 必须是数组")
    return errs


def english_notes(cand: dict, ingest: Path) -> list[str]:
    """英文项目里,判官写的说明整条是英文就退回。视觉去重按词袋比,英文虚词多,两张不同的图会并成一张;页卡又在引语核对的池子里,
    判官的转述会被当成原话。查进视觉台账的图说明、会进页卡 claims 的行、inspection_note。
    照抄的英文页标题(`## p.N — …`)不算转述;公式先去掉:17591 条现有 claims 里 1598 条没有汉字,去掉公式和标题只剩 35 条。"""
    if of_project(ingest) != "en":
        return []
    prose = re.sub(r"\$\$.*?\$\$|(?m:^#[^\n]*)", " ", cand["notes_md"], flags=re.S)
    bad = []
    for a in cand["audits"]:
        said = [(f"crops[{n}].desc", c.get("desc")) for n, c in enumerate(a.get("crops") or [], 1) if isinstance(c, dict)]
        said += [(f"additions[{n}].desc", x.get("desc")) for n, x in enumerate(a.get("additions") or [], 1) if isinstance(x, dict) and x.get("kind") == "figure"]
        said += [("inspection_note", a.get("inspection_note"))] + [("notes_md 里带页锚的一行(会进页卡 claims)", c) for c in page_claims(prose, a["page"])]
        bad += [f"p.{a['page']} {where} 整条是英文:{x[:60]!r}" for where, x in said if isinstance(x, str) and all_english(x)]
    return bad


def coalesce_rows(cand: dict) -> list[str]:
    """judge 常见错:一个 $$ 块在 rows 里被拆成若干碎片。若同页 rows 的某个有序子序列的 latex_final 拼接
    == 某 index 条目(去空白),就合并成一行(verdict: 任一 corrected→corrected, 否则 confirmed/unresolved 取最重)。
    拼不上的 index 条目返回精确说明,交给重派。"""
    problems = []
    by_page = {a["page"]: a for a in cand["audits"]}
    rank = {"unresolved": 2, "corrected": 1, "confirmed": 0}
    for e in cand.get("formula_index", []):
        a = by_page.get(e.get("page"))
        if a is None:
            problems.append(f"index p.{e.get('page')} 没有该页审计包"); continue
        rows = a.setdefault("rows", [])
        tgt = squash(e.get("latex"))
        if any(squash(r.get("latex_final")) == tgt or squash(r.get("latex_draft")) == tgt for r in rows):
            continue
        merged = None
        for i in range(len(rows)):
            acc = ""; parts = []
            for j in range(i, len(rows)):
                acc += squash(rows[j].get("latex_final")); parts.append(j)
                if acc == tgt:
                    merged = parts; break
                if not tgt.startswith(acc):
                    break
            if merged:
                break
        if merged:
            seg = [rows[j] for j in merged]
            verdict = max((r.get("verdict", "confirmed") for r in seg), key=lambda v: rank.get(v, 0))
            new = {"parser_latex": "".join(r.get("parser_latex", "") or "" for r in seg),
                   "latex_draft": " ".join(r.get("latex_draft", "") or "" for r in seg).strip(),
                   "latex_final": e["latex"], "verdict": verdict,
                   "repair_trigger": "unresolved" if verdict == "unresolved" else "formula_verification",
                   "diff": "[commit_batch 合并 %d 段碎片] " % len(seg) + " | ".join((r.get("diff") or "")[:120] for r in seg)}
            a["rows"] = [r for k, r in enumerate(rows) if k not in merged[:1]] if False else \
                        [r for k, r in enumerate(rows) if k not in set(merged)]
            a["rows"].insert(merged[0], new)
        else:
            problems.append(f"index p.{e.get('page')} 条目在该页 rows 里没有逐字相同的 latex_final,也拼不出:{e.get('latex','')[:80]!r}")
    return problems


def canonicalize_verdicts(cand: dict) -> list[dict]:
    """把 resolved row 的可推导枚举确定性归一化，避免为 schema 失配重跑昂贵 judge。

    ``unresolved`` 是视觉判断，保持原样；其余两值完全由 draft/final 去空白后的关系决定：
    相同即 confirmed，不同即 corrected。变更会写入 commit receipt，不静默洗掉 provenance。
    """
    changes: list[dict] = []
    for audit in cand.get("audits", []):
        for index, row in enumerate(audit.get("rows", []), start=1):
            old = row.get("verdict")
            if old == "unresolved":
                continue
            expected = "confirmed" if squash(row.get("latex_draft")) == squash(row.get("latex_final")) else "corrected"
            if old != expected:
                row["verdict"] = expected
                row["repair_trigger"] = "formula_verification"
                changes.append({"page": audit.get("page"), "row": index, "from": old, "to": expected})
    return changes


def _notes_formulas_by_page(notes_md: str) -> dict[int, list[str]]:
    """只识别合同已约定的 ``## p.N`` 页节和 ``$$`` 块；行内式不参与。"""
    headings = list(re.finditer(r"^## p\.(\d+)\b.*$", notes_md or "", flags=re.M))
    out: dict[int, list[str]] = {}
    for i, heading in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(notes_md)
        section = notes_md[heading.end():end]
        out[int(heading.group(1))] = display_formulas(section)
    return out


def _unescape_one_whole_latex_layer(value: str) -> str | None:
    """只处理「整串多逃了一层」：每个连续反斜杠段都必须是偶数，然后整体减半。"""
    runs = re.findall(r"\\+", value or "")
    if not runs or any(len(run) % 2 for run in runs):
        return None
    return re.sub(r"\\+", lambda m: "\\" * (len(m.group(0)) // 2), value)


def canonicalize_latex_escaping(cand: dict) -> list[dict]:
    """仅当整串单层反转义后唯一命中同页 notes ``$$`` 块时修复 index/row。

    notes 是本地比对键，不创造任何视觉裁决；无命中或多重命中保持原样，继续由
    coalesce/merge 拒绝。``parser_latex`` 是 provenance，不改。
    """
    formulas = _notes_formulas_by_page(cand.get("notes_md", ""))
    changes: list[dict] = []

    def fix(container: dict, key: str, page: int, target: str, index: int) -> None:
        old = container.get(key)
        if not isinstance(old, str):
            return
        once = _unescape_one_whole_latex_layer(old)
        if once is None:
            return
        matches = [formula for formula in formulas.get(page, []) if squash(formula) == squash(once)]
        if len(matches) != 1 or squash(old) == squash(matches[0]):
            return
        container[key] = matches[0]
        changes.append({"page": page, "target": target, "index": index, "field": key})

    for index, entry in enumerate(cand.get("formula_index", []), start=1):
        if isinstance(entry, dict) and isinstance(entry.get("page"), int):
            fix(entry, "latex", entry["page"], "formula_index", index)
    for audit in cand.get("audits", []):
        if not isinstance(audit, dict) or not isinstance(audit.get("page"), int):
            continue
        for index, row in enumerate(audit.get("rows", []), start=1):
            if isinstance(row, dict):
                fix(row, "latex_draft", audit["page"], "row", index)
                fix(row, "latex_final", audit["page"], "row", index)
    return changes


def latex_render_leaks(cand: dict) -> tuple[list[str], int]:
    r"""公式必须真能被 latex2mathml 渲染;不认识的命令会原样漏成学习页上的可见裸文本。

    **这是本文件唯一一条看渲染结果的闸:公式入库前就要过构建期的 converter,不能等到出页才暴露。**
    latex2mathml 遇到不认识的命令**不抛异常**,把命令原样写进 MathML 文本节点(实测 3.81:
    ``\framebox{X}`` → ``<mi>\framebox</mi>``)。产物仍是合法 MathML;0.39.17 以前 merge / bridge /
    verify_html 全绿,错误潜伏到出页才可见,那时公式早已入库、跨越了多道"已通过"的闸。
    2026-09-01 实测:判官把图上的 ``\boxed{X}`` 改写成 ``\framebox{X}``,
    过了 merge/bridge/verify 全部闸。

    用**构建期同一个 converter**(``md_to_fragments.math_html``)当场跑一遍,收它的停机信息:
    convert 抛错、有 ``\\`` 却没转出 ``<mtr>``、命令原样漏进文本节点(0.39.17 起由 math_html 自己查,
    附按源码匹配的等价写法 ``LEAK_HINTS``;以前这一查和提示表都在本文件里)。
    ponytail: 只扫 ``formula_index`` —— v3 已在 materialize 里强制 ``$$`` ↔ decisions 多重集
    相等且 index 由 latex_final 构成,v2 由 coalesce_rows 保 index↔rows,两条链的块级公式都在里面;
    行内 ``\(…\)`` 在 课程 F 的 2297 个真实公式里出现 0 次,不值得再扫一遍 notes。
    """
    entries = [e for e in cand.get("formula_index", []) if isinstance(e, dict)]
    texs = [(e.get("page"), e.get("latex")) for e in entries]
    texs = [(p, t) for p, t in texs if isinstance(t, str) and t.strip()]
    if not texs:
        return [], 0
    if importlib.util.find_spec("latex2mathml") is None:
        # 有公式才要这个依赖(与 math_html 的惰性导入同判据);但**不许静默跳过**——
        # 能自己关掉的闸不是闸,而这一类错除了这里没有第二处能看见。
        return ["本批有公式,但没装 latex2mathml,渲染泄漏闸无法执行:\n"
                "      python3 -m pip install --user latex2mathml"], 0
    from md_to_fragments import math_html   # 同目录;构建期用的就是这一个,平价复用

    errs = []
    for page, tex in texs:
        try:
            math_html(tex, "block")
        except SystemExit as exc:            # 停机信息含漏出的命令与等价写法,整段带上
            errs.append(f"p.{page} " + "\n      ".join(str(exc).splitlines()))   # 停机信息里已带 TeX 源码
    return errs, len(texs)


# --- 坐标系左下标扁平化闸(2026-09-05 六臂复测)---
# 判官看图对了(diff 写着「图上左下标 X 紧贴向量 v」),写 LaTeX 却把 `{}_{\mathcal X}\vec v` 写成
# `\mathcal X\vec v`——渲染出来是正常大小的 𝒳 摆在向量前,不是左标。Sonnet 5 个会话 3 个整批如此,
# merge / confirmed / 渲染闸全绿。只有源本身用这套记号时才开(别的领域 `\mathcal A\vec x` 可以是算子作用)。
FRAME_CONVENTION = re.compile(r"\{\}_\{?\\mathcal")
FRAME_CONVENTION_MIN = 3   # 包体里出现 ≥3 次即认定本源用左标记号(基线条目/证据都算)
FRAME_FLATTENED = re.compile(
    r"(?<![_^{])\\mathcal\s*\{?([A-Z])\}?\s*"
    r"(?:\\(?:vec|mathbf|boldsymbol|dot|ddot|hat|tilde|bar|omega|Omega)\b|[A-Za-z](?=_))")


def packet_text(meta: dict | None) -> str:
    """把 packet.json 的 parts 逐份读成一段文本;缺文件按空处理(闸只会因此不开,不会误拒)。"""
    out = []
    for part in (meta or {}).get("parts") or []:
        try:
            out.append(Path(part).read_text(encoding="utf-8"))
        except OSError:
            pass
    return "\n".join(out)


def frame_subscript_flattening(cand: dict, meta: dict | None) -> list[str]:
    r"""源用左标记号(包体 `{}_{\mathcal` ≥ FRAME_CONVENTION_MIN 次)时,formula_index 里
    `\mathcal X` 直接贴着向量/粗体/带 `_` 的标量 = 左标被扁平化,拒。"""
    if len(FRAME_CONVENTION.findall(packet_text(meta))) < FRAME_CONVENTION_MIN:
        return []
    errs = []
    for e in cand.get("formula_index", []):
        tex = e.get("latex") if isinstance(e, dict) else None
        if not isinstance(tex, str):
            continue
        hits = sorted({m.group(0) for m in FRAME_FLATTENED.finditer(tex)})
        if hits:
            errs.append(f"p.{e.get('page')} 坐标系左下标被扁平化 {hits}:本源记号是 `{{}}_{{\\mathcal X}}\\vec r`"
                        f"(左标),`\\mathcal X\\vec r` 渲染成正常大小的 𝒳 摆在向量前。回图核对后写成 `{{}}_{{\\mathcal X}}`:\n"
                        f"      {tex[:160]}")
    return errs


def build_packets(cand: dict, ingest: Path) -> dict[int, dict]:
    out = {}
    for a in cand["audits"]:
        p = a["page"]
        img = ingest / "detail" / f"p{p:04d}.png"
        pk = {"page": p,
              "evidence": {"image": f"detail/p{p:04d}.png", "sha256": sha256(img)},
              "rows": a.get("rows", []),
              "additions": a.get("additions", []),
              "crops": a.get("crops", []),
              "page_role": a.get("page_role", {"coverage_relation": ("content-delta" if source_form(ingest) == "slides"
                                                                     else "source-content"), "notes_delta": []}),
              "notes_edits": []}   # v2:笔记与审计同批产出,没有"起草→读图后改"的编辑对
        if a.get("not_formulas"):
            # merge_audits / audit_to_pagecards / verify_source_manifest 都按键名取值,不做白名单,
            # 所以这条留痕不会打扰它们;缺省不写,避免给 99% 的页凭空加一个恒空数组。
            pk["not_formulas"] = a["not_formulas"]
        out[p] = pk
    return out


def merge_notes(existing: str, batch_md: str, pages: list[int]) -> str:
    """按页节替换/追加:existing 里已有 `## p.N` 节(同页重提交)先删,再追加本批。

    2026-08-30 Codex 执行型审查 高#2:旧正则要求标题前必须有换行(`\\n## p\\.N`),文档
    **开头**的第一个页节因此永远删不掉,同页重提交会在 notes.md 里留下旧内容(旧公式仍
    留在文本里,真实 merge 甚至可能因为旧公式恰好也在 formula_index 里而蒙混过关)。
    改成 `(?:^|\\n)## p\\.N\\b…`:`^` 覆盖"标题就是文档第一行"这种情况。
    """
    text = existing or ""
    for p in pages:
        text = re.sub(rf"(?:^|\n)## p\.{p}\b.*?(?=\n## p\.\d+\b|\Z)", "", text, flags=re.S)
    text = text.rstrip("\n")
    return (text + "\n\n" if text else "") + batch_md.strip() + "\n"


def _rollback_and_reject(arm: Path, snap: Path, receipt: dict, receipt_path: Path,
                          label: str, reason_lines: list[str]) -> int:
    """merge 失败与 state 更新失败共用的回滚:把当前 arm(含这次失败的半成品)存进
    `.rejected/` 留证,再从快照复原 arm,最后删快照。

    2026-08-30 Codex 执行型审查 中#5:旧版回滚后 `.snapshot` 会残留,不清理,是事务垃圾。
    """
    rej = arm.with_name(arm.name + ".rejected")
    if rej.exists():
        shutil.rmtree(rej)
    if arm.exists():
        shutil.copytree(arm, rej)
        shutil.rmtree(arm)
    if snap.exists():
        shutil.copytree(snap, arm)
        shutil.rmtree(snap)
    receipt["status"] = "rejected"; receipt["kept_at"] = str(rej)
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"COMMIT-REJECT ({label}):\n  " + "\n  ".join(reason_lines) + f"\n  产物保留在 {rej},arm 已回滚")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate", type=Path, required=True)
    ap.add_argument("--arm", type=Path, required=True)
    ap.add_argument("--ingest", type=Path, required=True)
    ap.add_argument("--state", type=Path, required=True)
    ap.add_argument("--skill", type=Path, default=Path(__file__).resolve().parent.parent,
                     help="skill 仓根目录(默认:本脚本所在 scripts/ 的上一级,即本仓根)")
    ap.add_argument("--receipt", type=Path, required=True)
    ap.add_argument("--packet-meta", type=Path,
                    help="packet.json;candidate.v3 必填,v2 忽略")
    ap.add_argument("--merge-range", help="传给 merge_audits 的页区间(默认=本批)")
    ap.add_argument("--attempt-id", help="由 page_audit_batch active attempt 传入;直接调用可省略")
    ap.add_argument("--packet-sha256", help="由 page_audit_batch active attempt 传入;与 --attempt-id 成对")
    a = ap.parse_args()
    if not a.candidate.is_file():
        print(f"缺 candidate {a.candidate}"); return 2
    t0 = time.time()
    candidate_bytes = len(a.candidate.read_bytes())
    candidate_text = a.candidate.read_text(encoding="utf-8")
    candidate_text, json_escape_changes = repair_unknown_json_escapes(candidate_text)
    try:
        cand = json.loads(candidate_text)
    except json.JSONDecodeError as e:
        print(f"COMMIT-REJECT: candidate 不是合法 JSON: {e}"); return 1
    if not isinstance(cand, dict):
        # 2026-08-30 Codex 执行型审查 低#7:合法 JSON 但顶层不是对象(`[]`/`null`/数字…)时,
        # 后面的 cand.get(...) 会直接抛 AttributeError/traceback,拒绝接口不稳定。
        print(f"COMMIT-REJECT: candidate 顶层必须是对象,得到 {type(cand).__name__}"); return 1
    candidate_schema = cand.get("schema", "candidate.v2")
    if bool(a.attempt_id) != bool(a.packet_sha256):
        print("COMMIT-REJECT:--attempt-id 与 --packet-sha256 必须成对"); return 1
    if a.attempt_id and (cand.get("attempt_id") != a.attempt_id
                         or cand.get("packet_sha256") != a.packet_sha256):
        print("COMMIT-REJECT: candidate attempt_id/packet_sha256 与 active attempt 不匹配"); return 1
    materialized_stats = None
    meta = None
    if candidate_schema == "candidate.v3":
        if not a.packet_meta or not a.packet_meta.is_file():
            print(f"COMMIT-REJECT: candidate.v3 需要存在的 --packet-meta,得到 {a.packet_meta}")
            return 1
        try:
            meta = json.loads(a.packet_meta.read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                raise ValueError("packet metadata 顶层不是对象")
            cand, materialized_stats = materialize_v3(cand, meta)
        except (json.JSONDecodeError, ValueError) as exc:
            print(f"COMMIT-REJECT (candidate.v3 materialize): {exc}")
            return 1
    elif candidate_schema != "candidate.v2":
        print(f"COMMIT-REJECT: 不支持的 candidate schema {candidate_schema!r}")
        return 1
    materialized_bytes = len(json.dumps(cand, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    errs = validate(cand, a.ingest)
    if errs:
        print("COMMIT-REJECT:\n  " + "\n  ".join(errs)); return 1
    if (bad := english_notes(cand, a.ingest)):
        print("COMMIT-REJECT (说明要写中文,技术术语保留英文原词;页面写英文不影响这里):\n  " + "\n  ".join(bad)); return 1
    pages = cand["batch"]["pages"]
    latex_changes = canonicalize_latex_escaping(cand)
    probs = coalesce_rows(cand)
    if probs:
        print("COMMIT-REJECT (index↔rows):\n  " + "\n  ".join(probs)); return 1
    verdict_changes = canonicalize_verdicts(cand)
    # 渲染泄漏闸放在这里:latex 的两道确定性归一(escape/coalesce)都已跑完,查的就是最终入库的
    # 那份;而 arm 还一根手指没碰过 —— 拒 = 干净 return 1,不用建快照也不用回滚。
    leaks, latex_checked = latex_render_leaks(cand)
    if leaks:
        print("COMMIT-REJECT (LaTeX 渲染泄漏):\n  " + "\n  ".join(leaks)); return 1
    flat = frame_subscript_flattening(cand, meta)
    if flat:
        print("COMMIT-REJECT (左标扁平化):\n  " + "\n  ".join(flat)); return 1

    # 快照,失败回滚
    snap = a.arm.with_name(a.arm.name + ".snapshot")
    if snap.exists():
        shutil.rmtree(snap)
    if a.arm.exists():
        shutil.copytree(a.arm, snap)
    a.arm.mkdir(parents=True, exist_ok=True)

    packets = build_packets(cand, a.ingest)
    for p, pk in packets.items():
        atomic_write(a.arm / "audit" / f"p{p:04d}.json", json.dumps(pk, ensure_ascii=False, indent=1))
    notes_path = a.arm / "notes.md"
    atomic_write(notes_path, merge_notes(notes_path.read_text(encoding="utf-8") if notes_path.exists() else "",
                                         cand["notes_md"], pages))
    fi_path = a.arm / "formula_index.json"
    old = json.loads(fi_path.read_text(encoding="utf-8")) if fi_path.exists() else []
    old = [e for e in old if e.get("page") not in pages]
    atomic_write(fi_path, json.dumps(old + cand["formula_index"], ensure_ascii=False, indent=1))

    # merge 范围默认 = arm 里已有审计包的整段(同窗第 2 批起 index 含前批条目,只验本批会被判"无同页证据")
    have = sorted(int(f.stem[1:]) for f in (a.arm / "audit").glob("p*.json"))
    rng = a.merge_range or f"{min(have)}-{max(have)}"
    cmd = [sys.executable, str(a.skill / "scripts" / "merge_audits.py"), str(a.arm), rng, "--ingest", str(a.ingest)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    log = a.arm / "commit_batch.log"
    log.write_text(f"$ {' '.join(cmd)}\n--- stdout ---\n{r.stdout}\n--- stderr ---\n{r.stderr}\n", encoding="utf-8")
    receipt = {"generated_by": "commit_batch.py (v2 spike)", "pages": pages, "merge_rc": r.returncode,
               "merge_tail": (r.stdout + r.stderr).strip().splitlines()[-6:], "candidate_sha256": sha256(a.candidate),
               "attempt_id": a.attempt_id, "packet_sha256": a.packet_sha256,
               "json_unknown_escapes_canonicalized": json_escape_changes,
               "latex_escape_canonicalized": latex_changes,
               "candidate_schema": candidate_schema, "candidate_bytes": candidate_bytes,
               "materialized_candidate_bytes": materialized_bytes,
               "verdict_canonicalized": verdict_changes,
               "latex_render_checked": latex_checked,
               "artifacts": {"notes.md": sha256(notes_path), "formula_index.json": sha256(fi_path),
                             **{f"audit/p{p:04d}.json": sha256(a.arm / "audit" / f"p{p:04d}.json") for p in pages}},
               "elapsed_s": round(time.time() - t0, 2)}
    if materialized_stats is not None:
        receipt["v3_materialized"] = materialized_stats
    if r.returncode != 0:
        return _rollback_and_reject(a.arm, snap, receipt, a.receipt, "merge", receipt["merge_tail"])

    # 2026-08-30 Codex 执行型审查 严重#1:旧顺序是"merge PASS → 删快照 → 更新 state"——
    # state 更新抛异常(state.json 损坏、字段类型不对)时,arm 已经落了这次的新审计/notes/index,
    # 快照却已经删了,回不了滚,receipt/state 也没写,是个"半提交"。改成:state 更新在删快照
    # **之前**做,整个更新过程包在 try/except 里;字段类型校验不过就地清空(记 `state_repaired`,
    # 不是直接拒绝——脏 state 不该拖累一次干净的 merge PASS);真正的异常(state.json 顶层不是
    # 对象、干脆不是合法 JSON 结构、磁盘写不进去……)才触发和 merge 失败同一条回滚路径。
    state_repaired: list[str] = []
    try:
        state = json.loads(a.state.read_text(encoding="utf-8")) if a.state.exists() else {
            "schema": "unit_state.v2-spike", "done_pages": [], "glossary": [], "decisions": [], "last_summary": ""}
        if not isinstance(state, dict):
            raise ValueError(f"unit_state 顶层必须是对象,得到 {type(state).__name__}")
        done_pages = state.get("done_pages", [])
        if not (isinstance(done_pages, list)
                and all(isinstance(p, int) and not isinstance(p, bool) for p in done_pages)):
            state_repaired.append("done_pages")
            done_pages = []
        for k in ("glossary", "decisions"):
            v = state.get(k, [])
            if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                state_repaired.append(k)
                v = []
            state[k] = v
        delta = cand.get("state_delta", {}) or {}
        state["done_pages"] = sorted(set(done_pages) | set(pages))
        # 2026-08-30 Codex 执行型审查 中#6:旧版 next_page = max(done_pages)+1,遇到
        # done_pages=[1,3] 这种(增量提交/断点接力形成的)缺页会跳过页 2。改成"从
        # min(done_pages) 起第一个不在 done_pages 里的页号"。
        done_set = set(state["done_pages"])
        next_page = min(done_set)
        while next_page in done_set:
            next_page += 1
        state["next_page"] = next_page
        for k in ("glossary", "decisions"):
            for item in delta.get(k, []) or []:
                if item not in state[k]:
                    state[k].append(item)
        state["last_summary"] = delta.get("summary", state.get("last_summary", ""))
        state["last_commit"] = {"pages": pages, "receipt": str(a.receipt)}
        atomic_write(a.state, json.dumps(state, ensure_ascii=False, indent=1))
    except Exception as exc:
        receipt["reject_reason"] = f"unit_state 更新失败: {exc}"
        return _rollback_and_reject(a.arm, snap, receipt, a.receipt, "state", [receipt["reject_reason"]])

    if snap.exists():
        shutil.rmtree(snap)
    if state_repaired:
        receipt["state_repaired"] = state_repaired
    receipt["status"] = "committed"; receipt["state"] = str(a.state)
    a.receipt.write_text(json.dumps(receipt, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"COMMIT-OK pages={pages} merge=PASS next_page={state['next_page']} ({receipt['elapsed_s']}s)"
          + (f" ⚠ unit_state 的 {state_repaired} 坏了,已清空" if state_repaired else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
