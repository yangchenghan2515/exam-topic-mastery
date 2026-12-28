#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""收口一个（或多个）postwrite 页窗：merge → 桥 →（可选）一次台账验证，一条命令。

存在的理由是**省编排轮次**，不是省闸：编排侧每收一个页窗要手工跑 3–6 条 Bash，而每条
Bash 都要回读整个上下文。本脚本把它们串成一次调用，闸一个不少、一个不放宽。

三条纪律：
  1. **不复制任何闸逻辑**：merge_audits / audit_to_pagecards / verify_source_manifest 全部
     按 subprocess（`sys.executable`）调用。本脚本自己不解析审计包、不读 notes、不判 latex ——
     它只知道"谁先谁后""哪一步非零就停"。
     **输出与退出码的口径**（不是"原样透传"，别按那个假设写自动化）：被调脚本的**全文**
     只在 `<arm>/close_receipt.log`；控制台只在失败时打末 `--tail` 行（默认 20，带缩进与
     说明前缀，`--tail 0` 关掉）；子进程的**原始 rc** 记在 `<arm>/close_receipt.json` 与
     `--json` 汇总里；本脚本自己的退出码**归一**成 0/1/2，不等于子进程 rc。
  2. **merge 非 PASS 即停**：merge 是本合同的权威验证器，它没过就不进桥（本窗标 MERGE-FAIL）。
  3. **不做 git 操作**：提交与否是编排侧的判断。

用法：
  # 单窗
  close_postwrite_window.py --ingest work/ingest/<sid> \
      --window work/postwrite/<sid>/w0010-0017:10-17 --keyword-receipt <收据> --paired-notes
  # 整源（自动枚举 arm root 下的 wNNNN-MMMM 子目录，逐窗顺序收口，最后验一次台账）
  close_postwrite_window.py --ingest work/ingest/<sid> --arm-root work/postwrite/<sid> \
      --keyword-receipt <收据> --paired-notes --verify --emit-visual work/<sid>_视觉台账.json

输出（每窗一行 + 一行汇总；有 blocked 页时汇总前多一行 BLOCKED，不影响退出码）：
  WINDOW 0010-0017 merge=PASS bridge=OK rc=0
  SUMMARY windows=1 passed=1 failed=0 verify=PASS
失败时把该步输出的**末几行**（`--tail`，默认 20）一并打出来，省一次"再跑一遍看原因"的
往返；全文永远在 `<arm>/close_receipt.log`，子进程原始 rc 在收据里。
本脚本退出码：全过 0 / 任一窗（或 verify）失败 1 / 参数与枚举错误 2。
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MERGE = os.path.join(HERE, "merge_audits.py")
BRIDGE = os.path.join(HERE, "audit_to_pagecards.py")
VERIFY = os.path.join(HERE, "verify_source_manifest.py")
RECEIPT_NAME = "close_receipt.json"          # 每个 arm 一份机器可读收据（幂等判据之一）
LOG_NAME = "close_receipt.log"               # 每个 arm 一份全文日志（三个脚本的原话）
WINDOW_RE = re.compile(r"^w(\d{4})-(\d{4})$")
GENERATED_BY = "close_postwrite_window.py"
# 桥的退出码语义（见 audit_to_pagecards.py：report() → 2，commit_page_card.reject() → 1，
# --route 遇到整窗没有文字 → 3）。本脚本从不带 --route，出现 3 只可能是被调脚本改了约定。
BRIDGE_RC = {0: "OK", 1: "REJECT", 2: "BRIDGE-STOP"}


class UsageError(Exception):
    """参数 / 枚举错误 —— 一条都不跑，rc=2。"""


def bridge_id():
    """桥的产物标签：向 verify_source_manifest 要，别在这里维护第二份真值。"""
    try:
        sys.path.insert(0, HERE)
        import verify_source_manifest as vsm
        return vsm.POSTWRITE_BRIDGE
    except Exception:                                    # pragma: no cover - 环境坏了
        return "audit_to_pagecards.py"


