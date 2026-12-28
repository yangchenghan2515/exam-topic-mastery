#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""单页 page card 的一次调用闸:整卡校验 → 原子写入 → 回读比对 → 一行回执。

为什么存在:durability gate 要求「写入 → 重新读取 → 解析验证」,worker 自己做要 2–4 次
模型↔工具往返,而**每次往返都会把整段驻留上下文重新作为 input 送一遍**(2026-08-06
S3-L08 chunk-size A/B 实测,见 pdf-ingestion.md §4)。本脚本把这一环压成
一次调用,同时把校验从「模型自查」换成 verify_source_manifest.py 的同一套确定性规则——
省往返,还堵住模型介导机械检查的失误面。

用法:
  提交:  commit_page_card.py --manifest <source_manifest.json> --page N \
             --card page-cards/.draft-pNNNN.json [--keyword-receipt R] [--paired-notes]
         (--card 省略时从 stdin 读整卡 JSON)
  复核:  commit_page_card.py --manifest … --page N --check-only
         (校验磁盘上已提交的最终卡;恢复时逐页跑它,rc=0 即跳过)

回执:通过打印一行 `OK pNNNN …`;拒绝打印逐条 `REJECT:` 并 exit 1,**目标文件不动**。
一次只处理一页 —— 这不是限制,是 durability gate 本身。
"""
import argparse
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_source_manifest as vsm  # noqa: E402  复用同一套校验真值,不另立规则
from lang import all_english, of_project  # noqa: E402


def commit(mpath, page, card_path, check_only, keyword_receipt, paired_notes):
    del vsm.errors[:]
    del vsm.warnings[:]
    m = vsm.load(mpath, f"source manifest {mpath}")
    if not isinstance(m, dict):
        return reject(page)
    if vsm.bad_version(m.get("schema_version"), vsm.SOURCE_SCHEMA_VERSION):
        vsm.fail(f"{mpath} 的 schema_version={m.get('schema_version')!r} 无效"
                 f"(当前 source schema {vsm.SOURCE_SCHEMA_VERSION})")
    for k in ("source_id", "sha256", "page_index"):
        if k not in m:
            vsm.fail(f"{mpath} 缺字段 `{k}` —— 台账不完整,禁止据此提交")
    # paired notes 以 manifest 锁定值为准:编排者忘了传 flag 也拦得住(课程 F U3 的 48 页返工)。
    # CLI flag 只能**加严**,不能把 manifest 锁住的 True 关掉。
    paired_notes = bool(paired_notes) or (m.get("config") or {}).get("paired_notes") is True
    if vsm.errors:
        return reject(page)
    # 台账完整性(hash/页数/chunk 覆盖…)是 verify_source_manifest.py 的职责;
    # 这里只取当前页一行,把卡绑到它上面。
    root = os.path.dirname(os.path.abspath(mpath))
    page_row = next((r for r in m["page_index"]
                     if isinstance(r, dict) and r.get("page") == page), None)
    if page_row is None:
        vsm.fail(f"p.{page} 不在 manifest 的 page_index 里 —— 页码错了或台账不对")
        return reject(page)
    rel = page_row.get("page_card") or "page-cards/p%04d.json" % page
    target = os.path.join(root, rel)
    if os.path.isabs(rel) or not os.path.realpath(target).startswith(
            os.path.realpath(root) + os.sep):
        vsm.fail(f"p.{page} 的 page_card 路径逃出了摄取目录:{rel!r}")
        return reject(page)
    contract = vsm.manifest_contract(m, mpath)

    if check_only:
        card = vsm.load(target, f"已提交 page card {rel}")
    elif card_path:
        card = vsm.load(card_path, f"draft page card {card_path}")
    else:
        try:
            card = json.loads(sys.stdin.read())
        except ValueError as e:
            vsm.fail(f"stdin 不是合法 JSON:{e}")
            card = None

    keyword_page = None
    # 两档扫描策略同一条收据链(vsm.KEYWORD_SCANNING 是唯一事实源):scan-index 只是
    # 「命中不产生 detail 义务」,收据与逐页 hit/no-hit 一致性照查 —— 写死 == "scan-all"
    # 会让 scan-index 源的 keyword_page 恒为 None,check_card 把每一页都判成「与收据不一致」
    if contract.get("keyword_policy") in vsm.KEYWORD_SCANNING:
        if not keyword_receipt:
            vsm.fail(f"keyword_policy={contract.get('keyword_policy')} 必须带 --keyword-receipt "
                     "<scan_keywords.py 收据> —— keyword_scan 与收据的逐页一致性没法查")
        else:
            receipt = vsm.load(keyword_receipt, "关键词收据") or {}
            if receipt.get("source_sha256") != m.get("sha256"):
                vsm.fail("关键词收据的 source_sha256 与 manifest 不符 —— 收据描述的不是这份 PDF")
            rows = receipt.get("per_page") if isinstance(receipt.get("per_page"), list) else []
            keyword_page = {r.get("page"): r for r in rows if isinstance(r, dict)}.get(page)

    if isinstance(card, dict):
        # check_card 查 page/source_id/source_sha256;durability 三元组的第三项 chunk 在这补上
        if card.get("chunk") != page_row.get("chunk"):
            vsm.fail(f"page card p.{page} 的 chunk={card.get('chunk')!r} 与 manifest 的 "
                     f"{page_row.get('chunk')!r} 不符 —— 卡要绑到派发它的那个 chunk")
        # 图轴闭合在提交时就查:crop 引用错/hash 不符/本页 crop 零闭合当场退回,
        # 不必等源级 verify。全量覆盖对账(少裁一块)仍是 verify 的活 —— 那要重算逐页 layout,
        # 每提交一页跑一遍整份文档不值当。
        crops = ({r["path"]: (r.get("page"), r.get("sha256"))
                  for r in (m.get("crop_artifacts") or [])
                  if isinstance(r, dict) and r.get("path")}
                 if contract.get("visual_policy") in vsm.CROP_POLICIES else None)
        vsm.check_card(card, page, m, page_row, target, root, contract, "extraction",
                       keyword_page=keyword_page, paired_notes=paired_notes, crops=crops)
        # 看图手写的卡(没有文字的页窗)不经过 page_audit_commit,同一条在这里查;桥派生的卡那边查过了,claims 里还有照抄的英文标题
        if "postwrite_audit" not in card and of_project(mpath) == "en":
            said = [("inspection_note", card.get("inspection_note")), *(("claims", c) for c in card.get("claims") or []),
                    *(("figures[].note", f.get("note")) for f in card.get("figures") or [] if isinstance(f, dict))]
            for where, x in said:
                if isinstance(x, str) and all_english(x):
                    vsm.fail(f"page card p.{page} 的 {where} 整条是英文:{x[:60]!r} —— 说明要写中文,技术术语保留英文原词;页面写英文不影响这里")
    elif card is not None:
        vsm.fail(f"page card p.{page} 不是对象")
    if vsm.errors:
        return reject(page)

    if not check_only:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".p%04d." % page, suffix=".tmp",
                                   dir=os.path.dirname(target))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(card, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        reread = json.loads(open(target, encoding="utf-8").read())
        if reread != card:
            print(f"REJECT: p{page:04d} 回读内容与提交内容不一致 —— 磁盘状态不可信,人工排查")
            return 2
        if card_path and os.path.realpath(card_path) != os.path.realpath(target):
            os.unlink(card_path)  # draft 用完即弃,别让半成品文件在目录里冒充产物
    review = card.get("semantic_review") or {}
    mode = "check-only " if check_only else ""
    print(f"OK {mode}p{page:04d} decision={card.get('decision')} "
          f"detail={card.get('detail_vision')} formula_items={len(review.get('items') or [])} "
          f"-> {target}")
    return 0


def reject(page):
    for e in vsm.errors:
        print(f"REJECT: {e}")
    print(f"p{page:04d} 未提交({len(vsm.errors)} 条)。目标文件未改动;逐条修正后重新调用。")
    return 1


def selftest():
    """标定:先证明假样本会被拒,PASS 才算证据。"""
    import subprocess

    def run(args, stdin=None):
        return subprocess.run([sys.executable, os.path.abspath(__file__)] + args,
                              text=True, capture_output=True, input=stdin)

    with tempfile.TemporaryDirectory() as d:
        root = os.path.join(d, "ingest", "src")
        os.makedirs(os.path.join(root, "layout"))
        open(os.path.join(root, "layout", "p0001.json"), "w").write(
            json.dumps({"semantic_blocks": []}))
        sha = "f" * 64
        row = {"page": 1, "chunk": "chunk-001", "page_card": "page-cards/p0001.json",
               "text_status": "ok", "semantic_status": "ok", "semantic_flags": [],
               "layout_json": "layout/p0001.json", "formula_blocks": 0,
               "detail_candidates": []}
        mpath = os.path.join(root, "source_manifest.json")
        open(mpath, "w").write(json.dumps(
            {"schema_version": vsm.SOURCE_SCHEMA_VERSION, "source_id": "src", "sha256": sha,
             "pages": 1, "page_index": [row],
             "config": {"source_form": "notes", "semantic_policy": "raw-only",
                        "semantic_backend": "raw", "visual_policy": "none",
                        "keyword_policy": "none", "formula_review_policy": "none"}}))
        good = {"schema_version": vsm.PAGE_CARD_SCHEMA_VERSION, "source_id": "src",
                "source_sha256": sha, "page": 1, "chunk": "chunk-001",
                "text_status": "ok", "semantic_status": "ok", "semantic_flags": [],
                "preview_status": "skipped", "detail_vision": "not-needed",
                "detail_required_by": [], "page_type": "text", "slide_role": "content",
                "coverage_relation": "source-content", "decision": "compressed",
                "decision_reason": "", "claims": [], "terms": [], "figures": [],
                "notes_delta": [], "gaps": [], "unresolved": [], "blocking": [],
                "anchors": ["src:p.1"], "keyword_scan": "not-applicable",
                "inspection_note": "", "key_formula_blocks": [],
                "semantic_review": {"status": "not-needed", "items": []}}
        target = os.path.join(root, "page-cards", "p0001.json")
        base = ["--manifest", mpath, "--page", "1"]

        # 假样本必须拒,且不留文件
        for bad, why in ((dict(good, decision="keep"), "枚举越界"),
                         (dict(good, source_sha256="0" * 64), "源 hash 不符"),
                         (dict(good, chunk="chunk-999"), "chunk 归属不符"),
                         (dict(good, decision="dropped"), "dropped 无理由"),
                         ({k: v for k, v in good.items() if k != "blocking"}, "缺必填字段")):
            r = run(base, stdin=json.dumps(bad))
            assert r.returncode == 1 and "REJECT" in r.stdout, (why, r.stdout, r.stderr)
            assert not os.path.exists(target), f"{why}:拒绝后不得留下目标文件"

        # draft 文件提交:成功、draft 被清、回读一致
        draft = os.path.join(root, "page-cards", ".draft-p0001.json")
        os.makedirs(os.path.dirname(draft), exist_ok=True)
        open(draft, "w").write(json.dumps(good, ensure_ascii=False))
        r = run(base + ["--card", draft])
        assert r.returncode == 0 and r.stdout.startswith("OK p0001"), (r.stdout, r.stderr)
        assert os.path.exists(target) and not os.path.exists(draft)
        assert json.loads(open(target, encoding="utf-8").read()) == good

        # check-only:好卡过,篡改后拒
        r = run(base + ["--check-only"])
        assert r.returncode == 0 and "check-only" in r.stdout, (r.stdout, r.stderr)
        tampered = dict(good, decision="keep")
        open(target, "w").write(json.dumps(tampered))
        r = run(base + ["--check-only"])
        assert r.returncode == 1 and "REJECT" in r.stdout, (r.stdout, r.stderr)

        # stdin 提交幂等覆盖篡改文件
        r = run(base, stdin=json.dumps(good))
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert json.loads(open(target, encoding="utf-8").read()) == good
    print("selftest ok")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", help="source_manifest.json 路径")
    ap.add_argument("--page", type=int, help="页码(1 起)")
    ap.add_argument("--card", help="draft 整卡 JSON 路径;省略则读 stdin")
    ap.add_argument("--check-only", action="store_true",
                    help="只校验磁盘上已提交的最终卡,不写入(恢复时逐页判断用)")
    ap.add_argument("--keyword-receipt", help="scan_keywords.py 收据(keyword_policy=scan-all/scan-index 必带)")
    ap.add_argument("--paired-notes", action="store_true",
                    help="该源与 notes 配对(visual-evidence/content-delta 必须写 notes_delta)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.manifest or not a.page:
        ap.error("--manifest 与 --page 必填")
    return commit(a.manifest, a.page, a.card, a.check_only, a.keyword_receipt, a.paired_notes)


if __name__ == "__main__":
    sys.exit(main())
