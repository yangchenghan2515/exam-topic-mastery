#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""确定性合并:把逐节草稿按模块计划拼成一份 `<unit>_学习笔记.md`。

**为什么必须是脚本**:让主 agent 重新读完全部 section 再"重新生成"完整 MD,等于把
整份模块正文搬回主上下文,而且模型每读一遍就会顺手再总结一遍(实测第 4 步手写 HTML
丢 15–23%)。合并是纯搬运,搬运交给脚本 —— 它只会拼接、查重、查缺,**不会改写一个字**。

用法:
    assemble_note.py <plan.json> [-o <unit>_学习笔记.md] [--check] [--allow-slot-miss "<理由>"]
    assemble_note.py --selftest

计划文件(路径相对 plan.json 解析):
    {"schema_version": 1, "unit": "U3", "output": "U3_学习笔记.md",
     "sections": [{"id": "front", "file": "sections/00-front.md", "role": "preamble"},
                  {"id": "s1", "title": "线性高斯模型", "file": "sections/s1.md"}]}

硬失败:计划 schema 无效 · 缺节 / 文件读不到 / 空节 · section id 重复 · 标题重复 ·
留着未完成标记(TODO / TBD / FIXME / `<!-- draft -->`) · 正文节没过 slot_check(必备成分 / 视觉载体 / 可见文本)。
警告(不拦合并):plan 的 title 与节文件首行的标题不一致。标题以节文件首行为准,plan 的 title 已过时。

必备成分闸(审核 B-3):plan 里带 `tier` 或 `unit_type` 的节(3C 写作计划的正文节)逐节过
`slot_check.check_files(converter=False)`(必备成分、视觉载体、可见文本),有缺项就不合并。
以前 slot_check 只在 writing_tasks 里、且只查任务书声明了 outputs 的节,Agent 子代理写作路径与
无声明任务书都不经过它,删掉「变体」「常见错误」整页照样出。
合并是出页的必经环节,所以在这里再核一次。读 plan / 视觉台账 / 源集合抛异常 = 该节失败(与
writing_tasks.slot_failures 同口径)。课程模式的 plan(raw/drafts/<LNN>/plan.json)没有这两个字段,
打印一行「slot_check 未跑」照常合并。确需放行用 `--allow-slot-miss "<理由>"`:照样打印缺项和理由,继续合并。

合并写盘后自动跑一次引语核对(body_quote_check):打印命中数和源里找不到的英文引语。只供人裁决,不影响退出码,
因为真实单元里误报常见。源集合或比对池找不到时打印一行说明。
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import body_quote_check  # noqa: E402  同目录:英文引语回源核对
import slot_check  # noqa: E402  同目录:正文节必备成分的机械检查
from lang import T, LangError, declared, of_project  # noqa: E402

SCHEMA_VERSIONS = (1, 2)   # 2 = 带 mechanism / terms / apply 字段的新计划(templates/plan_fields.md),合并时两版一样
# 节标题:用于「两份稿写了同一节」的查重(计划里可以不写 title,那时只能从正文认)
HEAD_RE = re.compile(r"^#{2,4}\s+(.+?)\s*$", re.M)


def norm(s):
    return re.sub(r"\s+", "", s or "").lower()


