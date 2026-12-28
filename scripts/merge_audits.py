#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""确定性 merge:audit/pNNNN.json(页级审计包)→ verify_ledger.json + coverage_report.json,
并对 final notes/formula_index 做一致性校验。

`verify_ledger.json` 同时是**这次 merge 的输入指纹**(`status`/`pages`/`inputs` 四类
sha256):桥在派生页卡前复算核对,页卡闸再核对一次 —— 收据与它验过的那批文件绑死,
merge 之后再改任何一份都会被拒(陈旧产物防护)。

用法: python3 merge_audits.py <arm_dir> [start-end] [--ingest <ingest_root>]
  页区间默认 22-29;给 --ingest 时逐包核对 evidence sha256 与磁盘图一致(编排侧应总是给)。

校验一律走 require()(显式抛错),不用裸 assert —— `python -O` 关不掉
(2026-08-28 Codex 执行审查 RED#1)。
"""
import hashlib
import json
import re
import sys
from pathlib import Path

VERDICTS = {"confirmed", "corrected", "unresolved"}
TRIGGERS = {"formula_verification", "coverage_audit", "unresolved"}
# 补入条目必须**显式**声明是什么:承重图示靠关键词猜会静默漏进视觉台账(fail-open),
# 桥只按 kind=="figure" 派生 figures[]。
ADDITION_KINDS = {"formula", "figure", "claim"}
# 裁剪图读法(figure-crop-trigger 源)。`crops` **不进 PACKET_KEYS**:它是策略条件字段
# (只有 figure-crop-trigger 源才有裁剪图),让另外 26 个源交一个恒空的数组买不到东西;
# "一张不落"的完整性由桥对着 manifest.crop_artifacts 判(merge 手上没有 manifest)。
CROP_READS = {"crop", "page-detail"}
SLIDE_ROLES = {"content", "visual-evidence", "agenda", "admin", "duplicate"}
COVERAGE_RELATIONS = {"source-content", "visual-evidence", "content-delta", "redundant",
                      "admin-decorative"}
PACKET_KEYS = ("page", "evidence", "rows", "additions", "notes_edits")


class MergeError(SystemExit):
    def __init__(self, msg):
        super().__init__(f"MERGE-FAIL: {msg}")


def require(cond, msg):
    if not cond:
        raise MergeError(msg)


def squash(s):
    return re.sub(r"\s+", "", s or "")


# `.*?` 不是 `.+?`:`$$$$` 要配成一个空块让 check 拒掉;`.+?` 会跳过它、悄悄放行(2026-11-02 Codex F7)
DISPLAY_FORMULA = re.compile(r"\$\$(.*?)\$\$", re.S)
QUOTE_PREFIX = re.compile(r"^(?:[ \t\u3000]*>[ \t]?)+")   # 多层引用,层间允许空白(CommonMark 允许 ≤3 空格缩进)
QUOTE_ONE = re.compile(r"^[ \t\u3000]*>[ \t]?")   # 一层引用标记


def _quote_depth(line):
    """行首有几层 ``>``;0 = 不在引用块里。"""
    n = 0
    while (m := QUOTE_ONE.match(line)):
        line, n = line[m.end():], n + 1
    return n


def unquote(text):
    """只给**整块都在引用块里**的 ``$$…$$`` 剥行首 ``> `` 前缀,其余原样。一个块算「在引用块里」要同时满足:
    它跨越的每一行都以引用前缀开头,且开头 ``$$`` 前面除了引用前缀没有别的字(``> 0$$ $$a$$`` 里的第二个块
    不算,否则剥它所在的行会吃掉前一个普通公式里的 ``> 0``,Codex N1);剥的层数 = 这些行共有的最小引用层数,
    所以 callout 里公式另起一行写的 ``> 0`` 还留着(converter 对 callout 也只剥一层)。
    写在引用块 / callout 里的公式(Remark、跨源记号差)每行都带前缀,不剥则 ``>`` 混进公式正文,与
    formula_index / 审计行永远对不上(课程 A 2026-10-25 U1-notes p.25);按全文行首剥又会吃掉普通公式里
    另起一行的 ``> 0``,还让两条不同的式子归一撞车漏放(Codex F1)。前缀认全角空格(Codex F9)。
    剥掉的只有空白与 ``>``,块的配对不变。"""
    text = text or ""
    lines, depth = text.split("\n"), {}
    for m in DISPLAY_FORMULA.finditer(text):
        first = text.count("\n", 0, m.start())
        span = range(first, text.count("\n", 0, m.end()) + 1)
        before = text[text.rfind("\n", 0, m.start()) + 1:m.start()]          # 开头 $$ 前面的同行文字
        if QUOTE_PREFIX.fullmatch(before.rstrip(" \t")) and all(QUOTE_PREFIX.match(lines[i]) for i in span):
            d = min(_quote_depth(lines[i]) for i in span)
            for i in span:
                depth[i] = min(depth.get(i, d), d)
    out = []
    for i, s in enumerate(lines):
        for _ in range(depth.get(i, 0)):
            s = QUOTE_ONE.sub("", s, count=1)
        out.append(s)
    return "\n".join(out)


def display_formulas(text):
    """``$$`` 块正文(已剥引用前缀)。page_audit_commit 从这里导入:块级公式只有这一个抽取口径。"""
    return [m.group(1).strip() for m in DISPLAY_FORMULA.finditer(unquote(text))]


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def parse_args(argv):
    args = [a for a in argv[1:]]
    ingest = None
    if "--ingest" in args:
        i = args.index("--ingest")
        require(i + 1 < len(args), "--ingest 需要路径参数")
        ingest = Path(args[i + 1])
        del args[i:i + 2]
    require(1 <= len(args) <= 2, "用法: merge_audits.py <arm_dir> [start-end] [--ingest <root>]")
    arm = Path(args[0])
    if len(args) == 2:
        m = re.fullmatch(r"(\d+)-(\d+)", args[1])
        require(m, f"页区间格式应为 start-end,得到 {args[1]!r}")
        start, end = int(m.group(1)), int(m.group(2))
        require(start <= end, f"页区间反向:{start}-{end}(Codex RED#10)")
        pages = list(range(start, end + 1))
    else:
        pages = list(range(22, 30))
    return arm, pages, ingest


def check_in_notes(latex, notes, page, what):
    body = squash(latex)
    require(body, f"p.{page} {what} 的 latex 去空白后为空 —— 空串不构成公式(Codex RED#8)")
    require(body in notes, f"p.{page} {what} 不在 notes.md 终稿里:{latex[:60]!r}")


def main(argv):
    arm, pages, ingest = parse_args(argv)
    notes_path = arm / "notes.md"
    require(notes_path.is_file(), f"缺 {notes_path}")
    notes = squash(unquote(notes_path.read_text()))
    require(notes, "notes.md 为空 —— 没有可核对的终稿(Codex RED#7)")
    packets, ledger, coverage = {}, [], []
    for p in pages:
        f = arm / "audit" / f"p{p:04d}.json"
        require(f.exists(), f"缺页级审计包 {f}")
        pk = json.loads(f.read_text())
        require(isinstance(pk, dict), f"{f} 不是对象")
        missing = [k for k in PACKET_KEYS if k not in pk]
        require(not missing, f"p.{p} 审计包缺键 {missing} —— 空值也要显式写(Codex RED#3)")
        require(pk["page"] == p, f"{f.name} 内 page={pk['page']!r} 与文件名页号 {p} 不符")
        ev = pk["evidence"]
        require(isinstance(ev, dict) and isinstance(ev.get("image"), str)
                and isinstance(ev.get("sha256"), str) and ev.get("image") and ev.get("sha256"),
                f"p.{p} evidence 必须含字符串 image/sha256")
        require(ev["image"] == f"detail/p{p:04d}.png",
                f"p.{p} evidence.image={ev['image']!r} 不是本页整页高清图")
        if ingest is not None:
            img = ingest / ev["image"]
            require(img.is_file(), f"p.{p} 证据图 {img} 不在磁盘上")
            require(sha256_file(img) == ev["sha256"],
                    f"p.{p} 证据图 hash 与磁盘不符(Codex RED#2)")
        rows = pk["rows"]
        require(isinstance(rows, list),
                f"p.{p} rows 必须是数组(null/false 等假值不算空数组,Codex round-2 falsey 探针)")
        for n, r in enumerate(rows, 1):
            require(isinstance(r, dict), f"p.{p} rows[{n}] 不是对象")
            require(r.get("verdict") in VERDICTS,
                    f"p.{p} rows[{n}] verdict={r.get('verdict')!r} 不在 {sorted(VERDICTS)}")
            require(r.get("repair_trigger") in TRIGGERS,
                    f"p.{p} rows[{n}] repair_trigger={r.get('repair_trigger')!r} 非法")
            if r["verdict"] == "unresolved":
                require(bool((r.get("diff") or "").strip()), f"p.{p} rows[{n}] unresolved 必须写因")
            else:
                check_in_notes(r.get("latex_final"), notes, p,
                               f"rows[{n}]({r['verdict']}) 的终稿")
            if r["verdict"] == "corrected":
                require(squash(r.get("latex_final")) != squash(r.get("latex_draft")),
                        f"p.{p} rows[{n}] corrected 但 draft 与 final 相同")
            if r["verdict"] == "confirmed" and squash(r.get("latex_draft")):
                require(squash(r.get("latex_final")) == squash(r.get("latex_draft")),
                        f"p.{p} rows[{n}] confirmed 但 draft 与 final 不同 —— "
                        "改了内容就该判 corrected(枚举内语义洗白,Codex round-2)")
            ledger.append({"page": p, **r})
        adds = pk["additions"]
        require(isinstance(adds, list),
                f"p.{p} additions 必须是数组(null/false 等假值不算空数组)")
        for n, a in enumerate(adds, 1):
            require(isinstance(a, dict) and (a.get("desc") or "").strip(),
                    f"p.{p} additions[{n}] 缺 desc")
            kind = a.get("kind")
            require(kind in ADDITION_KINDS,
                    f"p.{p} additions[{n}] kind={kind!r} 必须显式写 {sorted(ADDITION_KINDS)} 之一 —— "
                    "承重图示不靠关键词猜(缺 kind 会让它静默漏出视觉台账)")
            if kind == "formula":
                check_in_notes(a.get("latex"), notes, p, f"additions[{n}]")
            elif (a.get("latex") or "").strip():
                check_in_notes(a["latex"], notes, p, f"additions[{n}]({kind})")
            ledger.append({"page": p, "latex_draft": None, "latex_final": a.get("latex"),
                           "verdict": "corrected", "repair_trigger": "coverage_audit",
                           "diff": f"coverage addition({kind}): " + a["desc"][:80]})
        crops = pk.get("crops", [])
        require(isinstance(crops, list), f"p.{p} crops 必须是数组")
        for n, c in enumerate(crops, 1):
            require(isinstance(c, dict), f"p.{p} crops[{n}] 不是对象")
            require(isinstance(c.get("crop"), str) and c["crop"].startswith("crops/"),
                    f"p.{p} crops[{n}] 的 crop 必须是 crops/… 路径")
            require(c.get("read") in CROP_READS,
                    f"p.{p} crops[{n}] read={c.get('read')!r} 非法({sorted(CROP_READS)})")
            require((c.get("desc") or "").strip(),
                    f"p.{p} crops[{n}] 缺 desc —— 裁了没人说话等于没看")
        role = pk.get("page_role")
        if role is not None:
            require(isinstance(role, dict), f"p.{p} page_role 必须是对象")
            require(role.get("slide_role", "content") in SLIDE_ROLES,
                    f"p.{p} page_role.slide_role={role.get('slide_role')!r} 非法")
            require(role.get("coverage_relation", "content-delta") in COVERAGE_RELATIONS,
                    f"p.{p} page_role.coverage_relation={role.get('coverage_relation')!r} 非法")
            delta = role.get("notes_delta", [])
            require(isinstance(delta, list) and all(isinstance(d, str) and d.strip() for d in delta),
                    f"p.{p} page_role.notes_delta 必须是非空字符串数组")
        cov_rows = [r for r in rows if r.get("repair_trigger") == "coverage_audit"]
        coverage.append({"page": p,
                         "found_missing": [a["desc"] for a in adds] +
                                          [(r.get("diff") or r.get("latex_final") or "")[:120]
                                           for r in cov_rows]})
        packets[p] = {"rows": len(rows), "additions": len(adds)}

    # 旗帜一致性:已核验条目不得再挂 suspect;index 结构必须存在(Codex RED#9)
    fi_path = arm / "formula_index.json"
    require(fi_path.is_file(), f"缺 {fi_path}")
    fi = json.loads(fi_path.read_text())
    entries = fi.get("formulas") if isinstance(fi, dict) else fi
    require(isinstance(entries, list),
            "formula_index 结构非法:顶层需为数组或含 formulas 数组的对象")
    bad_entries = [n for n, e in enumerate(entries, 1) if not isinstance(e, dict) or
                   not squash(e.get("latex")) or not isinstance(e.get("page"), int) or
                   isinstance(e.get("page"), bool) or e.get("page") < 1 or
                   not isinstance(e.get("suspect"), bool)]
    require(not bad_entries,
            "formula_index 条目必须含非空 latex、正整数 page、布尔 suspect;坏条目:" +
            str(bad_entries[:8]))
    settled_final = {squash(r.get("latex_final")) for r in ledger
                     if r.get("verdict") in ("confirmed", "corrected") and r.get("latex_final")}
    settled_pairs = {(r.get("page"), squash(r.get("latex_final"))) for r in ledger
                     if r.get("verdict") in ("confirmed", "corrected") and r.get("latex_final")}
    audited_pairs = {(r.get("page"), squash(value)) for r in ledger
                     for value in (r.get("latex_final"), r.get("latex_draft")) if value}
    indexed_pairs = {(e["page"], squash(e["latex"])) for e in entries}
    unverified_index = sorted(indexed_pairs - audited_pairs)
    require(not unverified_index,
            "formula_index 条目没有同页审计证据 —— "
            "登记本身不能替代看图核验:" + str(unverified_index[:5]))
    false_settled = sorted((e["page"], squash(e["latex"])) for e in entries
                           if not e["suspect"] and
                           (e["page"], squash(e["latex"])) not in settled_pairs)
    require(not false_settled,
            "formula_index 条目标成 suspect=false,却没有同页 confirmed/corrected 证据:" +
            str(false_settled[:5]))
    settled_draft = {squash(r.get("latex_draft")) for r in ledger
                     if r.get("verdict") == "corrected" and r.get("latex_draft")}
    stale = [e for e in entries if e.get("suspect") and
             (squash(e.get("latex")) in settled_final or
              squash(e.get("latex")) in settled_draft)]
    require(not stale, "已核验条目仍挂 suspect(或 index 还留着 corrected 前的草稿式),"
            "先更新旗子与条目再 merge:" + str([e.get("latex", "")[:40] for e in stale[:5]]))

    # 覆盖闸(合同阶段 1:formula_index 覆盖笔记全部公式)。块级定界符与 md_to_fragments
    # 一致(`$$…$$`);行内 `$x$` 是记号不是条目 —— 验收产物实测 27 块 ↔ 27 条 index、
    # 106 处行内不登记,所以判据锚在块级。漏登记 = 该公式不进逐条视觉核验,是义务泄漏。
    # ponytail: 不做围栏感知解析,代码块里的 $$ 会被当公式;报错直接点名那一段,人一眼能判。
    indexed = {squash(e.get("latex")) for e in entries if isinstance(e, dict)}
    notes_text = notes_path.read_text()
    # 奇偶闸:落单 `$$` 会让后续所有块配对错位(2026-09-15 U1a b28-29「10/27 未登记」的真因)。
    require(notes_text.count("$$") % 2 == 0,
            "notes.md 里 $$ 数为奇数,有落单定界符,块级配对已错位;先删散文里的字面量 $$")
    blocks = display_formulas(notes_text)
    require(all(blocks), "notes.md 有空的块级公式(`$$$$` 或 `$$ $$`)—— 写上公式或删掉定界符")
    unregistered = [b for b in blocks if squash(b) not in indexed]
    require(not unregistered,
            f"{len(unregistered)}/{len(blocks)} 条块级公式没登记进 formula_index —— "
            "漏登记的公式绕开逐条视觉核验;补齐再 merge:" +
            str([squash(b)[:40] for b in unregistered[:5]]))
    orphan = [e for e in entries if isinstance(e, dict) and squash(e.get("latex")) not in notes]
    require(not orphan, "formula_index 里有终稿中不存在的条目(改写后没同步?):" +
            str([squash(e.get("latex", ""))[:40] for e in orphan[:5]]))
    require(indexed or not settled_final,
            f"formula_index 为空,却有 {len(settled_final)} 条已核验公式 —— "
            "写了公式不登记就绕开了核验义务")

    total_adds = sum(len(c["found_missing"]) for c in coverage)
    (arm / "coverage_report.json").write_text(json.dumps(
        {"generated_by": "merge_audits.py", "pages": coverage,
         "total_found_missing": total_adds}, ensure_ascii=False, indent=1))
    # 收据必须**绑住这次 merge 的输入**:先落 coverage 再落 ledger,把四类输入的 sha256
    # 一并记进 ledger。否则「先 merge 通过 → 再改审计包/终稿/index → 再跑桥」这条**陈旧
    # 产物**路径没人拦得住:detail 图 hash 只证明包引用了当前图片,证明不了它属于这次 merge。
    inputs = {rel: sha256_file(arm / rel) for rel in
              ["notes.md", "formula_index.json", "coverage_report.json"] +
              ["audit/p%04d.json" % p for p in pages]}
    (arm / "verify_ledger.json").write_text(json.dumps(
        {"generated_by": "merge_audits.py", "status": "passed", "pages": pages,
         "inputs": inputs, "items": ledger}, ensure_ascii=False, indent=1))
    print("merged:", json.dumps(packets))
    print("ledger rows:", len(ledger), "| coverage finds:", total_adds,
          "| evidence hash:", "verified" if ingest is not None else
          "NOT verified(未给 --ingest;编排侧应总是给)")


if __name__ == "__main__":
    main(sys.argv)
