#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""3A 学习规格草稿的机器格式与考试覆盖检查:3A 写完就跑,不等 3C 出页后由 verify 才暴露。

为什么存在:课程 B 3A 自测题返工两轮(第一轮 78 个(考点, 动作)里 17 个没题;第二轮 61 个题号里 27 个
一题对同一考点标了两种动作),返工的 token 约是起草的八成;两门课各自写了一份检查脚本,
EU / M / Q 的行格式也各不相同(spec-first ⑤ 只说「题干 + 目标 ID + 题型标签」)。本脚本把行格式定下来。

行格式(spec-first ②③⑤ 以本段为准;英文规格的句干写 The reader will understand:、The reader may wrongly believe、Question group,
不管项目是哪种语言,两种写法都认):
  EU   行首 `**<EU-id>** 读者将理解：<完整命题>`      (前面可有 `- `,ID 后可有 `·`)
  M    行首 `- **<M-id>**（<EU-id>）读者可能误以为：…`  (括注可省)
       EU / M / Q 的 ID 加粗都可省;句干写在行首而前面没有 ID 的判 FAIL,句干出现在行中的不算定义。
  Q    行首 `- **<Q-id>** · <题型> · tests:G1,G2 · exam:E-XX-01.judge · 题干…`
       tests / exam 与 3C 的 `<!-- q: tests:… exam:… -->` 同一套写法,3C 照抄即可;exam 写 `考点.动作`,
       动作是 verify 的五个词之一;一道题对同一考点只标一种动作(评分点落在哪种动作上就标哪种)。
       题号后紧跟 `·`(或 `｜`)才算题头,别处提到题号不算;题号加粗可省;exam 只在备考版写,非考试题可以不写。
  题组 `- **<Q-id>** · 题组 · <共用题干>`,不写 tests / exam;子题题号 = 题组题号 + 小写字母
       (`Q-U2-L04-1a`),每个子题照 Q 行写,至少 2 道。要同一题干练几种动作就拆成题组。
  每讲 4–6 题按题号数(题组算一道,前缀 = 题号去掉最后一段),超出只警告。

检查(FAIL):一条 EU 都没认出;EU / M 句干行没有 ID;Q 题号重复(含与题组题号重复)、缺 tests、写了 tests: /
exam: 却没给值、exam 写法不合法、同考点两种动作、题组少于 2 道子题、子题没有题组题头、题组题头写了 tests / exam;残留 `<!-- draft -->`;给了 --exam-map 时,(考点, 动作)
不在图谱里或图谱里的(考点, 动作)没有任何一道题。考点范围:--pages 给了就取 assigned_pages 与它相交的考点,
否则取全部(图谱里不写 assigned_pages 时,把全部单元的草稿一起传进来)。口径与 verify_html.py 的考试层一致。

用法:
  check_learning_spec.py work/3A/U2_3A草稿.md [--exam-map output/X_考点图谱.json --pages U2]
  check_learning_spec.py work/3A/U*_3A草稿.md --exam-map output/X_考点图谱.json      # 课程级
退出码 0 = 全过,1 = 有 FAIL,2 = 输入读不到或图谱结构不合格(没有 targets、考点缺 actions、assigned_pages 混写)。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_html import EXAM_ACTIONS  # noqa: E402  与整页 verify 同一份动作词表

LEAD = r"^\s*(?:[-*]\s+)?"
ID = r"(?:\**([A-Za-z][\w.-]*\d)\**\s*[·:：]?\s*)?(?:[（(][^）)]*[）)]\s*)?"   # ID 加粗可省,后面可跟 `·` 与括注
EU_LINE = re.compile(LEAD + ID + r"(?:读者将理解|(?i:The reader will understand))\s*[:：]")
M_LINE = re.compile(LEAD + ID + r"(?:读者可能误以为|(?i:The reader may wrongly believe))")
GROUP = ("题组", "question group")
Q_LINE = re.compile(LEAD + r"\**(Q[-\w]*\d)([a-z]?)\**(?=\s*[·｜|])(.*)")   # 题号后紧跟分隔符才是题头,「Q-1 (e)：…」是引用
KEY = re.compile(r"\b(tests|exam)\s*:\s*([^\s·｜|]*)")   # 值可空:写了键却没给值要报,不能当成没写


def split_ids(v: str) -> list[str]:
    return [x for x in re.split(r"[,，、]", v) if x]


