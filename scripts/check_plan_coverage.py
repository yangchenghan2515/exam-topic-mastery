#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""消费闭合检查:被摄取的内容页必须被某个正文节的 anchors 用到,或显式豁免。

为什么存在:两头的闸各自都绿 —— joint verify 保证每页被**摄取**且裁决闭合,
verify_html 保证考点与标记闭合 —— 但「摄取了的内容页有没有被任何节**消费**」两头都
不管。实测:某份讲义有连续三页摄取全绿、
14 节正文 0 处使用;更糟的是视觉收敛时还把课件的两页让位给了它们 ——「闭的是错的环:
验证了证据存在,没验证证据被消费」,靠 front writer 兑现不了自己写下的承诺才偶然发现。

用法:
    python3 scripts/check_plan_coverage.py modules/U3/plan.json \
        --manifest ingest/U3-L06-slides/source_manifest.json [--manifest …] \
        [--sections modules/U3/sections] \
        [--waive "U3-notes-x:8-10:内容已并入 s14,不单列"] \
        [-o U3_消费闭合收据.json]
    python3 scripts/check_plan_coverage.py --selftest

内容页判据(从 page cards 读,不信 manifest 自报):decision ∈ {expanded, compressed,
appendix} 且 coverage_relation ∈ {source-content, content-delta}。visual-evidence 页
不在此列 —— 它们的消费由视觉台账闸(verify_html --visual-manifest)独立闭合;
redundant / admin-decorative / dropped 是显式判过「不必单独消费」的裁决。