def slot_gate(plan_path, secs, root, allow=None):
    """正文节逐节过 slot_check;返回 True = 可以合并(全过、或带理由放行、或 plan 没有正文节)。"""
    body = [s for s in secs if isinstance(s, dict) and ("tier" in s or "unit_type" in s)]
    if not body:
        print("slot_check 未跑:plan 无 tier 节(课程模式等非 3C 计划)")
        return True
    plan, miss = Path(plan_path), {}
    for s in body:
        try:
            if s.get("unit_type") not in slot_check.SLOTS:
                m = [f"unit_type={s.get('unit_type')!r} 不在 {sorted(slot_check.SLOTS)} 内 —— 必备成分没法判"]
            else:
                (m,) = slot_check.check_files(plan, [Path(root) / s["file"]], converter=False).values()
        except Exception as e:   # noqa: BLE001  fail-closed:查不了就是没过
            m = [f"slot_check 读 plan/视觉台账/源集合失败:{type(e).__name__}: {e}"]
        if m:
            miss[s.get("id")] = m
    try:                                   # 逐节查不出两节各嵌一遍同一份图文件(2026-12-27:课程 A 5 处、课程 D 5 处)
        files = [(str(s.get("id")), Path(root) / str(s["file"])) for s in secs if isinstance(s, dict) and s.get("file")]
        for sid, m in slot_check.twice_embedded([x for x in files if x[1].is_file()], Path(root)).items():
            miss.setdefault(sid, []).extend(m)
    except Exception as e:   # noqa: BLE001  fail-closed
        miss.setdefault("整个单元", []).append(f"查重复嵌图失败:{type(e).__name__}: {e}")
    try:
        if (note := slot_check.unchecked_note(plan)):
            print(f"  ({note})")
    except Exception as e:   # noqa: BLE001  上面逐节已按失败记过
        print(f"  (源集合读不了:{e})")
    if not miss:
        print(f"slot_check ✅ {len(body)} 个正文节全过")
        return True
    for sid, m in miss.items():
        print(f"  ✗ slot_check {sid}:" + "".join(f"\n      - {x}" for x in m))
    if allow:
        print(f"  ⚠ --allow-slot-miss 放行 {len(miss)} 节:{allow}")
        return True
    print(f"结论:{len(miss)} 个正文节没过 slot_check,不产出合并结果 —— 补齐后重跑;"
          f"确需放行加 --allow-slot-miss \"<理由>\"")
    return False


def quote_report(plan_path, secs):
    """逐节引语核对。源集合与 slot_check 同口径(project_file),比对池由 body_quote_check 从源集合推出来。"""
    plan = Path(plan_path)
    try:
        source_set = slot_check.project_file(plan, "_source_set.json")
        if not source_set.is_file():
            print(f"引语核对没跑:找不到源集合 {source_set}")
            return
        ingest, texts, other = body_quote_check.source_set_pool(source_set)
        body_quote_check.check([str(plan.parent / s["file"]) for s in secs], ingest, 3, texts, other)
    except (Exception, LangError) as e:   # noqa: BLE001  合并已经写盘,这一步出什么错都不改退出码(LangError 是 SystemExit)
        print(f"引语核对没跑:{type(e).__name__}: {e}")


