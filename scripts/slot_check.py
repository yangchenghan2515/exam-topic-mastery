#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""正文节必备成分的机械检查:按 plan 里的单元型 × tier × 是否考点节,核每节该有的成分在不在。

为什么:2026-10-19 课程 E 实测,effort 从 medium 提到 high / xhigh 都不能保证 exam 最小学习闭环的
「真题型变体 / 常见错误」写齐(U5 s08、s09 三档都缺),冷读与 verify_html 也查不到——前者只看读不读得下去,
后者只查考点有没有映射。所以由本脚本按标记词逐节核;writer 过了它才许删 `<!-- draft -->`,
writing_tasks.py 在任务结束后再核一遍,不过就把该节打回 draft 并记 incomplete。

判据是**标记词出现与否**(写法约定见 templates/writer_spec_digest.md「G. 必备成分标记词」),
不判写得好不好;槽位没有源支撑时按 granularity「槽位不得反向扩张内容」留空,并在节内写一行
`<!-- slot-skip: <成分> <理由> -->` 显式豁免(理由必填)。

视觉载体也查:plan 分给该节的每个 visual id,按视觉台账的 action 核载体——embedded 要用源图两行合同
(`<!-- visual: id … -->` 紧贴 `![…](figures/…)`,also 认领也算),redrawn 要落在
`<figure class="diagram" data-visual-id="id">`;载体放反或缺席都算缺。以前要到整页 verify 才硬失败
(课程 A 3C 首轮 128 节里 13 处)。台账默认取 `<项目根>/<plan 的 unit>_视觉台账.json`
(项目根 = plan 所在目录往上两级,与 section_packet 同口径),`--visual-ledger` 可改。

标题源锚(只查正文节):标题行里每一处页码都要写成「<源 id> p.N」,源 id 登记过,页码不超过该源的页数,见 head_anchor_check。
有没有锚由 verify_html 管。源集合取 `<项目根>/<unit>_source_set.json`,`--source-set` 可改;
找不到时标题源锚和下面的页码上界都不查,命令行、assemble_note、writing_tasks 收据写明没查。

可见文本三条闸(正文节与辅助节都查,辅助节 = plan 里没有 unit_type 的前言、易错点、自测、练习、待查清单):
页码超出本单元源核 PDF 的最大页数(〔补充源:…〕里的不算;正文节标题行不看,它由标题源锚按各源自己的页数查);lang.py 的 SPEC_JARGON;
本 plan 的正文节 id(如 s06)。辅助节不查成分与载体,converter 照跑。
T2 正文节另查 lang.py 的 T2_BANNED(很简单、显而易见……),只看正文节;代码围栏里的不查,整页 verify 会查。
通则(课程 B 3C,2026-10-26):整页 verify 的硬失败规则,凡能单节判的,这里也判一次,并覆盖辅助节;
新增 verify 规则时同时问一句「单节能不能判」。以前这些要等整页 verify 才暴露,编排者手修后重建一轮。
能共用的判据直接从 verify_html、lang.py 导入,不在这里另抄一份:渲染残留(--converter)调的就是 verify_html.latex_residue。
用法:
  slot_check.py --plan modules/U3/plan.json --sections s13,s14 [--converter] [--visual-ledger X.json]
  slot_check.py --plan … --files modules/U3/sections/s13.md …            # 按文件找 plan 条目
退出码:0 全过;1 有节缺成分;2 参数错误,或 --files 里有文件在 plan 里对不上(列为「不在 plan 里」,不静默跳过;2026-10-27 起)。--converter 另把每节单独包一层跑 md_to_fragments(逐节自检)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOT_IN_PLAN = "不在 plan 里"   # check_files 对不上 plan 的文件给这个前缀;CLI 见到就 rc=2,writing_tasks 收尾记 incomplete
sys.path.insert(0, str(HERE))
from lang import T, DECL_RE, LangError, hits, mismatch, of_project  # noqa: E402  与整页 verify 同一份词表和正则
from verify_html import RESIDUE_FIX, cites, latex_residue  # noqa: E402
from note_sections import head_title  # noqa: E402,F401  assemble_note 从这里取
from section_packet import SAME_LOOK, PlanError, anchor_pages, anchor_spans, same_look  # noqa: E402  标题页码和核对取证同一套解析