def sha256_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def window_name(start, end):
    return "w%04d-%04d" % (start, end)


def parse_range(text, where):
    m = re.fullmatch(r"(\d+)-(\d+)", text.strip())
    if not m:
        raise UsageError(f"{where}:页区间应为 start-end，得到 {text!r}")
    start, end = int(m.group(1)), int(m.group(2))
    if start > end:
        raise UsageError(f"{where}:页区间反向 {start}-{end}")
    return start, end


def split_window_spec(spec):
    """`<arm_dir>:<start>-<end>`（`:区间` 可省，从目录名取）。

    **目录名永远是权威**：arm 目录名必须是 `wNNNN-MMMM`，写了显式区间还必须与它逐字相等。
    显式区间曾经可以绕过目录名校验 —— 那等于允许"目录叫 w0010-0017、按 18-25 收口"，
    收据、日志与页卡会各说各话（Codex 执行审查 · 中#1）。
    """
    arm, sep, tail = spec.rpartition(":")
    explicit = None
    if sep and re.fullmatch(r"\d+-\d+", tail.strip()):
        explicit = parse_range(tail, f"--window {spec}")
    else:
        arm = spec
    base = os.path.basename(os.path.normpath(arm))
    m = WINDOW_RE.match(base)
    if not m:
        raise UsageError(f"--window {spec!r} 的 arm 目录名 {base!r} 不是 wNNNN-MMMM —— "
                         "页窗目录按 merge 收据自报的页窗命名，写了显式区间也不豁免")
    named = (int(m.group(1)), int(m.group(2)))
    if explicit is not None and explicit != named:
        raise UsageError("--window %s：显式区间 %d-%d 与目录名 %s 说的 %d-%d 不一致 —— "
                         "两边必须一致，否则收据与页卡各说各话"
                         % (spec, explicit[0], explicit[1], base, named[0], named[1]))
    return arm, named


def enumerate_arm_root(arm_root):
    if not os.path.isdir(arm_root):
        raise UsageError(f"--arm-root {arm_root} 不是目录")
    found = []
    for name in sorted(os.listdir(arm_root)):
        m = WINDOW_RE.match(name)
        if m and os.path.isdir(os.path.join(arm_root, name)):
            found.append((os.path.join(arm_root, name), (int(m.group(1)), int(m.group(2)))))
    if not found:
        raise UsageError(f"{arm_root} 下没有 wNNNN-MMMM 形式的页窗目录 —— "
                         "worker 还没交付，或 arm root 给错了")
    return found


def normalize_chunks(chunks, where):
    """chunks[] 必须是 [{id, pages:[int,…]}, …]。畸形一律 CLOSE-STOP，不许抛 traceback
    （Codex 执行审查 · 中#2：`pages: [{}]` 会让 set() 抛 TypeError，rc=1 且没有原话）。"""
    if not isinstance(chunks, list) or not chunks:
        raise UsageError(f"{where} 没有 chunks[] —— 台账不完整，先跑 prepare_slides.py")
    out = []
    for i, c in enumerate(chunks, 1):
        if not isinstance(c, dict):
            raise UsageError(f"{where} 的 chunks[{i}] 不是对象:{c!r}")
        pages = c.get("pages")
        if not isinstance(pages, list) or not pages:
            raise UsageError(f"{where} 的 chunks[{i}]({c.get('id')!r}) 的 pages 不是非空数组:"
                             f"{pages!r}")
        bad = [x for x in pages if not isinstance(x, int) or isinstance(x, bool)]
        if bad:
            raise UsageError(f"{where} 的 chunks[{i}]({c.get('id')!r}) 的 pages 里有非整数页号:"
                             f"{bad[:5]!r}")
        out.append({"id": c.get("id"), "pages": pages})
    return out


