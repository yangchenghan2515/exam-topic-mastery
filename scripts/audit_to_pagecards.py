#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""postwrite 页级审计的桥:页级审计包 + 终稿 → **合法 page cards**。

为什么存在:postwrite 合同(references/page-audit.md)不产 page-cards/,而
`verify_source_manifest --emit-visual`、`check_plan_coverage`、写作链全都从 page card 取
事实。改这些闸的风险 >> 加一座桥,所以这里把审计包确定性翻译成页卡,下游一行不改。

桥的三条纪律(违反其一就不是桥而是伪造):
  1. **不替 worker 裁决**:卡上的每条内容都能指回审计包/终稿/layout 的某一行;
     无从派生的字段宁可让下游闸拒(打印明细并退出非零),不填一个"看起来合规"的值。
  2. **绝不产 dropped**:弃页不可逆,桥无权弃页(admin/duplicate 一律保守判 content)。
  3. **整窗没有文字的页窗不接**(见 no_text_window)。figure-crop-trigger 自 v1.1 起可服务 ——
     审计包按页带 `crops[]`,逐张给出 worker 的读法与说法(见 crop_figures)。

用法:
  派发前定模式: audit_to_pagecards.py --ingest <ingest/sid> --pages 22-29 --route
  交付时派生卡: audit_to_pagecards.py --ingest <ingest/sid> --arm <arm 输出目录> --pages 22-29 \
      [--keyword-receipt R] [--paired-notes]        # 必须先跑通 merge_audits.py
