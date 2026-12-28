#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""检查学习 HTML:目录全命中、离线自包含、颗粒度落在 granularity-spec.md 的区间。

用法:
    verify_html.py <html_path> [--minutes N]

--minutes 给了才检查小节数(小节数区间由音频时长定,见 references/granularity-spec.md)。
退出码:1 = 硬失败;0 = 没有硬失败(含只有警告、忠实性没查够)。
报告的 status:failed 有硬失败;passed_unreviewed 没有硬失败,但有正文节没查够忠实性;passed 两样都过。脚本拦不住编造的断言,
这里只数 review_tasks 的核对结果(note_sections.review_count),只有 passed 才能写「完成」。
两档的分界:**规范判死的进 errors**(目录缺失/断链、外部资源、零正文小节、重复 id、
源材料读不到或为空、非 slides 页没给 --transcript 也没给 --no-transcript-reason[level 1]、
保留率低于严重线、slides 正文节标题缺源锚/台账不平、标注单侧缺失[level 1]),
**判断类进 warnings**(密度/条数/体量偏离区间 —— 内容密度可以合法偏离,但你要能说出理由)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from html import unescape as html_unescape
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lang import T, find_term, hits, mismatch, of_html, on_disk, page_code_han, reader_text  # noqa: E402
from note_sections import review_count, version  # noqa: E402
QUIZ_MIN, QUIZ_MAX = 4, 10
DIAGRAM_MAX = 4                      # 0 张是合法结果,只查上界
BODY_CJK_MIN, BODY_CJK_MAX = 400, 1200      # 单节体量(中文字)
BODY_WORD_MIN, BODY_WORD_MAX = 250, 800     # 单节体量(英文词)
# 保留率:笔记中文字 ÷ 逐字稿中文字,只查中文源。口头禅/重复/口误约占 20–35% 该删干净,
# 描述性内容可缩减 —— 而描述性内容占比因体裁而异,所以下限随体裁浮动。
# 低于下限 20 个百分点即为严重。不给 --genre 时按最严的 lecture 算。
GENRE_FLOOR = {"lecture": 0.65, "talk": 0.55, "conversation": 0.50, "demo": 0.50}
ALARM_MARGIN = 0.20
# `slides` 是**幻灯片讲义**这一路输入,不在 GENRE_FLOOR 里 —— 它的转换方向与逐字稿相反:
# 逐字稿冗余但完整,机制全在防删(保留率地板、单节下界);幻灯片已压缩但不完整(论证在讲者
# 嘴里),照搬那两条会系统性逼出编造(37 词/页的讲义去凑 400 字下界,多出来的全是编的)。
# 所以 slides 跳过这两闸,编造由忠实性核对查。见 references/slides-mode.md。
GENRES = sorted(GENRE_FLOOR) + ["slides"]
# 单元标注（可选）:`<!-- unit: mechanism tier:T2 goal:G3 revisit:#s7 -->`。
# 整族**自门控** —— 页里没有它就全部跳过,旧产物零回归。
UNIT_RE = re.compile(r"<!--\s*unit:\s*(.*?)\s*-->")
UNIT_TYPES = {"concept", "mechanism", "procedure", "example", "survey"}
T2_MAX = 3              # 硬上限;超了就是标签通胀（granularity-spec §1.5）
T2_BUDGET = 2.5         # T2 字数 ≥ 2.5 × T0 中位数
T2_MIN_T0_SAMPLE = 3    # T0 少于这个数,中位数没有统计意义,预算闸明示跳过(S5:n=1 恒误报)
# 正文节标题里的源锚:页码、章节号或录像时间。带源 id 的锚留在标题文字里,别的渲染成 <span class="ts">,都按可见文本认
HEAD_ANCHOR_RE = re.compile(r"\b[pP]\.\s*\d|§\s*\d|\d{1,2}:\d{2}:\d{2}")
# MD→HTML 是「换个呈现」,不是再总结一轮。低于此说明第 4 步又删了一遍。
FIDELITY_OK, FIDELITY_ALARM = 0.90, 0.75
# --- 考试目标层(references/objective-profiles.md §13)。**整族自门控** ---
# 触发源三选一:页里有 `exam:` 标注 / 给了 --exam-map / 页首元信息写了「备考版」。
# 都没有 = mastery 产物,整族跳过,旧产物与非 exam 流程零回归。
OBJECTIVES = ("mastery", "exam")
EXAM_ACTIONS = {"derive", "calculate", "judge", "explain", "select"}
EXAM_CONFIDENCE = {"high", "medium", "low"}
# 视觉台账(slides-mode §4):每张承重视觉一条,四种裁决穷尽且互斥。
# embedded / redrawn 必须在页里留下 data-visual-id;text-replaced / dropped 必须写理由。
VISUAL_ACTIONS = {"embedded", "redrawn", "text-replaced", "dropped"}
VISUAL_IN_PAGE = ("embedded", "redrawn")
# 不渲染成 DOM 的区域:注释与 script/style/noscript(原始文本,到第一个闭标签为止)一次从左往右扫,
# 谁先开始谁赢,与浏览器分词同序;template 是惰性内容、可嵌套,另由内向外剥。没闭合就吞到文末。
UNRENDERED_RE = re.compile(r"<!--.*?(?:-->|\Z)|<(script|style|noscript)\b.*?(?:</\1\s*>|\Z)",
                           re.S | re.I)
TEMPLATE_RE = re.compile(r"<template\b(?:(?!<template\b).)*?(?:</template\s*>|\Z)", re.S | re.I)
# 开标签按引号感知切:属性值里的 `<figure …` 字样整段被吞进外层标签,不会被当成标签
TAG_RE = re.compile(r"""<([A-Za-z][\w:-]*)((?:[^>"']|"[^"]*"|'[^']*')*)>""")
# 属性按记号切:名字是整段记号(`x-data-visual-also` 不是 data-visual-also),引号里的值整段跳过
ATTR_TOKEN_RE = re.compile(r"""([^\s"'>/=]+)(\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+))?""")
# 自测 / 练习题的**绑定结构**(converter 产出)。目标↔题对齐的 `tested` 只能从这里生成 ——
# 以前从全页任意 `<!-- q: … -->` 注释收集,一条孤立注释、零道题也能算"目标被题覆盖"。
QUIZ_ITEM_RE = re.compile(r'<(details|li) class="quiz-item"([^>]*)>(.*?)</\1>', re.S)
# 没绑上题的裸注释:converter 现在一律停机,页里还有就说明是手改的或旧产物,得重跑
STRAY_Q_RE = re.compile(r"<!--\s*q:")

warnings: list[str] = []
errors: list[str] = []


def drop_unrendered(chunk: str) -> str:
    """剔掉浏览器不会建成 DOM 节点的区域:注释 / script / style / noscript / template。

    视觉台账只认真会渲染的图:注释或 template 里的 `<figure class="source-figure">`
    以前也算「已放置」(Codex 审查 866af1f P1-3)。
    """
    chunk = UNRENDERED_RE.sub(" ", chunk)
    while (inner := TEMPLATE_RE.sub(" ", chunk)) != chunk:      # 由内向外剥嵌套 template
        chunk = inner
    return chunk


def drop_hidden(chunk: str) -> str:
    """剔掉不算可见正文的整块:不渲染区(drop_unrendered)+ svg/math + 旧双语页默认隐藏的英文对照行。

    `.enq` 是旧双语页默认隐藏的英文原句,重验旧页时不剔掉会体量翻倍、语种判成英文、套错阈值。
    math(MathML)也剔:公式 token 混进可见文本会 ①把公式密集节误判成"英文词模式"
    套错体量阈值 ②让术语拓扑序把公式里的记号当"裸用"报噪声(课程 E 验证跑 V5/V14 实测)。
    """
    chunk = drop_unrendered(chunk)
    for tag in ("svg", "math"):
        chunk = re.sub(rf"<{tag}\b.*?</{tag}>", " ", chunk, flags=re.S | re.I)
    return re.sub(r'<(\w+)[^>]*class="[^"]*\benq\b[^"]*"[^>]*>.*?</\1>', " ", chunk, flags=re.S)


def strip_markup(chunk: str) -> str:
    """粗略取可见文本:先 drop_hidden 剔整块,再去标签压空白。"""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", drop_hidden(chunk))).strip()


# 渲染残留:公式或表格没渲染,源码以纯文本留在页上。查的是裸定界符 \( \) \[ \] 与 \begin{、
# 恰好两个的 $$(「($$$)」表示贵,不算)、单个 $…$、表格分隔行(整行 |---|---|,或 |--- 打头),
# 以及裸露的反斜杠转义:\ 加两个以上字母,或加 | { } % _ $ & # , ; 之一。来历:没写定界符的公式(图注里直接写
# 「ab\dot{x}^2」);latex2mathml 不认、原样进 MathML 的命令(<mi>\arg</mi>、<mo>\{</mo>、
# <mtext>50\%</mtext>,本机 课程 B/课程 A/课程 E 等);散文里没处理的 Markdown 转义(如「file\_name」)。
# 单个字母不算,散文里的 \n 不报。
# 单个 $…$ 要同时满足:两个 $ 之间有 \ ^ _ { = 之一;边界按 Pandoc(左 $ 右侧、右 $ 左侧不贴空白,
# 右 $ 后不跟数字,与 math-rendering.md 第 12 条批注框同口径),左 $ 也不紧跟在另一个 $ 后。
# 只按前一条判时,本机成品页回归有 5 处误报:「单次 $1.50 … = 合计 $」这类金额 3 处、
# 「贵($$$)」1 处、正则锚「^abc$ 」1 处;加上边界后为 0。
# verify 主流程与 slot_check.converter_check 共用这一份:以前两边各维护一份正则、各补各的形态,
# 分叉后两边漏的不一样(课程 B 3C,2026-10-26)。来历:表格单元格的裸 | 切坏行留下 \(…\)(课程 E U4 V19);
# 多行 \[ 漏成 <p>\[</p>(课程 A 25 处);引用块里的表格(S5 s11);单 $…$ converter 不认(课程 B 3C 试跑一节 15 处)。
RESIDUE_RE = re.compile(r"\\[()\[\]]|\\begin\{|(?<!\$)\$\$(?!\$)"
                        r"|(?<!\$)\$(?!\s)(?=[^$\n]*[\\^_{=])[^$\n]{1,160}(?<!\s)\$(?!\d)"
                        r"|\|[ \t]*:?-{3,}[ \t]*(?:\|[ \t]*:?-{3,}[ \t]*)*\||\|---"
                        r"|\\(?:[a-zA-Z]{2,}|[|{}%_$&#,;])")
RESIDUE_FIX = ("常见根因:表格单元格里的裸 | 把行切坏(条件用 \\mid,绝对值用 \\lvert…\\rvert);"
               "块级公式的 `$$` / `\\[` 没独占一行开头,或写进了 > 引用块(引用块里改用行内 `\\(…\\)`);"
               "单个 `$…$` 不渲染,改写成 `\\(…\\)`;"
               "表格分隔行裸漏多是表格放进了 > 引用块(拿出来);"
               "裸露的反斜杠是公式没写 `\\(…\\)`,或 latex2mathml 不认的写法漏成了文字(`\\arg\\max` 写 `\\argmax`;"
               "放大的定界符写 `\\left…\\right`,放大的绝对值写 `\\Bigl| … \\Bigr|`;`\\text{}` 里的 `\\%` 等移到外面),"
               "散文里的路径或 Markdown 转义要包进反引号")


class _Visible(HTMLParser):
    """latex_residue 的可见文本,按浏览器分词取:属性不算正文,实体解码(&#36; 就是 $);注释与
    script/style/noscript/template/svg/pre/code 里的不算,没闭合就算到文末(反引号包住的示例源码不误伤)。
    MathML 照扫:<mtext> 里的字原样显示,\\text{$x_1$} 露出的 $x_1$ 是真残留;<annotation> 里是 KaTeX
    一类渲染器存的 TeX 源码,浏览器不显示,不算(本机 harness 页 85 处)。每个标签处记一个换行,
    单 $…$、分隔行与裸露的反斜杠都不跨元素。以前用正则剥标签,属性里的 <code> 字样会吞掉后面的正文(Codex 复核)。"""
    SKIP = frozenset("script style noscript template svg pre code annotation annotation-xml".split())

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = self.main = 0
        self.saw_main, self.chunks = False, []          # [(在不在 main 里, 文本)]

    def handle_starttag(self, tag, attrs):
        self.skip += tag in self.SKIP
        self.main += tag == "main"
        self.saw_main |= tag == "main"
        self.chunks.append((True, "\n"))

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "main" and self.main:
            self.main -= 1
        self.chunks.append((True, "\n"))

    def handle_data(self, data):
        if not self.skip:
            self.chunks.append((self.main > 0, data))


def latex_residue(html: str) -> list[str]:
    """整页或 converter 片段里的渲染残留,返回命中原文。页里有 <main> 只看 main 里的(目录栏等不算)。"""
    p = _Visible()
    p.feed(html)
    # 文末没收尾的 <!--、<a … 浏览器不显示;留给 close() 会被当文本吐出,还会逐个 < 重扫(3.12 实测)。
    # 只丢以 < 开头的剩余部分;因文末 & 暂存的正文照常由 close() 吐出(Codex 复审)
    if p.rawdata.startswith("<"):
        p.rawdata = ""
    p.close()
    text = "".join(t for in_main, t in p.chunks if in_main or not p.saw_main)
    return RESIDUE_RE.findall(text.replace("\r", "\n"))      # 浏览器把 CR 当换行


def quiz_items(html: str) -> list:
    """页里**绑定到真实题目**的自测 / 练习条目。

    `<details class="quiz-item" data-tests="G1,G3">`(自测,带折叠答案)与
    `<li class="quiz-item" …>`(练习,只有题干)两种载体。converter 保证注释与题目
    一一绑定,所以这里读到的每一条都对应一道真题目 —— 不再是"页里有这个 ID"。
    """
    out = []
    for m in QUIZ_ITEM_RE.finditer(html):
        tag, attrs, inner = m.group(1), m.group(2), m.group(3)
        summ = re.search(r"<summary\b[^>]*>(.*?)</summary>", inner, re.S)
        ans = re.search(r'<div class="self-a"[^>]*>(.*?)</div>', inner, re.S)
        num = re.search(r'<span class="qn">\s*(\d+)\s*<', inner)
        stem = re.sub(r'<span class="(?:qn|reveal)"[^>]*>.*?</span>', " ",
                      summ.group(1) if summ else inner, flags=re.S)
        out.append({"tag": tag,
                    "tests": {v.strip() for v in _attr(attrs, "data-tests").split(",") if v.strip()},
                    "exam": {v.strip() for v in _attr(attrs, "data-exam").split(",") if v.strip()},
                    "num": num.group(1) if num else "",
                    "stem": strip_markup(stem),
                    "answer": strip_markup(ans.group(1)) if ans else None})
    return out


def q_ids(items: list, key: str) -> set:
    """题目集合 → 它们引用的目标 / 考点 ID 并集。"""
    return {v for it in items for v in it[key]}