# (单元型, tier) → [(成分, 至少几次)]。成分的标记词在 lang.py 的 MARK。tier 逐级累加(T1 含 T0 的要求)。appendix 不查槽位。
SLOTS = {
    "concept": {"T0": [], "T1": [("误解卡", 1)], "T2": [("误解卡", 2), ("日常义", 1), ("停想", 2)]},
    "mechanism": {"T0": [], "T1": [("停想", 1), ("边界条件", 1)], "T2": [("停想", 1), ("边界条件", 1), ("例题", 1)]},
    "procedure": {"T0": [("分步", 1)], "T1": [("分步", 1), ("具名策略框", 1)],
                  "T2": [("分步", 1), ("具名策略框", 1), ("真题型变体", 2)]},
    "example": {"T0": [("例题", 1), ("怎么想", 1), ("结果合理吗", 1)],
                "T1": [("例题", 1), ("怎么想", 1), ("结果合理吗", 1), ("fading", 1)],
                "T2": [("例题", 1), ("怎么想", 1), ("结果合理吗", 1), ("fading", 1)]},
    "survey": {"T0": [("对比表", 1)], "T1": [("对比表", 1)], "T2": [("对比表", 1)]},
}
# 考点节(plan 的 tests 非空)的 exam 最小学习闭环:考点依赖的推导 / 例题 / 常见错误 / 真题型变体
EXAM = {"concept": [("常见错误", 1)], "survey": [("常见错误", 1)],
        "mechanism": [("例题", 1), ("常见错误", 1), ("真题型变体", 1)],
        "procedure": [("例题", 1), ("常见错误", 1), ("真题型变体", 1)],
        "example": [("例题", 1), ("常见错误", 1), ("真题型变体", 1)]}
SKIP = re.compile(r"<!--\s*slot-skip:\s*(\S+)\s+(\S.*?)\s*-->")
# 载体:源图 = visual 注释(主 id + also);概念图 = figure.diagram 上的 data-visual-id(属性顺序不限)
VIS_NOTE = re.compile(r"^\s*<!--\s*visual:\s*(\S+?)\s*(?:also:\s*(.*?)\s*)?(?:source:.*?)?-->\s*$", re.M)
DIAGRAM = re.compile(r'<figure\b(?=[^>]*\bclass="[^"]*\bdiagram\b)[^>]*?\bdata-visual-id="([^"]+)"')


# 录像时间前面紧挨着的词当作源 id
HEAD_STAMP = re.compile(r"(?<![A-Za-z0-9_:.\-])([A-Za-z0-9][\w.\-]*)\s+\[?\d{1,2}:\d{2}:\d{2}")


def head_anchor_check(text: str, pages: dict, lang: str) -> list[str]:
    """标题行里的每一处页码,核对时都要取得到。pages = {源 id: 页数}。
    取证(review_tasks.evidence)用 anchor_pages 从标题行取页,取不到的不算缺失、也没有提示;
    所以把它取得到的片段去掉,标题行里还剩页码写法就判缺。只有章节号或时间戳的,页码这一关不管。"""
    head = visible(next((x for x in text.splitlines() if re.match(r"###\s+\d+\.", x)), ""))
    try:
        cited = anchor_pages(head)
    except PlanError as e:
        return [f"标题源锚的页码写错了:{e}"]
    rest = head
    for *_, i, j in reversed(anchor_spans(head)):
        rest = rest[:i] + " " + rest[j:]
    top = {}
    for sid, n in cited:
        top[sid] = max(n, top.get(sid, 0))
    miss = []
    if (bare := [m.group().strip() for m in T[lang].PAGE_NUM_RE.finditer(rest)]):
        miss.append(f"标题行里的页码 {bare} 前面没有紧挨着源 id —— 写成 [<源 id> p.8–10],小写 p.;"
                    "同一个源的几处用逗号接(p.7–8, p.11),换源用「·」隔开、重写源 id")
    if (unknown := sorted(({*top, *HEAD_STAMP.findall(head)}) - {*pages})):
        miss.append(f"标题源锚里的源 id {unknown} 没登记在源集合里 —— 照抄源集合的 source_id")
    if (nopage := sorted(s for s in top if s in pages and type(pages[s]) is not int)):
        miss.append(f"标题源锚按页引了没有页数的源 {nopage} —— 转录稿写时间戳(<源 id> 00:21:49–00:23:02);PDF 就在源集合里补上 pages")
    if (over := [f"{s} p.{n}(共 {pages[s]} 页)" for s, n in sorted(top.items()) if type(pages.get(s)) is int and n > pages[s]]):
        miss.append(f"标题源锚的页码超出该源:{over}")
    return miss