def chunk_problem(chunks, start, end):
    """页窗边界必须照抄 manifest.chunks[].pages（合同「页窗与重开已提交批」）。

    判据：本窗页集合 == 若干个**完整** chunk 的并集。切一半 chunk 会让页窗与 contact
    sheet 对不上，judge 手上的证据就不是这一窗的证据。
    """
    want = set(range(start, end + 1))
    touched = [c for c in chunks if want & set(c["pages"])]
    if not touched:
        return (f"没有任何 chunk 覆盖 p.{start}-{end}（该源 chunk 共 {len(chunks)} 块）"
                " —— 页码错了或摄取目录给错了")
    covered = set().union(*(set(c["pages"]) for c in touched))
    if covered == want:
        return None
    partial = ["%s(p.%s-%s)" % (c["id"], min(c["pages"]), max(c["pages"]))
               for c in touched if not set(c["pages"]) <= want]
    missing = sorted(want - covered)
    return ("页窗 %d-%d 与 chunks 对不上：%s%s —— 页窗边界照抄 chunks[].pages，"
            "不另划（references/page-audit.md「页窗与重开已提交批」）"
            % (start, end,
               ("切开了 " + "、".join(partial)) if partial else "",
               ("；这些页没有 chunk：%s" % missing[:8]) if missing else ""))


def collect_windows(args, manifest):
    chunks = normalize_chunks(manifest.get("chunks"),
                              os.path.join(args.ingest, "source_manifest.json"))
    # 两种给窗方式**互斥**：混用时"这一跑到底收了哪些窗"取决于目录里有什么，
    # 而不是命令行说了什么（Codex 执行审查 · 高#2）。
    if args.window and args.arm_root:
        raise UsageError("--window 与 --arm-root 互斥：要么逐窗点名，要么整源枚举，"
                         "混用会让「这一跑收了哪些窗」变成目录内容的函数")
    specs = [split_window_spec(s) for s in (args.window or [])]
    if args.arm_root:
        specs += enumerate_arm_root(args.arm_root)
    if not specs:
        raise UsageError("给 --window <arm_dir>:<start>-<end>（可重复）或 --arm-root <目录>")
    windows, seen = [], {}
    for arm, (start, end) in specs:
        arm = os.path.abspath(arm)
        if not os.path.isdir(arm):
            raise UsageError(f"arm 目录不存在:{arm}")
        name = window_name(start, end)
        if name in seen:
            raise UsageError(f"页窗 {name} 给了两次({seen[name]} 与 {arm})")
        seen[name] = arm
        if problem := chunk_problem(chunks, start, end):
            raise UsageError(problem)
        windows.append({"arm": arm, "window": name, "start": start, "end": end})
    overlap = {}
    for w in windows:
        for page in range(w["start"], w["end"] + 1):
            if page in overlap:
                raise UsageError(f"p.{page} 同时属于 {overlap[page]} 与 {w['window']} —— "
                                 "两份裁决会打架")
            overlap[page] = w["window"]
    return sorted(windows, key=lambda w: (w["start"], w["end"]))


def card_paths(manifest, root):
    """页 → 页卡绝对路径（以 manifest 的 page_card 为准，与 commit_page_card 同一套判据）。"""
    out = {}
    for row in manifest.get("page_index") or []:
        if isinstance(row, dict) and isinstance(row.get("page"), int):
            rel = row.get("page_card") or "page-cards/p%04d.json" % row["page"]
            out[row["page"]] = os.path.join(root, rel)
    return out


def blocked_pages(windows, cards):
    """本次各窗里 `blocking` 非空的页号。只供打印提醒，不进退出码；读不动的卡交给验证器报。"""
    out = []
    for page in sorted({p for w in windows for p in range(w["start"], w["end"] + 1)}):
        try:
            with open(cards.get(page) or "", encoding="utf-8") as f:
                card = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(card, dict) and card.get("blocking"):
            out.append(page)
    return out


def card_fingerprints(w, root, cards, bridge_tag):
    """本窗 `页卡相对路径 → sha256`；任何一页缺席 / 读不动 / 不是桥的产物 → None。

    一次读取同时做两件事：算内容指纹、看它是不是桥派生的这一窗的卡。
    """
    out = {}
    for page in range(w["start"], w["end"] + 1):
        path = cards.get(page)
        if not path or not os.path.isfile(path):
            return None
        try:
            with open(path, "rb") as f:
                raw = f.read()
            card = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return None
        if not isinstance(card, dict) or card.get("generated_by") != bridge_tag:
            return None
        if ((card.get("postwrite_audit") or {}).get("window")) != w["window"]:
            return None
        out[os.path.relpath(path, root)] = hashlib.sha256(raw).hexdigest()
    return out