def parse_draft(text: str) -> dict:
    """{eu: [id], m: [id], q: {题号: {tests, exam, line}}, groups: {题组号}, bad: [str]}。"""
    eu, m, q, groups, bad = [], [], {}, set(), []
    for n, line in enumerate(text.splitlines(), 1):
        if (mm := EU_LINE.match(line)):
            (eu.append(mm.group(1)) if mm.group(1) else bad.append(f"第 {n} 行 EU 句干前没有 ID `**<EU-id>**`"))
            continue
        if (mm := M_LINE.match(line)):
            (m.append(mm.group(1)) if mm.group(1) else bad.append(f"第 {n} 行误解句干前没有 ID `**<M-id>**`"))
            continue
        if not (mm := Q_LINE.match(line)):
            continue
        base, suf, rest = mm.groups()
        qid = base + suf
        if next((f.strip().lower() for f in re.split(r"[·｜|]", rest) if f.strip()), "") in GROUP:
            if suf:
                bad.append(f"{qid} 题组题头不能带字母后缀")
            elif base in groups:
                bad.append(f"题组 {base} 写了两次")
            if KEY.search(rest):
                bad.append(f"题组 {base} 的题头写了 tests / exam(只写在子题上)")
            groups.add(base)
            continue
        if qid in q:
            bad.append(f"{qid} 题号重复")
        keys: dict[str, list[str]] = {}
        for k, v in KEY.findall(rest):
            keys.setdefault(k, []).extend(split_ids(v))
            if not split_ids(v):
                bad.append(f"{qid} 写了 {k}: 却没给值")
        q[qid] = {"base": base, "suf": suf, "tests": keys.get("tests", []), "exam": keys.get("exam", []), "line": n}
    bad += [f"{g} 既是题组题头又是单题题号" for g in sorted(groups & set(q))]
    for d, what in ((eu, "EU"), (m, "M")):
        bad += [f"{what} ID 重复:{i}" for i, c in Counter(d).items() if c > 1]
    if not eu:
        bad.append("一条 EU 行都没认出来(行首写 `**<EU-id>** 读者将理解：…`)")
    if "<!-- draft -->" in text:
        bad.append("残留 `<!-- draft -->`")
    return {"eu": eu, "m": m, "q": q, "groups": groups, "bad": bad}


def check_questions(d: dict, pairs: set | None) -> tuple[list[str], set, list[str]]:
    """→ (FAIL 行, 题目覆盖到的 (考点, 动作), 警告行)。pairs = 图谱里的 (考点, 动作);None 表示没给图谱。"""
    bad, got, warn = [], set(), []
    items = Counter()
    for qid, x in d["q"].items():
        if x["suf"]:
            items[x["base"]] += 1
        if not x["tests"]:
            bad.append(f"{qid} 没写 tests:<目标 ID>")
        targets = []
        for tok in x["exam"]:
            tid, _, act = tok.rpartition(".")
            if not tid or act not in EXAM_ACTIONS:
                bad.append(f"{qid} 的 exam:{tok} 不是「考点.动作」(动作取 {sorted(EXAM_ACTIONS)})")
                continue
            if pairs is not None and (tid, act) not in pairs:
                bad.append(f"{qid} 标了图谱里没有的 {tid}.{act}")
            targets.append(tid)
            got.add((tid, act))
        bad += [f"{qid} 对 {t} 标了 {c} 种动作(一题对同一考点只标一种;两种都要练就拆成题组)"
                for t, c in Counter(targets).items() if c > 1]
    bad += [f"题组 {g} 只有 {items[g]} 道带字母后缀的子题(至少 2 道)" for g in sorted(d["groups"]) if items[g] < 2]
    bad += [f"{b}a… 有带字母后缀的子题,却没有「题组」题头" for b in sorted(set(items) - d["groups"])]
    per = Counter(b.rsplit("-", 1)[0] for b in {x["base"] for x in d["q"].values()} | d["groups"])
    warn += [f"{k} 有 {c} 个题号(规格每讲 4–6,题组算一个;多出的在 3C 放进练习)" for k, c in sorted(per.items())
             if not 4 <= c <= 6]
    return bad, got, warn