def body_size(text: str) -> tuple[int, int, int]:
    """返回 (计数, 下界, 上界)。CJK 占比高按字算,否则按词算。"""
    cjk = len(re.findall(r"[一-鿿]", text))
    words = len(re.findall(r"[A-Za-z][A-Za-z'-]*", text))
    if cjk >= words:
        return cjk, BODY_CJK_MIN, BODY_CJK_MAX
    return words, BODY_WORD_MIN, BODY_WORD_MAX


def counts(text: str) -> tuple[int, int]:
    """(中文字数, 英文词数)"""
    return len(re.findall(r"[一-鿿]", text)), len(re.findall(r"[A-Za-z][A-Za-z'-]*", text))


def note_text(html: str) -> str:
    """笔记正文可见文本:只剔注释和 svg / script / style。page_sha256 按它算。"""
    main = re.search(r"<main\b[^>]*>(.*)</main>", html, flags=re.S)
    chunk = main.group(1) if main else html
    # 注释先整条剥掉:旧页面里 gap 注释的说明是自由文本,里面的 `x > 0` 会让下面的 `<[^>]+>` 只剥到第一个 `>`,
    # 后半段漏进保留率,以及术语、tier、页锚三个闸(Fable 读审 S2)
    chunk = re.sub(r"<!--.*?-->", " ", chunk, flags=re.S)
    for tag in ("svg", "script", "style"):
        chunk = re.sub(rf"<{tag}\b.*?</{tag}>", " ", chunk, flags=re.S | re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", chunk))


def page_sha256(html: str) -> str:
    """成品页正文文字的版本:验收时写进报告,build_index 出总览时重算,不同就是验收后又改过。
    讲间导航不算:build_index 每次出总览都重写它。只换图认不出来(note_text 不含图)。"""
    return version(note_text(re.sub(r'<nav class="lecnav .*?</nav>', "", html, flags=re.S)))


def section_overflow(text: str, n: int, lang: str) -> list[str]:
    """可见文本里指向本页、却大于本页正文节数 n 的「第 N 节」。单元级节号拆页后会变,读者会被带到不存在的节。"""
    t, back = T[lang], 12 if lang == "zh" else 24        # 往前看几个字符找「讲、章、书」:英文词长
    return [item for ref in t.SEC_REF_RE.finditer(text)
            if not t.SEC_ELSEWHERE_RE.search(text[max(0, ref.start() - back):ref.start()])
            for item in re.findall(t._SEC_ITEM, ref.group())
            if max(map(int, re.findall(r"\d+", item))) > n]


def read_transcript(path: str) -> str:
    """读逐字稿;.srt 去掉序号行与时间轴行。"""
    raw = open(path, encoding="utf-8", errors="replace").read()
    if path.lower().endswith(".srt") or "-->" in raw[:2000]:
        raw = "\n".join(
            ln for ln in raw.splitlines()
            if "-->" not in ln and not re.fullmatch(r"\s*\d+\s*", ln)
        )
    return raw


def file_sha256(path: str):
    """按字节的 sha256;读不到回 None(读不到本身由调用方的闸判)。"""
    try:
        return hashlib.sha256(open(path, "rb").read()).hexdigest()
    except OSError:
        return None


def section_range(minutes: float) -> tuple[int, int]:
    """时长 → 正文小节数区间。边界:<15 / 15–<45 / 45–90(含 90) / >90,
    与 granularity-spec §2(b) 对齐(90 恰好落在 8–14,不是 12–20)。"""
    if minutes < 15:
        return 3, 5
    if minutes < 45:
        return 5, 9
    if minutes <= 90:
        return 8, 14
    return 12, 20


def bold(term, html, lang):
    """术语的加粗定义点。英文不分大小写:词表里写 Kalman gain,句首句中写法不同是常事。"""
    return re.search(rf"<strong>\s*{re.escape(term)}\s*</strong>", html, 0 if lang == "zh" else re.I)


def term_topology(html, secs, lang):
    """先用后定义:术语在正文里**裸着出现**的位置早于它首次加粗(=定义点)的位置。

    **术语表是唯一的术语来源**,只认「关键概念」节里 `- **术语**:释义` 这种规范
    写法(md-note-spec 模板)。不这么做的话,正文里所有用于强调的加粗都会被当成
    术语定义 —— 实测会把用于强调的普通词全报出来,误报压倒真阳性。
    术语表不合规范的笔记自动跳过这一条,不硬猜。
    """
    g = re.search(r'id="glossary"(.*?)</section>', html, re.S)
    if not g:
        return None, []
    # 英文词表里术语后面可以带原文名:`- **Kalman gain** (卡尔曼增益): …`
    note = "" if lang == "zh" else r"(?:\s*\([^()<]*\))?"
    terms = [t.strip() for t in
             re.findall(rf"<li><strong>([^<]{{2,{T[lang].TERM_MAX}}})</strong>{note}\s*[:：]", g.group(1))]
    terms = [t for t in terms if re.search(r"[一-鿿A-Za-z]", t)]
    if not terms:
        return None, []
    body = "\n".join(secs)
    bad = []
    for term in terms:
        d = bold(term, body, lang)
        if not d:
            continue                                  # 正文没加粗过 = 另一类问题,不在本条
        if find_term(term, strip_markup(body[:d.start()]), lang):
            bad.append(term)
    return len(terms), bad


def _attr(s: str, name: str, default=""):
    """标签属性串里 `name` 的值。同名取第一个(与 HTML 一致);属性名必须整段相等。

    只认 converter 输出的规范写法 `name="value"`:单引号、等号两侧空格当作没写(已知边界)。
    """
    for m in ATTR_TOKEN_RE.finditer(s):
        if m.group(1).lower() == name:
            v = m.group(2) or ""
            return v[2:-1] if v.startswith('="') else default
    return default


def rendered_tags(html: str):
    """剔掉不渲染区后的全文,以及其中每个开标签的 (小写标签名, 属性串, 标签结束位置)。"""
    text = drop_unrendered(html)
    return text, [(m.group(1).lower(), m.group(2), m.end()) for m in TAG_RE.finditer(text)]


def source_figures(html: str) -> list:
    """页里**会渲染**的源图(从课件回嵌的原图)。概念图是自绘 SVG,不在这里。"""
    text, tags = rendered_tags(html)
    figs = []
    for name, attrs, end in tags:
        if name != "figure" or "source-figure" not in _attr(attrs, "class").split():
            continue
        close = text.find("</figure>", end)
        inner = text[end:close if close >= 0 else len(text)]
        img = next((m.group(2) for m in TAG_RE.finditer(inner) if m.group(1).lower() == "img"), None)
        cap = re.search(r"<figcaption\b[^>]*>(.*?)</figcaption>", inner, re.S)
        also = _attr(attrs, "data-visual-also", None)
        figs.append({"id": _attr(attrs, "data-visual-id"),
                     "source": _attr(attrs, "data-source"),
                     # 空项原样留着(`"B,"` → ["B", ""]),visual_audit 判死;没写这个属性才是 []
                     "also": [] if also is None else [a.strip() for a in also.split(",")],
                     "alt": _attr(img, "alt").strip() if img is not None else "",
                     "src": _attr(img, "src").strip() if img is not None else "",
                     "caption": strip_markup(cap.group(1)) if cap else ""})
    return figs


def cites(caption: str, source) -> bool:
    """图注里写没写这个出处(「s26-02 p.1」不许被「s26-02 p.10」顶替)。"""
    return bool(source) and re.search(rf"(?<![\w-]){re.escape(source)}(?!\d)", re.sub(r"\s+", " ", caption)) is not None


def caption_audit(figs: list, lang: str) -> tuple:
    """源图图注里的摄取审计字样:返回 (硬词, 软词) 两张 [(visual id, 命中词)]。〔图源〕出处标不算。

    先解实体再查:页面上看到的是解码后的字,编码过的〔图源〕也要先认出来再剥掉(P2-3)。"""
    hard, soft = [], []
    for i, f in enumerate(figs, 1):
        cap, tag = re.sub(r"〔[^〔〕]*〕", "", html_unescape(f["caption"])), f["id"] or f"#{i}"
        if (m := T[lang].CAPTION_AUDIT_HARD.search(cap)):
            hard.append((tag, m.group(0)))
        elif (m := T[lang].CAPTION_AUDIT_SOFT.search(cap)):
            soft.append((tag, m.group(0)))
    return hard, soft


def check_source_figures(figs: list) -> None:
    """源图的三件必备:身份(id + 来源)、可读性(alt + 图注)、自包含(data URI)。

    机器只查「在不在、身份对不对、资源是否自包含」—— 裁切对不对、坐标读不读得清、
    图注有没有读反,那是人的活(slides-mode §4 的人工视觉 QA)。
    """
    for i, f in enumerate(figs, 1):
        tag = f["id"] or f"第 {i} 张(无 id)"
        before = len(errors)
        if not f["id"]:
            errors.append(f"源图 #{i} 没有 data-visual-id —— 台账对不上账,机器无从判断它该不该在")
        if not f["source"]:
            errors.append(f"源图 {tag} 没有 data-source —— 回嵌的原图必须能指回是哪一页")
        if not f["alt"]:
            errors.append(f"源图 {tag} 的 alt 为空 —— 图挂掉或读屏时这张图就等于不存在")
        if not f["caption"]:
            errors.append(f"源图 {tag} 没有 figcaption —— 图注要说清「这张图在证明什么」,不是装饰")
        if not f["src"].startswith("data:image/"):
            errors.append(f"源图 {tag} 不是 data URI(src={f['src'][:60]!r})—— "
                          f"本地路径/外链会让学习页离线打不开,构建期必须内嵌")
        f["ok"] = len(errors) == before      # 残缺的源图在视觉台账里不算合法到场


def visual_audit(html: str, path: str, figs: list, source_manifest_path=None,
                 require_generated=False) -> None:
    """视觉台账对账:台账说要进页面的,页面里必须真有;页面里有的,台账必须认。

    「0 张概念图合法」说的是自绘概念图 —— 承重的**源图**遗漏是另一回事,这一条就是
    为它设的闸(有一次整段课件的仿真图全丢了,机检当年全绿)。
    """
    try:
        data = json.loads(open(path, encoding="utf-8").read())
    except (OSError, ValueError) as e:
        errors.append(f"--visual-manifest 读不到或不是合法 JSON:{e} —— 视觉闭包闸没跑")
        return
    items = data.get("visuals", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        errors.append(f"视觉台账的 visuals 不是数组:{path}")
        return
    if require_generated:
        if not isinstance(data, dict) or data.get("schema_version") != 2 or \
                not str(data.get("generated_by", "")).startswith("verify_source_manifest.py visual"):
            errors.append("新 slides 的视觉台账必须由 verify_source_manifest.py --emit-visual 生成，"
                          "手写台账可能漏掉 page card 候选")
            return
        if data.get("searched_all_pages") is not True or data.get("visual_candidates") != len(items):
            errors.append("视觉台账没有证明逐页候选已全部汇入，或 visual_candidates 计数不符")
        if not items and data.get("visual_candidates") == 0:
            print("  视觉台账 ✅ 已逐页分诊，未识别到承重视觉候选")
        if source_manifest_path:
            try:
                ledger = json.loads(open(source_manifest_path, encoding="utf-8").read())
                if not isinstance(ledger, dict):
                    raise ValueError("源摄取台账不是 JSON 对象")
                expected = {row.get("source_id"): row.get("sha256")
                            for row in ledger.get("sources") or [] if isinstance(row, dict)}
                if data.get("source_hashes") != expected:
                    errors.append("视觉台账的 source_hashes 与源摄取台账不一致 —— 两本台账不属于同一批源")
            except (OSError, ValueError) as exc:
                errors.append(f"视觉台账无法对照源摄取台账:{exc}")
            else:
                # 拆页的页台账只装本页那一份:重算比的是它声明的单元台账,子集关系另核(subset_parent)
                whole = subset_parent(path, data, items) if "subset_of" in data else items
                if whole is not None:
                    visual_recheck(whole, source_manifest_path, ledger)
        else:
            warnings.append("没给 --source-manifest,视觉台账与页卡的逐条重算没跑 —— "
                            "台账与 plan 被同步改写时查不出来")

    # 页里两类载体分开认:embedded 必须落在**源图**上,redrawn 必须落在**概念图**上。
    # 只查 id 存在的话,一个 <div data-visual-id="x"> 就能冒充"图已嵌入"(Codex 审查 P1-3)。
    # 只认浏览器真会建成 DOM 的开标签:注释 / template / script 里的字样、属性值里的 `<figure` 都不算。
    _, tags = rendered_tags(html)
    fig_src = {f["id"]: f["source"] for f in figs if f["id"]}
    # also:一张源图认领同一张图重复登记的 embedded id(同页的 audit-NN 与 bNNN,或讲义与课件各登一次);
    # 认领是否合法(在台账、是 embedded、source 相同、列表无空项)在台账循环之后逐条核
    also_ids = [a for f in figs for a in f["also"] if a]
    diagram_ids = set()
    for name, attrs, _ in tags:
        if name != "figure" or "diagram" not in _attr(attrs, "class").split():
            continue
        if _attr(attrs, "data-visual-also", None) is not None:
            errors.append(f"概念图 {_attr(attrs, 'data-visual-id')!r} 带了 data-visual-also —— "
                          f"概念图不支持 also,also 只用于源图认领同一张图的 embedded 重复登记")
        if (did := _attr(attrs, "data-visual-id")):
            diagram_ids.add(did)

    seen, required, kinds = {}, [], {}
    deduped = set()   # 台账去重并掉的条目(dropped,reason「重复于 <主id>」):also 可以认领,别的 dropped 不行
    for n, it in enumerate(items, 1):
        if not isinstance(it, dict):
            errors.append(f"视觉台账第 {n} 条不是对象:{it!r}")
            continue
        # 字段必须真的是字符串:`{"id": 123}` 被 str() 一裹就"合法"了,那是把 schema
        # 检查做成了摆设(Codex 审查 P2-2)
        if not isinstance(it.get("id"), str) or not isinstance(it.get("action"), str):
            errors.append(f"视觉台账第 {n} 条的 id / action 必须是字符串:{it!r}")
            continue
        vid, action = it["id"].strip(), it["action"].strip()
        if not vid:
            errors.append(f"视觉台账第 {n} 条没有 id")
            continue
        if vid in seen:
            errors.append(f"视觉台账里 id 重复:{vid!r}(第 {seen[vid]} 条与第 {n} 条)")
            continue
        seen[vid] = n
        src0 = it.get("source")
        kinds[vid] = (action, src0.strip() if isinstance(src0, str) else None)
        if action == "dropped" and isinstance(it.get("reason"), str) and it["reason"].strip().startswith("重复于"):
            deduped.add(vid)
        if action not in VISUAL_ACTIONS:
            errors.append(f"视觉台账 {vid!r} 的 action={action!r} 不在 {sorted(VISUAL_ACTIONS)} 内")
            continue
        if action in VISUAL_IN_PAGE:
            required.append(vid)
            source = it.get("source")
            if not isinstance(source, str) or not source.strip():
                errors.append(f"视觉台账 {vid!r}(action={action})没有 source —— 承重视觉必须能指回原页")
            elif action == "embedded":
                if vid not in fig_src and vid not in also_ids:
                    errors.append(f"视觉台账 {vid!r} 声称 embedded,但页里没有对应的源图 "
                                  f"<figure class=\"source-figure\"> —— 光有 id 不算图进来了")
                elif vid in fig_src and fig_src[vid] != source.strip():
                    errors.append(f"视觉台账 {vid!r} 的来源对不上:台账写 {source.strip()!r},"
                                  f"页面写 {fig_src[vid]!r} —— 出处错了等于没有出处")
            elif vid not in diagram_ids:
                errors.append(f"视觉台账 {vid!r} 声称 redrawn,但页里没有带这个 id 的概念图 "
                              f"<figure class=\"diagram\">")
        elif not isinstance(it.get("reason"), str) or not it["reason"].strip():
            errors.append(f"视觉台账 {vid!r}(action={action})没有 reason —— "
                          f"文字替代与舍弃都是判断,判断必须留下理由")

    primary = [v for _, attrs, _ in tags if (v := _attr(attrs, "data-visual-id", None)) is not None]
    page = primary + also_ids                # also id 与主 id 同在一个唯一性命名空间
    if (dup := sorted(i for i, c in Counter(page).items() if c > 1)):
        errors.append(f"页里 data-visual-id(含 also)重复:{dup} —— id 是台账与页面对账的键,必须唯一")

    valid_also, ok_ids = set(), {f["id"] for f in figs if f.get("ok", True)}
    for f in figs:
        if not f.get("ok", True):            # 残缺源图(缺 id / 来源 / alt / 图注 / data URI)认领不了
            continue
        if "" in f["also"]:                  # 与 converter 同口径;这张图的 also 一条都不算
            errors.append(f"源图 {f['id']!r} 的 data-visual-also 有空项:{','.join(f['also'])!r} —— "
                          f"逗号之间必须是 id")
            continue
        for a in f["also"]:
            if a not in kinds:
                errors.append(f"源图 {f['id']!r} 的 also 认领了台账里没有的 id {a!r}")
            elif kinds[a][0] != "embedded" and a not in deduped:
                errors.append(f"源图 {f['id']!r} 的 also 认领了 {a!r}(action={kinds[a][0]})—— "
                              f"also 只认领同一张源图的 embedded 重复登记,"
                              f"或台账去重并掉的 dropped(reason 以「重复于」开头)")
            # 去重会跨源并图,source 本就不同(Codex F5)。别的跨页认领(讲义与课件的同一张图):图注写出那一页才放行,
            # 外观由 slot_check.also_check 比(这里没有被认领那张图的文件)
            elif a not in deduped and kinds[a][1] != f["source"] and not cites(f["caption"], kinds[a][1]):
                errors.append(f"源图 {f['id']!r} 的 also 认领了 {a!r},但台账 source {kinds[a][1]!r} "
                              f"与这张图的 data-source {f['source']!r} 不同 —— 不同页的同一张图可以认领,"
                              f"但图注要写出那一页,如〔图源:{f['source']} · {kinds[a][1]}〕")
            elif a not in dup:
                valid_also.add(a)

    def placed(v):
        """合法到场:载体对(embedded→源图主 id 且来源一致,或合法 also;redrawn→概念图)且页内不撞号。"""
        if v in dup:
            return False
        if kinds[v][0] == "redrawn":
            return v in diagram_ids
        return (v in fig_src and fig_src[v] == kinds[v][1] and v in ok_ids) or v in valid_also

    if (missing := [v for v in required if not placed(v)]):
        errors.append(f"台账要求进页面的视觉有 {len(missing)} 个没找到:{missing} —— "
                      f"承重原图遗漏正是这条闸要拦的事(embedded 要真嵌图,redrawn 要在重绘的 "
                      f"<figure class=\"diagram\"> 上带 data-visual-id)")
    if (extra := sorted(v for v in set(primary) if v not in seen)):   # also 的缺条目上面已报
        errors.append(f"页里这些 visual id 不在台账里:{extra} —— 台账是唯一事实源,补进去或删掉")
    print(f"  视觉台账 必带视觉 {len(required) - len(missing)}/{len(required)}"
          f"(其中 also 认领 {len(valid_also)} 个) · 源图 {len(figs)} 张 · 台账 {len(seen)} 条")


SUBSET_REPORT: dict = {}   # 拆页覆盖由哪几本页台账给出,写进 json 报告 visual_subset,由编排核对等于页集合


def emitted_visual_ledger(d) -> bool:
    """verify_source_manifest.py --emit-visual 生成的 schema 2 完整台账:逐页搜完、计数与条目数相符。"""
    items = d.get("visuals") if isinstance(d, dict) else None
    return isinstance(items, list) and d.get("schema_version") == 2 \
        and str(d.get("generated_by", "")).startswith("verify_source_manifest.py visual") \
        and d.get("searched_all_pages") is True and d.get("visual_candidates") == len(items)


def entry_ids(items) -> list | None:
    """每条都是对象、id 是非空字符串时回 id 列表(可含重复),否则 None。"""
    if not isinstance(items, list):
        return None
    ids = [it.get("id") if isinstance(it, dict) else None for it in items]
    return ids if all(isinstance(v, str) and v.strip() for v in ids) else None


def subset_parent(path: str, data: dict, items: list) -> list | None:
    """拆页的页台账(granularity §(d)「小节数 > 区间上限 → 拆成多页」):`subset_of` 是同目录单元台账的裸文件名。
    回单元台账的 visuals,由 visual_recheck 与页卡逐条重算;这里另核:单元台账本身完整(每条是对象、id 唯一)、
    两本 source_hashes 相同、页台账每条与单元台账同 id 条目一字不差、同目录里**合格的**同 subset_of 页台账
    合起来覆盖单元台账(拆页漏分的图会掉在两页之间,哪页的闭包闸都不查它)。合格 = 完整台账、hashes 与单元台账
    相同、每条与单元台账一字不差;不合格的同名兄弟不计入覆盖,记警告。参与覆盖的页台账名写进报告 visual_subset,
    陈旧的页台账(没有对应页面)也会算进去,所以编排要核对这份名单等于实际页集合。闭包闸照旧只按本页台账查本页。
    单元台账读不了或不完整:记错、回 None(重算没法跑)。2026-11-08 起,起因 课程 A v2 拆页 12 页全报「台账里没有」。"""
    n0 = len(errors)
    rel = data.get("subset_of")
    if not isinstance(rel, str) or not rel or "\0" in rel or rel in (".", "..") or os.path.basename(rel) != rel:
        errors.append(f"视觉台账的 subset_of 必须是同目录单元台账的裸文件名(不带目录),现在是 {rel!r}")
        return None
    real = os.path.realpath(path)
    base = os.path.dirname(real)
    whole_path = os.path.realpath(os.path.join(base, rel))
    if whole_path == real or os.path.dirname(whole_path) != base:
        errors.append(f"subset_of {rel!r} 解析到 {whole_path},不是页台账同目录里的另一本台账")
        return None
    try:
        whole = json.loads(open(whole_path, encoding="utf-8").read())
    except (OSError, ValueError) as e:
        errors.append(f"subset_of 指向的单元台账 {rel!r} 读不到或不是合法 JSON:{e} —— 拆页的页台账没法核")
        return None
    wids = entry_ids(whole.get("visuals")) if isinstance(whole, dict) else None
    if not emitted_visual_ledger(whole) or "subset_of" in whole or wids is None or len(set(wids)) != len(wids):
        errors.append(f"subset_of 指向的 {rel!r} 不是 verify_source_manifest.py --emit-visual 生成的完整单元台账"
                      f"(不能是另一本页台账;计数要与条目数相符;每条是对象、id 是非空字符串且不重复)")
        return None
    wmap = dict(zip(wids, whole["visuals"]))
    if whole.get("source_hashes") != data.get("source_hashes"):
        errors.append(f"页台账与单元台账 {rel!r} 的 source_hashes 不同 —— 两本台账不属于同一批源")
    if entry_ids(items) is None:
        errors.append("页台账的 visuals 里有不是对象、或 id 不是非空字符串的条目")
        return whole["visuals"]
    bad = [it["id"] for it in items if wmap.get(it["id"]) != it]
    if bad:
        errors.append(f"拆页的页台账有 {len(bad)} 条与单元台账 {rel!r} 的同 id 条目不同或单元台账里没有:"
                      f"{bad[:8]}{'…' if len(bad) > 8 else ''} —— 页台账只能从单元台账原样摘条目,改裁决要改页卡再重新生成")

    def qualified(sib) -> bool:
        ids = entry_ids(sib.get("visuals"))
        return emitted_visual_ledger(sib) and ids is not None and sib.get("source_hashes") == whole.get("source_hashes") \
            and all(wmap.get(v) == it for v, it in zip(ids, sib["visuals"]))

    covered, pages, rejected = set(), [], []
    for name in sorted(os.listdir(base)):
        if not name.endswith(".json"):
            continue
        try:
            sib = json.loads(open(os.path.join(base, name), encoding="utf-8").read())
        except (OSError, ValueError):
            if name.endswith("_视觉台账.json"):
                warnings.append(f"同目录的 {name} 读不了,没算进拆页覆盖;它若是本单元的页台账,覆盖检查就少了一页")
            continue
        if not isinstance(sib, dict) or sib.get("subset_of") != rel:
            continue
        if qualified(sib):
            pages.append(name)
            covered |= {it["id"] for it in sib["visuals"]}
        else:
            rejected.append(name)
    if rejected:
        warnings.append(f"这些台账声明了 subset_of={rel!r} 但不合格(不完整、hashes 不同或条目与单元台账不同),"
                        f"没算进拆页覆盖:{rejected}")
    if (lost := [v for v in wmap if v not in covered]):
        errors.append(f"单元台账 {rel!r} 有 {len(lost)} 条不在任何一本合格页台账里:{lost[:8]}{'…' if len(lost) > 8 else ''}"
                      f" —— 拆页把它们漏了,哪一页的闭包闸都不会查"
                      + ("(本页台账不合格、没算进覆盖,这些多半是本页的条目:先修上面那条)"
                         if os.path.basename(real) not in pages else ""))
    SUBSET_REPORT.update(unit_ledger=whole_path, pages=pages, rejected=rejected)
    if len(errors) == n0:
        print(f"  视觉台账 ✅ 拆页子集:{len(items)} 条与单元台账 {rel} 逐条相同;"
              f"合格页台账 {pages} 合起来覆盖单元台账 {len(wmap)} 条(核对名单等于本单元的页)")
    return whole["visuals"]


def visual_recheck(items: list, ledger_path: str, ledger: dict) -> None:
    """严格档:从页卡重算视觉候选,与传入台账逐条比 id / action / source(审核 B-6)。

    台账是项目根的普通 JSON,只核 generated_by 与计数的话,同时改台账与 plan(或把条目改成
    dropped + 任意 reason)整页 verify 照样过。重算直接调 verify_source_manifest.emit_visual_manifest,
    判据只有一份。先按不去重比;对不上的条目再按去重结果认 —— 去重只会把 embedded/redrawn 并成
    dropped「重复于」,所以手改出来的 dropped 两头都认不了。manifest 路径取源摄取台账 sources[].manifest
    (emit 时相对 cwd 写入),按台账所在目录及其上三级、再按当前 cwd 解析,取第一个 source_id 与 sha256
    都和该行一致的。"""
    import contextlib
    import io
    import tempfile
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import verify_source_manifest as vsm   # 按需导入:只有 slides 严格档走到这里

    # 台账可能放在项目根下的子目录(课程 B:work/notes/ledgers/),manifest 却相对项目根写:往上找三级
    bases = [os.path.dirname(os.path.abspath(ledger_path))]
    for _ in range(3):
        bases.append(os.path.dirname(bases[-1]))

    def cands(rel):
        return [rel] if os.path.isabs(rel) else [os.path.join(b, rel) for b in bases] + [rel]

    def manifest_matches(path, row):
        try:
            m = json.loads(open(path, encoding="utf-8").read())
        except (OSError, ValueError):
            return False
        return isinstance(m, dict) and m.get("source_id") == row.get("source_id") \
            and m.get("sha256") == row.get("sha256")

    manifests = []
    for n, row in enumerate(ledger.get("sources") or [], 1):
        rel = row.get("manifest") if isinstance(row, dict) else None
        if not isinstance(rel, str) or not rel:
            errors.append(f"源摄取台账第 {n} 行没有 manifest 路径 —— 视觉台账没法从页卡重算;"
                          f"用当前 verify_source_manifest.py --emit 重新生成源摄取台账")
            return
        hit = next((c for c in cands(rel) if manifest_matches(c, row)), None)
        if not hit:
            errors.append(f"源摄取台账第 {n} 行的 manifest {rel!r} 找不到、读不了,或 source_id / sha256 与该行不符"
                          f"(按台账所在目录及其上三级、当前目录解析)—— 视觉台账没法从页卡重算。"
                          f"中间产物已清掉的旧页:改用 --spec-level 0,或把 work/ingest 恢复回来再验")
            return
        manifests.append(hit)
    order = None
    if isinstance(ss := ledger.get("source_set"), dict) and isinstance(ss.get("path"), str):
        try:
            order = [r.get("source_id") for r in json.loads(open(ss["path"], encoding="utf-8").read())
                     .get("sources") or [] if isinstance(r, dict)]
        except (OSError, ValueError, AttributeError):
            order = None   # 与 emit 时不给 --source-set 同口径:按 manifest 顺序定主条目

    def emit(dedupe):
        """{id: 台账条目};重算失败回错误串。vsm 的全局 errors / warnings 用完回滚,不污染。"""
        n_err, n_warn = len(vsm.errors), len(vsm.warnings)
        try:
            with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
                out = os.path.join(d, "visual.json")
                vsm.emit_visual_manifest(manifests, out, ledger.get("unit") or "", dedupe=dedupe, order=order)
                doc = json.loads(open(out, encoding="utf-8").read()) if os.path.isfile(out) else None
        except Exception as e:   # noqa: BLE001  重算出什么错都算闸没跑通,不能当一致
            return f"{type(e).__name__}: {e}"
        finally:
            got = vsm.errors[n_err:]
            del vsm.errors[n_err:], vsm.warnings[n_warn:]
        if doc is None:
            return "; ".join(got) or "没产出视觉台账"
        return {v.get("id"): v for v in doc.get("visuals") or [] if isinstance(v, dict)}

    raw = emit(False)
    if isinstance(raw, str):
        errors.append(f"视觉台账从页卡重算失败:{raw[:300]} —— 视觉台账没法核对,先修页卡再验")
        return
    norm = lambda v: v.strip() if isinstance(v, str) else v   # noqa: E731
    mine = {norm(it.get("id")): it for it in items if isinstance(it, dict)}
    bad = [f"{v}(页卡里没有)" for v in mine if v not in raw]
    bad += [f"{v}(台账里没有)" for v in raw if v not in mine]
    deduped = None
    for vid in (v for v in mine if v in raw):
        want, have = raw[vid], mine[vid]
        if norm(have.get("source")) != norm(want.get("source")):
            bad.append(f"{vid}(source 台账 {have.get('source')!r} ≠ 页卡 {want.get('source')!r})")
        elif norm(have.get("action")) != want.get("action"):
            if deduped is None:
                deduped = emit(True)
            if isinstance(deduped, str):
                bad.append(f"{vid}(action 台账 {have.get('action')!r} ≠ 页卡 {want.get('action')!r};"
                           f"去重重算失败:{deduped[:200]})")
            elif norm(have.get("action")) != (deduped.get(vid) or {}).get("action"):
                bad.append(f"{vid}(action 台账 {have.get('action')!r} ≠ 页卡 {want.get('action')!r},"
                           f"去重后也不是)")
    if bad:
        errors.append(f"视觉台账与页卡不一致:{bad[:8]}{'…' if len(bad) > 8 else ''} —— 台账只能由 "
                      f"verify_source_manifest.py --emit-visual 从页卡生成,改裁决要改页卡再重新生成")
    else:
        print(f"  视觉台账 ✅ 与页卡逐条重算一致({len(raw)} 条)")


def source_audit(html: str, path: str, lang: str) -> None:
    """源摄取台账对账:HTML 里自报的页数必须等于**逐页 page card 数出来的**真实统计。

    与 `--visual-manifest` 是两条独立的闸,职责不重叠:
      * 源摄取台账关「漏页、没读、重复页、过期缓存」——「内容页 N + 弃页 M = 总页数 P」
        这三个数以前完全由 agent 自报,可以内部自洽而与 PDF 毫无关系;
      * 视觉台账关「承重视觉没进成品」。
    台账本身(hash / 页集合 / chunk 并集 / 逐页裁决)由 `verify_source_manifest.py` 验,
    这里只做「成品页 ↔ 台账」这一段对账。
    """
    try:
        data = json.loads(open(path, encoding="utf-8").read())
    except (OSError, ValueError) as e:
        errors.append(f"--source-manifest 读不到或不是合法 JSON:{e} —— 源摄取闸没跑")
        return
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        errors.append(f"源摄取台账的 schema_version 无效:{path} —— 用 "
                      f"`verify_source_manifest.py --emit` 生成,别手写")
        return
    t = data.get("totals") or {}
    for k in ("pages", "content_pages", "dropped_pages"):
        # `type(x) is int` 而不是 isinstance:bool 是 int 的子类,`"pages": true` 会过 isinstance
        if type(t.get(k)) is not int or t[k] < 0:
            errors.append(f"源摄取台账的 totals.{k}={t.get(k)!r} 不是非负整数 —— 没有真值就没有对账物")
            return
    # **空台账不是通过**:sources=0 / pages=0 的台账让这条闸跑了,但对账的集合是空的 ——
    # 这个 skill 栽过两次的同一种形状(v0.15.0 的两个 fail-open)
    if not t.get("sources") or t["pages"] <= 0:
        errors.append(f"源摄取台账是空的(sources={t.get('sources')!r},pages={t['pages']}) —— "
                      f"空集不是「全部合格」,先跑 verify_source_manifest.py 摄取真实的源")
        return
    # 台账自身要先自洽:内容页 + 弃页必须等于总页数。不查这一条的话,一份残缺摄取
    # (17 页有卡、总数写 42)产出的台账能当真值用,等于把自报台账换了个地方
    if t["content_pages"] + t["dropped_pages"] != t["pages"]:
        errors.append(f"源摄取台账自身不平:内容页 {t['content_pages']} + 弃页 {t['dropped_pages']}"
                      f" ≠ 总页数 {t['pages']} —— 台账本身就没盖住全部页,"
                      f"先跑 `verify_source_manifest.py` 修到全绿再 --emit")
        return
    if data.get("status") == "blocked" or t.get("blocked_pages"):
        errors.append(f"源摄取台账里还有 {t.get('blocked_pages', '?')} 页 blocked —— "
                      f"读不可靠的页不许出现在成品里(先解决读取,或显式记成源缺口)")
    if (lm := T[lang].LEDGER_RE.search(strip_markup(html))):
        la, lb, lc = map(int, lm.groups())
        real = (t["content_pages"], t["dropped_pages"], t["pages"])
        if (la, lb, lc) != real:
            errors.append(
                f"页覆盖台账与源摄取台账对不上:页里写「内容页 {la} + 弃页 {lb} = 总页数 {lc}」,"
                f"逐页裁决数出来的是「{real[0]} + {real[1]} = {real[2]}」 —— "
                f"自报的数字与真实页集合不符,回去核对 page card")
        else:
            print(f"  源摄取台账 ✅ 页数与逐页裁决一致({la} + {lb} = {lc};"
                  f"{t.get('sources', '?')} 份源)")
    else:
        errors.append("页里没有机器可读的台账行「内容页 N + 弃页 M = 总页数 P」,"
                      "而 --source-manifest 给了真值 —— 补上这一行才能对账(slides-mode §2)")
    # 页锚不得超出真实页数。多份源时只能拿**最大的那一份**当上界(页锚不带源身份),
    # 单源模块下这条是精确的;多源下它拦的是「p.300 这种明显编造的锚」。
    # 正文节标题不看:它带源 id,合并前由 slot_check.head_anchor_check 按该源自己的页数查过(可以引没摄取的习题课、作业)。
    cap = t.get("max_pages_in_one_source") or t["pages"]
    # 〔补充源:…〕里的页码指的是**覆盖集之外**的材料,拿本课页数当上界会误伤
    body = re.sub(r'<span class="sec-num"[^>]*>\s*\d+\s*</span>.*?(?=<span class="(?:sec-gist|chev)"|</summary>)', " ", html, flags=re.S)
    body = T[lang].SUPP_TAG_RE.sub(" ", strip_markup(note_text(body)))
    over = sorted({int(g) for m in T[lang].PAGE_NUM_RE.finditer(body)
                   for g in re.findall(r"\d+", m.group()) if int(g) > cap})
    if over:
        errors.append(f"页锚超出真实页数:{over[:8]}{'…' if len(over) > 8 else ''}"
                      f"(单份源最多 {cap} 页)—— 指不到的页码等于没有出处")


def kv_ids(comments, key):
    """从一批注释正文里摘 `key:a,b` 的 ID 集合。`unit:` / `q:` 两侧共用同一套语法。
    goal:none 是「本节不服务目标」的写法(plan 的 goal 为空时写,写作摘要 B 节),不是 ID:以前它被当成目标「none」,
    对齐闸报「目标没有题考它」,整页都是 none 时还把题判成指向不存在的目标(课程 B 7 第 2 条)。只对 goal 这样处理:
    考点节写 exam:none 不是合法写法,照旧当 ID 收,对账会报出来(第 2 批读审 Fable N2)。"""
    out = set()
    for c in comments:
        for kv in c.split():
            if kv.startswith(key + ":"):
                out |= {v for v in kv[len(key) + 1:].split(",") if v and not (key == "goal" and v == "none")}
    return out


def _ne_list(v):
    return isinstance(v, list) and bool(v)


def _ne_str(v):
    return isinstance(v, str) and bool(v.strip())


def _ref_list(v):
    """题号表:非空、元素都是非空字符串、不重复。"""
    return isinstance(v, list) and bool(v) and all(_ne_str(r) for r in v) and len(set(v)) == len(v)


def _vol(text):
    """体量(中文字 + 英文词);跨语种比大小时用它,避免 body_size 两套单位打架。"""
    c, w = counts(text)
    return c + w


def page_keys(html, path):
    """这一页的身份:`<body data-page>` 与文件名主干。考点图谱的 assigned_pages 对它匹配。"""
    m = re.search(r'<body[^>]*\bdata-page="([^"]*)"', html)
    stem = os.path.splitext(os.path.basename(path))[0]
    return {k for k in ((m.group(1).strip() if m else ""), stem) if k}


def check_prereqs(html, secs, names, lang):
    """必要前置:每项要么在页里有加粗定义点(正文/词表),要么写进「读前须知」= 声明为读者已会。

    这一条与体量无关 —— "这一节比较短" 豁免不了 "读者根本没被建立起这个概念"。
    """
    quote = lambda s: re.sub("[′’]", "'", s)   # noqa: E731  撇号写法不同(x′ / x')算同一个名字
    html = quote(html)
    pre = re.search(r'id="prereq"(.*?)</section>', html, re.S)
    pre_text = strip_markup(pre.group(1)) if pre else ""
    gloss = re.search(r'id="glossary"(.*?)</section>', html, re.S)
    body = quote("\n".join(secs))
    for name in sorted(n for n in names if isinstance(n, str) and n.strip()):
        name = quote(name.strip())
        in_pre = find_term(name, pre_text, lang)
        d = bold(name, body, lang)
        in_gloss = bool(gloss and bold(name, gloss.group(1), lang))
        if not (in_pre or d or in_gloss):
            errors.append(f"必要前置「{name}」在页里没有建立 —— 考点图谱把它列为前置,"
                          f"正文里既没有加粗定义点,「读前须知」也没声明读者已会。"
                          f"二选其一:写进正文,或写进读前须知的「假定你已经会」")
        elif d and not in_pre and find_term(name, strip_markup(body[:d.start()]), lang):
            warnings.append(f"必要前置「{name}」在首次加粗定义之前就被裸用 —— "
                            f"看是承重使用(要调顺序)还是议程里先点名(合法)")


def ai_dep(html, lang):
    """正文里「回头问 AI」的说法。英文那条正则要求句首,而去掉标签以后段落、列表项连成一行:先在每个块的开头补一个句点。"""
    if lang != "zh":
        html = re.sub(r"(<(?:p|li|td|th|dd|div|h\d|blockquote|summary|figcaption)\b[^>]*>)", r"\1. ", html)
    return T[lang].AI_DEP_RE.findall(strip_markup(note_text(html)))


def map_han(targets, lang) -> str | None:
    """英文项目的考点图谱里,会印上页面的字段有汉字 → 一句话。前置名还要在正文里逐字出现,中文图谱对不上英文页。
    section_packet 写作前也查这一条。题干、答案照抄原卷,不在这里。"""
    if lang == "zh":
        return None
    bad = [f"{t.get('id')}.{k}" for t in targets if isinstance(t, dict) for k in ("topic", "prerequisites", "common_traps")
           if re.search("[一-鿿]", str(t.get(k) or ""))]
    return (f"输出语言是 {lang},考点图谱里却有 {len(bad)} 个字段是中文:{'、'.join(bad[:12])}{'…' if len(bad) > 12 else ''} —— "
            "译成英文,另存成项目根的 <course>_考点图谱.json;中文原件移到 work/exam/" if bad else None)


def exam_pair(tok):
    """练习侧 exam: 标注 `E01.judge` → ("E01", "judge");没带合法动作 → (tok, "")。
    按最后一个点切,后缀是五种动作之一才算动作,ID 自带点也不会误切。"""
    tid, _, act = tok.rpartition(".")
    return (tid, act) if tid and act in EXAM_ACTIONS else (tok, "")


def exam_layer(html, secs, args, lang):
    """考试目标层。自门控:三个触发源都不在场就整族跳过(mastery 产物零回归)。"""
    # 正文侧只到考点;练习侧写成 `考点.动作`(严口径,objective-profiles §11),双向映射按考点对账
    body_ids = {exam_pair(v)[0] for v in kv_ids(UNIT_RE.findall(html), "exam")}
    # 练习侧只从**绑定到真实题目**的结构里取(v0.15.0)。以前是全页扫 `<!-- q: … -->`,
    # 一条谁也没绑上的注释就能让某个考点显示"练习映射 ✔",而页里一道题都没有。
    items = quiz_items(html)
    prac_pairs = {exam_pair(v) for v in q_ids(items, "exam")}
    prac_ids = {tid for tid, _ in prac_pairs}
    head = re.search(r"<h1\b.*?(?=<section\b|$)", html, re.S)
    declared = bool(head and T[lang].EXAM_DECL_RE.search(strip_markup(head.group(0))))   # 写了就自动按 exam 档验收,不靠人记得带 --objective
    if not (body_ids or prac_ids or args.exam_map or declared or args.objective == "exam"):
        return
    is_exam = args.objective == "exam" or declared
    print("  [考试目标层" + (" · 备考版" if is_exam else "") + "]")

    # 双向映射:一个考点要么两侧都有,要么就不该出现。单侧 = 闸没跑,不是"部分通过"
    if (no_prac := sorted(body_ids - prac_ids)):
        errors.append(f"这些考试目标只有正文、没有练习或自测:{no_prac} —— "
                      f"读者能读懂 ≠ 考试条件下做得对,每个考点必须有一道题(自测节或练习节里"
                      f"写 `<!-- q: tests:… exam:… -->`)")
    if (no_body := sorted(prac_ids - body_ids)):
        errors.append(f"这些考试目标只有练习、没有正文解释:{no_body} —— "
                      f"只给题不给解释就是把理解外包给读者(正文小节标注里补 `exam:`)")
    if (bare := sorted(t for t, a in prac_pairs if not a)):
        errors.append(f"这些练习的 exam: 没带合法的题型动作:{bare} —— 写成 `考点ID.动作`(如 `E1.judge`),"
                      f"动作是小写的 {sorted(EXAM_ACTIONS)} 之一;同一考点的不同动作是不同题型,要分开验收")
    # 一题对同一考点只算一种动作(和图谱侧「每题恰好一个动作」同一条),否则一道题就能顶掉两种问法
    dbl = set()
    for it in items:
        ts = [t for t, a in map(exam_pair, it["exam"]) if a]
        dbl |= {t for t in ts if ts.count(t) > 1}
    if dbl:
        errors.append(f"这些考点在同一道题里标了不止一个动作:{sorted(dbl)} —— 只标评分点所在的那个动作;"
                      f"两种动作都要练,就出两道题")

    if not args.exam_map:
        if is_exam:
            errors.append("备考版必须给 --exam-map <course>_考点图谱.json —— "
                          "考试覆盖闸没有对账物,「每个考点都被覆盖」无从验证")
        print(f"  考试目标 正文 {len(body_ids)} 个 · 练习 {len(prac_ids)} 个"
              f"(未给 --exam-map,只查了双向映射与动作写法)")
        return

    try:
        data = json.loads(open(args.exam_map, encoding="utf-8").read())
    except (OSError, ValueError) as e:
        errors.append(f"--exam-map 读不到或不是合法 JSON:{e} —— 考试覆盖闸没跑")
        return
    targets = data.get("targets") if isinstance(data, dict) else data
    if not isinstance(targets, list) or not targets:
        errors.append(f"考点图谱里没有非空的 targets 数组:{args.exam_map} —— 没有对账物")
        return
    if (han := map_han(targets, lang)):
        errors.append(han)

    keys, seen, mine, prereqs = page_keys(html, args.html_path), {}, [], set()
    assigned, unassigned, acts_of = [], [], {}
    for n, t in enumerate(targets, 1):
        if not isinstance(t, dict) or not _ne_str(t.get("id")):
            errors.append(f"考点图谱第 {n} 条缺合法的 id(非空字符串):{t!r}")
            continue
        tid = t["id"].strip()
        if tid in seen:
            errors.append(f"考点图谱里 id 重复:{tid!r}(第 {seen[tid]} 条与第 {n} 条)")
            continue
        seen[tid] = n
        # 可回溯性(objective-profiles §6.3):派生的考点分析不是证据,原题与官方答案才是
        if not _ref_list(t.get("question_refs")):
            errors.append(f"考点 {tid} 没有合法的 question_refs(非空、不重复的字符串数组) —— "
                          f"回不到具体试卷题号的「高频考点」是猜出来的,不是数出来的")
        if not _ne_list(t.get("years")):
            errors.append(f"考点 {tid} 没有 years —— 考点必须能回到具体年份/考试期次")
        if not (_ne_list(t.get("official_solution_anchors"))
                or _ne_str(t.get("no_official_solution"))):
            errors.append(f"考点 {tid} 既没有 official_solution_anchors,也没写 "
                          f"no_official_solution 理由 —— 期望步骤与评分点由官方答案定义")
        if not _ne_list(t.get("course_source_anchors")) and not (
                t.get("exam_only_delta") is True and _ne_str(t.get("delta_reason"))):
            errors.append(f"考点 {tid} 没有 course_source_anchors —— 课程源里确实找不到,"
                          f"就登记 exam_only_delta:true + delta_reason(objective-profiles §6.4),"
                          f"别让它无声地既不在课程里也不在台账里")
        for c in (t.get("conflicts") or []):
            if not (isinstance(c, dict) and _ne_str(c.get("resolution"))):
                errors.append(f"考点 {tid} 的 conflicts 条目没有 resolution —— "
                              f"官方答案与正文口径冲突必须裁决**并记录**:{c!r}")
        # 严口径(objective-profiles §7):同考点 + 同题型动作才算同一类题,动作不同就在本考点 actions[] 里另起一条
        if "observable_action" in t:
            errors.append(f"考点 {tid} 还在考点层写单值 observable_action —— 已改为 actions[]:"
                          f"每种题型动作一条,各列自己的 question_refs")
        acts, n0 = t.get("actions"), len(errors)
        if not _ne_list(acts):
            errors.append(f"考点 {tid} 没有 actions(非空数组) —— 每道题都要标题型动作;同考点不同动作分条记,"
                          f"不能笼统算成同一类题")
        else:
            names, owned, ok = set(), [], _ref_list(t.get("question_refs"))
            for a in acts:
                if not isinstance(a, dict):
                    errors.append(f"考点 {tid} 的 actions 条目不是对象:{a!r} —— "
                                  f"每条写 {{observable_action, question_refs}}")
                    ok = False
                    continue
                name = a.get("observable_action")
                if not isinstance(name, str) or name not in EXAM_ACTIONS:
                    errors.append(f"考点 {tid} 的 actions 条目 observable_action={name!r} "
                                  f"不在 {sorted(EXAM_ACTIONS)} 内")
                elif name in names:
                    errors.append(f"考点 {tid} 的动作 {name} 出现了两条 —— 同一动作的题并进同一条")
                else:
                    names.add(name)
                if _ref_list(a.get("question_refs")):
                    owned += a["question_refs"]
                else:
                    errors.append(f"考点 {tid} 的动作 {name} 没有合法的 question_refs"
                                  f"(非空、不重复的字符串数组)")
                    ok = False
            # 题号表全都合法才对账,免得一处类型错连带出一串假报;条目内重复已被 _ref_list 拦下
            if ok:
                refs = set(t["question_refs"])
                if (dup := sorted({r for r in owned if owned.count(r) > 1})):
                    errors.append(f"考点 {tid} 的题 {dup} 挂在多个动作下 —— 一道题只标一个动作,"
                                  f"按评分点落在哪种动作上来定")
                if (lost := sorted(refs - set(owned))):
                    errors.append(f"考点 {tid} 的题 {lost} 没有归到任何动作 —— 每道题都要标题型动作")
                if (extra := sorted(set(owned) - refs)):
                    errors.append(f"考点 {tid} 的 actions 里有题 {extra} 不在本考点 question_refs 里")
            # actions[] 自身有错就不拿它去查页面的动作覆盖:图谱错只报图谱,不连带冤枉页面
            if len(errors) == n0:
                acts_of[tid] = names
        if (cf := t.get("confidence")) is not None and cf not in EXAM_CONFIDENCE:
            errors.append(f"考点 {tid} 的 confidence={cf!r} 不在 {sorted(EXAM_CONFIDENCE)} 内")
        pages = t.get("assigned_pages") or []
        (assigned if _ne_list(pages) else unassigned).append(tid)
        if not _ne_list(pages) or (keys & set(p for p in pages if isinstance(p, str))):
            mine.append(tid)
            prereqs |= {p for p in (t.get("prerequisites") or []) if isinstance(p, str)}

    # 前置只放概念名(§7.2)。写成考点 id 时,页面在读前须知里列出 id 就能过 check_prereqs,读者却读不出要先会什么
    if (idpre := sorted({f"{t['id'].strip()}←{p.strip()}" for t in targets
                         if isinstance(t, dict) and _ne_str(t.get("id"))
                         for p in (t.get("prerequisites") or []) if isinstance(p, str) and p.strip() in seen})):
        errors.append(f"考点图谱的 prerequisites 里写了考点 id:{idpre[:6]}{'…' if len(idpre) > 6 else ''} —— "
                      f"前置只放概念名(objective-profiles §7.2):换成被依赖考点建立的概念名"
                      f"(如「条件概率与全概率公式」),页面在读前须知或正文加粗写出这个名字")

    if assigned and unassigned:
        errors.append(f"考点图谱里有的考点指派了页、有的没指派:{sorted(unassigned)} —— "
                      f"没指派的那些没有任何一页认领,课程级覆盖就是虚的。"
                      f"要么全部写 assigned_pages,要么全都不写")

    mine_set = set(mine)
    if (miss_body := sorted(mine_set - body_ids)):
        errors.append(f"这些考试目标在本页没有正文映射:{miss_body} —— "
                      f"图谱说本页覆盖它,正文里却没有任何 `<!-- unit: … exam:{miss_body[0]} -->`")
    if (miss_prac := sorted(mine_set - prac_ids)):
        errors.append(f"这些考试目标在本页没有练习/自测映射:{miss_prac} —— "
                      f"「能在考试条件下做对」必须由题来验收,不是由正文长度")
    if (orphan := sorted((body_ids | prac_ids) - set(seen))):
        errors.append(f"页里这些 exam: 标注指向图谱里不存在的考试目标:{orphan}")
    if (elsewhere := sorted((body_ids | prac_ids) & set(seen) - mine_set)):
        warnings.append(f"本页标了图谱指派给别页的考点:{elsewhere} —— "
                        f"作为回访/复习是合法的,确认不是指派写错了")
    # 严口径(objective-profiles §7、§11):本页认领的考点,actions[] 里每种动作都要有一道对应动作的题
    done = {}
    for t, a in prac_pairs:
        done.setdefault(t, set()).add(a)
    for tid in sorted(mine_set):
        if (lack := sorted(acts_of.get(tid, set()) - done.get(tid, set()))):
            errors.append(f"考点 {tid} 的动作 {lack} 在本页没有对应练习 —— 每种动作至少一道 "
                          f"`exam:{tid}.{lack[0]}` 的题;练过一种问法不等于练过另一种")
    if (stray := sorted(f"{t}.{a}" for t, a in prac_pairs
                        if a and t in acts_of and a not in acts_of[t])):
        errors.append(f"这些练习标的动作不在该考点的 actions[] 里:{stray} —— "
                      f"真题没考这种问法,就不算考点覆盖;题可以留,只写 tests:")
    n_act = sum(len(acts_of.get(t, ())) for t in mine_set)
    n_done = sum(len(acts_of.get(t, set()) & done.get(t, set())) for t in mine_set)
    print(f"  考试目标 图谱 {len(seen)} 个 · 本页 {len(mine)} 个 · "
          f"正文映射 {len(mine_set & body_ids)} · 练习映射 {len(mine_set & prac_ids)} · "
          f"动作映射 {n_done}/{n_act}")
    if not han:                       # 图谱是中文时每一条都会报「没有建立」,上面那句已经说清楚了
        check_prereqs(html, secs, prereqs, lang)

    if not is_exam:
        return
    # --- 以下只在备考版跑(objective-profiles §2.3 的三条防退化闸 + §13 的必带视觉)---
    if not args.visual_manifest:
        errors.append("备考版必须给 --visual-manifest —— 「必带视觉证据有没有被压成纯文字」"
                      "只有视觉台账这条闸能查(全判 text-replaced 也行,但要逐条写理由)")
    if (ai := ai_dep(html, lang)):
        errors.append(f"页面里出现「回头问 AI」式的路径({len(ai)} 处:{ai[:3]})—— 备考版必须能独立"
                      f"学习/复习/自测/纠错;补不上的地方按待查清单显式标注为缺口,"
                      f"不能把理解外包给对话式 AI")
    if (cheat := re.search(r'id="cheatsheet"(.*?)</section>', html, re.S)):
        cn = _vol(strip_markup(cheat.group(1)))
        bn = sum(_vol(strip_markup(b)) for b in secs)
        print(f"  速查表 {cn} · 正文精读 {bn}")
        if bn and cn >= bn:
            errors.append(f"速查表体量({cn})≥ 正文精读总体量({bn})—— cheat sheet 只能是"
                          f"附录或伴随产物,不能替代完整备考页(objective-profiles §2.3)")


def check_quiz_items(items, goals):
    """spec-first 页面的**逐题**体检:题号 / 题干 / 折叠答案 / data-tests / 目标存在。

    「同一个 ID 在正文的 goal: 与某条 q: 注释里各出现一次」不等于有题考它 —— 覆盖是由
    **真实题目**构成的。所以这里逐题查,而不是比两个全局集合(v0.15.0 修的 fail-open)。
    `<li class="quiz-item">` 是练习题(只有题干、答案在别处),不查答案那一条。
    """
    if not items:
        errors.append(f"页里标了 {len(goals)} 个 goal: 目标,却一道绑定到题目的自测题都没有 —— "
                      f"孤立的 `<!-- q: tests:… -->` 注释不算题。在 `## 🧪 自测` 里写编号题,"
                      f"注释紧贴题干上一行(见 references/md-note-spec.md 自测节)")
        return
    for n, it in enumerate(items, 1):
        where = f"第 {it['num'] or n} 题"
        if it["tag"] == "details" and not it["num"]:
            errors.append(f"{where}没有题号徽标 <span class=\"qn\"> —— 题号是题目的身份")
        if not it["stem"]:
            errors.append(f"{where}题干可见文本为空 —— 空题干考不了任何目标")
        if it["tag"] == "details" and not (it["answer"] or "").strip():
            errors.append(f"{where}的答案是空的 —— 检索练习要求「先自己答、再展开核对」,"
                          f"没有答案就没有核对物(答案写在 <details> 里,别以 `>` 开头)")
        if not it["tests"]:
            errors.append(f"{where}没有 tests: 目标 —— 走了 spec-first 3A 的材料每道题都要"
                          f"标它考哪个目标,漏一道这道题就不进对齐闸")
        elif goals and (bad := sorted(it["tests"] - goals)):
            errors.append(f"{where}指向正文里不存在的目标 {bad}")


def spec_level_1(html, secs, args, lang):
    """SPEC 扩展验收闸。默认关;`--spec-level 1` 打开。"""
    print("  [spec-level 1]")
    t, text = T[lang], strip_markup(note_text(html))

    # 术语拓扑序（CL-1）
    n_terms, bad = term_topology(html, secs, lang)
    if n_terms is None:
        print("  术语拓扑序 —(术语表不是 `- **术语**:释义` 规范写法,跳过)")
    else:
        print(f"  术语拓扑序 {n_terms - len(bad)}/{n_terms} 条术语先定义后使用")
        if bad:
            # 只报警不判死:脚本分不清「承重使用」与「议程里先点个名」。实测有的讲
            # 在开篇议程里先列出几个缩写、后文才定义 —— 那是合法的
            # 预告,不是先用后定义。人来判这一条,机器只负责把候选找出来。
            warnings.append(f"这些术语裸文本出现在首次加粗之前:{bad[:6]}"
                            f"{'…' if len(bad) > 6 else ''}。"
                            f"逐个看是**承重使用**(要修)还是议程/目录里先点名(合法)")

    # 负面清单（ST-9 / TC-6 / TC-15）
    if (leak := sorted(hits(t.SPEC_JARGON, text, lang))):
        errors.append(f"产物里出现了规范内部术语 {leak} —— 学习者不认识这些词,"
                      f"它们是生成侧的工作语言")
    if (onto := hits(t.ONTOLOGY_CLAIMS, text, lang)):
        errors.append(f"出现本体断言 {onto} —— 只能写「多数学习者在这里卡住」,"
                      f"「是不是门槛」因人而异")
    for i, b in enumerate(secs, 1):
        if not (u := UNIT_RE.search(b)) or "tier:T2" not in u.group(1):
            continue
        if (hit := hits(t.T2_BANNED, strip_markup(b), lang)):
            errors.append(f"T2 小节 #{i} 出现禁用语 {hit} —— 把卡住归因为读者笨,"
                          f"会把人推向死记硬背")

    # 自测题 lint（ST-13 / Q-C2）
    quiz = re.search(r'id="quiz"(.*?)</section>', html, re.S)
    if quiz:
        q = quiz.group(1)
        if (bad_q := hits(t.QUIZ_BANNED, strip_markup(q), lang)):
            warnings.append(f"自测题命中题面禁忌 {bad_q}(「以上皆是」无区分度;"
                            f"否定题干容易考成阅读理解)")
        exposed = len(re.findall(r'<span class="qn">', q)) - len(re.findall(r"<details", q))
        if exposed > 0:
            errors.append(f"有 {exposed} 道题的答案不在折叠块里 —— 答案与题面同屏,"
                          f"检索练习就不成立")

    # 目标 ↔ 题对齐（AL-1 / AL-2，双向标注门控）
    goals = kv_ids(UNIT_RE.findall(html), "goal")
    items = quiz_items(html)
    tested = q_ids(items, "tests")
    if goals or tested:
        check_quiz_items(items, goals)
    if goals and tested:
        print(f"  目标 {len(goals)} 个 · 被题覆盖 {len(goals & tested)} 个")
        if (naked := sorted(goals - tested)):
            warnings.append(f"这些目标没有任何题考它:{naked} —— 说了不考的目标是装饰"
                            f"(课程模式逐讲跑时,该目标若由别的讲的题覆盖,说明理由即可放行)")
        if (orphan := sorted(tested - goals)):
            errors.append(f"这些题指向不存在的目标 ID:{orphan}")
    elif goals or tested:
        # 单侧标注 = 闸没法跑。以前这里静默跳过 —— "跑过 level 1 没报"会被误读成
        # "对齐已验证"。走了 spec-first 3A 的材料两侧都必填(goal: 在单元标注,tests: 在自测节)
        errors.append(f"目标↔题对齐无法评估:goal: 标注 {len(goals)} 个 / q: tests: 标注 {len(tested)} 个 "
                      f"—— 单侧缺失,这条闸没跑。补齐另一侧标注(见 planning-spec.md 3C)")
    else:
        print("  目标↔题对齐 —(无 goal:/tests: 标注,跳过;spec-first 材料两侧必填)")


def selftest() -> int:
    """解析逻辑的最小自检:隐藏英文剔除、语种判定、区间映射。"""
    zh = T["zh"]
    assert strip_markup('<p>中文<span class="enq en-tr">English here</span></p>') == "中文"
    assert strip_markup("<svg><path d='M5 3'/></svg>正文") == "正文"
    assert strip_markup("<p>中文<math><mi>K</mi><mo>=</mo><mi>PH</mi></math></p>") == "中文"
    assert body_size("你好世界" * 10)[1:] == (BODY_CJK_MIN, BODY_CJK_MAX)
    assert body_size("hello world " * 10)[1:] == (BODY_WORD_MIN, BODY_WORD_MAX)
    assert body_size("你好世界" * 10)[0] == 40
    assert section_range(10) == (3, 5) and section_range(50) == (8, 14)
    assert section_range(200) == (12, 20)
    # 边界三点:15 进 5–9(表格写「<15」),45 进 8–14,90 进 8–14(不是 12–20)
    assert section_range(15) == (5, 9) and section_range(45) == (8, 14)
    assert section_range(90) == (8, 14) and section_range(90.5) == (12, 20)
    # slides 台账行与标题源锚:两种全角/半角写法都认
    assert zh.LEDGER_RE.search("内容页 37 + 弃页 5 = 总页数 42").groups() == ("37", "5", "42")
    assert zh.LEDGER_RE.search("内容页 1 ＋ 弃页 0 ＝ 42 页")
    assert not zh.LEDGER_RE.search("内容页很多,弃页几张")
    for head in ("3 标题 p.8–10", "3 标题 [U1-notes P. 7]", "3 标题 §3.2", "3 标题 [U1-tr 00:45:42–00:46:15]"):
        assert HEAD_ANCHOR_RE.search(head), head
    for head in ("3 标题 step.5", "3 混合比 2:15", "3 标题 §."):
        assert not HEAD_ANCHOR_RE.search(head), head
    assert GENRE_FLOOR["lecture"] > GENRE_FLOOR["conversation"]  # 讲授比对谈更严
    assert min(GENRE_FLOOR.values()) - ALARM_MARGIN > 0
    # slides 是体裁选项但没有保留率地板 —— 它跳过那一闸,不是"地板为 0"
    assert "slides" in GENRES and "slides" not in GENRE_FLOOR
    # 单元标注:整族自门控 —— 认得出标注,也认得出"页里没有标注"
    assert UNIT_RE.search("<!-- unit: mechanism tier:T2 -->")
    assert not UNIT_RE.search("<!-- 普通注释 -->")
    assert UNIT_RE.search("<!-- unit: concept tier:T0 -->").group(1) == "concept tier:T0"
    assert "mechanism" in UNIT_TYPES and "机制型" not in UNIT_TYPES
    assert T2_MAX == 3 and T2_BUDGET == 2.5      # 与 granularity-spec §1.5 对齐
    # spec-level 1 的判据面
    # note_text 先剥注释:gap 说明里的 `>` 不让后半段漏进可见文本
    assert "乙" not in note_text('<main><p>甲</p><!-- gap: a > b 乙 tier:T2 p.99 --></main>')
    assert "开集" in zh.SPEC_JARGON and "承重缺口" in zh.SPEC_JARGON
    assert all(w not in "这一节讲的是排序算法的基本框架" for w in zh.SPEC_JARGON)
    assert any(w in "以上皆是" for w in zh.QUIZ_BANNED)
    # 术语拓扑序:只认规范术语表,没有就跳过(返回 None 而不是硬猜)
    assert term_topology("<div>没有术语表</div>", ["<p>正文</p>"], "zh") == (None, [])
    g = '<section id="glossary"><ul><li><strong>归并排序</strong>:一种方法</li></ul></section>'
    assert term_topology(g, ["<p>先裸用 归并排序 </p><p><strong>归并排序</strong>:定义</p>"], "zh") == (1, ["归并排序"])
    assert term_topology(g, ["<p><strong>归并排序</strong>:定义</p><p>再用 归并排序 </p>"], "zh") == (1, [])
    # 源图解析:身份 / 可读性 / 自包含三组字段都要摘得出来,概念图不能被算成源图
    fig = ('<figure class="source-figure" data-visual-id="U1-V1-p03" data-source="L01 p.3">'
           '<img src="data:image/png;base64,AAA" alt="示例曲线" loading="lazy">'
           "<figcaption>示例曲线的说明</figcaption></figure>")
    got = source_figures(fig + '<figure class="diagram"><svg></svg></figure>')
    assert len(got) == 1 and got[0]["id"] == "U1-V1-p03" and got[0]["source"] == "L01 p.3"
    assert got[0]["alt"] == "示例曲线" and got[0]["caption"] == "示例曲线的说明"
    assert got[0]["src"].startswith("data:image/") and got[0]["also"] == []
    also = source_figures(fig.replace('data-source="L01 p.3"',
                                      'data-source="L01 p.3" data-visual-also="A-b001, A-b002"'))
    assert also[0]["also"] == ["A-b001", "A-b002"] and also[0]["id"] == "U1-V1-p03", also
    assert source_figures("<p>没有图</p>") == []
    assert _attr(' class="diagram" data-visual-id="V2"', "data-visual-id") == "V2"
    # 属性名整段相等:前缀伪属性、引号值里的字样都不算;只认规范写法 name="value"
    assert _attr(' x-data-visual-also="B"', "data-visual-also", None) is None
    assert _attr(""" title='data-visual-id="Z"' data-visual-id="A\"""", "data-visual-id") == "A"
    assert _attr(" data-visual-also='B'", "data-visual-also", None) is None      # 已知边界
    assert _attr(' data-visual-also=""', "data-visual-also", None) == ""
    # 不渲染区:注释 / template(含嵌套与未闭合)/ script / style / noscript 里的源图都不算
    for wrap in ("<!--{}-->", "<template>{}</template>", "<template><template></template>{}</template>",
                 "<template>{}", "<script type=\"text/plain\">{}</script>", "<style>{}</style>",
                 "<noscript>{}</noscript>", "<!--{}"):
        assert source_figures(wrap.format(fig)) == [], wrap
    assert source_figures("<script>var s='<!--';</script>" + fig)[0]["id"] == "U1-V1-p03"
    # 属性值里的 `<figure class="source-figure"` 不是标签
    assert source_figures("""<figure class="diagram" title='<figure class="source-figure"'>"""
                          '<svg></svg></figure>') == []
    # 页锚页码:单页与页码区间都要摘得出来,时间戳与普通小数不能误命中
    assert [m.group() for m in zh.PAGE_NUM_RE.finditer("见 p.27 与 p.3–5")] == ["p.27", "p.3–5"]
    assert [m.group() for m in zh.PAGE_NUM_RE.finditer("p.3、999;p.3, 7–999)p.3~999。p.4、2024 年;p.4、2024-slides")] == [
        "p.3、999", "p.3, 7–999", "p.3~999", "p.4", "p.4"]
    # 全角 ｐ．与「第 N 页」同样是页锚 —— 只认半角的话,换个写法就绕过上界检查
    assert [m.group() for m in zh.PAGE_NUM_RE.finditer("〔ｐ．98〕与第 99 页")] == ["ｐ．98", "第 99 页"]
    assert not zh.PAGE_NUM_RE.search("12:34 处讲到") and not zh.PAGE_NUM_RE.search("约 0.5 秒")
    assert VISUAL_ACTIONS == {"embedded", "redrawn", "text-replaced", "dropped"}
    assert set(VISUAL_IN_PAGE) < VISUAL_ACTIONS      # 只有这两种要求页里留痕
    # 考试目标层:标注解析、备考版声明、AI 依赖句式。全部自门控,认不出就等于闸没跑
    assert kv_ids(["mechanism tier:T2 goal:G1 exam:E2,E4"], "exam") == {"E2", "E4"}
    assert kv_ids(["mechanism tier:T2 goal:G1 exam:E2,E4"], "goal") == {"G1"}
    assert kv_ids(["survey tier:T0 goal:none", "concept tier:T0 goal:G2"], "goal") == {"G2"}   # none 不是目标 ID
    assert kv_ids(["concept tier:T0 goal:none exam:none"], "exam") == {"none"}   # exam:none 不放行
    assert kv_ids(["tests:G1,G3 exam:E2"], "tests") == {"G1", "G3"}
    assert kv_ids(["mechanism tier:T2"], "exam") == set()      # 没标 exam: 就是空集,不是崩
    assert kv_ids(["goal:G1 examples:X"], "exam") == set()     # 前缀相似的键不许误命中
    assert exam_pair("E01.judge") == ("E01", "judge")
    assert exam_pair("E-DP-01") == ("E-DP-01", "")              # 裸考点:没带动作
    assert exam_pair("E1.2.derive") == ("E1.2", "derive")       # 按最后一个点切,ID 自带点不误切
    assert exam_pair("E1.guess") == ("E1.guess", "")            # 后缀不是动作就不算动作
    assert exam_pair(".judge") == (".judge", "")
    assert zh.EXAM_DECL_RE.search("目标:备考版(依据 2021–2025 期末真题)")
    assert zh.EXAM_DECL_RE.search("目标:备考版")
    assert zh.EXAM_DECL_RE.search("目标:应试备考版")               # 短前缀放行
    assert not zh.EXAM_DECL_RE.search("目标:学习理解版")
    assert not zh.EXAM_DECL_RE.search("目标:学习理解版(另有备考版,见同目录)")  # 交叉引用不误判
    assert not zh.EXAM_DECL_RE.search("读者:准备期末的本课学生")   # 只认「目标:」那一行
    assert zh.AI_DEP_RE.search("这一步没展开,可以问 AI 补一下")
    assert len(ai_dep("<main><ul><li>Ask Gemini.</li></ul></main>", "en")) == 1 and ai_dep("<main><p>We ask the LLM to rank.</p></main>", "en") == []
    assert zh.AI_DEP_RE.search("建议询问 ChatGPT 了解细节")
    assert zh.AI_DEP_RE.search("If unclear, ask an LLM for the derivation.")
    assert not zh.AI_DEP_RE.search("这一步课程材料未给出,已收进待查清单")
    assert not zh.AI_DEP_RE.search("本讲讨论 ChatGPT 的对齐方法与 RLHF")   # 讲 AI 的课不误伤
    assert EXAM_ACTIONS == {"derive", "calculate", "judge", "explain", "select"}
    assert "both" not in OBJECTIVES              # both 不是单页的验收档,两份各验一次
    assert _ne_list([1]) and not _ne_list([]) and not _ne_list("abc") and not _ne_list(None)
    assert _ne_str(" x ") and not _ne_str("  ") and not _ne_str(None) and not _ne_str(["x"])
    assert page_keys('<body data-page="U3">', "/tmp/EX2026_备考版.html") == {"U3", "EX2026_备考版"}
    # 自测 / 练习题:tested 只能从**绑定过**的结构生成,裸注释一条都不认
    qi = quiz_items('<details class="quiz-item" data-tests="G1,G3" data-exam="E2">'
                    '<summary><span class="qn">2</span><span>题干在这</span>'
                    '<span class="reveal">点击看答案 ▸</span></summary>'
                    '<div class="self-a">答案在这</div></details>')
    assert len(qi) == 1 and qi[0]["tests"] == {"G1", "G3"} and qi[0]["exam"] == {"E2"}
    assert qi[0]["num"] == "2" and qi[0]["stem"] == "题干在这" and qi[0]["answer"] == "答案在这"
    assert quiz_items("<!-- q: tests:G1 --><!-- q: tests:G9 -->") == []   # 孤立注释不是题
    assert q_ids(qi, "tests") == {"G1", "G3"} and q_ids([], "tests") == set()
    li = quiz_items('<li class="quiz-item" data-tests="G4">练习题干</li>')
    assert li[0]["tests"] == {"G4"} and li[0]["answer"] is None and li[0]["stem"] == "练习题干"
    assert STRAY_Q_RE.search("<!-- q: tests:G1 -->") and not STRAY_Q_RE.search("<!-- unit: q -->")
    h, s = caption_audit([{"id": "A", "caption": "左上（bbox 0,10–100,80）：示例图〔图源：S p.1〕"},
                          {"id": "B", "caption": "整页版：比裁剪图多了页面标题"},
                          {"id": "C", "caption": "随机裁剪图像做增强；预测框 bbox 与真值框"},
                          {"id": "D", "caption": "示例图乙〔图源：crops/p0001-b001.png〕"}], "zh")
    assert h == [("A", "bbox 0")] and s == [("B", "裁剪图")], (h, s)
    print("selftest ✅")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("html_path", nargs="?")
    ap.add_argument("--minutes", type=float, help="音频时长(分钟),给了才检查小节数区间")
    ap.add_argument("--transcript", action="append", metavar="PATH",
                    help="源材料路径(.txt/.srt);给了才检查内容保留率(只查中文源)。**可重复**——"
                         "笔记合成了多个来源时(课程模式的字幕 + 网页课件)必须把它们都给上,"
                         "否则分母偏小、比值虚高,65%% 的闸门就失去参照")
    ap.add_argument("--no-transcript-reason", metavar="理由",
                    help="非 slides 页确实没有逐字稿时的显式放行:保留率闸不跑,只出警告并把理由写进报告。"
                         "不给 --transcript 也不给它 = spec-level 1 硬失败、spec-level 0 警告")
    ap.add_argument("--md", help="对应的 _学习笔记.md;默认按同目录同名自动找,用于 MD→HTML 保真度")
    ap.add_argument("--genre", choices=GENRES, default="lecture",
                    help="体裁,决定保留率下限(默认 lecture,最严)。"
                         "**幻灯片讲义走 --genre slides**:跳过保留率地板与单节下界,改查标题源锚")
    ap.add_argument("--visual-manifest", metavar="PATH",
                    help="视觉台账 JSON(`[{id,source,action,reason}]`,action ∈ embedded/"
                         "redrawn/text-replaced/dropped)。给了才跑视觉闭包闸:台账里 embedded/"
                         "redrawn 的 id 必须在页里找得到。**承重原图遗漏只有这条闸能查**")
    ap.add_argument("--source-manifest", metavar="PATH",
                    help="源摄取台账 JSON(`verify_source_manifest.py --emit` 产出)。给了才把"
                         "页里自报的「内容页 N + 弃页 M = 总页数 P」与**逐页裁决数出来的真值**"
                         "对账,并查页锚是否超出真实页数。**它与 --visual-manifest 是两条独立的闸**:"
                         "前者关漏页/没读/过期缓存,后者关承重视觉没进成品。"
                         "`--genre slides --spec-level 1` 的新产物不给它 = 硬失败")
    ap.add_argument("--objective", choices=OBJECTIVES, default="mastery",
                    help="这一页的目标模式(references/objective-profiles.md)。默认 mastery = "
                         "现行为。**备考版给 `--objective exam`**:加查必带视觉台账在不在、"
                         "速查表有没有喧宾夺主、有没有「回头问 AI」的路径。`both` 不是这里的取值 —— "
                         "两个兄弟版本各自验一次。页首写了「目标:备考版」的会自动按 exam 档验")
    ap.add_argument("--exam-map", metavar="PATH",
                    help="考点图谱 JSON(`{targets:[{id,question_refs,years,…}]}`,schema 见 "
                         "objective-profiles §7.2)。给了才跑考试覆盖闸:每个考点要有正文映射 + "
                         "练习映射、可回溯到年份/题号/答案锚、必要前置在页里建立过")
    ap.add_argument("--spec-level", type=int, choices=[0, 1], default=0,
                    help="0=现行为(默认);1=打开 SPEC 扩展验收闸(术语拓扑序、"
                         "自测题 lint、负面清单、目标↔题对齐)。旧产物普遍过不了 level 1,"
                         "它是给新材料用的")
    ap.add_argument("--json-report", metavar="PATH",
                    help="写机器可读验证结果;build_index.py 出总览时读它,逐页打印验收状态。status 有三种:"
                         "failed、passed_unreviewed(忠实性没查够,退出码仍为 0)、passed")
    ap.add_argument("--selftest", action="store_true", help="跑解析逻辑自检后退出")
    args = ap.parse_args()

    if args.selftest:
        return selftest()
    if not args.html_path:
        ap.error("缺少 html_path")
    if args.no_transcript_reason is not None and not args.no_transcript_reason.strip():
        ap.error("--no-transcript-reason 的理由不能为空")
    if args.no_transcript_reason and args.transcript:
        ap.error("--transcript 与 --no-transcript-reason 只能给一个")

    try:
        raw = open(args.html_path, "rb").read()
    except OSError as e:
        print(f"读不到文件:{e}", file=sys.stderr)
        return 1
    # 只读一次:报告里的 html_sha256 必须是被验的那份字节(换行归一与文本模式读法相同)
    html = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")

    lang = of_html(html)
    t = T[lang]

    print(f"FILE: {os.path.basename(args.html_path)}")

    # --- 语言:正文和界面文字对不对得上 <html lang>;英文页的脚本、样式里不许有汉字(按钮文字大半在 JS 字符串里) ---
    if (why := mismatch(html, lang)):
        errors.append(why)
    if lang != "zh" and (left := page_code_han(html)):
        errors.append(f"页面的脚本或样式里有 {len(left)} 行汉字,按钮和提示会显示成中文:{left[:3]} —— "
                      "用当前脚本重新拼页,或运行 upgrade_study_interactions.py")

    # --- 硬检查 1:目录链接全部命中 section id ---
    if 'id="toc"' in html:
        toc_block = html.split('id="toc"', 1)[1].split("</nav>", 1)[0]
        hrefs = re.findall(r'href="#([^"]+)"', toc_block)
        ids = set(re.findall(r'\bid="([^"]+)"', html))
        missing = [h for h in hrefs if h not in ids]
        print(f"  目录链接 {len(hrefs)} 条,命中 {len(hrefs) - len(missing)}")
        if missing:
            errors.append(f"目录断链:{missing}")
    else:
        errors.append("没找到 id=\"toc\" —— 学习页必须有浮动目录(html-learning-spec 硬性要求);"
                      "没有目录说明这不是一张按规格生成的学习页")

    # 重复 id:目录跳转与标记层的块 key 都按 id 寻址,重复会静默指错节点
    if (dup := sorted(i for i, c in Counter(re.findall(r'\bid="([^"]+)"', html)).items() if c > 1)):
        errors.append(f"重复的 DOM id:{dup[:6]}{'…' if len(dup) > 6 else ''} —— "
                      f"目录跳转与「没搞懂/批注」的块 key 会指错节点(常见根因:MD 小节编号重复)")

    # --- 硬检查 2:离线自包含。只算「资源加载」,<a href> 外链(如时间戳跳转)不算 ---
    # 单双引号、大小写、srcset/poster 都要认 —— 只认小写双引号的话一条 src='…' 就绕过去了
    ext = re.findall(r"\bsrc\s*=\s*[\"']https?://[^\"']+", html, flags=re.I)
    ext += re.findall(r"<link\b[^>]*\bhref\s*=\s*[\"']https?://[^\"']+", html, flags=re.I)
    ext += re.findall(r"\bsrcset\s*=\s*[\"'][^\"']*https?://", html, flags=re.I)
    ext += re.findall(r"\bposter\s*=\s*[\"']https?://[^\"']+", html, flags=re.I)
    ext += re.findall(r"@import|url\(\s*['\"]?https?:", html, flags=re.I)
    print(f"  外部资源依赖 {len(ext)}" + ("" if ext else " ✅ 自包含"))
    if ext:
        errors.append(f"有外部资源依赖(破坏离线):{ext[:3]}")

    # --- 内容保留率:长稿最容易悄悄丢内容,这是唯一直接测它的指标 ---
    if args.genre == "slides":
        if args.transcript:
            warnings.append("--genre slides 下忽略 --transcript 的保留率检查 —— "
                            "幻灯片是压缩产物,拿它当分母算出的比值没有意义(见 slides-mode.md)")
    elif args.transcript:
        try:
            src = "\n".join(read_transcript(p) for p in args.transcript)
            tc, tw = counts(src)
        except OSError as e:
            # 显式给了 --transcript 就是要跑保留率闸;读不到 = 闸没跑,不能当通过
            errors.append(f"--transcript 指定的源材料读不到:{e} —— 保留率闸没跑,修正路径后重验")
        else:
            if tc + tw == 0:
                errors.append(f"--transcript 源材料是空的:{args.transcript} —— 保留率闸没有分母")
            else:
                nsrc = f"{len(args.transcript)} 份源材料" if len(args.transcript) > 1 else ""
                if tc < tw and lang == "zh":
                    print("  英文源不查保留率,漏内容看忠实性核对")
                elif tc >= tw and lang != "zh":
                    print("  中文源、英文笔记,字数没法比,不查保留率,漏内容看忠实性核对")
                elif lang != "zh":
                    # 同是英文就按词比。公式先去掉:MathML 里一个字母算一个词,会把比值撑高。65% 还没拿真实英文笔记标定,只警告
                    nw = counts(note_text(re.sub(r"<math\b.*?</math>", " ", html, flags=re.S)))[1]
                    ratio = nw / tw
                    print(f"  内容保留率 {ratio:.0%}({nw}/{tw} 英文词" + (f";{nsrc}" if nsrc else "") + ";低于 65% 警告)")
                    if ratio < 0.65:
                        warnings.append(f"保留率 {ratio:.0%} 低于 65% —— 疑似压缩过头。确认少掉的是口头禅与可缩减的描述性内容,而不是论证与限定条件。")
                else:
                    nc = counts(note_text(html))[0]
                    ratio = nc / tc
                    floor = GENRE_FLOOR[args.genre]
                    print(f"  内容保留率 {ratio:.0%}({nc}/{tc} 中文字"
                          + (f";{nsrc}" if nsrc else "")
                          + f";{args.genre} 下限 {floor:.0%})")
                    if ratio < floor - ALARM_MARGIN:
                        # 规范判死:granularity §3.5「低于下限 20pp 即为严重,回去重做第 3 步」,
                        # 且「唯独保留率偏低没有合法理由」—— 不可放行的条件不给放行通道
                        errors.append(
                            f"保留率 {ratio:.0%} 低于 {args.genre} 的严重线 {floor - ALARM_MARGIN:.0%} —— "
                            f"几乎肯定删掉了实质内容,回去重做第 3 步。"
                            f"回到逐字稿逐段核对:哪些逻辑链条/限定条件/例子要点/数字没进笔记。"
                        )
                    elif ratio < floor:
                        warnings.append(
                            f"保留率 {ratio:.0%} 低于 {args.genre} 的 {floor:.0%} —— 疑似压缩过头。"
                            f"确认少掉的是口头禅与可缩减的描述性内容,而不是论证与限定条件。"
                        )
    elif args.no_transcript_reason:
        warnings.append(f"未给 --transcript,保留率闸没跑 —— 显式放行:{args.no_transcript_reason.strip()}")
    else:
        # 不给就静默不跑 = 长稿悄悄丢内容没人知道(审核 B-1)。新材料判死,旧产物只警告
        (errors if args.spec_level >= 1 else warnings).append(
            "未给 --transcript,保留率闸没跑 —— 长稿必加;确实没有逐字稿就 "
            "--no-transcript-reason \"<理由>\"")

    # --- MD→HTML 保真度:第 4 步只该换呈现,不该再总结一轮 ---
    md_path = args.md
    if md_path is None:
        # 目标模式的兄弟命名(objective-profiles §12)也要认 —— 认不出就是**静默跳过**
        # 保真度检查,备考版正好是最需要它的那一档
        for x, k in ((x, k) for x in ((t,) if lang == "zh" else T.values()) for k in ("NOTE", "MASTERY", "EXAM")):
            if args.html_path.endswith(suf := getattr(x, k + "_HTML")):
                if os.path.exists(guess := on_disk("", args.html_path[:-len(suf)], k + "_MD", lang)):
                    md_path = guess
                    break
    if md_path:
        try:
            md_text = open(md_path, encoding="utf-8").read()
        except OSError as e:
            warnings.append(f"读不到 MD,跳过保真度检查:{e}")
        else:
            if (m := re.search(r"<!-- md: (\w+) -->", html)) and m.group(1) != version(md_text):
                errors.append(f"页面不是从 {md_path} 现在这一版转出来的 —— MD 改过就重跑 md_to_fragments 和 build_html;"
                              "页面是新的、这份 MD 是没更新的副本,就更新它,或用 --md 指到正本")
            if lang == "zh":
                (mc, mw), (nc, nw) = counts(md_text), counts(note_text(html))
            else:      # 按词数时公式里的字母、MathML 的字符代码也算词,删掉一成正文仍显示 112%:两边用同一套剥法,公式和代码都不数
                main = re.search(r"<main\b[^>]*>(.*)</main>", html, flags=re.S)
                (mc, mw), (nc, nw) = counts(reader_text(md_text, svg=False)), counts(reader_text(main[1] if main else html, svg=False))
            base, got = (mc, nc) if mc >= mw else (mw, nw)
            fid = got / base if base else 0
            print(f"  MD→HTML 保真度 {fid:.0%}(对照 {os.path.basename(md_path)})")
            if fid < FIDELITY_ALARM:
                warnings.append(
                    f"保真度 {fid:.0%} —— 第 4 步又删了一遍。HTML 是 MD 的**视图**,"
                    f"该搬的全搬,压缩只允许发生在第 3 步。"
                )
            elif fid < FIDELITY_OK:
                warnings.append(f"保真度 {fid:.0%} 低于 {FIDELITY_OK:.0%} —— 确认 HTML 没漏掉 MD 里的小节/例子。")

    # --- 颗粒度:正文小节 ---
    # 只有 .sec-num 是**数字**徽标的才是「正文精读」小节。速查表 / 易错点 / 练习这类附录小节
    # 用 emoji 徽标(⌨ ⚠ 📝),本来就短,不参与小节数与体量检查。
    blocks = re.findall(r'<section class="block"[^>]*>(.*?)</section>', html, flags=re.S)
    folded = [b for b in blocks if '<details class="sec"' in b]
    secs = [b for b in folded if re.search(r'class="sec-num"[^>]*>\s*\d+\s*<', b)]
    appendix = len(folded) - len(secs)
    print(f"  正文小节 {len(secs)}" + (f"(另有 {appendix} 个附录小节,不计入)" if appendix else ""))
    if not secs:
        errors.append("正文小节数 = 0 —— 页里没有任何数字编号的 <details class=\"sec\"> 小节;"
                      "空笔记/非学习页不能当通过(学习版.html 必须有正文精读层)")
    elif (over := section_overflow(note_text(html), len(secs), lang)):
        errors.append(f"可见文本里有 {len(over)} 处节号超出本页(正文只有 {len(secs)} 节):{sorted(set(over))[:8]} —— "
                      "节间引用写节标题,不写「第 N 节」;说的是别的单元或书时,前面写出名字")
    if args.minutes is not None:
        lo, hi = section_range(args.minutes)
        if not lo <= len(secs) <= hi:
            warnings.append(
                f"小节数 {len(secs)} 不在 {args.minutes:g} 分钟对应的 {lo}–{hi} 区间"
                + ("(>20 应拆成多页)" if len(secs) > 20 else "")
            )

    # 每节:必须有 gist;体量在区间内
    no_gist, oversized, undersized = [], [], []
    for i, b in enumerate(secs, 1):
        summary = b.split("</summary>", 1)[0]
        gist = re.search(r'class="sec-gist"[^>]*>(.*?)</span>', summary, flags=re.S)
        if not gist or not strip_markup(gist.group(1)):
            no_gist.append(i)
        body = b.split("</summary>", 1)[1] if "</summary>" in b else ""
        n, blo, bhi = body_size(strip_markup(body))
        # T2 小节豁免上界:它的体量由 2.5×T0 中位数的预算规则管(§1.5 有自己的 thin 警告)。
        # 两条同时套会把窗口挤没 —— T0 中位数 ≥480 时下限(2.5×)已高于 1200 上界,无解(实测)
        is_t2 = (um := UNIT_RE.search(b)) and "tier:T2" in um.group(1)
        if n > bhi and not is_t2:
            oversized.append(f"#{i}({n})")
        # 含代码块 / 表格的小节:结构本身承载信息,纯文字量会低估,不判偏短。
        # slides 整档不判偏短 —— 讲义本来就短,逼够字数只会逼出编造。
        elif args.genre != "slides" and n < blo and "<pre>" not in body and "<table" not in body:
            undersized.append(f"#{i}({n})")

    if no_gist:
        warnings.append(f"这些小节的 <summary> 里没有 .sec-gist 一行要点,收起后即空白:{no_gist}")
    if oversized:
        warnings.append(f"这些小节偏长(疑似塞了两个概念,考虑拆):{oversized}")
    if undersized:
        warnings.append(f"这些小节偏短(考虑并入相邻节):{undersized}")

    # 体裁自门控的兜底:页里有 slides 专属的台账行,却没跑 slides 档 = 整族闸没跑。
    # **不自动改档**(那会让旧产物从通过变硬失败),只是不再让它静默发生。
    if args.genre != "slides" and t.LEDGER_RE.search(strip_markup(html)):
        warnings.append("页里有 slides 专属的台账行「内容页 N + 弃页 M = 总页数 P」,"
                        "但这次没跑 `--genre slides` —— 标题源锚 / 漏页 / 源摄取整族闸都没跑。"
                        "成文材料的验收命令见 references/slides-mode.md §8")

    # --- 页覆盖台账与标题源锚(仅 slides) ---
    if args.genre == "slides":
        # 页覆盖台账:内容页 + 弃页 = 总页数(漏页闸,slides 三大失败模式之一)。
        # 机器可读行格式钉在 slides-mode §2;找不到该行 = 台账闸没跑,给警告提醒补行。
        if (lm := t.LEDGER_RE.search(strip_markup(html))):
            la, lb, lc = map(int, lm.groups())
            if la + lb != lc:
                errors.append(f"页覆盖台账不平:内容页 {la} + 弃页 {lb} ≠ 总页数 {lc} —— "
                              f"有页没被裁决过(漏页不是删句,是整页没进视野)")
            else:
                print(f"  页覆盖台账 ✅ 内容页 {la} + 弃页 {lb} = {lc}")
        elif not args.source_manifest:
            warnings.append("没找到机器可读的台账行「内容页 N + 弃页 M = 总页数 P」(写进「覆盖」行,"
                            "格式见 slides-mode §2)—— 漏页闸没跑")
        # 自报的三个数可以内部自洽而与 PDF 无关。新材料必须给源摄取台账,
        # 让它们与逐页 page card 数出来的真值对账(spec-level 0 = 旧产物,只警告)
        if not args.source_manifest:
            msg = ("没给 --source-manifest,源摄取闸没跑 —— 页里的「内容页 N + 弃页 M = 总页数 P」"
                   "目前完全由生成方自报,平不平证明不了「每页都真的被读过、被裁决过」。"
                   "跑 `verify_source_manifest.py … --emit <unit>_源摄取台账.json` 再验"
                   "(见 references/pdf-ingestion.md)")
            (errors if args.spec_level >= 1 else warnings).append(msg)
        # 只查有没有锚;源 id 和页码对不对由 slot_check 逐节对源集合。一行要点里的页码不算
        heads = [strip_markup(re.split(r'<[^<>]*class="sec-gist"', b.partition("</summary>")[0])[0]) for b in secs]
        if (bare := [h[:30] for h in heads if not HEAD_ANCHOR_RE.search(h)]):
            errors.append(f"{len(bare)} 个正文节标题没有源锚:{bare[:8]}{'…' if len(bare) > 8 else ''} —— "
                          f"标题行尾写 [<源 id> p.8–10],讲义没有页码写 [§3.2],录像写 [<源 id> 00:21:49–00:23:02]")
        elif heads:
            print(f"  标题源锚 ✅ {len(heads)} 节都有")

    # --- 单元标注（自门控）:页里出现 <!-- unit: --> 才启用,旧产物整族跳过 ---
    if UNIT_RE.search(html):
        units = []
        for i, b in enumerate(secs, 1):
            m = UNIT_RE.search(b)
            if not m:
                continue
            f = m.group(1).split()
            kv = dict(p.split(":", 1) for p in f if ":" in p)
            units.append({"i": i, "type": f[0] if f and ":" not in f[0] else "",
                          "tier": kv.get("tier", "T0"), "revisit": kv.get("revisit", ""),
                          "words": body_size(strip_markup(b))[0]})
        t2 = [u for u in units if u["tier"] == "T2"]
        t0w = sorted(u["words"] for u in units if u["tier"] == "T0")
        print(f"  单元标注 {len(units)}/{len(secs)} 节 · T2 {len(t2)} 个")

        bad_type = [f'#{u["i"]}({u["type"] or "缺"})' for u in units if u["type"] not in UNIT_TYPES]
        if bad_type:
            errors.append(f"单元型不在五型内(concept/mechanism/procedure/example/survey):{bad_type}")
        # granularity §1.5 的数量硬约束:max(1, ⌈小节数/8⌉) 且硬上限 3 —— 两条都是"硬",
        # 超了就是标签通胀,判死而不是提醒
        t2_cap = min(T2_MAX, max(1, -(-len(secs) // 8)))
        if len(t2) > t2_cap:
            errors.append(f"T2 有 {len(t2)} 个,上限 min({T2_MAX}, ⌈{len(secs)}/8⌉) = {t2_cap} —— "
                          f"标签通胀,按信号强度把弱的降回 T1")
        if any(u["i"] == len(secs) for u in t2):
            errors.append("T2 出现在最后一个正文小节 —— granularity §1.5 禁止:"
                          "门槛概念要求后置回访,放末节就没有回访空间了")
        if t2 and len(t0w) >= T2_MIN_T0_SAMPLE:
            med = t0w[len(t0w) // 2]
            thin = [f'#{u["i"]}({u["words"]}<{int(med * T2_BUDGET)})'
                    for u in t2 if u["words"] < med * T2_BUDGET]
            if thin:
                warnings.append(f"这些 T2 小节字数没到 T0 中位数({med})的 {T2_BUDGET}×:{thin}。"
                                f"门槛概念写得和常规节一样长,等于没当门槛概念处理")
        elif t2 and t0w:
            print(f"  T2 长度预算闸跳过:T0 样本只有 {len(t0w)} 节"
                  f"(<{T2_MIN_T0_SAMPLE}),中位数没有统计意义 —— S5 实测 n=1 时恒定误报")
        ids = set(re.findall(r'\bid="([^"]+)"', html))
        for u in t2:
            if not u["revisit"]:
                warnings.append(f"T2 小节 #{u['i']} 没写 revisit —— 门槛概念要求后置回访,"
                                f"只讲一次就过是 false proxy 的温床")
            elif u["revisit"].lstrip("#") not in ids:
                errors.append(f"T2 小节 #{u['i']} 的回访锚点 {u['revisit']} 在页内找不到")
        # 风险闸:tier 是生成侧元数据,渲染进正文就成了对读者的本体断言
        if re.search(r"tier\s*[:：]\s*T[012]", strip_markup(note_text(html))):
            errors.append("正文里出现了 tier 标记 —— 它是生成侧的预算元数据,不是教学内容")

    # 没绑上题的裸 `<!-- q: … -->`:converter 现在把孤立注释判死,页里还有就只有两种
    # 来源 —— 手改的 HTML,或 v0.15.0 之前生成的旧产物。两种都得回去重跑,否则那些注释
    # 看着像"这个目标有题考",而对齐闸根本读不到它们。
    if STRAY_Q_RE.search(html):
        errors.append("页里有没绑定到任何题目的 `<!-- q: … -->` 注释 —— 注释必须紧贴它标注的"
                      "那道编号题,由 md_to_fragments.py 渲染成 <details class=\"quiz-item\" "
                      "data-tests=\"…\">。用当前 converter 重跑第 4 步(旧产物需重建)")

    if args.spec_level >= 1:
        spec_level_1(html, secs, args, lang)

    # 考试目标层:整族自门控,mastery 产物走到这里直接返回(见 exam_layer 头一段)
    exam_layer(html, secs, args, lang)

    # --- 未渲染的 LaTeX / 表格残留(判据见 latex_residue,slot_check 逐节查的是同一份):
    # 页面"看起来差不多"但公式是裸源码,其余检查全绿也发现不了。
    if (lat := latex_residue(html)):
        errors.append(f"可见文本里有未渲染的 LaTeX 残留 {len(lat)} 处(如 {'、'.join(lat[:3])}) —— {RESIDUE_FIX}")

    # --- 读者声明:这一页是给谁看的,必须写在页首 ---
    # 基线(哪些概念不展开)是防啰嗦也防看不懂的唯一旋钮;不声明读者,后面每一条
    # "该不该展开"的判断都没有标尺。整份页面里只查一次,便宜。
    # 取 <h1> 到第一个 <section> 之间那段(= 页首信息块)。**别按 </div></div> 嵌套去匹配** ——
    # 实际结构是 callout 里嵌 co-head + 若干 blockquote,那种写法永远匹配不上、等于一直误报。
    head = re.search(r"<h1\b.*?(?=<section\b|$)", html, re.S)
    if not (head and t.READER_RE.search(strip_markup(head.group(0)))):
        warnings.append("页首信息块里没有「读者:…」行 —— 没声明给谁看，"
                        "「这个概念要不要展开」就没有判据。见 references/md-note-spec.md")

    # --- 标记层（没搞懂 / 批注 / 荧光重点）---
    if "mtsn-marks:" not in html:
        warnings.append("没有「没搞懂 / 批注」标记层 —— 是不是没用 templates/base.html 拼页？")
    else:
        m = re.search(r'<body[^>]*\bdata-project="([^"]*)"[^>]*\bdata-page="([^"]*)"', html)
        if not m:
            errors.append("标记层在,但 <body> 缺 data-project / data-page,标记无处可存")
        elif any(p in v for v in m.groups() for p in ("[项目名", "[本页短名")):   # 只认模板原占位(两个属性都查),文件名里的 `[` 合法(Codex 审查 P2-3)
            errors.append("<body> 的 data-project / data-page 还是模板占位没填:%r / %r" % m.groups())
        elif m.group(2) == "index":
            print("  标记层:总览页模式(聚合各页标记)")
        else:
            print("  标记层 ✅ %s / %s" % m.groups())
            highlight_contract = {
                "荧光按钮": 'className = "mk-fab h"',
                "文字下方画布": ".hl-block-layer { position: absolute; inset: 0; z-index: -1",
                "换色互斥": "normalizeHighlightList(list.concat([fresh]), text)",
                "MathML 上下标并行": "centerTolerance = Math.max(10, lineHeight * .44)",
                "擦除模式": "function toggleHighlightEraseMode()",
                "定向擦除": "function eraseHighlightAtOffset(blockKey, field, offset)",
                "批注阅览卡可划线": 'view.dataset.hlField = "nh"',
                "批注高亮重定位": "function reanchorMemoHighlights(k, text)",
                "批注高亮入记录": "note_highlights: noteHighlights.map",
                "表格高亮不被背景遮挡": "CSS.highlights.set(TABLE_HL_NAMES[color], registry)",
                "先工具后目标": t.ERASE_HINT,
                "菜单外点收起": 'ev.target.closest(".mk-panel,.mk-tab")',
                "源图组默认展开": 'document.querySelectorAll("details.figgroup")',
                "记录事件": "highlight_added",
                "对不上位置的标记不删": 'var PK = "mtsn-marks-page:"',      # 旧存储的页一载入就删掉失配的标记,不提示
            }
            missing_highlight = [name for name, token in highlight_contract.items() if token not in html]
            if missing_highlight:
                msg = "荧光重点交互合同不完整:" + " / ".join(missing_highlight) + "；运行 upgrade_study_interactions.py"
                (errors if args.spec_level >= 1 else warnings).append(msg)
            memo_contract = {
                "离线 LaTeX 运行时": "MTSN_MEMO_LATEX_RUNTIME_VERSION = 1",
                "默认阅览卡": 'class=\"memo-view\" role=\"button\"',
                "点击进入编辑": "enterMemoEdit(box, ta)",
                "退出返回阅览": 'box.classList.remove(\"editing\")',
                "原文派生预览": "renderMemoPreview(box, ta.value)",
                "安全压缩空白": "function compactMemoText(text)",
                "单美元公式筛选": "function memoMathSource(text)",
            }
            missing_memo = [name for name, token in memo_contract.items() if token not in html]
            if missing_memo:
                msg = "批注阅览/编辑合同不完整:" + " / ".join(missing_memo) + "；运行 upgrade_study_interactions.py"
                (errors if args.spec_level >= 1 else warnings).append(msg)
            if "normalizeMemoLatex" in html or "repairedMemoCount" in html:
                msg = "批注层仍包含自动修正 LaTeX 的旧原型；记录必须保留用户原始字符串，运行 upgrade_study_interactions.py"
                (errors if args.spec_level >= 1 else warnings).append(msg)

    # --- 自测与概念图 ---
    quiz = len(re.findall(r'<span class="qn">', html))
    print(f"  自测题 {quiz}")
    if not QUIZ_MIN <= quiz <= QUIZ_MAX:
        warnings.append(f"自测题 {quiz} 道,建议 {QUIZ_MIN}–{QUIZ_MAX}(且每条核心要点至少被 1 题覆盖)")

    diagrams = len(re.findall(r'<figure class="diagram"', html))
    figs = source_figures(html)
    # 两类图分开报:概念图是**自绘**的,没有真结构就不该画,0 张合法;源图是**回嵌**的
    # 承重原图,0 张只在「这一讲确实没有承重视觉」时才合法 —— 这句判断机器做不了,
    # 只有 --visual-manifest 的台账能兜(见下)。两个数并排印,免得把前一句读成后一句。
    print(f"  概念图 {diagrams}(自绘,0 张合法) · 源图 {len(figs)}(回嵌原图)")
    if diagrams > DIAGRAM_MAX:
        warnings.append(f"概念图 {diagrams} 张偏多,确认每张都在替代文字说明而非装饰")
    check_source_figures(figs)
    hard, soft = caption_audit(figs, lang)
    if hard:
        (errors if args.spec_level >= 1 else warnings).append(
            f"{len(hard)} 条源图图注带摄取审计字样,读者看到的是台账:{hard[:5]} —— 图注写「这张图在证明什么」,"
            "从视觉台账 note 里取描述句和作用句改写,坐标、xref、crop、DPI、MinerU 不进图注")
    if soft:
        warnings.append(f"{len(soft)} 条源图图注带读图过程话:{soft[:5]} —— 说的是页上相邻两张图的关系就留,"
                        "说的是摄取时怎么读的就删")
    # 两本台账**分别验、互不代替**:源摄取关漏页,视觉关漏图。给一本不豁免另一本。
    if args.source_manifest:
        source_audit(html, args.source_manifest, lang)
    if args.visual_manifest:
        visual_audit(html, args.visual_manifest, figs, args.source_manifest,
                     args.genre == "slides" and args.spec_level >= 1)
    elif args.genre == "slides" and args.spec_level >= 1:
        errors.append("没给 --visual-manifest,视觉闭包闸没跑 —— 新 slides 必须使用"
                      " verify_source_manifest.py --emit-visual 生成的台账；即使候选为 0 也要显式留痕")

    # --- 忠实性查过几节 ---
    review = {"total": len(secs), "checked": 0, "changed": [], "unchecked": [], "open": []}
    if not md_path or not os.path.isfile(md_path):
        review["why"] = "找不到配对的 MD(用 --md 指定)"
    elif (got := review_count(md_path, args.html_path, lang))["total"] != len(secs):
        review["why"] = f"MD 有 {got['total']} 节,页面有 {len(secs)} 节:页面不是从现在这份 MD 转出来的"
    else:
        review = got
    done, total = review["checked"], review["total"]
    print(f"  忠实性：查过 {done}/{total} 节，其中 {len(review['changed'])} 节之后又改过"
          + (f"({review['why']})" if "why" in review else ""))
    for label, xs in (("没查够", review["unchecked"]), ("核对之后又改过", review["changed"]),
                      ("报过问题,正文没改也没对账", review["open"])):
        if xs:
            print(f"    {label}：{'、'.join(xs[:8])}" + (f" 等 {len(xs)} 节" if len(xs) > 8 else ""))
    status = "failed" if errors else "passed_unreviewed" if done < total else "passed"

    # --- 汇总 ---
    for w in warnings:
        print(f"  ⚠ {w}")
    for e in errors:
        print(f"  ✗ {e}")
    if args.json_report:
        report = {
            "schema_version": 1,
            "generated_by": "verify_html.py",
            "file": os.path.abspath(args.html_path),
            "html_sha256": hashlib.sha256(raw).hexdigest(),
            "text_sha256": page_sha256(html),
            "status": status,
            "faithfulness": review,
            "hard_failures": len(errors),
            "warnings": len(warnings),
            "error_messages": errors,
            "warning_messages": warnings,
            "profile": {"genre": args.genre, "spec_level": args.spec_level,
                        "objective": args.objective,
                        "source_manifest": os.path.abspath(args.source_manifest)
                        if args.source_manifest else None,
                        "visual_manifest": os.path.abspath(args.visual_manifest)
                        if args.visual_manifest else None,
                        "transcripts": [{"path": os.path.abspath(t), "sha256": file_sha256(t)}
                                        for t in args.transcript or []],
                        "no_transcript_reason": args.no_transcript_reason},
        }
        if SUBSET_REPORT:
            report["visual_subset"] = SUBSET_REPORT
        open(args.json_report, "w", encoding="utf-8").write(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(f"  验证报告 → {args.json_report}({report['status']})")
    if errors:
        print("结论:硬失败,必须修")
        return 1
    if status == "passed_unreviewed":
        print(f"结论：脚本检查通过，忠实性没查够（{done}/{total}），不能写完成")
        return 0
    print("结论:通过" + (f",{len(warnings)} 条警告(能说清理由就可以放行)" if warnings else " ✅"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