def already_closed(w, root, cards, bridge_tag):
    """这一窗是否已经收过口。判据**只看落盘产物**，不信任何自报的"做完了"：

      ① arm 里有本脚本的收据，rc=0 且窗名/摄取目录对得上；
      ② 收据记的 verify_ledger.json sha256 与磁盘现值相同 —— 重跑过 merge（改过审计包/
         终稿/index）就不算已收口，必须重走；
      ③ 本窗每一页的页卡都在摄取目录里、由桥生成、`postwrite_audit.window` 是这一窗，
         **且内容 sha256 与收口那一刻逐字节相同** —— 只看"在不在 + 标签对不对"挡不住
         "卡还在、内容被改过"（Codex 执行审查 · 高#1：改 inspection_note 后仍命中缓存）。
    返回 None 表示"没收过口"，否则返回原因字符串（只用于日志）。
    """
    receipt_path = os.path.join(w["arm"], RECEIPT_NAME)
    if not os.path.isfile(receipt_path):
        return None
    try:
        receipt = load_json(receipt_path)
    except (ValueError, OSError):
        return None
    if not isinstance(receipt, dict) or receipt.get("rc") != 0:
        return None
    if receipt.get("window") != w["window"]:
        return None
    if receipt.get("ingest") and os.path.realpath(receipt["ingest"]) != os.path.realpath(root):
        return None
    ledger_path = os.path.join(w["arm"], "verify_ledger.json")
    if not os.path.isfile(ledger_path) or \
            receipt.get("verify_ledger_sha256") != sha256_file(ledger_path):
        return None
    # merge 收据自报的四类输入若与 arm 里的现状对不上（merge 之后又改过 notes/index/包），
    # 一律不敢用缓存 —— 这不是替桥做陈旧产物检查（那一条仍由桥执行、由它拒绝），
    # 而是让缓存判据**保守到底**：拿不准就重走一遍 merge，让权威验证器自己说话。
    try:
        inputs = (load_json(ledger_path) or {}).get("inputs") or {}
    except (ValueError, OSError):
        return None
    for rel, want in inputs.items():
        src = os.path.join(w["arm"], rel)
        if not os.path.isfile(src) or sha256_file(src) != want:
            return None
    want_cards = receipt.get("page_cards")
    if not isinstance(want_cards, dict) or not want_cards:
        return None                     # 旧版收据没记指纹：保守当作没收过口，重走一遍
    if card_fingerprints(w, root, cards, bridge_tag) != want_cards:
        return None
    return f"{w['window']} 已收口（收据 rc=0 + {w['end'] - w['start'] + 1} 页派生卡逐字节对上）"


def log_step(log_path, title, cmd, rc, output):
    stamp = datetime.datetime.now().isoformat(timespec="seconds")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"\n===== {stamp} {title} rc={rc} =====\n")
        f.write("$ " + " ".join(cmd) + "\n")
        f.write(output if output.endswith("\n") or not output else output + "\n")


def run_step(cmd, log_path, title):
    proc = subprocess.run([str(c) for c in cmd], text=True, capture_output=True)
    output = (proc.stdout or "") + (proc.stderr or "")
    log_step(log_path, title, [str(c) for c in cmd], proc.returncode, output)
    return proc.returncode, output


def show_failure(title, output, log_path, tail):
    """失败时把原话的末几行打到 stdout —— 编排侧不必再开一次 Bash 去看日志。"""
    lines = [ln for ln in (output or "").splitlines() if ln.strip()]
    if tail > 0 and lines:
        shown = lines[-tail:]
        more = f"（末 {len(shown)}/{len(lines)} 行，全文见 {log_path}）"
        print(f"  ↳ {title} 原话{more}：")
        for line in shown:
            print("    " + line)
    else:
        print(f"  ↳ {title} 原话见 {log_path}")