def required(entry: dict) -> list[tuple[str, int]]:
    ut, tier = entry.get("unit_type"), entry.get("tier")
    if tier == "appendix" or ut not in SLOTS:
        return []
    need = dict(SLOTS[ut].get(tier, SLOTS[ut]["T0"]))
    if entry.get("tests"):
        for k, n in EXAM.get(ut, []):
            need[k] = max(need.get(k, 0), n)
    return sorted(need.items())


def check_text(entry: dict, text: str, lang: str) -> list[str]:
    """返回缺失清单(空 = 过)。只查结构与成分,不查 draft(writer 在删 draft 之前跑它)。"""
    t, miss = T[lang], []
    lines = text.lstrip("\n").splitlines()
    if not lines or not re.match(r"### \d+\. \S", lines[0]):
        miss.append("首行不是「### N. 标题」")
    head = "\n".join(lines[:4])
    if not re.search(r"<!--\s*unit:.*\bgoal:\S", head):
        miss.append("标题下缺 `<!-- unit: … goal:… -->`(plan 里本节 goal 为空时写 goal:none,不留空也不省略)")
    if entry.get("tests") and not re.search(r"<!--\s*unit:.*\bexam:(?!none\b)\S", head):
        miss.append("考点节的 unit 注释缺 exam:(照抄 plan 的 tests;考点节不能写 exam:none)")
    if not re.search(r"^>\s*(\*\*一行要点\*\*)?", "\n".join(lines[1:5]), re.M):
        miss.append("缺一行要点")
    if not t.CLOSING_RE.search(text):
        miss.append(f"缺收尾行「{t.CLOSING}」")
    # T2 与否看 unit 注释,和 verify_html 同口径
    if re.search(r"<!--\s*unit:.*\btier:T2\b", head) and (hit := hits(t.T2_BANNED, visible(text), lang)):
        miss.append(f"T2 节出现禁用语 {hit} —— 把卡住归因为读者笨;直接说结论,删掉这个评价")
    skipped = {}
    for name, why in SKIP.findall(text):
        skipped[name] = why
    body = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    for name, n in required(entry):
        if name in skipped:
            continue
        got = len(re.findall(t.MARK[name], body, re.M))
        if got < n:
            miss.append(f"缺「{name}」(要 ≥{n},找到 {got};标记词 /{t.MARK[name]}/)")
    return miss


def carrier_check(entry: dict, text: str, ledger: dict[str, str] | None) -> list[str]:
    """plan 分给该节的 visual 逐个对台账 action 核载体;ledger=None 表示找不到台账。"""
    vids = entry.get("visuals") or []
    if not vids:
        return []
    if ledger is None:
        return ["plan 给这节分了 visual,却找不到视觉台账 —— 用 --visual-ledger 指定"]
    emb, red = set(), set(DIAGRAM.findall(text))
    for vid, also in VIS_NOTE.findall(text):
        emb.add(vid)
        emb.update(x.strip() for x in also.split(",") if x.strip())
    miss = []
    for v in vids:
        act = ledger.get(v)
        if act == "embedded" and (v in red or v not in emb):
            miss.append(f"视觉 {v} 台账是 embedded,正文" + ("画成了 figure.diagram" if v in red else "里没有")
                        + " —— 写源图两行合同 `<!-- visual: id source: … -->` + `![图注](figures/…)`")
        elif act == "redrawn" and (v in emb or v not in red):
            miss.append(f"视觉 {v} 台账是 redrawn,正文" + ("嵌了原图(visual 注释)" if v in emb else "里没有")
                        + f' —— 写 `<figure class="diagram" data-visual-id="{v}"><svg …>`,前面不写 visual 注释')
        elif act is None:
            miss.append(f"视觉 {v} 不在视觉台账里")
    return miss