派生完照旧跑 `commit_page_card.py --check-only`(桥内部走的就是同一个 commit 闸)。
"""
import argparse
import difflib
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import commit_page_card                          # noqa: E402  复用同一条提交/校验闸
import verify_source_manifest as vsm             # noqa: E402  复用同一套真值

GENERATED_BY = vsm.POSTWRITE_BRIDGE          # 生产者身份只有一份,派生卡的换证认它
AUDIT_DIR = vsm.POSTWRITE_AUDIT_DIR         # 证据在摄取目录里的落点(摄取目录必须自足)
MERGE_RECEIPTS = ("verify_ledger.json", "coverage_report.json")
# 收据 `inputs` 覆盖的四类输入都要随包进摄取目录 —— 闸要能就地复算 hash,
# 摄取目录必须自足(arm 是 worker 的临时地盘,会被清)。
COPIED_INPUTS = ("notes.md", "formula_index.json")
ADDITION_KINDS = {"formula", "figure", "claim"}   # 与 merge_audits.py 同一套枚举
# 视觉裁决:**只转录审计包声明的那一个**,绝不替判(HANDOFF 的「桥只能转录不能替判」)。
# 0.37.1 之前这里硬编码 "redrawn",实测全库 1490/1877 条被打上这个默认值、真该 redrawn 的仅约 10%,
# 于是写作期视觉闸要求把上百张装饰照片「重绘」。缺声明时落 "unjudged" —— 说实话,不猜。
VISUAL_ACTIONS = {"embedded", "redrawn", "dropped"}
# kind 与 action 是**同一个声明的两个投影**,一起从 visual 派生 —— 分开硬编码会互相打架:
# 闸规定 kind∈{evidence,understanding} 就不许 dropped,而旧代码把 kind 也钉死成 evidence,
# 于是「装饰照判舍弃」在闸上无法表达。派生不是替判:类别是 judge 声明的,这里只是转录成两个字段。
VISUAL_KIND = {"embedded": "evidence", "redrawn": "evidence", "dropped": "reference"}
CROP_READS = {"crop", "page-detail"}             # 审计包里每张 qualifying crop 的读法
NEEDS_REASON_ROLE = {"admin", "duplicate"}       # 这两个角色必须写 decision_reason
# slides 双源裁决:这三个 relation 把 slide_role 钉死(verify_source_manifest 逐条查),
# 只有 content-delta 让角色自由。桥据此回填,省得 worker 一条一条撞。
PINNED_ROLE = {"visual-evidence": {"visual-evidence"}, "redundant": {"duplicate"},
               "admin-decorative": {"admin", "agenda"}}
MIN_BIND_RATIO = 0.60          # 近似绑定下限;低于它宁可判"无块可绑"


def squash(s):
    return re.sub(r"\s+", "", s or "")


def bind_rows(rows, blocks):
    """审计行 → layout 公式块的一一绑定。返回 {行下标: (block_id, 策略, ratio)}。

    两轮确定性贪心:先 squash 精确(草稿式或终稿式命中 parsed_text),再 difflib 近似。
    ponytail: 贪心按行序取最优,极端情况下可能与整体最优不同;ratio 写进卡里可审计,
    真出现错绑再上匈牙利匹配。
    """
    free, bound = sorted(blocks), {}
    for i, row in enumerate(rows):
        for key in ("latex_draft", "latex_final"):
            text = squash(row.get(key))
            hit = next((b for b in free if text and
                        text == squash(blocks[b].get("parsed_text"))), None)
            if hit:
                free.remove(hit)
                bound[i] = (hit, "exact", 1.0)
                break
    for i, row in enumerate(rows):
        if i in bound or not free:
            continue
        text = squash(row.get("latex_draft")) or squash(row.get("latex_final"))
        if not text:
            continue
        ratio, hit = min(((difflib.SequenceMatcher(
            None, text, squash(blocks[b].get("parsed_text"))).ratio(), b) for b in free),
            key=lambda pair: (-pair[0], pair[1]))       # 同分取字典序最小的块 id
        if ratio >= MIN_BIND_RATIO:
            free.remove(hit)
            bound[i] = (hit, "fuzzy", round(ratio, 3))
    # 第三轮:parser 只认出块几何、没抽出文字(parsed_text 全空,formula-not-in-markdown
    # 家族)时内容绑定在数学上不可能。仅在「剩余未绑行数 == 剩余空文块数」的确定性场景
    # 按阅读顺序绑定,策略显式记 positional 留审计;其余情况仍拒绝(诚实优先)。
    rest = [i for i in range(len(rows)) if i not in bound and
            (squash(rows[i].get("latex_final")) or squash(rows[i].get("latex_draft")))]
    # 行数 ≥ 空文块数即可:交付驱动的审计常覆盖比 parser 检出更多的公式(行内式等),
    # 按序取前 N 行填槽;空 parsed 下块 id 只是槽位,错位危害≈0 且策略留痕。
    # 行数 < 块数仍拒绝 —— 那是真的欠核验,不是绑定问题。
    if rest and free and len(rest) >= len(free) and \
            all(not squash(blocks[b].get("parsed_text")) for b in free):
        for i, b in zip(rest, free):
            bound[i] = (b, "positional", 0.0)
        free = []
    return bound


def review_item(row, block_id, block, how, ratio, page, evidence, contract, n, problems, tag):
    """一条审计行 → 一个 semantic_review item(逐字段可指回来源)。"""
    parsed, final = block.get("parsed_text"), row.get("latex_final")
    item = {"block_id": block_id, "kind": "formula", "parsed": parsed, "evidence": evidence,
            "binding": {"strategy": how, "ratio": ratio},
            # row = 该行在审计包 rows[] 里的 1-based 位置:闸按行号逐行回对包里的原文,
            # 只比总数会放过"换掉一行"和"重复一行凑数"
            "audit": {**{k: row.get(k) for k in
                         ("latex_draft", "latex_final", "verdict", "repair_trigger", "diff")},
                      "row": n}}
    if contract.get("formula_locator_policy") == "bbox-first":
        item["locator"] = ({"strategy": "bbox", "bbox": block["bbox"]}
                           if block.get("bbox") is not None else
                           {"strategy": "markdown-span",
                            "markdown_span": block.get("markdown_span"),
                            "neighbor": f"审计包 p{page:04d} 第 {n} 行(草稿式 "
                                        f"{squash(row.get('latex_draft'))[:40]})"})
    if row.get("verdict") == "unresolved":
        item.update(result="unresolved", verified=final,
                    note=row.get("diff") or "审计包判 unresolved")
    elif not vsm.visible(final):
        problems.append(f"{tag} 审计行 #{n} verdict={row.get('verdict')!r} 却没有 latex_final —— "
                        "桥不替它编终稿;补齐审计包后重跑")
        item.update(result="unresolved", verified=final, note="latex_final 缺失")
    elif squash(final) == squash(parsed):
        # 只差空白 = 同一条公式:confirmed 要求 verified 与 parsed 逐字节相同,取 parsed
        item.update(result="confirmed", verified=parsed)
    else:
        item.update(result="corrected", verified=final,
                    note=row.get("diff") or
                    f"终稿与 parser 解析不一致(审计 verdict={row.get('verdict')},以 detail 图为准)")
    return item


def page_claims(notes, page, limit=12):
    """保守抽取该页要点:只取**显式带本页页锚**的行(宁少勿造,claims 只作检索键)。"""
    anchor = re.compile(rf"(?:[Pp]\.?\s*|第\s*)0*{page}(?:\s*页|\b)")
    out = []
    for line in notes.splitlines():
        text = line.strip().lstrip("#->*+ \t").strip()
        if text and anchor.search(line) and text[:200] not in out:
            out.append(text[:200])
    return out[:limit]


def page_figures(additions, sid, page, evidence):
    """只按显式 `kind == "figure"` 派生视觉候选。

    关键词猜测(旧版按"图/曲线/diagram…"判词)是 **fail-open**:worker 写"红色轨迹显示发散"
    就漏出视觉台账,而 `--emit-visual` 再也看不到这条遗漏 —— 视觉覆盖闸失去事实输入。
    kind 由 merge_audits.py 强制,缺 kind 在 merge 就被拒,轮不到这里猜。
    """
    figures = []
    for n, add in enumerate(additions, 1):
        desc = add.get("desc") or ""
        if add.get("kind") != "figure":
            continue
        act = add.get("visual") if add.get("visual") in VISUAL_ACTIONS else "unjudged"
        figures.append({"id": f"{sid}-p{page:04d}-audit-{n:02d}", "source": f"{sid} p.{page}",
                        "kind": VISUAL_KIND.get(act, "evidence"), "action": act,
                        "note": f"coverage_audit 补入:{desc}"[:400],
                        **({"reason": desc[:200]} if act == "dropped" else {}),
                        "evidence": {"kind": "page-detail", "path": evidence},
                        "generated_by": GENERATED_BY})
    return figures


def page_crops(manifest, page):
    """本页 qualifying 裁剪图 ``{rel: (crop_id, sha256)}``。

    照抄 `manifest.crop_artifacts`(与 `commit_page_card.py` 同一读法),不在这里重算判据 ——
    "少裁一块就是静默丢图"那道重算闸在 `verify_source_manifest.check_crop_artifacts`,
    两处各算一遍必然漂移。
    """
    return {r["path"]: (r.get("id"), r.get("sha256"))
            for r in manifest.get("crop_artifacts") or []
            if isinstance(r, dict) and r.get("page") == page and r.get("path")}


def crop_figures(packet, manifest, page, sid, evidence, tag, problems):
    """figure-crop-trigger 源:本页每张 qualifying crop 逐张派生 figures[] 条目。

    `read` 是**读图那一方**的裁决,桥不替它判(合同两条前提里的第①条"该区域在整页图上
    是否清晰可辨"只有看图的人能判):
      `read="crop"`        → 单独读了 crop 原图 → `evidence.kind=crop`(hash 照抄 manifest)
      `read="page-detail"` → 在整页 detail 上看清了这块 → 走 `covers_crop` 抵扣
    少一张 / 多一张 / read 非法 / desc 为空都停在桥这一步。下游的"零闭合"闸也拦得住,
    但那时已经写了一半的卡 —— 早拒省事。
    """
    want = packet.get("crops")
    have = page_crops(manifest, page)
    if not isinstance(want, list):
        problems.append(f"{tag} visual_policy=figure-crop-trigger,审计包必须带 crops[] —— "
                        f"本页 {len(have)} 张 qualifying 裁剪图每张都要有说法")
        return []
    seen, figures = set(), []
    for n, row in enumerate(want, 1):
        if not isinstance(row, dict):
            problems.append(f"{tag} crops[{n}] 不是对象")
            continue
        rel, how, desc = row.get("crop"), row.get("read"), row.get("desc")
        if rel not in have:
            problems.append(f"{tag} crops[{n}] 的 {rel!r} 不是本页 qualifying 裁剪图 —— "
                            "只能对 manifest.crop_artifacts 里本页那几张给说法")
            continue
        if rel in seen:
            problems.append(f"{tag} crops[{n}] 重复登记 {rel} —— 一张图一条说法")
            continue
        if how not in CROP_READS:
            problems.append(f"{tag} crops[{n}] read={how!r} 非法(crop / page-detail)")
            continue
        if not vsm.visible(desc):
            problems.append(f"{tag} crops[{n}] 缺 desc —— 裁了没人说话等于没看")
            continue
        seen.add(rel)
        cid, sha = have[rel]
        slug = (cid or "").rsplit("-", 1)[-1] or "crop%02d" % n
        act = row.get("visual") if row.get("visual") in VISUAL_ACTIONS else "unjudged"
        figures.append({
            "id": f"{sid}-p{page:04d}-{slug}", "source": f"{sid} p.{page}",
            "kind": VISUAL_KIND.get(act, "evidence"), "action": act, "note": desc[:400],
            **({"reason": desc[:200]} if act == "dropped" else {}),
            "evidence": ({"kind": "crop", "path": rel, "sha256": sha} if how == "crop" else
                         {"kind": "page-detail", "path": evidence, "covers_crop": rel}),
            "generated_by": GENERATED_BY})
    if missing := sorted(set(have) - seen):
        problems.append(f"{tag} 审计包漏了本页的 qualifying 裁剪图 {missing} —— 一张都不能空着")
    return figures


def window_dir(ledger):
    """本次 merge 收据在摄取目录里的落点名 —— 由**收据自报的页窗**决定,不由 --pages 决定
    (同一次 merge 多跑几次桥落在同一处,幂等;不同页窗互不覆盖)。"""
    pages = ledger["pages"]
    return "w%04d-%04d" % (pages[0], pages[-1])


def page_role(packet, contract, paired, tag, additions, problems):
    """页角色 = **读图那一方**的判断,桥只转录。返回 (slide_role, relation, notes_delta, reason)。

    桥判不了"这一页相对讲义加了什么"(它没读过讲义),也判不了"这是装饰页还是正文页"。
    包里没写就退回保守默认(content / content-delta / 只有 coverage 补入),paired 源上
    默认值填不满 `notes_delta` 闸时**停在桥这一步**,而不是逐页被 commit 闸拒。
    注:桥仍然**绝不产 `dropped`**(弃页不可逆);worker 说 admin 只改角色标签,不弃页。
    """
    # notes_delta **只**来自 worker 的显式声明。曾经拿 additions[].desc 顶替 —— 那是语义
    # 混淆:补入是"图上有、笔记缺"(相对本源草稿),notes_delta 是"相对讲义的增量",两个轴。
    # 一页可以零解析缺口却整页都是讲义没有的东西,反之亦然。
    delta = []
    role, relation, reason = "content", ("content-delta" if contract.get("source_form") == "slides"
                                         else "source-content"), ""
    declared = packet.get("page_role")
    if isinstance(declared, dict):
        role = declared.get("slide_role") or role
        relation = declared.get("coverage_relation") or relation
        reason = declared.get("reason") or ""
        delta = [d for d in (declared.get("notes_delta") or []) if vsm.visible(d)]
        if role not in vsm.SLIDE_ROLES:
            problems.append(f"{tag} page_role.slide_role={role!r} 非法({sorted(vsm.SLIDE_ROLES)})")
        # slides 源的 relation 是**双源裁决**枚举(讲义 × 课件),比全集窄;而且其中三个值
        # 把 slide_role **钉死**(下游闸逐条查)。这里一次判完并直接把钉死的那个角色填上 ——
        # 那不是替 worker 判断,是枚举自己的定义;worker 另写了个冲突的角色才报错。
        # 非 slides 源只有两个值(合同 + `verify_source_manifest.py` 的页卡闸都是这两个)。
        # 这里曾放行整个 COVERAGE_RELATIONS,于是 notes 源写 `content-delta` 桥静默通过、
        # 到页卡闸才炸;更糟的是 `visual-evidence` 一落地,paired_notes 就索要 notes_delta,
        # 把本没有该轴的源拖进去。桥不放宽任何闸 —— 就地停在这里。
        legal = ({"visual-evidence", "content-delta", "redundant", "admin-decorative"}
                 if contract.get("source_form") == "slides" else {"source-content", "admin-decorative"})
        if relation not in legal:
            problems.append(f"{tag} page_role.coverage_relation={relation!r} 不在本源可用枚举内 "
                            f"{sorted(legal)} —— 讲义已完整覆盖本页写 `redundant`")
        elif pinned := PINNED_ROLE.get(relation):
            if declared.get("slide_role") and declared["slide_role"] not in pinned:
                problems.append(f"{tag} coverage_relation={relation} 钉死 slide_role∈{sorted(pinned)},"
                                f"但 page_role.slide_role={declared['slide_role']!r} —— 二选一改到自洽")
            elif not declared.get("slide_role") or role not in pinned:
                role = sorted(pinned)[0]
        if role in NEEDS_REASON_ROLE and not vsm.visible(reason):
            problems.append(f"{tag} page_role.slide_role={role} 必须写 reason —— "
                            "课务页 / 重复页也要说清为什么这么判")
    elif declared is not None:
        problems.append(f"{tag} page_role 必须是对象")
    if paired and relation in {"content-delta", "visual-evidence"} and not delta:
        problems.append(f"{tag} 与讲义配对且 coverage_relation={relation},却没有 notes_delta —— "
                        "在审计包里写 page_role.notes_delta(这一页相对讲义的增量),"
                        "或按实情把 coverage_relation 判成 admin-decorative / redundant;"
                        "桥没读过讲义,替不了这个判断")
    return role, relation, delta, reason


def build_card(page, manifest, row, root, contract, arm, notes, keyword_page, problems,
               window, paired):
    sid, tag = manifest["source_id"], f"{manifest['source_id']} p.{page}"
    packet = vsm.load(os.path.join(arm, "audit", "p%04d.json" % page), f"审计包 {tag}")
    if not isinstance(packet, dict):
        problems.append(f"{tag} 缺页级审计包(audit/p{page:04d}.json)—— 页覆盖不变式要求逐页有包")
        return None
    if packet.get("page") != page:
        problems.append(f"{tag} 审计包内 page={packet.get('page')!r} 与文件名页号不符 —— "
                        "拿别页的包冒充本页(Codex RED#4)")
        return None
    VERDICTS = {"confirmed", "corrected", "unresolved"}
    TRIGGERS = {"formula_verification", "coverage_audit", "unresolved"}
    for n, r in enumerate(packet.get("rows") or [], 1):
        if not isinstance(r, dict) or r.get("verdict") not in VERDICTS \
                or r.get("repair_trigger") not in TRIGGERS:
            problems.append(f"{tag} 审计行 #{n} verdict/repair_trigger 非法 —— 桥不做枚举洗白,"
                            f"先跑 merge_audits 修包(Codex RED#5):{str(r)[:80]}")
    for n, a in enumerate(packet.get("additions") or [], 1):
        if not isinstance(a, dict) or a.get("kind") not in ADDITION_KINDS:
            problems.append(f"{tag} 补入条目 #{n} 缺显式 kind({sorted(ADDITION_KINDS)}) —— "
                            "没 kind 就只能靠判词猜承重图示,那是 fail-open;先跑 merge_audits 修包")
    evidence = "detail/p%04d.png" % page
    claim = (packet.get("evidence") or {})
    image = os.path.join(root, evidence)
    if claim.get("image") != evidence:
        problems.append(f"{tag} 审计包的 evidence.image={claim.get('image')!r} 不是本页整页高清图 {evidence}")
    elif not os.path.isfile(image):
        problems.append(f"{tag} 审计包引用的 {evidence} 不在摄取目录里")
    elif claim.get("sha256") != vsm.sha256_file(image):
        problems.append(f"{tag} 审计包记的图 hash 与磁盘上的 {evidence} 不符 —— 旧图不得冒充证据")

    blocks = layout_blocks(root, row, tag, problems)
    rows = packet.get("rows") or []
    additions = packet.get("additions") or []
    bound = bind_rows(rows, blocks)
    items, unbound, blocking = [], [], []
    for n, audit_row in enumerate(rows, 1):
        if (n - 1) in bound:
            block_id, how, ratio = bound[n - 1]
            items.append(review_item(audit_row, block_id, blocks[block_id], how, ratio,
                                     page, evidence, contract, n, problems, tag))
        else:
            unbound.append({"id": f"postwrite-v{n:03d}", **audit_row, "row": n})
        if audit_row.get("verdict") == "unresolved":
            blocking.append(f"p.{page} 公式未核实:{audit_row.get('diff') or audit_row.get('latex_draft')}")
    results = {item["result"] for item in items}
    status = ("unresolved" if "unresolved" in results else "corrected" if "corrected" in results
              else "confirmed" if items else "not-needed")

    role, relation, delta, reason = page_role(packet, contract, paired, tag, additions, problems)
    reasons = set(row.get("detail_candidates") or [])
    if items or blocks:
        reasons.add("formula-review")
    if role == "visual-evidence":
        reasons.add("visual-evidence")     # 承重视觉页的 detail 触发器,由角色直接推出
    scan = "not-applicable"
    if contract.get("keyword_policy") in vsm.KEYWORD_SCANNING:
        scan = (keyword_page or {}).get("status")
        if scan == "scanned-hit" and contract.get("keyword_policy") == "scan-all":
            reasons.add("keyword-hit")
    figures = page_figures(additions, sid, page, evidence)
    if contract.get("visual_policy") in vsm.CROP_POLICIES:
        figures += crop_figures(packet, manifest, page, sid, evidence, tag, problems)
    tally = {r: sum(i["result"] == r for i in items) for r in sorted(vsm.SEMANTIC_REVIEW_RESULTS)}
    note = (f"postwrite 审计包派生:rows {len(rows)}(绑定 {len(items)}/未绑 {len(unbound)};"
            + "、".join(f"{k} {v}" for k, v in tally.items()) +
            f")、coverage additions {len(additions)};证据 {evidence}")
    return {
        "schema_version": vsm.PAGE_CARD_SCHEMA_VERSION,
        "source_id": sid, "source_sha256": manifest.get("sha256"), "page": page,
        "chunk": row.get("chunk"), "text_status": row.get("text_status"),
        "semantic_status": row.get("semantic_status"),
        "semantic_flags": row.get("semantic_flags") or [],
        # 新模式无逐页 preview 义务;合同强制逐页分诊时,整页 detail 已严格覆盖 preview,
        # 取 manifest 允许的最小合规值并在 generated_by / inspection_note 里标明派生身份
        "preview_status": ("reviewed" if contract.get("visual_policy") in
                           {"preview-all-trigger-detail"} | vsm.CROP_POLICIES else "skipped"),
        "detail_vision": "reviewed",
        "detail_required_by": sorted(reasons),
        "page_type": "formula" if blocks or items else "text",
        "slide_role": role,                # 角色由包里的 page_role 声明,桥只转录
        "coverage_relation": relation,
        "decision": "compressed", "decision_reason": reason,
        "claims": page_claims(notes, page), "terms": [],
        "figures": figures,
        "notes_delta": delta,
        "gaps": [], "unresolved": list(blocking), "blocking": blocking,
        "anchors": [f"{sid}:p.{page}"], "keyword_scan": scan,
        "inspection_note": note,
        "key_formula_blocks": sorted(item["block_id"] for item in items),
        "semantic_review": {"status": status, "items": items},
        "generated_by": GENERATED_BY,
        "postwrite_audit": {"packet": "%s/p%04d.json" % (AUDIT_DIR, page), "window": window,
                            "unbound_rows": unbound,
                            "unreviewed_blocks": sorted(set(blocks) - {i["block_id"] for i in items})},
    }


def layout_blocks(root, row, tag, problems):
    """借 verify_source_manifest 的 layout 读取(公式块真值只有一份)。"""
    before = len(vsm.errors)
    blocks = vsm.layout_formula_blocks(root, row, tag)
    problems += vsm.errors[before:]
    del vsm.errors[before:]
    return blocks


def check_merge_receipt(arm, pages, problems):
    """merge 收据必须绑住**这次 merge 的输入**,否则「merge 通过 → 改包/改终稿 → 跑桥」
    这条陈旧产物路径就是敞开的。逐条复算 `inputs` 里的 sha256,对不上就停在桥这一步。"""
    path = os.path.join(arm, "verify_ledger.json")
    if not os.path.isfile(path):
        problems.append(f"缺 merge 收据 {path} —— 先跑 merge_audits.py(PASS 才落盘)")
        return None
    ledger = vsm.load(path, "merge 收据 verify_ledger.json")
    problems += vsm.errors
    del vsm.errors[:]
    if not isinstance(ledger, dict):
        return None
    if shape := vsm.receipt_problems(ledger, pages):
        problems += [f"merge 收据:{p}" for p in shape]
        return None
    for rel, want in sorted(ledger["inputs"].items()):
        src = os.path.join(arm, rel)
        if not os.path.isfile(src):
            problems.append(f"merge 收据记的输入 {rel} 不在 arm 里 —— 产物被移走或改名")
        elif vsm.sha256_file(src) != want:
            problems.append(f"{rel} 与 merge 时的内容不符 —— merge 通过之后又被改过,"
                            "重跑 merge_audits.py 再派生(陈旧产物不得交付)")
    return ledger


def no_text_window(rows, pages):
    """整个页窗的 semantic 与 raw 都没有文字时,返回这些页该怎么办;否则返回 None(走 postwrite)。

    派发**前**用 `--route` 问一次,交付时 main() 再问同一个函数 —— 判据只有一份,不会漂移。
    """
    blind = [p for p in pages if (rows.get(p) or {}).get("text_status") != "ok" and
             (rows.get(p) or {}).get("semantic_status") not in {"ok", "degraded"}]
    if len(blind) == len(pages):
        return ("p.%d-%d 整窗没有文字(semantic 与 raw 双空),不走 postwrite,写作时直接看页图。"
                "页卡照样逐页要有:prepare_slides.py --detail 出页图,看图写卡(text_status / semantic_status "
                "照抄 manifest,inspection_note 写明「没有文字」和图上有什么;字段见 "
                "pdf-ingestion.md「Page card」),逐页用 commit_page_card.py 提交"
                % (pages[0], pages[-1]))
    if blind:
        print(f"⚠ 页窗内 {len(blind)}/{len(pages)} 页 semantic+raw 双空({blind[:8]}):judge 照样逐页看整页图,"
              "不用另外处理")
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ingest", required=True, help="摄取目录(含 source_manifest.json 与 detail/)")
    ap.add_argument("--arm", help="postwrite 输出目录(audit/ notes.md formula_index.json);"
                                  "--route 时不需要")
    ap.add_argument("--pages", required=True, help="页区间 start-end(与 merge_audits.py 同形制)")
    ap.add_argument("--keyword-receipt", help="scan_keywords.py 收据(keyword_policy 非 none 时必带)")
    ap.add_argument("--paired-notes", action="store_true", help="该源与讲义配对(透传给提交闸)")
    ap.add_argument("--route", action="store_true",
                    help="只做**派发前**模式判定:打印结论与理由(rc=0 走 postwrite,3 = 整窗没有文字,写作时直接看页图)")
    args = ap.parse_args()

    root = os.path.abspath(args.ingest)
    mpath = os.path.join(root, "source_manifest.json")
    del vsm.errors[:]
    manifest = vsm.load(mpath, f"source manifest {mpath}")
    if not isinstance(manifest, dict):
        return report(vsm.errors)
    contract = vsm.manifest_contract(manifest, mpath)
    problems = list(vsm.errors)
    del vsm.errors[:]
    start, _, end = args.pages.partition("-")
    if not (start.isdigit() and end.isdigit() and int(start) <= int(end)):
        problems.append(f"--pages {args.pages!r} 非法(需 start-end 且 start<=end,反向区间拒绝)")
        return report(problems)
    pages = list(range(int(start), int(end) + 1))
    rows = {r.get("page"): r for r in manifest.get("page_index") or [] if isinstance(r, dict)}
    # 页号存在性必须在路由**之前**判:缺页会被 no_text_window 当成"双空页"(取不到状态),
    # 于是 --route 给出 postwrite、worker 照派,直到交付才发现那一页根本不存在。
    if absent := [p for p in pages if p not in rows]:
        problems.append(f"p.{absent} 不在 manifest 的 page_index 里(该源共 {len(rows)} 页)"
                        " —— 页码错了或台账不对")
        return report(problems)
    if args.route and problems:                       # 合同不合法的 manifest 不给路由结论
        return report(problems)
    no_text = no_text_window(rows, pages)
    if args.route:
        print("路由结论:" + (no_text or "postwrite(默认合同由 SKILL.md 指定;判据是退出码,不是本行字样)"))
        return 3 if no_text else 0
    if no_text:
        problems.append(no_text)
    if not args.arm:
        problems.append("缺 --arm(postwrite 输出目录);只做派发前模式判定请加 --route")
        return report(problems)
    ledger = check_merge_receipt(args.arm, pages, problems)
    window = window_dir(ledger) if isinstance(ledger, dict) else None
    # paired 以 manifest 锁定值为准,CLI flag 只能加严(与 commit_page_card 同一套判据)
    paired = bool(args.paired_notes) or (manifest.get("config") or {}).get("paired_notes") is True
    notes_path = os.path.join(args.arm, "notes.md")
    notes = ""
    if os.path.isfile(notes_path):
        notes = open(notes_path, encoding="utf-8").read()
        if not notes.strip():
            problems.append(f"终稿 {notes_path} 为空 —— 空文件不是笔记(Codex RED#7),"
                            "先跑完 postwrite 流程")
    else:
        problems.append(f"终稿 {notes_path} 不存在 —— claims 无从派生,先跑完 merge_audits.py")
    keyword_pages = {}
    if contract.get("keyword_policy") in vsm.KEYWORD_SCANNING:
        if not args.keyword_receipt:
            problems.append(f"keyword_policy={contract['keyword_policy']} 必须带 --keyword-receipt")
        else:
            receipt = vsm.load(args.keyword_receipt, "关键词收据") or {}
            keyword_pages = {r.get("page"): r for r in receipt.get("per_page") or []
                             if isinstance(r, dict)}
            problems += vsm.errors
            del vsm.errors[:]

    cards = {}
    for page in pages:
        card = build_card(page, manifest, rows[page], root, contract, args.arm, notes,
                          keyword_pages.get(page), problems, window, paired)
        problems += vsm.errors
        del vsm.errors[:]
        if card is not None:
            cards[page] = card
    if problems:
        return report(problems)

    # 证据拷进摄取目录:别的闸全都假设摄取目录自足,而 arm 是 worker 的临时地盘(会被清)。
    # 拷贝逐字节相同,重跑幂等;防伪的锚点仍是包里那个必须等于本页 detail PNG 的 hash。
    dest = os.path.join(root, AUDIT_DIR)
    os.makedirs(os.path.join(dest, window), exist_ok=True)
    # 收据 / 终稿 / index 按页窗分放,逐页包扁平放(pNNNN 天然不撞)—— 整源多页窗时
    # 扁平存放会让后一个窗口的收据覆盖前一个,前面所有页卡当场失效(派发前探针实测)
    for name in MERGE_RECEIPTS + COPIED_INPUTS:
        shutil.copyfile(os.path.join(args.arm, name), os.path.join(dest, window, name))
    for page in cards:
        shutil.copyfile(os.path.join(args.arm, "audit", "p%04d.json" % page),
                        os.path.join(dest, "p%04d.json" % page))

    rc = 0
    for page, card in cards.items():
        draft = os.path.join(root, "page-cards", ".draft-p%04d.json" % page)
        os.makedirs(os.path.dirname(draft), exist_ok=True)
        with open(draft, "w", encoding="utf-8") as f:
            json.dump(card, f, ensure_ascii=False, indent=1)
        status = commit_page_card.commit(mpath, page, draft, False,
                                         args.keyword_receipt, args.paired_notes)
        if status:
            rc = status
            if os.path.exists(draft):
                os.unlink(draft)     # 半成品不许留在目录里冒充产物
    if rc:
        print("派生卡未全部提交 —— 上面的 REJECT 是下游闸的原话。桥不放宽闸,"
              "要么补审计包证据后重跑,要么该页看页图手写页卡、用 commit_page_card.py 提交。")
    else:
        print(f"audit_to_pagecards: {len(cards)} 页派生卡已提交(generated_by={GENERATED_BY})")
    return rc


def report(problems):
    for problem in problems:
        print(f"BRIDGE-STOP: {problem}")
    print(f"未派生任何页卡({len(problems)} 条)。桥只搬运证据,缺证据不补空值。")
    return 2


if __name__ == "__main__":
    sys.exit(main())