def close_window(w, args, root, cards, bridge_tag):
    """收口一窗。返回 (收据 dict, 失败原话) —— 收据同时落盘到 <arm>/close_receipt.json。

    失败原话由调用方在打完 WINDOW 行之后再打（先结论后原话，扫行的人不用往回翻）。
    """
    log_path = os.path.join(w["arm"], LOG_NAME)
    result = {"generated_by": GENERATED_BY, "window": w["window"],
              "pages": [w["start"], w["end"]], "arm": w["arm"], "ingest": os.path.abspath(root),
              "merge": "SKIPPED", "bridge": "SKIPPED", "rc": 0, "cached": False,
              "steps": [], "log": log_path}
    if not args.force and (why := already_closed(w, root, cards, bridge_tag)):
        # 状态照实报成 PASS/OK（磁盘上就是这个状态），`cached` 说明这一跑没重做
        result.update(merge="PASS", bridge="OK", cached=True, note=why)
        return result, None                 # 已收口的窗不重跑（--force 强制重跑）

    rc, out = run_step([sys.executable, MERGE, w["arm"], "%d-%d" % (w["start"], w["end"]),
                        "--ingest", root], log_path, f"merge {w['window']}")
    result["steps"].append({"step": "merge", "rc": rc})
    if rc != 0:
        result.update(merge="FAIL", rc=rc)
        write_receipt(w, result)
        return result, ("merge_audits.py", out)   # merge 非 PASS 即停：不进桥
    result["merge"] = "PASS"
    ledger = os.path.join(w["arm"], "verify_ledger.json")
    if os.path.isfile(ledger):
        result["verify_ledger_sha256"] = sha256_file(ledger)

    cmd = [sys.executable, BRIDGE, "--ingest", root, "--arm", w["arm"],
           "--pages", "%d-%d" % (w["start"], w["end"])]
    if args.keyword_receipt:
        cmd += ["--keyword-receipt", args.keyword_receipt]
    if args.paired_notes:
        cmd += ["--paired-notes"]
    rc, out = run_step(cmd, log_path, f"bridge {w['window']}")
    result["steps"].append({"step": "bridge", "rc": rc})
    result["bridge"] = BRIDGE_RC.get(rc, "ERROR")
    result["rc"] = rc
    if rc == 0:
        # 下次收口拿它对账：页卡被改过就不算已收口（指纹取不到就不记，等于禁用缓存）
        result["page_cards"] = card_fingerprints(w, root, cards, bridge_tag) or {}
    write_receipt(w, result)
    return result, (("audit_to_pagecards.py", out) if rc != 0 else None)