def also_check(text: str, rows: dict[str, dict], module_dir: Path) -> list[str]:
    """跨页认领(讲义与课件的同一张图、课件后几页又放一次)逐页核两样:图注写出那一页;那一页被认领的图里至少有一张和主图
    外观对得上(同页的子图、重复登记跟着它走)。认错了不会自己报错:被认领的图从页面上消失,台账照样算到场。
    同源页的 also、台账去重并掉的(dropped)不在这里查。"""
    miss = []
    for m in VIS_NOTE.finditer(text):
        vid, line = m.group(1), text[m.end():].lstrip("\n").split("\n", 1)[0]
        pages: dict[str, list[str]] = {}
        for a in (x.strip() for x in (m.group(2) or "").split(",")):
            r = rows.get(a) or {}
            if r.get("action") == "embedded" and r.get("source") != (rows.get(vid) or {}).get("source"):
                pages.setdefault(str(r.get("source") or ""), []).append(a)
        img = re.search(r"\]\(([^)\s]+)\)", line)
        main = module_dir / (img.group(1) if img else f"figures/{vid}.png")
        for src, ids in pages.items():
            if not cites(line, src):
                miss.append(f"视觉 {vid} 用 also 认领了 {src} 的 {ids},图注没写这一页 —— 〔图源〕里补上「{src}」")
            got = [s for a in ids if (s := same_look(main, module_dir / "figures" / f"{a}.png")) is not None]
            if not got or max(got) < SAME_LOOK:
                miss.append(f"视觉 {vid} 用 also 认领了 {src} 的 {ids},"
                            + (f"外观对不上(最高 {max(got):.2f},要 ≥ {SAME_LOOK})" if got else "图片读不了,没法比外观")
                            + " —— 先核 id;本节还有更像它的图,就并到那一张;图多了标题、图例或手写而对不上的,不合并,"
                              "照旧各写两行合同、收进折叠块")
    return miss


def twice_embedded(files: list[tuple[str, Path]], module_dir: Path) -> dict[str, list[str]]:
    """整个单元里同一份图文件嵌了两次的;{后一处的节 id: 说明}。files = [(节 id, 节文件)]。"""
    seen, miss = {}, {}
    for sid, f in files:
        for m in re.finditer(VIS_NOTE.pattern + r"\n+!\[.*\]\(([^)\s]+)\)", f.read_text(encoding="utf-8"), re.M):
            p = module_dir / m.group(3)               # 图片路径相对模块目录(合并后的 MD 在那里)
            if not p.is_file():
                continue                               # 缺图由 converter 停机
            old = seen.setdefault(hashlib.sha256(p.read_bytes()).hexdigest(), (sid, m.group(1)))
            if old != (sid, m.group(1)):
                miss.setdefault(sid, []).append(
                    f"图 {m.group(1)} 和 {old[0]} 节的 {old[1]} 是同一份文件 —— 同一张图:只嵌一处,另一处用文字指过去,id 用 also 并进去"
                    "(要先在 plan 里分给同一节);同一页的两张不同的图:在 figure_crops.json 各写各的框,重跑 stage_figures.py")
    return miss


def project_file(plan: Path, suffix: str) -> Path:
    """<项目根>/<plan 的 unit><suffix>;项目根 = plan 所在目录往上两级。
    单元拆页时页 plan 的 unit 是页名(U1a):没有页自己的文件(如 U1a_source_set.json)就用所在单元(模块目录名)的那份。
    不回退的话页码上界闸会因找不到源集合静默不跑(2026-11-08 Fable 审查 R-1)。"""
    unit = json.loads(plan.read_text(encoding="utf-8")).get("unit") or plan.parent.name
    root, module = plan.resolve().parent.parent.parent, plan.resolve().parent.name
    own = root / f"{unit}{suffix}"
    return own if own.exists() or unit == module else root / f"{module}{suffix}"