def assemble(plan_path, out_path=None, check=False, allow_slot_miss=None):
    errors = []
    try:
        plan = json.loads(open(plan_path, encoding="utf-8").read())
    except (OSError, ValueError) as e:
        print(f"⛔ 计划读不到或不是合法 JSON:{e}", file=sys.stderr)
        return 1
    lang = of_project(plan_path) or "zh"
    if plan.get("schema_version") not in SCHEMA_VERSIONS:
        errors.append(f"计划的 schema_version={plan.get('schema_version')!r} 无效(认 {SCHEMA_VERSIONS})")
    secs = plan.get("sections")
    if not isinstance(secs, list) or not secs:
        errors.append("计划的 `sections` 必须是非空数组 —— 没有节序就没有确定的拼装顺序")
        secs = []

    root = os.path.dirname(os.path.abspath(plan_path))
    seen_id, seen_title, seen_file, parts = {}, {}, {}, []
    for i, s in enumerate(secs, 1):
        if not isinstance(s, dict):
            errors.append(f"第 {i} 节不是对象:{s!r}")
            continue
        sid, rel = s.get("id"), s.get("file")
        if not sid:
            errors.append(f"第 {i} 节没有 `id`")
        elif sid in seen_id:
            errors.append(f"section id 重复:{sid!r}(第 {seen_id[sid]} 节与第 {i} 节)—— "
                          f"id 是节的身份,重复会让缺节检查失效")
        else:
            seen_id[sid] = i
        title = s.get("title")
        if title:
            if norm(title) in seen_title:
                errors.append(f"节标题重复:{title!r}(第 {seen_title[norm(title)]} 节与第 {i} 节)"
                              f" —— 两节同名多半是并行 writer 写重了")
            else:
                seen_title[norm(title)] = i
        if not rel:
            errors.append(f"第 {i} 节({sid})没有 `file`")
            continue
        path = os.path.join(root, rel)
        # 路径约束:计划文件写错一个路径就静默把别处的文本当正文拼进来
        # (空/未完成检查对任意文本文件都成立,拦不住)
        if os.path.isabs(rel) or not os.path.realpath(path).startswith(
                os.path.realpath(root) + os.sep):
            errors.append(f"第 {i} 节({sid})的 file 逃出了计划所在目录:{rel!r} —— "
                          f"只许计划目录内的相对路径")
            continue
        if not os.path.exists(path):
            errors.append(f"缺节:{sid} 的 {rel} 不存在 —— 缺一节就整份不拼,别产出半份笔记")
            continue
        real = os.path.realpath(path)
        if real in seen_file:
            errors.append(f"同一个文件被列了两次:{rel}(第 {seen_file[real]} 节与第 {i} 节)"
                          f" —— 计划里重复列节会把同一段正文搬两遍")
            continue
        seen_file[real] = i
        try:
            text = open(path, encoding="utf-8").read()
        except (OSError, UnicodeDecodeError) as e:
            errors.append(f"第 {i} 节({sid})的 {rel} 读不了:{e}")
            continue
        if not text.strip():
            errors.append(f"空节:{sid} 的 {rel} 没有内容")
            continue
        if (m := T[lang].UNFINISHED_RE.search(text)):
            errors.append(f"未完成的节:{sid} 里还留着 {m.group(0)!r} —— 写完再合并")
            continue
        if title and (ft := slot_check.head_title(text)) and norm(ft) != norm(title):
            print(f"  ⚠ 标题漂移:{sid} plan 写「{title}」,节文件首行是「{ft}」—— 标题以节文件首行为准,"
                  f"读标题的工具取节文件首行;plan 的 title 已过时")
        # 计划里没写 title 时,从正文的首个 `##`/`###` 标题认 —— 否则「两个并行 writer
        # 写重了」这条闸只要计划里省掉 title 就整个不跑
        if not title and (hm := HEAD_RE.search(text)):
            key = norm(hm.group(1))
            if key in seen_title:
                errors.append(f"节标题重复:{hm.group(1)!r}(第 {seen_title[key]} 节与第 {i} 节)"
                              f" —— 两节同名多半是并行 writer 写重了")
                continue
            seen_title[key] = i
        parts.append((sid, text.rstrip() + "\n"))

    if errors:
        for e in errors:
            print(f"  ✗ {e}")
        print("结论:硬失败,不产出合并结果")
        return 1
    if not slot_gate(plan_path, secs, root, allow_slot_miss):
        return 1

    merged = "\n".join(t for _, t in parts)
    # 搬运的自检:每一节的正文都必须原样出现在结果里(不总结、不改写、不去重)
    for sid, t in parts:
        assert t.rstrip() in merged, sid
    if lang != "zh" and declared(merged) is None:          # 合并后的 MD 常被单独拿走,第一行写明语言
        merged = f"<!-- lang: {lang} -->\n{merged}"
    rel_out = plan.get("output") or f"{plan.get('unit', 'module')}{T[lang].NOTE_MD}"
    if not out_path and (os.path.isabs(rel_out) or not os.path.realpath(
            os.path.join(root, rel_out)).startswith(os.path.realpath(root) + os.sep)):
        print(f"  ✗ 计划的 output 逃出了计划所在目录:{rel_out!r}")
        return 1
    out = out_path or os.path.join(root, rel_out)
    print(f"合并 {len(parts)} 节 · {len(merged)} 字符 → {out}"
          + ("(--check,未写盘)" if check else ""))
    for sid, t in parts:
        print(f"    {sid}({len(t)} 字符)")
    if not check:
        open(out, "w", encoding="utf-8").write(merged)
        quote_report(plan_path, secs)
    return 0


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        def plan(secs, name="plan.json"):
            p = os.path.join(d, name)
            open(p, "w", encoding="utf-8").write(json.dumps(
                {"schema_version": 1, "unit": "U9", "output": "out.md", "sections": secs}))
            return p
        def sec(fn, text):
            open(os.path.join(d, fn), "w", encoding="utf-8").write(text)
            return fn
        a = sec("a.md", "# 头\n> 来源:测试\n")
        b = sec("b.md", "### 1. 甲 [p.1]\n正文甲。〔p.1〕\n")
        c = sec("c.md", "### 2. 乙 [p.2]\n正文乙。〔p.2〕\n")
        ok = plan([{"id": "front", "file": a}, {"id": "s1", "title": "甲", "file": b},
                   {"id": "s2", "title": "乙", "file": c}])
        assert assemble(ok) == 0
        got = open(os.path.join(d, "out.md"), encoding="utf-8").read()
        # 顺序确定 + 内容原样(不二次总结)
        assert got.index("正文甲") < got.index("正文乙")
        assert "正文甲。〔p.1〕" in got and "正文乙。〔p.2〕" in got
        assert got == "# 头\n> 来源:测试\n\n### 1. 甲 [p.1]\n正文甲。〔p.1〕\n\n### 2. 乙 [p.2]\n正文乙。〔p.2〕\n"
        assert assemble(plan([{"id": "s1", "file": b}, {"id": "s1", "file": c}])) == 1   # id 重复
        assert assemble(plan([{"id": "s1", "title": "甲", "file": b},
                              {"id": "s2", "title": " 甲 ", "file": c}])) == 1           # 标题重复
        assert assemble(plan([{"id": "s1", "file": "missing.md"}])) == 1                 # 缺节
        d1 = sec("d.md", "### 3. 丙\nTODO: 补推导\n")
        assert assemble(plan([{"id": "s3", "file": d1}])) == 1                           # 未完成
        e1 = sec("e.md", "   \n")
        assert assemble(plan([{"id": "s4", "file": e1}])) == 1                           # 空节
        # 必备成分闸(B-3):mechanism T1 要「停想」「边界条件」
        head = "### 1. 机制甲\n<!-- unit: mechanism tier:T1 goal:G1 -->\n> **一行要点**:甲。\n"
        tail = "\n你现在应该能:说出甲。\n"
        full = sec("m.md", head + "停一下,想一想为什么。适用范围:只在线性时成立。" + tail)
        thin = sec("t.md", head + "正文只讲了结论。" + tail)
        entry = {"unit_type": "mechanism", "tier": "T1"}
        assert assemble(plan([{"id": "s1", "file": full, **entry}])) == 0
        assert assemble(plan([{"id": "s1", "file": thin, **entry}]), check=True) == 1   # --check 同样拦
        assert assemble(plan([{"id": "s1", "file": thin, **entry}]), allow_slot_miss="测试放行") == 0
        assert assemble(plan([{"id": "s1", "file": full, "tier": "T1"}])) == 1          # 缺 unit_type 没法判
        bad_ledger = plan([{"id": "s1", "file": full, **entry, "visuals": ["V1"]}])     # 有 visual 却无台账
        assert assemble(bad_ledger) == 1
    print("selftest ✅")
    return 0


def main():
    ap = argparse.ArgumentParser(description="按模块计划确定性合并逐节草稿")
    ap.add_argument("plan", nargs="?", help="模块计划 JSON")
    ap.add_argument("-o", "--out", help="输出 MD 路径(默认取计划里的 output)")
    ap.add_argument("--check", action="store_true", help="只查不写")
    ap.add_argument("--allow-slot-miss", metavar="理由",
                    help="正文节必备成分没写齐也合并(打印缺项与理由)。理由必填")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.plan:
        ap.error("缺少 plan")
    if args.allow_slot_miss is not None and not args.allow_slot_miss.strip():
        ap.error("--allow-slot-miss 的理由不能为空")
    return assemble(args.plan, args.out, args.check, args.allow_slot_miss)


if __name__ == "__main__":
    sys.exit(main())