def write_receipt(w, result):
    path = os.path.join(w["arm"], RECEIPT_NAME)
    payload = dict(result)
    payload["status"] = "passed" if result["rc"] == 0 else "failed"
    payload["closed_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
        f.write("\n")


def run_verify(args, root, log_path):
    cmd = [sys.executable, VERIFY, os.path.join(root, "source_manifest.json"),
           "--stage", "ingest"]
    if args.keyword_receipt:
        cmd += ["--keyword-receipt", args.keyword_receipt]
    if args.emit_visual:
        cmd += ["--emit-visual", args.emit_visual]
    rc, out = run_step(cmd, log_path, "verify_source_manifest")
    if rc != 0:
        show_failure("verify_source_manifest.py", out, log_path, args.tail)
    return rc, out


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ingest", required=True, help="摄取目录（含 source_manifest.json）")
    ap.add_argument("--window", action="append", metavar="ARM:START-END",
                    help="一个页窗：<arm 目录>:<起>-<止>（可重复；:区间 可省，从目录名取）。"
                         "arm 目录名必须是 wNNNN-MMMM 且与显式区间一致；与 --arm-root 互斥")
    ap.add_argument("--arm-root", metavar="DIR",
                    help="自动枚举该目录下的 wNNNN-MMMM 页窗子目录（与 --window 互斥）")
    ap.add_argument("--keyword-receipt", metavar="PATH", help="透传给桥与验证器")
    ap.add_argument("--paired-notes", action="store_true", help="透传给桥（只能加严）")
    ap.add_argument("--verify", action="store_true",
                    help="全部窗过桥后跑一次 verify_source_manifest.py --stage ingest")
    ap.add_argument("--emit-visual", metavar="PATH",
                    help="视觉台账落点，透传给验证器；**必须与 --verify 同用**，否则报参数错误")
    ap.add_argument("--json", metavar="PATH", dest="json_out", help="机器可读汇总收据落点")
    ap.add_argument("--force", action="store_true", help="已收口的窗也重跑")
    ap.add_argument("--tail", type=int, default=20, metavar="N",
                    help="失败时打印被调脚本输出的末 N 行（默认 20；0 = 不打印）。"
                         "控制台**不是**原样透传：全文在 <arm>/close_receipt.log，"
                         "子进程原始 rc 在 close_receipt.json 里")
    args = ap.parse_args()

    root = os.path.abspath(args.ingest)
    mpath = os.path.join(root, "source_manifest.json")
    try:
        # --emit-visual 只有验证器会写：没有 --verify 就是"要了台账却不会生成"，
        # 静默忽略会让调用方以为出件了（Codex 执行审查 · 中#3）
        if args.emit_visual and not args.verify:
            raise UsageError("--emit-visual 只在 --verify 时生效（视觉台账由 "
                             "verify_source_manifest.py 出件）—— 加上 --verify，"
                             "或去掉 --emit-visual")
        if not os.path.isfile(mpath):
            raise UsageError(f"{mpath} 不存在 —— --ingest 给的是摄取目录（含 source_manifest.json）")
        try:
            manifest = load_json(mpath)
        except ValueError as e:
            raise UsageError(f"{mpath} 不是合法 JSON:{e}")
        if not isinstance(manifest, dict):
            raise UsageError(f"{mpath} 顶层不是对象")
        windows = collect_windows(args, manifest)
    except UsageError as e:
        print(f"CLOSE-STOP: {e}")
        return 2

    cards = card_paths(manifest, root)
    tag = bridge_id()
    results, failed = [], 0
    for w in windows:
        result, failure = close_window(w, args, root, cards, tag)
        results.append(result)
        if result["rc"] != 0:
            failed += 1
        print("WINDOW %s merge=%s bridge=%s rc=%d%s"
              % (w["window"][1:], result["merge"], result["bridge"], result["rc"],
                 " cached" if result["cached"] else ""))
        if failure:
            show_failure(failure[0], failure[1], result["log"], args.tail)

    verify = "skipped"
    if args.verify:
        if failed:
            print("verify 跳过：还有窗没过桥，台账必然不完整 —— 先修上面的窗")
        else:
            rc, _ = run_verify(args, root, os.path.join(windows[-1]["arm"], LOG_NAME))
            verify = "PASS" if rc == 0 else "FAIL"
    blocked = blocked_pages([w for w, r in zip(windows, results) if r["rc"] == 0], cards)   # 没收成的窗,盘上是旧卡
    if blocked:
        print("BLOCKED p.%s:有没读清的内容,收窗照过,但写作前总核验(--stage writing)会拦;先看原图核实"
              % ", p.".join(map(str, blocked)))
    print("SUMMARY windows=%d passed=%d failed=%d verify=%s"
          % (len(results), len(results) - failed, failed, verify))

    ok = failed == 0 and verify != "FAIL"
    if args.json_out:
        payload = {"generated_by": GENERATED_BY, "ingest": root,
                   "windows": len(results), "passed": len(results) - failed, "failed": failed,
                   "verify": verify, "status": "passed" if ok else "failed",
                   "closed_at": datetime.datetime.now().isoformat(timespec="seconds"),
                   "window_index": results}
        if parent := os.path.dirname(os.path.abspath(args.json_out)):
            os.makedirs(parent, exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
            f.write("\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