def map_pairs(path: Path, pages: set[str]) -> dict[tuple, int]:
    """{(考点, 动作): 分值};图谱有 assigned_pages 且给了 --pages 时只取相交的考点。
    图谱结构不合格(没有 targets 数组、考点缺 actions、assigned_pages 一半写一半不写)抛 ValueError,
    不能当成「0 对全覆盖」放行;口径同 verify_html 的考试层。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    targets = data.get("targets") if isinstance(data, dict) else None
    if not isinstance(targets, list) or not targets or not all(isinstance(t, dict) and t.get("id") for t in targets):
        raise ValueError(f"{path} 没有合法的 targets 数组(每条是带 id 的对象)")
    for t in targets:
        acts = t.get("actions")
        if not isinstance(acts, list) or not acts or not all(
                isinstance(a, dict) and a.get("observable_action") in EXAM_ACTIONS for a in acts):
            raise ValueError(f"考点 {t['id']} 没有合法的 actions(非空数组,动作取 {sorted(EXAM_ACTIONS)})")
    if len({bool(t.get("assigned_pages")) for t in targets}) > 1:
        raise ValueError("图谱里 assigned_pages 有的考点写了、有的没写:要么全写,要么全不写")
    return {(t["id"], a["observable_action"]): a.get("marks_total") or 0
            for t in targets if not pages or not t.get("assigned_pages") or set(t["assigned_pages"]) & pages
            for a in t["actions"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("drafts", nargs="+", type=Path)
    ap.add_argument("--exam-map", type=Path, help="<course>_考点图谱.json;给了才查(考点, 动作)覆盖")
    ap.add_argument("--pages", default="", help="逗号分隔的页 / 单元 id,按图谱 assigned_pages 取本次要覆盖的考点")
    a = ap.parse_args(argv)
    try:
        texts = {p: p.read_text(encoding="utf-8") for p in a.drafts}
        need = map_pairs(a.exam_map, set(split_ids(a.pages))) if a.exam_map else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"读不到输入:{e}")
        return 2
    fails, got = 0, set()
    for p, text in texts.items():
        d = parse_draft(text)
        bad, g, warn = check_questions(d, set(need) if need is not None else None)
        bad = d["bad"] + bad
        got |= g
        print(f"{p.name}: EU {len(d['eu'])} · M {len(d['m'])} · 题 {len(d['q'])}(题组 {len(d['groups'])})"
              + (" ✅" if not bad else f" ❌ {len(bad)}"))
        print("".join(f"  FAIL {b}\n" for b in bad) + "".join(f"  WARN {w}\n" for w in warn), end="")
        fails += len(bad)
    if need is not None:
        miss = sorted((k for k in need if k not in got), key=lambda k: -need[k])
        print(f"考试覆盖:{len(need)} 对,已覆盖 {len(need) - len(miss)}" + (f",缺 {len(miss)}" if miss else " ✅"))
        print("".join(f"  FAIL 没有题:{t}.{act}({need[(t, act)]} 分)\n" for t, act in miss), end="")
        fails += len(miss)
    return 1 if fails else 0


def _selftest() -> None:
    good = "\n".join([
        "**U2-L04-1** 读者将理解：水的沸点随气压变化。",
        "- **M-U2-1**（U2-L04-1）读者可能误以为：沸点是固定的。",
        "- **Q-U2-L04-1** · 题组 · 共用题干",
        "- **Q-U2-L04-1a** · 计算 · tests:G1 · exam:E-IH-01.calculate · 算 q",
        "- **Q-U2-L04-1b** · 判断 · tests:G1 · exam:E-IH-01.judge · 判断",
        "- Q-U2-L04-2 · 解释 · tests:G2 · 无考点的题",
    ])
    d = parse_draft(good)
    assert d["eu"] == ["U2-L04-1"] and d["m"] == ["M-U2-1"] and d["groups"] == {"Q-U2-L04-1"}, d
    pairs = {("E-IH-01", "calculate"), ("E-IH-01", "judge")}
    bad, got, _ = check_questions(d, pairs)
    assert not d["bad"] and not bad and got == pairs, (d["bad"], bad, got)
    worse = "\n".join([
        "读者将理解：没有 ID 的 EU。",
        "- **Q-U2-L04-1a** · tests:G1 · exam:E-IH-01.calculate,E-IH-01.judge · 两种动作",
        "- **Q-U2-L04-2** · exam:E-IH-01:judge · 冒号写法、缺 tests",
        "- **Q-U2-L04-3** · 题组 · 只有一道子题",
        "- **Q-U2-L04-3a** · tests:G1 · exam:E-XX-09.derive · 图谱外",
        "<!-- draft -->",
    ])
    assert any("一条 EU 行都没认出来" in x for x in parse_draft("- Q-1 · tests:G1 · 题")["bad"])
    d = parse_draft(worse)
    bad, got, _ = check_questions(d, pairs)
    msgs = " | ".join(d["bad"] + bad)
    for frag in ("EU 句干前没有 ID", "残留", "标了 2 种动作", "不是「考点.动作」", "没写 tests",
                 "题组 Q-U2-L04-3 只有 1", "Q-U2-L04-1a… 有带字母后缀的子题", "图谱里没有的 E-XX-09.derive"):
        assert frag in msgs, (frag, msgs)
    # 写了键却没给值、题组头带 tests、题组号与单题号相同(Codex P1-02、P2-01、P2-02)
    d = parse_draft("**U2-EU1** 读者将理解：甲。\n- Q-U2-1 · tests:G1 · exam: · 题\n"
                    "- Q-U2-2 · 题组 · tests:G1 · 共用\n- Q-U2-2 · tests:G1 · 同号单题")
    msgs = " | ".join(d["bad"])
    for frag in ("Q-U2-1 写了 exam: 却没给值", "题组 Q-U2-2 的题头写了 tests / exam", "Q-U2-2 既是题组题头又是单题题号"):
        assert frag in msgs, (frag, msgs)
    # 图谱结构不合格不能当「0 对全覆盖」(Codex P1-01、P2-04、P2-08)
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        for bad_map in ({"targets": [{"id": "E1"}]}, {"targets": [{"id": "E1", "actions": []}]}, [], {"targets": [3]},
                        {"targets": [{"id": "E1", "actions": [{"observable_action": "judge"}], "assigned_pages": ["U1"]},
                                     {"id": "E2", "actions": [{"observable_action": "judge"}]}]}):
            f = Path(t) / "m.json"
            f.write_text(json.dumps(bad_map), encoding="utf-8")
            try:
                map_pairs(f, set())
            except ValueError:
                continue
            raise AssertionError(f"图谱该被拒:{bad_map}")
    print("check_learning_spec selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        _selftest()
    else:
        sys.exit(main())