def load_object(path: Path) -> dict:
    """读 JSON 对象;`null`、数组等非对象抛 ValueError(writing_tasks 接住记 incomplete,不崩成 AttributeError,Codex F3)。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} 不是 JSON 对象")
    return data


def load_ledger(plan: Path, path: Path | None = None) -> dict[str, dict] | None:
    """{visual id: 台账条目};文件不存在返回 None。"""
    path = path or project_file(plan, "_视觉台账.json")
    if not path.is_file():
        return None
    return {v.get("id"): v for v in load_object(path).get("visuals", []) if isinstance(v, dict)}


def source_rows(path: Path) -> list[dict]:
    return [s for s in load_object(path).get("sources", []) if isinstance(s, dict)]


def load_sources(plan: Path, path: Path | None = None) -> dict | None:
    """{源 id: 页数};找不到本单元的源集合返回 None。
    标题会引别的单元的源,所以源 id 从同目录全部 *_source_set.json 收,同名的以本单元为准。"""
    path = path or project_file(plan, "_source_set.json")
    if not path.is_file():
        return None
    return {s.get("source_id"): s.get("pages")
            for f in [*sorted(path.parent.glob("*_source_set.json")), path] for s in source_rows(f)}


def load_page_cap(plan: Path, path: Path | None = None) -> int | None:
    """本单元源核 PDF 的最大页数(verify 页锚上界的同口径:摄取的就是这些 PDF);找不到源集合返回 None。"""
    path = path or project_file(plan, "_source_set.json")
    if not path.is_file():
        return None
    pages = [s.get("pages") for s in source_rows(path) if s.get("kind") == "pdf" and s.get("role") == "source-core"]
    return max((p for p in pages if type(p) is int and p > 0), default=None)


def unchecked_note(plan: Path, path: Path | None = None) -> str | None:
    """页码这次有哪几道没查;命令行、assemble_note、writing_tasks 收据都印这一句。"""
    path = path or project_file(plan, "_source_set.json")
    if not path.is_file():
        return f"找不到源集合 {path.name},页码上界和标题源锚没查"
    if load_page_cap(plan, path) is None:
        return f"{path.name} 里没有源核 PDF 的页数,页码上界没查"
    return None


def visible(text: str) -> str:
    """Markdown 的可见文本(粗略):去注释、代码围栏、公式、svg、标签和链接目标。公式先去,免得 `x<y` 被当成标签。"""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"^\s*(```|~~~).*?^\s*\1", " ", text, flags=re.S | re.M)
    text = re.sub(r"\$\$.*?\$\$|\\\[.*?\\\]|\\\(.*?\\\)", " ", text, flags=re.S)
    text = re.sub(r"<svg\b.*?</svg>", " ", text, flags=re.S | re.I)
    text = re.sub(r"</?[A-Za-z][^>]*>", " ", text)
    return re.sub(r"\]\([^)]*\)", "]", text)


def visible_check(text: str, ids: list[str], cap: int | None, lang: str, body: bool = False) -> list[str]:
    """整页 verify 硬失败规则的单节版(课程 B 3C 整页 verify 才报出的几类);正文节(body)与辅助节都查。"""
    t, vis, miss = T[lang], visible(text), []
    if cap:
        text_ = re.sub(r"(?m)^###\s+\d+\..*$", " ", vis, count=1) if body else vis   # 标题行由 head_anchor_check 按该源页数查
        text_ = t.SUPP_TAG_RE.sub(" ", text_)
        if (over := sorted({int(g) for m in t.PAGE_NUM_RE.finditer(text_) for g in re.findall(r"\d+", m.group()) if int(g) > cap})):
            miss.append(f"页码超出本单元源核 PDF 的最大页数 {cap}:{over[:8]} —— 正文节的出处写进标题行的 "
                        "[<源 id> p.N];正文和辅助节里都不写裸页码")
    if (leak := sorted(hits(t.SPEC_JARGON, vis, lang))):
        miss.append(f"可见文本里有内部术语 {leak} —— 换成读者认得的说法")
    # 节 id 只认 ASCII 边界:中文字符算 \w,「见s06」用 \b 会漏;s26-01 这类源 id 带连字符,不误伤
    pat = r"(?<![A-Za-z0-9_-])(" + "|".join(map(re.escape, ids)) + r")(?![A-Za-z0-9_-])"
    if ids and (hit := sorted(set(re.findall(pat, vis)))):
        miss.append(f"可见文本里有本 plan 的节 id {hit} —— 节间引用写节标题")
    if (why := mismatch(text, lang)):
        miss.append(why)
    if lang != "zh" and DECL_RE.search(text):
        miss.append("节文件里写了 <!-- lang: … --> —— 删掉,合并时由脚本写进笔记第一行")
    return miss


def converter_check(module_dir: Path, text: str, lang: str, body: bool = True) -> list[str]:
    """单节包一层跑真 converter(正文节套「正文精读」,辅助节自带 ## 标题、不套);包装文件放在模块目录里让 figures/ 相对路径能解析。
    包装文件名每次唯一:以前按 hash(text) 命名,两个并发检查遇到相同正文就同名,一方 unlink 时另一方的 converter 读不到文件
    (writing_tasks --parallel 收尾偶发「converter 停机:FileNotFoundError」,2026-10-27 由并行测试暴露)。"""
    with tempfile.TemporaryDirectory() as out:
        tmp = module_dir / f".slotcheck_{uuid.uuid4().hex}.md"
        tmp.write_text((T[lang].BODY_WRAP if body else T[lang].AUX_WRAP) + text, encoding="utf-8")
        try:
            r = subprocess.run([sys.executable, str(HERE / "md_to_fragments.py"), str(tmp), out],
                               capture_output=True, text=True)
        finally:
            tmp.unlink(missing_ok=True)
        if r.returncode != 0:
            return [f"converter 停机:{(r.stdout + r.stderr).strip()[-200:]}"]
        leaks = latex_residue((Path(out) / "main.html").read_text(encoding="utf-8"))
        return [f"渲染残留 {len(leaks)} 处(如 {'、'.join(leaks[:3])}) —— {RESIDUE_FIX}"] if leaks else []


def load_plan(plan: Path) -> list[dict]:
    secs = json.loads(plan.read_text(encoding="utf-8"))["sections"]
    return [s for s in secs if isinstance(s, dict)]


def check_files(plan: Path, files: list[Path], converter: bool = False, ledger_path: Path | None = None,
                source_set_path: Path | None = None) -> dict[str, list[str]]:
    """{相对 plan 目录的文件: 缺失清单};辅助节(没有 unit_type)只查可见文本与 converter。
    plan 的 sections[].file 里对不上的文件不跳过,列为「不在 plan 里」(fail-closed):2026-10-27 的 A/B 试验里产物放在
    tmp/ 下,这里静默跳过、rc=0,驱动器收尾 32 个任务全记 ok,writer 自跑 180 次也都是空输出。
    键用相对 plan 目录的路径;对不上的、或经软链解析到 plan 目录外的,用绝对路径。"""
    secs, lang = load_plan(plan), of_project(plan) or "zh"
    ledger = load_ledger(plan, ledger_path)      # plan 没写 visuals 也要读:正文里照样可能有跨页认领
    ids = [str(s["id"]) for s in secs if "unit_type" in s and s.get("id")]
    actions = None if ledger is None else {k: v.get("action") for k, v in ledger.items()}
    cap, src = load_page_cap(plan, source_set_path), load_sources(plan, source_set_path)
    out = {}
    for f in files:
        f = f.resolve()
        hit = [s for s in secs if (plan.parent / str(s.get("file", ""))).resolve() == f]
        if not hit:
            out[str(f)] = [f"{NOT_IN_PLAN}:{plan} 的 sections[].file 没有这个文件(plan 目录 {plan.parent.resolve()})"]
            continue
        body = "unit_type" in hit[0]
        text = f.read_text(encoding="utf-8") if f.is_file() else ""
        if not text:
            miss = ["文件不存在或为空"]
        else:
            miss = (check_text(hit[0], text, lang) + carrier_check(hit[0], text, actions) + also_check(text, ledger or {}, plan.parent)
                    + (head_anchor_check(text, src, lang) if src is not None else []) if body else []) + visible_check(text, ids, cap, lang, body)
            if converter:
                miss += converter_check(plan.parent, text, lang, body)
        try:
            key = str(f.relative_to(plan.parent.resolve()))
        except ValueError:      # sections 是指向 plan 目录外的软链:resolve 后不在 plan 目录下
            key = str(f)
        out[key] = miss
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True, type=Path)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sections", help="逗号分隔的节 id")
    g.add_argument("--files", nargs="+", type=Path)
    ap.add_argument("--converter", action="store_true", help="另对每节单独跑 md_to_fragments")
    ap.add_argument("--visual-ledger", type=Path, help="视觉台账;默认 <项目根>/<unit>_视觉台账.json")
    ap.add_argument("--source-set", type=Path, help="源集合(取页码上界和源 id);默认 <项目根>/<unit>_source_set.json")
    a = ap.parse_args()
    if not a.plan.is_file():
        print(f"错误:找不到 {a.plan}")
        return 2
    secs = load_plan(a.plan)
    if a.sections:
        ids = [x for x in a.sections.split(",") if x]
        byid = {s.get("id"): s for s in secs}
        bad = [i for i in ids if i not in byid]
        if bad:
            print(f"错误:plan 里没有 {bad}")
            return 2
        files = [a.plan.parent / byid[i]["file"] for i in ids]
    else:
        files = a.files
    try:
        res = check_files(a.plan, files, a.converter, a.visual_ledger, a.source_set)
    except LangError as e:
        print(e)
        return 2
    for f, miss in res.items():
        print(("PASS " if not miss else "FAIL ") + f + ("" if not miss else "\n  - " + "\n  - ".join(miss)))
    if (note := unchecked_note(a.plan, a.source_set)):
        print(f"({note};用 --source-set 指定)")
    if any(m.startswith(NOT_IN_PLAN) for miss in res.values() for m in miss):
        print(f"错误:有文件在 {a.plan} 里对不上(上面标「{NOT_IN_PLAN}」);--files 要给 plan 的 sections[].file 列着的文件")
        return 2
    return 1 if any(res.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
