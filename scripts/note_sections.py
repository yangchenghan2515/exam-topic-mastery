# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""正文节怎么切、版本怎么算、忠实性查过几节。review_tasks 写核对结果,verify_html 数核对过的节,两边共用这一份:
切法或算法不同,核对过的节就对不上。

- 切节与 converter 同口径:「## 正文精读」下(节文件没有 `##`,从头算),`### N.` 起,到下一个 `### N.` 或 `## ` 前;
  不带编号的 `### ` 归上一节;代码围栏里的不算标题。
- 版本 = 去掉全部空白后的 sha256:合并、换行不改变版本,改一个字就变。
- 核对结果(faith、note 两维,旧项目另有 recheck)里的 sections = [{title, version}],readers = 这一节要几个读者。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from lang import T, page_stem
from md_to_fragments import FENCE_RE, HEAD_RE, SEC_BODY, SECTION_HEADS, head_roles, parse_sec_head

# 首行 `### N. 标题 [源锚]` 里的标题。标题以节文件这一行为准:处置代理会改节文件标题,plan 的 title 不跟着改
# (课程 A v2 路线页读 plan 标题,2 节静默显示旧标题)。读标题的工具都调 head_title,不读 plan 的 title。
HEAD_TITLE = re.compile(r"###\s+\d+\.\s*(.*?)\s*(?:\[[^\[\]]*\])?\s*$")


def head_title(text: str) -> str | None:
    """节文件首行的标题(去掉编号和行尾源锚);首行不是「### N. 标题」返回 None。"""
    m = HEAD_TITLE.match(text.lstrip("\n").split("\n", 1)[0])
    return m.group(1) if m else None


def version(text: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", "", text).encode("utf-8")).hexdigest()


def sections(text: str) -> list[dict]:
    """节文件、合并后的 MD、单篇笔记 → [{title, version}],页面顺序。"""
    out: list[list[str]] = []
    cur, fence, in_body = None, "", True
    for ln in text.split("\n"):
        if (m := FENCE_RE.match(ln.strip())):
            if not fence:
                fence = m.group(1)
            elif m.group(1).startswith(fence) and not m.group(2).strip():
                fence = ""
        elif not fence and (h := HEAD_RE.match(ln)):
            in_body, cur = SECTION_HEADS.index(SEC_BODY) in head_roles(h.group(1).strip()), None
        elif not fence and in_body and parse_sec_head(ln):
            cur = []
            out.append(cur)
        if cur is not None:
            cur.append(ln)
    return [{"title": head_title(s[0]), "version": version("\n".join(s))} for s in out]


def critic_dir(md) -> Path:
    """核对结果放哪:从笔记所在目录起往上找两级,第一个有 work/ 的用它的 work/critic/;都没有就放在笔记旁边。"""
    here = Path(os.path.abspath(md)).parent
    root = next((d for d in [here, *here.parents][:3] if (d / "work").is_dir()), here)
    return root / "work" / "critic"


def note_key(md) -> str:
    """整篇核对的结果按笔记相对项目根的路径起名:一批笔记放在同一个目录、或分在 notes/ 与 notes-备考/ 里,都不会互相顶替。"""
    return "-".join(Path(os.path.abspath(md)).relative_to(critic_dir(md).parents[1]).with_suffix("").parts)


def _load(f: Path) -> dict:
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def review_count(md, html, lang) -> dict:
    """成品页有几节查过忠实性 → {total, checked, changed: [标题], unchecked: [标题], open: [标题]}。冷读不算。
    查过 = 同一轮同一维里,版本对得上的不同读者数 ≥ 结果里记的读者数;或者处置后对过账
    (review_summary reconcile 写的 fix/reconciled.json;旧项目是模型复查),而且处置前那一版查过。
    changed(算在 checked 里)= 版本对不上,但同页同名标题的某一版查够过,之后又改了。
    同页:按课程清单的 page(拿成品页文件名去查,与 add_course_nav.py 同一种查法;`<body data-page>` 在出总览之前是长文件名,不能用),
    整篇核对按 note_key。没有 readers 的旧结果当没做过。
    open = 核对报过问题、正文没改也没对过账的,和旧项目里复查说没修好、之后还没改的;整篇核对没有处置记录,正文一处没改就列出来。"""
    crit, stem = critic_dir(md), Path(html).name.replace(T[lang].NOTE_HTML, "") if lang == "zh" else page_stem(html)
    hit = [x for x in _load(crit.parents[1] / "course.json").get("lectures") or [] if os.path.basename(x.get("stem", "")) == stem]
    pages = {note_key(md), hit[0].get("page", stem) if len(hit) == 1 else stem}
    secs = sections(Path(md).read_text(encoding="utf-8"))
    now = {s["version"] for s in secs}
    seen: dict[tuple, tuple[set, int]] = {}
    flagged, rechecks = {}, []
    for dim in ("faith", "recheck", "note"):
        for f in crit.glob(f"*/{dim}/*.json"):
            r = _load(f)
            if not isinstance(r.get("readers"), int):
                continue
            bad = r.get("findings") or any(c.get("fixed") in ("no", "partial", "rejected_wrong") for c in r.get("checks") or [])
            if bad and r["sections"] and all(s["version"] in now for s in r["sections"]):
                flagged.setdefault(dim, {})[r["item"]] = "整篇核对" if dim == "note" else r["sections"][0]["title"]
            if dim == "recheck":
                rechecks.append(r)
                continue
            for s in r["sections"]:
                key = (f.parent, r["page"], s["title"], s["version"])
                got, need = seen.get(key, (set(), 1))
                seen[key] = (got | {r["reader"]}, max(need, r["readers"]))
    for f in crit.glob("*/fix/reconciled.json"):
        try:
            rechecks += json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    enough = [k[1:] for k, (got, need) in seen.items() if len(got) >= need]   # (页, 标题, 版本)
    passed = {k[2] for k in enough}
    # 对账、复查只管处置前后的差别:处置前那一版(base)查过,现在这一版才算查过
    enough += [(r["page"], s["title"], s["version"]) for r in rechecks if r.get("base") in passed for s in r["sections"]]
    names = [s["title"] for s in secs]
    versions = {k[2] for k in enough}
    titles = {k[1] for k in enough if k[0] in pages and names.count(k[1]) == 1}   # 同页重名的认不出是哪一节,只认版本
    rest = [s["title"] for s in secs if s["version"] not in versions]
    unchecked = [x for x in rest if x not in titles]
    return {"total": len(secs), "checked": len(secs) - len(unchecked), "changed": [x for x in rest if x in titles],
            "unchecked": unchecked, "open": sorted({t for dim, x in flagged.items() for k, t in x.items()
                                                    if dim != "faith" or k not in {r["item"] for r in rechecks}})}