anchors 是自由文本,解析调 section_packet.anchor_pages(证据包、check_plan_structure 用的同一个函数):
每个「源 id + p.」只取紧跟的页码串。源 id 要与 manifest 的 source_id 完全相同,不认别名
(check_plan_structure 早就要求 anchors 写全 id)。以前这里自带一套「按分号 / 顿号切片段 + 别名最长匹配」,
口径与证据包不一:「p.3 和 p.7」这里记已消费,证据包却没把第 7 页给 writer;「A p.78 · B p.57」把 57 记到 A;
「n26-02 p.3、p.5」丢掉第 5 页(课程 B 7 第 4 条,2026-11-16 统一;真实流水线口径下两个项目 100 条文本受影响,
统一后都是纠正,单元级覆盖结论不变)。
这是一张网,不是证明 —— 但 B2 此前是零覆盖。
未覆盖且未豁免 → exit 1;豁免必须带理由,进收据留档。
"""
import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from section_packet import anchor_pages  # noqa: E402  同目录:anchors 只有这一个解析函数

CONTENT_DECISIONS = {"expanded", "compressed", "appendix"}
CONTENT_RELATIONS = {"source-content", "content-delta"}
ANCHOR_RE = re.compile(r"〔([^〕]*)〕")


def parse_coverage(texts, page_limits):
    """从 anchors / 〔〕文本集合解析 {sid: set(pages)};源 id 不在 page_limits 里的不算,越界页码丢弃(切片源的原书页号等)。"""
    covered = {sid: set() for sid in page_limits}
    for text in texts:
        for sid, p in anchor_pages(str(text)):
            if sid in covered and p <= page_limits[sid]:
                covered[sid].add(p)
    return covered


def content_pages(manifest_path):
    """从 page cards 读内容页集合。卡片缺失即 fail-loud —— 本检查跑在 verify 之后。"""
    m = json.loads(open(manifest_path, encoding="utf-8").read())
    root = os.path.dirname(os.path.abspath(manifest_path))
    sid, total = m["source_id"], int(m["pages"])
    pages = set()
    for row in m.get("page_index") or []:
        rel = row.get("page_card") or ("page-cards/p%04d.json" % row["page"])
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            raise RuntimeError(f"{sid} p.{row.get('page')} 的 page card 不存在({rel})—— "
                               f"消费闭合检查必须跑在摄取 verify 全绿之后")
        card = json.loads(open(path, encoding="utf-8").read())
        if card.get("decision") in CONTENT_DECISIONS and \
                card.get("coverage_relation") in CONTENT_RELATIONS:
            pages.add(card.get("page"))
    return sid, total, pages


def parse_waives(items):
    """`sid:页或区间(逗号分隔):理由` → {sid: {page: reason}};没理由不算豁免。"""
    waived = {}
    for item in items or []:
        parts = str(item).split(":", 2)
        if len(parts) != 3 or not parts[2].strip():
            raise RuntimeError(f"--waive 格式错(应为 sid:页码:理由,理由必填):{item!r}")
        sid, spec, reason = parts[0].strip(), parts[1], parts[2].strip()
        for chunk in spec.split(","):
            m = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", chunk)
            if not m:
                raise RuntimeError(f"--waive 页码段不合法:{chunk!r}(来自 {item!r})")
            lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
            for p in range(lo, hi + 1):
                waived.setdefault(sid, {})[p] = reason
    return waived


def check(plan_path, manifest_paths, sections_dir, waive_items, out_path):
    plan = json.loads(open(plan_path, encoding="utf-8").read())
    sources = [content_pages(mp) for mp in manifest_paths]
    limits = {sid: total for sid, total, _ in sources}
    texts = [(f"plan {s.get('id')}.anchors", s.get("anchors") or "") for s in plan.get("sections") or []]
    if sections_dir:
        for path in sorted(glob.glob(os.path.join(sections_dir, "*.md"))):
            texts += [(os.path.basename(path), t) for t in ANCHOR_RE.findall(open(path, encoding="utf-8").read())]
    covered = {sid: set() for sid in limits}
    for where, text in texts:   # 逐条解析:页码非法时报出是哪个节文件或哪一节的 anchors(第 2 批读审 Fable N6)
        try:
            part = parse_coverage([text], limits)
        except ValueError as e:   # section_packet.PlanError
            raise ValueError(f"{where}:{e}") from None
        for sid in covered:
            covered[sid] |= part[sid]
    waived = parse_waives(waive_items)
    report, uncovered_total = {}, 0
    for sid, total, pages in sources:
        uncovered = sorted(pages - covered[sid] - set(waived.get(sid) or {}))
        uncovered_total += len(uncovered)
        report[sid] = {
            "content_pages": len(pages),
            "covered": len(pages & covered[sid]),
            "waived": {str(p): r for p, r in sorted((waived.get(sid) or {}).items())
                       if p in pages},
            "uncovered": uncovered,
        }
        if uncovered:
            print(f"✗ {sid}:内容页 {uncovered} 没有被任何节 anchors 消费,也未豁免")
    if out_path:
        receipt = {"schema_version": 1, "generated_by": "check_plan_coverage.py",
                   "plan": os.path.basename(plan_path), "sources": report}
        open(out_path, "w", encoding="utf-8").write(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    ok = uncovered_total == 0
    print(f"consumption {'✅' if ok else '⛔'} "
          f"{sum(r['covered'] for r in report.values())} 页已消费 / "
          f"{sum(len(r['waived']) for r in report.values())} 页豁免 / "
          f"{uncovered_total} 页悬空")
    return 0 if ok else 1


def selftest():
    lim = {"U9-L01-slides": 49, "U9-L02-slides": 28, "U9-notes-x": 12, "U4-hw25-3": 30, "ps25-3": 20}
    cov = parse_coverage(["U9-L01-slides p.14-16(示例主题);U9-notes-x p.4", "U9-L02-slides p.900(越界丢弃)"], lim)
    assert cov["U9-L01-slides"] == {14, 15, 16} and cov["U9-notes-x"] == {4}
    assert cov["U9-L02-slides"] == set()
    assert parse_coverage(["U5-hw25-4 p.17-21", "hw25-3 p.2", "L15 p.3"], lim)["U4-hw25-3"] == set()   # 外单元 id、别名都不认
    assert parse_coverage(["补充源：2099 HW9 第 3 题 p.3"], lim)["ps25-3"] == set()   # 页码不是源 id(旧别名「3」认错过)
    two = parse_coverage(["U9-notes-x p.8 · U9-L02-slides p.5"], lim)
    assert two["U9-notes-x"] == {8} and two["U9-L02-slides"] == {5}   # 「·」分开的两个源各记各的
    sup = parse_coverage(["x26-sup06 p.1, p.4", "x26-sup06 p.1(图 x26-sup06-p0005-fig1,式 3)"], {"x26-sup06": 6})
    assert sup["x26-sup06"] == {1, 4}                   # id 里的 p06 / p0005、式 3 都不是页码
    w = parse_waives(["U9-notes-x:8-10:内容已并入 s14"])
    assert set(w["U9-notes-x"]) == {8, 9, 10}
    try:
        parse_waives(["U9-notes-x:8:"])
        raise AssertionError("没理由的豁免必须被拒")
    except RuntimeError:
        pass
    # 端到端:B2 事故形态 —— 摄取全绿但 p.8-10 无人消费,必须 exit 1;豁免后放行
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        ing = os.path.join(d, "ingest", "U9-notes-x")
        os.makedirs(os.path.join(ing, "page-cards"))
        rows = []
        for p in (7, 8, 9, 10):
            rel = "page-cards/p%04d.json" % p
            open(os.path.join(ing, rel), "w", encoding="utf-8").write(json.dumps(
                {"page": p, "decision": "expanded", "coverage_relation": "source-content"}))
            rows.append({"page": p, "page_card": rel})
        mp = os.path.join(ing, "source_manifest.json")
        open(mp, "w", encoding="utf-8").write(json.dumps(
            {"source_id": "U9-notes-x", "pages": 12, "page_index": rows}))
        pp = os.path.join(d, "plan.json")
        open(pp, "w", encoding="utf-8").write(json.dumps(
            {"sections": [{"id": "s01", "anchors": "U9-notes-x p.7"}]}))
        assert check(pp, [mp], None, [], None) == 1
        sec = os.path.join(d, "sections")
        os.makedirs(sec)
        open(os.path.join(sec, "s07.md"), "w", encoding="utf-8").write("正文〔U9-notes-x p.0〕。")
        try:   # 非法页码要报出节文件名(读审 Fable N6)
            check(pp, [mp], sec, [], None)
            raise AssertionError("p.0 必须停机")
        except ValueError as e:
            assert "s07.md" in str(e), e
        assert check(pp, [mp], None, ["U9-notes-x:8-10:内容已并入 s14"], None) == 0
        rec = os.path.join(d, "receipt.json")
        assert check(pp, [mp], None, ["U9-notes-x:8-10:理由"], rec) == 0
        got = json.loads(open(rec, encoding="utf-8").read())
        assert got["sources"]["U9-notes-x"]["waived"]["8"] == "理由"
    print("selftest ✅")
    return 0


def main():
    ap = argparse.ArgumentParser(description="内容页 × plan anchors 消费闭合检查")
    ap.add_argument("plan", nargs="?", help="模块 plan.json")
    ap.add_argument("--manifest", action="append", default=[],
                    help="source_manifest.json,可重复(该模块全部纳入源)")
    ap.add_argument("--sections", help="sections 目录;正文 〔…〕 微标并入覆盖集")
    ap.add_argument("--waive", action="append", default=[],
                    help="显式豁免:`sid:页码或区间:理由`,理由必填并进收据")
    ap.add_argument("-o", "--out", help="消费闭合收据 JSON 输出路径")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.plan or not args.manifest:
        ap.error("需要 plan.json 与至少一个 --manifest")
    try:
        return check(args.plan, args.manifest, args.sections, args.waive, args.out)
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        print(f"⛔ {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
