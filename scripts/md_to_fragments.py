#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
r"""把标准化的学习笔记 MD 机械转换成 build_html.py 需要的 4 个片段。

用法:  md_to_fragments.py <note.md> <fragments_dir> [--asset-root DIR] [--force]

**为什么要有这个脚本**:第 4 步(MD→HTML)原本由 agent 手写 HTML 片段,而手写就会
顺手再总结一遍 —— 实测旧产物这一步丢了 15–23% 的内容。机械转换让保真度在构造上就是 100%。

依赖 MD 遵循 references/md-note-spec.md 的体例:
    ### N. 中文标题 / EN title [12:34]      → 锚也可以是页码 [p.12] / [p.3–5] /
                                             [p.14, p.15] 或章节号 [§3.2](幻灯片讲义)
    > **一行要点**：…                    → summary 里的 .sec-gist
    中文段落
旧双语笔记的英文对照写法(见 OLD_EN_RE)一律停机,不渲染。

**源图(从课件回嵌的原图)**——两行合同,详见 md-note-spec.md「视觉合同」:
    <!-- visual: U1-L01-p0005-fig1 source: U1-L01 p.5 -->
    ![图注与替代文字〔图源:U1-L01 p.5〕](figures/U1-L01-p0005-fig1.png)
路径相对 MD 解析、只许本地相对路径(默认限于 MD 所在目录,`--asset-root` 可再放行一个根)、
png/jpeg/webp、构建期转 data URI(产物仍是单文件自包含)。缺图 / 缺 id / id 重复一律停机。
同一张图重复登记的 embedded id 用 `<!-- visual: <主id> also: <id2>,<id3> source: … -->`
让这一张图认领(落成 data-visual-also),verify 核 also 只认领 embedded 条目,别页的要在图注写出那一页。
概念图(自绘 SVG)仍走 `<figure class="diagram">` 原样透传;要进视觉台账就加
`data-visual-id="…"` 属性,`verify_html.py --visual-manifest` 按同一份台账对账。

**视觉重点标记**——语义由 MD 明示,转换器只负责稳定落成同一套 UI:
    <!-- formula: key -->
    $$p(x \mid z)=\cdots$$

    > [!ACCENT] 必须记住
    > 这段话是主结论。
支持 `ACCENT / INFO / EXAMPLE / SUCCESS / WARNING`;标记必须紧贴公式或连续引用块。

**自测、练习里的「小节标题」变成页内链接**:「」里的文字和本页某个小节标题逐字相同才变;代码里的不动。
写着「…」一节却对不上的,保持文字并打印提醒。

**两种"不认识"分开处理**:未识别的**普通行**按普通段落输出(不丢内容);未在识别集里的
**`##` 二级标题**当场停机 —— 那是整节丢失,不是一行样式差异(SECTION_HEADS 是唯一事实源)。
"""
import base64
import contextlib
import hashlib
import html as _html
import os
import re
import sys
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lang import T, mismatch, of_md, short  # noqa: E402

CHEV = ('<span class="chev"><svg width="16" height="16" viewBox="0 0 16 16">'
        '<path d="M5 3l6 5-6 5" fill="none" stroke="currentColor" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg></span>')
# ── 受支持的 `##` 二级标题:**唯一事实源** ──────────────────────────────
# find() 的关键词、附录徽标表、目录生成、以及「未知标题」校验全部从这里派生。
# 以前这三处各写一套隐式规则,不在识别集里的 `##` 节被**静默丢弃** —— 一份笔记可以
# 自创 `## 我的补充`,全套机检照样绿,而那一节根本没进页面。现在改成停机报错(V2)。
SEC_PATH = ("学习路径", "Learning path")
SEC_PREREQ = ("读前须知", "Before you read")
SEC_CORE = ("核心要点", "Key Takeaways")
SEC_BODY = ("正文精读", "Detailed Notes")
SEC_SUMMARY = ("总结", "Summary")
SEC_QUIZ = ("自测", "Self-check", "Quiz")
# 附录小节:emoji 徽标而非数字序号 —— verify_html.py 据此把它们排除在颗粒度检查外。
# 「待查清单」必须在此集合里:md-note-spec「内容政策」第 3 条要求补不上的缺口在这一节收一条,
# converter 不认它,写了也出不了页(课程 E 验证跑实测,F1)。
APPENDIX = [("🔑", "glossary", ("关键概念", "Glossary")),
            ("⌨", "cheatsheet", ("命令速查", "Cheat sheet")),
            ("⚠", "pitfalls", ("易错点", "Pitfalls")),
            ("📝", "exercises", ("练习", "Exercises")),
            ("📋", "todo", ("待查清单", "Open questions"))]
SECTION_HEADS = ([SEC_PATH, SEC_PREREQ, SEC_CORE, SEC_BODY, SEC_SUMMARY, SEC_QUIZ]
                 + [keys for _, _, keys in APPENDIX])
# ATX 标题允许 0–3 个前导空格(CommonMark)。不认缩进的话 `  ## 我的节` 既不进校验
# 也不成块,整节内容当场蒸发 —— 正是 V2 要堵的那个洞,只是换了个入口(Codex 审查 P0-1)。
HEAD_RE = re.compile(r"^ {0,3}##\s+(?!#)(.*)$")
FENCE_RE = re.compile(r"^(`{3,}|~{3,})(.*)$")
# 块级公式定界符 = 恰好两个 $:「($$$)」表示贵,不是定界符。inline() 的块级匹配与引用块闸共用这一份,
# 与 verify_html.RESIDUE_RE 同口径(审核 S2-F1:inline 曾写 `\$\$(.+?)\$\$`,同行两处 ($$$) 中间文字被渲染成块级公式)
DOLLARS2 = r"(?<!\$)\$\$(?!\$)"


def head_roles(head):
    """`## 🔑 关键概念 / Glossary` → 命中的角色下标集合。

    先剥前导 emoji / 符号,再按 `/` 拆中英双语标题,**按前缀**比对:
    `命令速查(Cheat Sheet 公式)` 这类真实写法要认,`我的总结心得` 这种不能靠"含子串"
    蒙混过关(子串匹配会让自创节被当成合法节,再被 find() 静默丢掉 —— Codex 审查 P1-1)。
    英文名不分大小写:`Key takeaways`、`Key Takeaways` 都有人写。
    """
    parts = [re.sub(r"^\W+", "", p).strip().lower() for p in re.split(r"\s*/\s*", head)]
    return {i for i, keys in enumerate(SECTION_HEADS)
            for k in keys for p in parts if p.startswith(k.lower())}


def esc(s):
    return _html.escape(s, quote=False)


# ── 写作内容进页面 HTML 的闸 ─────────────────────────────────────────────
# 三处写作内容会直接成为页面 HTML:latex2mathml 的输出、Markdown 链接的网址、行首 HTML 透传行。
# 以前都原样写入,写作里的标签和属性会在浏览器里生效(2026-10-26 安全审查实测)。闸只校验、
# 不改写:放行的内容逐字节不变,页面与修复前一致;不放行就停机,报出是哪个标签或属性。
# MathML 标签表与 last-minute-exam-prep 的 lint_part.py 同一份。
MATHML_TAGS = frozenset(
    "math mrow mi mo mn ms mtext mspace msub msup msubsup munder mover munderover mfrac msqrt mroot "
    "mstyle merror mpadded mphantom mfenced menclose mtable mtr mtd mlabeledtr maction semantics "
    "annotation annotation-xml mmultiscripts mprescripts none".split())
# latex2mathml 3.81 会写的排版属性(源码与语料实测)。\href / \style / \class 落成的
# href / style / class 不在表里:公式里的链接和样式不进学习页。
MATHML_ATTRS = frozenset(
    "xmlns display mathvariant displaystyle scriptlevel mathcolor mathbackground mathsize notation "
    "width height depth lspace rspace voffset stretchy fence separator form largeop movablelimits "
    "accent accentunder minsize maxsize symmetric linethickness columnalign columnlines columnspacing "
    "rowalign rowlines rowspacing frame framespacing linebreak".split())
# 透传行:概念图(自绘 SVG)、自测与推导的折叠块、图注、锚点。标签表来自 290 份现存笔记与
# tests/ 里的构造页(2026-10-26)。
RAW_TAGS = frozenset(
    "details summary figure figcaption a div p ul ol li svg g defs symbol use marker clippath mask "
    "pattern lineargradient radialgradient stop style title desc path rect circle ellipse line "
    "polyline polygon text tspan b strong i em code span sub sup br".split())
# 会让浏览器去取资源的属性;href 另按 safe_url 判
URL_ATTRS = frozenset("src srcset srcdoc action formaction data ping poster background".split())


def safe_url(u):
    """网址只许 http(s)、页内锚点 `#…` 和相对路径。浏览器认协议前会删掉制表符和换行,
    所以带控制字符或空白的网址一律不许。"""
    if re.search(r"[\x00-\x20\x7f]", u):
        return False
    return bool(re.match(r"(?i)https?://", u)) or not re.match(r"[A-Za-z][A-Za-z0-9+.\-]*:", u)


# 样式里能让浏览器去取外部资源的写法:url()、@import、旧 IE 的 expression()。实体写法先还原再查
# (2026-11-02 安全审核 C3:style="background:url(https://…)" 曾过闸,页脚却写着零外部资源)。
# `url(#id)` 是 SVG 引用页内 marker / 渐变的写法(课程 A U1 s03、s12 实有),放行。image-set() 直接拿字串当网址。
# 反斜杠一律不许:CSS 转义能把 `url(` 拼成 `\75rl(`、`u\rl(` 等无数形态,与其模拟 CSS 分词器不如整个不要——
# 290 份现存笔记的透传行样式里零反斜杠(2026-11-02 执行型审查复测 P2-A 后 grep 夹具与四个项目)。
# 这道闸是声明性的:真正拦住外部请求的是页面 CSP(default-src 'none'),浏览器实测 CSP 全部拦下;
# 闸只保证产物与「零外部资源」的承诺一致。
# image-set() 一律拒:它一个括号里能列多个地址,首项 "#m" 后面可以跟外站(Astra 审查 P2-1);只有 url(#id) 放行
STYLE_FETCH = re.compile(r"""(?i)url\s*\((?!\s*['"]?\s*#)|image-set\s*\(|@import|expression\s*\(""")


def style_ok(css):
    text = _html.unescape(css)
    return "\\" not in text and not STYLE_FETCH.search(text)


def raw_attr_ok(tag, name, value):
    """透传行的属性:事件属性(on…)和取资源的属性不许;只有 <a> 的 href 可以指向站外(safe_url),
    其余标签(use、渐变、图样…)的 href 只许页内 `#id`;任何属性值(style、fill、filter…)里都不许 url() / @import。"""
    if name.startswith("on") or name in URL_ATTRS or "\\" in _html.unescape(value):   # 反斜杠对 href 也不许(Astra P2-2)
        return False
    if name in ("href", "xlink:href"):
        return safe_url(value) if tag == "a" else value.startswith("#")
    return style_ok(value)


class TagGate(HTMLParser):
    """浏览器会从这段文本建出哪些节点:每个标签、属性都要过白名单,不过就记进 bad。

    只放行 html.parser 与浏览器分词一致的写法。正文里没被认出的 `<`(含 <style> 里的)、
    不规整的注释、声明与处理指令、没闭合的 <style>,两边各认各的,一律不放行。
    """

    def __init__(self, tags, attr_ok, comments=False):
        super().__init__(convert_charrefs=False)
        self.tags, self.attr_ok, self.comments, self.bad = tags, attr_ok, comments, []

    def handle_starttag(self, tag, attrs):
        if tag not in self.tags:
            self.bad.append(f"<{tag}>")
        self.bad += [f"<{tag} {k}>" for k, v in attrs if not self.attr_ok(tag, k, v or "")]

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        if tag not in self.tags:
            self.bad.append(f"</{tag}>")

    def handle_data(self, data):
        # `<` 后面跟字母、`!`、`/`、`?` 才是标签或注释的开头;html.parser 没认出来的这种 `<`
        # 浏览器可能认得。`a < b` 这类两边都当文本,放行
        if re.search(r"<[A-Za-z!/?]", data):
            self.bad.append("没认出来的 <")
        if self.cdata_elem == "style" and not style_ok(data):
            self.bad.append("<style> 里取外部资源")

    def handle_comment(self, data):
        if not self.comments or data.startswith((">", "->")) or "--" in data:
            self.bad.append("<!--…-->")

    def handle_decl(self, data):
        self.bad.append(f"<!{data[:20]}>")

    unknown_decl = handle_decl

    def handle_pi(self, data):
        self.bad.append(f"<?{data[:20]}>")

    def check(self, text):
        self.feed(text)
        self.close()
        if self.cdata_elem:            # 没闭合的 <style>:浏览器会把后文都吞成样式文本
            self.bad.append(f"<{self.cdata_elem}> 没闭合")
        return sorted(set(self.bad))


SVG_RE = re.compile(r"<svg\b(.*?)</svg>", re.S | re.I)
STYLE_RE = re.compile(r"(<style[^>]*>)(.*?)(</style\s*>)", re.S | re.I)
# 只认「普通选择器{声明}」;@ 规则、属性选择器、伪类、引号、空的选择器(多一个逗号)都不认。
# 每段空白只有一处能吃:两处都能吃时,十几条分行规则加一条不认的写法就指数回溯,该停机时卡死(读审 r2)
_SEL = r"[\w.#*>+~-][\w\s.#*>+~-]*"
PLAIN_CSS = re.compile(rf"(?:\s*{_SEL}(?:,\s*{_SEL})*\{{[^{{}}]*\}})+\s*")


def scope_svg_styles(html):
    """把每张自绘图里的 <style> 限定在这张图里:内联 SVG 的 <style> 对整页生效,一张图写 `text{…}` 会改同页别的图。

    <svg> 加一个本图专用的 data-svg,每个选择器末尾接 `:where([data-svg=x],[data-svg=x] *)`:只留本图里的元素,
    :where 不计优先级,图里各条规则谁赢不变。认不准的写法停机,不猜:带样式的图里套 <svg>、PLAIN_CSS 认不出的样式、
    写在 <svg> 外面的 <style>。"""
    def stop(css):
        raise SystemExit(f"自绘图的 <style> 没法限定在这张图里:{css.strip()[:80]}\n"
                         f"  <style> 写在 <svg> 里面、图里不再套 <svg>;只写普通选择器(标签、.类、#id),"
                         f"不写 @ 规则、[属性]、:伪类")

    def fix(m):
        if "<style" not in m.group(1).lower():
            return m.group(0)
        if "<svg" in m.group(1).lower():
            stop(m.group(0))
        mark = "s" + hashlib.sha1(m.group(1).encode("utf-8")).hexdigest()[:8]
        only = f":where([data-svg={mark}],[data-svg={mark}] *)"

        def style(s):
            css = re.sub(r"/\*.*?\*/", "", s.group(2), flags=re.S).strip()
            if css and not PLAIN_CSS.fullmatch(css):
                stop(css)
            return s.group(1) + re.sub(r"([^{}]+)\{", lambda r: ",".join(
                x.strip() + only for x in r.group(1).split(",")) + "{", css) + s.group(3)
        return f'<svg data-svg="{mark}"' + STYLE_RE.sub(style, m.group(1)) + "</svg>"

    out = SVG_RE.sub(fix, html)
    if (left := [c for _, c, _ in STYLE_RE.findall(out) if c.strip() and ":where([data-svg=" not in c]):
        stop(left[0])
    return out


_convert = None
# latex2mathml 不认的命令的已知等价写法,只列实测撞过的。按**源码**匹配:漏出来的 token 未必是病灶
# (`\Bigg\downarrow` 漏的是 `\downarrow`,病灶是 `\Bigg` 前缀)。不自动替换:写的人该知道自己写了什么。
# 原在 page_audit_commit,0.39.17 起 math_html 停机时用,pw2 与构建期共用。
LEAK_HINTS = (
    (re.compile(r"\\framebox\b"), r"\framebox{X} → \boxed{X}"),
    # 不推荐 \operatorname{arg\,max}:3.81 把它渲成斜体单字母外加一个空 <mo/>;\argmax 是正体、下标在正下方
    (re.compile(r"\\arg(?![A-Za-z])"), r"\arg\max → \argmax(\arg\min → \argmin)"),
    (re.compile(r"\\(?:big|Big|bigg|Bigg)[lrm]?\s*\\"),
     r"\Big\lfloor…\Big\rfloor → \left\lfloor…\right\rfloor,集合括号写 \left\{…\right\},"
     r"范数写 \left\lVert…\right\rVert,绝对值写 \Bigl| … \Bigr|(\big/\Big 前缀会吞掉后面那条命令)"),
    (re.compile(r"\\text\{[^{}]*\\[^A-Za-z]"),
     r"\text{} 里的 \% \_ \& \$ \# 与 \, \; \ 会原样显示:符号移到 \text{} 外(\text{Weight }(10\%)),空白直接打空格"),
)


def math_html(tex, display):
    """LaTeX → MathML,**构建期**转换。产物无 JS、离线可读、现代浏览器原生渲染。

    惰性导入:没有公式的笔记一行依赖都不需要。有公式却没装依赖就当场停机并给出
    安装命令 —— 静默降级成一堆裸 LaTeX 源码比报错难查得多。
    """
    global _convert
    if _convert is None:
        try:
            from latex2mathml.converter import convert
        except ImportError:
            raise SystemExit(
                "这份笔记里有 LaTeX 公式,渲染需要 latex2mathml:\n"
                "    python3 -m pip install --user latex2mathml") from None
        _convert = convert
    tex = tex.strip()
    # latex2mathml 不认 aligned(实测 3.81:转出来一行 <mtr> 都没有,多行公式被**静默**
    # 压成一行)。换成它认的 `align*` —— 不能换 `align`,那个会自动给每行加 (1)(2) 编号,
    # 而 aligned 本来不编号,凭空多出来的编号是可见的错。
    tex = re.sub(r"\\(begin|end)\{aligned\}", r"\\\1{align*}", tex)
    # 同一类:它不认的排版细节把参数原样显示(实测 3.81:`\\[4pt]` → 可见的「[ 4pt ]」,`\\*` 与
    # `\operatorname*` → 可见的「*」)。删掉只丢间距与上下标位置,它本来也画不出。中括号里不是长度
    # (`\\ [0,1]` 是区间)就不动。
    tex = re.sub(r"(\\\\)\*?(?:\s*\[\s*-?[\d.]+\s*(?:pt|em|ex|mm|cm|in|bp|pc|dd|sp|mu)\s*\])?", r"\1", tex)
    tex = tex.replace(r"\operatorname*", r"\operatorname")
    try:
        out = _convert(tex, display=display)
    except Exception as exc:                       # 单条公式写错不该产出半张坏页
        raise SystemExit(f"公式渲染失败: {tex[:80]}") from exc
    # 兜住同一类静默失败的其余成员:源码里有换行符 `\\` 却没转出表格行 = 被压成一行。
    # 宁可停机报出来,也别产出一张"看着像公式、其实丢了几行"的页。
    if r"\\" in tex and "<mtr" not in out:
        raise SystemExit(
            f"公式有换行 `\\\\` 却没渲染成多行,latex2mathml 大概率不认这个环境:\n"
            f"    {tex[:120]}\n"
            f"  改用它支持的环境(align / cases / bmatrix / pmatrix / matrix)重写。")
    # 还有一个成员:它不认的命令**不抛异常**,原样进文本节点(3.81 实测 `\arg` → <mi>\arg</mi>,
    # `\big\lVert` → <mo>\lVert</mo>,`\Bigl\{` → <mo>\{</mo>,`\text{50\%}` → <mtext>50\%</mtext>),
    # 读者看到的是源码。0.39.17 回归时本机 23 页 163 处,以前只有 pw2 提交时查带字母的那一类。
    # 逐个文本节点查:`\backslash` 渲出的 \ 总是独占一个节点,不算。
    if leak := sorted({t.strip() for t in map(_html.unescape, re.findall(r">([^<]+)<", out))
                       if "\\" in t and t.strip() != "\\"}):
        hints = [h for p, h in LEAK_HINTS if p.search(tex)]
        raise SystemExit(
            f"公式渲染后露出 LaTeX 命令 {leak}(latex2mathml 不认,会原样显示在页上):{tex[:80]}\n"
            f"  等价写法:{'; '.join(hints) if hints else '改用 latex2mathml 支持的写法'}")
    if bad := TagGate(MATHML_TAGS, lambda t, k, v: k in MATHML_ATTRS).check(out):
        raise SystemExit(
            f"公式渲染出了 MathML 以外的内容 {bad}:{tex[:80]}\n"
            f"  latex2mathml 不转义 \\text{{}} / \\mbox{{}} 一类文本命令里的 <,\\href / \\style / "
            f"\\class 会落成链接和样式属性,都会原样进页面。\n"
            f"  把这段文字移到公式外面(比较号写成 \\lt / \\gt),链接写在公式外。")
    return out


_TITLES = {}      # 小节标题原文 → 节号。只在转自测、练习时有内容(section_links)


@contextlib.contextmanager
def section_links(secs):
    """这期间 inline 把「小节标题」变成页内链接。几节同名的不加:指哪一节都可能错,页面上看不出。
    多处源锚 `[s1 p.3 · t1 00:10–00:12]` 不进 .ts 徽标,还留在 sc["title"] 里,用 head_title 去掉;有 .ts 的标题已经干净,
    再去一次会把标题自己的方括号(「区间 [0, 1]」)也去掉。"""
    from note_sections import head_title  # noqa: PLC0415  note_sections 顶层导入本文件,只能在这里导
    titles = [(sc["title"] if sc["ts"] else head_title(f"### {sc['num']}. {sc['title']}"), sc["num"]) for sc in secs if sc["title"]]
    names = [t for t, _ in titles]
    _TITLES.update({t: num for t, num in titles if names.count(t) == 1})
    try:
        yield
    finally:
        _TITLES.clear()


def link_titles(s, slots, lang):
    """「」里的文字和本页某个小节标题逐字相同 → 链接(存进 slots,原位留占位符)。引号按配对取:有的标题自己带「」。
    英文笔记写 the "…" section。写着「…」一节却对不上的,打印提醒:标题改过、写错了,或指的是别的页。
    代码、公式、现成链接里的不动:公式和链接还没处理,占位符放进去会漏到页面上,或链接套链接。"""
    skip = [m.span() for m in re.finditer(r"(`+).+?\1|\\\(.+?\\\)|" + DOLLARS2 + ".+?" + DOLLARS2 + r"|\[[^\]]+\]\([^)\s]+\)", s, re.S)]
    t, stack, pairs = T[lang], [], []
    if lang == "zh":
        for i, ch in enumerate(s):
            if ch == t.TITLE_OPEN:
                stack.append(i)
            elif ch == t.TITLE_CLOSE and stack:
                pairs.append((stack.pop(), i))
    else:   # 西文直引号开和闭是同一个字符:相邻两个引号之间都试一遍,前面多出一个(5" 英寸)也不会整段错位
        q = [i for i, ch in enumerate(s) if ch in t.TITLE_OPEN + t.TITLE_CLOSE]
        pairs = list(zip(q, q[1:]))
    out, end = [], 0
    for a, b in sorted(pairs):
        if a < end or any(x <= a < y for x, y in skip):
            continue
        title = s[a + 1:b]
        if (num := _TITLES.get(title)) is None:
            if s.startswith(t.TITLE_SECTION, b + 1):
                print(f"[md_to_fragments] 提醒:自测或练习里的「{title}」一节,本页没有这个小节标题(或有几节同名),没加链接")
            continue
        slots.append(f'<a href="#s{num}">{s[a]}{inline(title, lang, links=False)}{s[b]}</a>')
        out += [s[end:a], f"\x00{len(slots) - 1}\x00"]
        end = b + 1
    return "".join(out) + s[end:]


def inline(s, lang, links=True):
    """行内 markdown → HTML。顺序要紧:先抠出代码,免得里面的 * _ 被当成强调。"""
    slots = []
    if links and _TITLES:
        s = link_titles(s, slots, lang)

    def stash(m):
        code = m.group(2)
        # CommonMark:``…`` 这种写法两端各留一个空格好放下字面反引号,渲染时去掉
        if code.startswith(" ") and code.endswith(" ") and code.strip():
            code = code[1:-1]
        slots.append(f"<code>{esc(code)}</code>")
        return f"\x00{len(slots) - 1}\x00"

    # 按反引号**条数**配对:`x` 与 ``含 ` 的 x`` 都能正确闭合。写死单反引号会把
    # ``echo `date` -u`` 从中间切断,后半句连着后文一起烂掉。
    s = re.sub(r"(`+)(.+?)\1", stash, s)

    # 公式在代码**之后**抠:`$$x$$` 写在反引号里是想展示 LaTeX 源码,不该被渲染。
    # 又必须在 esc() 之前 —— LaTeX 里的 < & _ ^ 一旦被转义或被强调正则吃掉就废了。
    def math_stash(m, display):
        tex = m.group(1)
        # `\(…\)` 同时是 **Vim / POSIX 正则的捕获组语法**,散文里真的会出现:实测语料
        # 中未被反引号保护的恰有一处,内容是 `...`,被当成公式渲染掉了。要求括号里至少
        # 有一个字母或数字 —— 真公式必然有,`\(...\)` 这类纯符号的正则写法就放过去。
        # 残留风险:没加反引号的 `\(\d\+\)` 仍会被当公式(语料中不存在)。散文里提到
        # 正则请照 Markdown 常规做法包反引号,见 md-note-spec.md。
        if display == "inline":
            if not re.search(r"[A-Za-z0-9]", tex):
                return m.group(0)
            # 照样能渲染,只是旁边多印一个反斜杠,后面的检查都看不见。公式里面的 `\\(`(矩阵换行后紧跟括号)在匹配中间,不会误报
            if m.string[m.start() - 1:m.start()] == "\\" or tex.endswith("\\"):
                raise SystemExit(f"公式定界符多转义了一层,改成一个反斜杠(不是公式就包进反引号;公式末尾的换行 \\\\ 删掉):{m.string[max(m.start() - 1, 0):m.end()][:80]}")
        slots.append(math_html(tex, display))
        return f"\x00{len(slots) - 1}\x00"

    s = re.sub(DOLLARS2 + r"(.+?)" + DOLLARS2, lambda m: math_stash(m, "block"), s, flags=re.S)
    s = re.sub(r"\\\((.+?)\\\)", lambda m: math_stash(m, "inline"), s, flags=re.S)
    s = esc(s)
    # 网址不含空白(CommonMark 的链接目标规则)。`[0, 1](图内另有标注)` 是区间加括注,不是链接
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: link(m.group(2), m.group(1)), s)
    s = re.sub(r"&lt;(https?://[^&\s]+)&gt;", lambda m: link(m.group(1), m.group(1)), s)
    # 惰性匹配而非 [^*]+:粗体里套斜体(**先读 *附录* 一节**)很常见,
    # 排除星号会让整段配不上,字面 ** 就漏进正文。
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", s)
    s = re.sub(r"〔([^〕]*)〕", lambda m: src_tag(m, lang), s)          # 出处微标(反引号里的已被抠走,不受影响)
    return re.sub(r"\x00(\d+)\x00", lambda m: slots[int(m.group(1))], s)


def link(url, text):
    """`[text](url)` 与 `<url>` → <a>。url 是 esc() 过的正文:先还原成作者写的原文,过了
    safe_url 再按属性转义。以前直接拼进 href,而 esc() 不转引号,网址里的 `"` 会闭合属性。"""
    url = _html.unescape(url)
    if not safe_url(url):
        raise SystemExit(f"链接网址不安全:{url[:80]!r} —— 只许 http(s)://、#锚点和相对路径")
    if url.startswith("#"):                          # 页内跳转不开新标签页:同一页开两份,批注会互相覆盖
        return f'<a href="{attr(url)}">{text}</a>'
    return f'<a href="{attr(url)}" target="_blank" rel="noopener">{text}</a>'


def src_tag(m, lang):
    """出处微标 → 三色 span。新笔记只在图注里写〔图源〕;其余写法是旧笔记的来源标记,重建时照旧上色。

    灰 = 来自源材料 · 蓝 = 从别处引来 · 琥珀 = 编者自己补的。
    """
    inner = m.group(1)
    cls = ("editor" if any(w in inner for w in T[lang].SRC_EDITOR) else
           "bridge" if any(w in inner for w in T[lang].SRC_BRIDGE) else "core")
    return f'<span class="src src-{cls}">〔{inner}〕</span>'


def attr(s):
    """属性值转义(esc() 是正文用的 quote=False,直接拿来填属性会漏引号)。"""
    return _html.escape(str(s), quote=True)


# ── 源图(从课件回嵌的原图)────────────────────────────────────────────
# 概念图是自绘 SVG,可以整段写进 MD;源图不行 —— base64 塞回 MD 就没法编辑了。
# 所以 MD 里留**相对资源路径**,内嵌只发生在构建期(这一步),产物仍是单文件自包含。
# `also:` 让一张源图认领同一张图重复登记的 embedded id(judge 补登的 audit-NN 与解析块
# bNNN 常描述同一张图),免得同一张图嵌两遍。写在 source: 之前,逗号分隔。
VISUAL_RE = re.compile(
    r"^<!--\s*visual:\s*(\S+?)\s*(?:also:\s*(.*?)\s*)?(?:source:\s*(.*?))?\s*-->$")
# 核心公式必须由作者明示,不能在 HTML 末尾按“第 N 个公式”猜。
FORMULA_RE = re.compile(r"^<!--\s*formula:\s*(key)\s*-->$", re.I)
# GitHub admonition 风格,但只开放本视觉语言已有的五种语义。
CALLOUT_RE = re.compile(
    r"^>\s*\[!(ACCENT|INFO|EXAMPLE|SUCCESS|WARNING)\]\s*(.*?)\s*$", re.I
)
# `<!-- q: tests:G1,G3 exam:E2 -->`:**绑定紧随其后的那一道编号题**,渲染成
# `<details class="quiz-item" data-tests="…">`。以前是原样透传,于是一条谁也没绑上的
# 孤立注释就能让 verify 的「目标被题覆盖」变绿 —— 零道题、空题干、空答案照样算覆盖。
Q_RE = re.compile(r"^<!--\s*q:\s*(.*?)\s*-->$")


def quiz_attrs(payload, lineno):
    """`tests:G1,G3 exam:E2` → ` data-exam="E2" data-tests="G1,G3"`。两个键都空就停机。"""
    kv = {}
    for tok in payload.split():
        k, _, v = tok.partition(":")
        if k in ("tests", "exam") and (ids := [x.strip() for x in v.split(",") if x.strip()]):
            kv[k] = ",".join(ids)
    if not kv:
        raise SystemExit(f"MD 第 {lineno} 行的 q: 注释里没有 tests: / exam: 的 ID:{payload!r}"
                         f" —— 空注释绑不到任何目标,写全或删掉")
    return "".join(f' data-{k}="{attr(v)}"' for k, v in sorted(kv.items()))


def visible(h):
    """HTML 片段的可见文本。判「题干 / 答案是不是空的」用它。"""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)).strip()
# pandoc 的 `{ width=88% }` 尾巴一并吃掉:语料里的图片行普遍带它,不认会当普通段落漏掉
IMG_RE = re.compile(r"^!\[(.*)\]\(([^)]+?)\)\s*(?:\{[^}]*\})?\s*$")
IMG_KINDS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}
# 资产上下文:MD 所在目录 + 可选的 --asset-root。main() / demo() 负责置位。
_ASSETS = {"root": ".", "roots": (), "seen": {}}


def sniff_kind(data):
    """按**字节头 + 收尾结构**认图,不信扩展名。

    只验魔数是不够的:8 字节的"PNG"、3 字节的"JPEG"照样能编成 data URI,产出一张
    浏览器画不出来的图 —— 而台账会把它记成"承重视觉已嵌入"(Codex 审查 P1-2)。
    所以再查一眼收尾:PNG 要有 IEND、JPEG 要有 EOI、WebP 的 RIFF 声明长度不得超过实际。
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png" if len(data) >= 33 and b"IEND" in data[-12:] else None
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg" if data.rstrip(b"\x00\r\n ").endswith(b"\xff\xd9") else None
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        declared = int.from_bytes(data[4:8], "little")
        return "webp" if len(data) >= 20 and declared + 8 <= len(data) else None
    return None


def resolve_asset(path, lineno):
    """相对 MD 解析资源路径,并挡住三类"别把任意本机文件打包进 HTML"。"""
    if re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*:", path):     # http(s): / data: / file: / C:
        raise SystemExit(f"MD 第 {lineno} 行的图片不是本地相对路径:{path!r} —— "
                         f"外链图片破坏离线自包含,data:/file: 也不许写进 MD。"
                         f"把图片存进资产目录,用相对路径引用。")
    if os.path.isabs(path):
        raise SystemExit(f"MD 第 {lineno} 行的图片用了绝对路径:{path!r} —— "
                         f"只许相对路径(相对 MD 文件),否则产物无法移植。")
    full = os.path.realpath(os.path.join(_ASSETS["root"], path))
    if not any(full == r or full.startswith(r + os.sep) for r in _ASSETS["roots"]):
        raise SystemExit(f"MD 第 {lineno} 行的图片路径逃出了资产根:{path!r}\n"
                         f"  允许的根:{list(_ASSETS['roots'])}\n"
                         f"  (要引用别处的图,把那一层显式传给 --asset-root)")
    if os.path.splitext(full)[1].lower() not in IMG_KINDS:
        raise SystemExit(f"MD 第 {lineno} 行的图片扩展名不支持:{path!r} —— "
                         f"只支持 {sorted(IMG_KINDS)}")
    return full


def source_figure(alt, path, visual, lineno, lang):
    """`![alt](rel.png)` + 紧邻的 `<!-- visual: id source: … -->` → 自包含 <figure>。"""
    if visual is None:
        raise SystemExit(
            f"MD 第 {lineno} 行的图片没有紧邻的 visual 标注,视觉台账对不上账:\n"
            f"    <!-- visual: <唯一ID> source: <来源页码> -->\n"
            f"    ![图注〔图源:…〕]({path})\n"
            f"  (台账格式见 references/slides-mode.md §4;标注必须紧贴在图片行上一行)")
    vid, src, vline, also_raw = visual
    also = [] if also_raw is None else [a.strip() for a in also_raw.split(",")]
    if "" in also:
        raise SystemExit(f"MD 第 {vline} 行的 visual 标注 {vid!r} 的 also 里有空 id:{also_raw!r}")
    if len(set(also)) != len(also) or vid in also:
        raise SystemExit(f"MD 第 {vline} 行的 visual 标注 {vid!r} 的 also 有重复 id 或与主 id 相同:"
                         f"{also_raw!r}")
    if "also:" in src:
        raise SystemExit(f"MD 第 {vline} 行的 visual 标注 {vid!r}:also: 必须写在 source: 之前")
    # id 是台账与页面对账的**键**,要能原样在两边比对:一旦含引号/尖括号,写进属性会被
    # 实体转义(不会注入,但台账里的原值与页面里的转义值再也对不上,变成假的 missing+extra)。
    # 所以在源头限成安全字符集(Codex 审查 P2-2)。
    for x in [vid, *also]:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", x):
            raise SystemExit(f"MD 第 {vline} 行的 visual id 含非法字符:{x!r} —— "
                             f"只许字母数字与 . _ : -(首字符须是字母或数字)")
    if not src:                          # 没写 source: 就从图注的〔图源:…〕里取,别让人写两遍
        m = T[lang].FIG_SOURCE_RE.search(alt)
        src = m.group(1).strip() if m else ""
    if not src:
        raise SystemExit(f"MD 第 {vline} 行的 visual 标注 {vid!r} 没有来源 —— "
                         f"要么写 `source: L01 p.5`,要么在图注里标〔图源:L01 p.5〕")
    for x in [vid, *also]:               # 主 id 与 also id 共用一个全页唯一性命名空间
        if x in _ASSETS["seen"]:
            raise SystemExit(f"visual id 重复:{x!r}(第 {_ASSETS['seen'][x]} 行已用过,"
                             f"第 {vline} 行又出现)—— id 是台账与页面对账的键,必须唯一")
    for x in [vid, *also]:
        _ASSETS["seen"][x] = vline
    caption = inline(alt, lang)
    alt_txt = re.sub(r"〔[^〕]*〕", "", alt).replace("**", "").replace("*", "").strip()
    if not alt_txt:
        raise SystemExit(f"MD 第 {lineno} 行的图片没有图注/替代文字 —— "
                         f"只有出处标记不算(读图障碍者与图挂掉时全靠这段文字)")
    full = resolve_asset(path, lineno)
    try:
        data = open(full, "rb").read()
    except OSError as e:
        raise SystemExit(f"MD 第 {lineno} 行的图片读不到:{e} —— "
                         f"承重原图缺失时不许静默出一张少图的学习页") from None
    kind = sniff_kind(data)
    if kind is None:
        raise SystemExit(f"MD 第 {lineno} 行的图片内容不是 png/jpeg/webp:{path!r}")
    if kind != IMG_KINDS[os.path.splitext(full)[1].lower()]:
        raise SystemExit(f"MD 第 {lineno} 行的图片扩展名与实际内容不符:{path!r} "
                         f"实际是 {kind} —— 改对扩展名,别让 data URI 的 MIME 撒谎")
    b64 = base64.b64encode(data).decode("ascii")
    return (f'<figure class="source-figure" data-visual-id="{attr(vid)}" '
            f'data-source="{attr(src)}"'
            + (f' data-visual-also="{attr(",".join(also))}"' if also else "") + ">"
            f'<img src="data:image/{kind};base64,{b64}" alt="{attr(alt_txt)}" loading="lazy">'
            f"<figcaption>{caption}</figcaption></figure>")


class Block:
    """把 MD 正文行流转成 HTML 块。"""

    def __init__(self, lang):
        self.out, self.lang = [], lang

    def para(self, text):
        self.out.append(f"<p>{inline(text, self.lang)}</p>")

    def raw(self, h):
        self.out.append(h)

    def html(self):
        return "\n".join(self.out)


def split_row(line):
    """表格行 → 单元格。只在**未转义**的 `|` 处切分,再把 `\\|` 还原成字面竖线 ——
    但**行内数学区 `\\(…\\)` 里的 `\\|` 原样保留**:那是 LaTeX 范数(≡ \\Vert),按
    markdown 转义还原成裸 `|` 会把范数静默降级成绝对值,渲染合法、含义已变
    (实测 3 处:同一段式子 表格外出 ‖、格内出 |)。"""
    cells = re.split(r"(?<!\\)\|", line.strip())
    if cells and not cells[0].strip():
        cells = cells[1:]
    if cells and not cells[-1].strip():
        cells = cells[:-1]
    out = []
    for cell in cells:
        parts = re.split(r"(\\\(.*?\\\))", cell.strip())
        out.append("".join(part if k % 2 else part.replace("\\|", "|")
                           for k, part in enumerate(parts)))
    return out


def demo():
    """自检:三个踩过的行内解析坑。`md_to_fragments.py --selfcheck`"""
    md = ["| 命令 | 作用 | 坑 |", "|---|---|---|",
          "| `x \\| y` | 甲 | 乙 |",
          "| `p \\| q r \\| …` | 丙 | 丁 |"]
    h = render(md, "zh")
    for row in re.findall(r"<tr>(?:(?!</tr>).)*?</tr>", h, re.S)[1:]:
        assert row.count("<td>") == 3, f"格数错位: {row}"
    assert "<code>x | y</code>" in h, f"`\\|` 没还原成字面竖线: {h}"

    # 表格单元格内数学区的 \| 是 LaTeX 范数,不是 markdown 转义:同一段式子
    # 表格内外必须渲染出同一个 ‖(U+2016)。降级成 | 的话渲染合法、含义已变。
    # split_row 的保留断言零依赖恒跑;渲染断言按 latex2mathml 可用性门控 —— selfcheck
    # 必须在未装可选依赖的环境照常可跑(装依赖属渲染路径的 fail-loud,不属自检的)。
    cell = split_row(r"| \(\|x-\mu\|_2^2\) | prose \| pipe |")
    assert cell == [r"\(\|x-\mu\|_2^2\)", "prose | pipe"], cell
    try:
        from latex2mathml.converter import convert as _probe  # noqa: F401
        has_l2m = True
    except ImportError:
        has_l2m = False
    if has_l2m:
        in_table = render([r"| 式 | 注 |", "|---|---|", r"| \(\|x-\mu\|_2^2\) | 范数 |"], "zh")
        outside = render([r"段落里 \(\|x-\mu\|_2^2\) 一条"], "zh")
        for frag, where in ((in_table, "表格内"), (outside, "表格外")):
            assert "‖" in frag or "x02016" in frag.lower(), \
                f"{where}的 \\| 没渲染成 ‖: {frag}"
    else:
        print("selfcheck: 缺 latex2mathml,表格内 ‖ 渲染断言跳过(split_row 保留断言已跑)")

    # 粗体套斜体:整段要成 <strong>,字面 ** 不能漏出来
    b = inline("**先读 *附录* 一节**", "zh")
    assert b == "<strong>先读 <em>附录</em> 一节</strong>", b

    # 双反引号代码段里含字面反引号:不能从中间切断
    c = inline("看到 ``echo `date` -u`` 而不是 `$()`", "zh")
    assert c == "看到 <code>echo `date` -u</code> 而不是 <code>$()</code>", c

    # 列表项续行:续行并进同一项
    li = render(["- 中文项", "  > 📹 续行中文。**要点**"], "zh")
    assert li.count("<li>") == 1 and "续行中文" in li and "<strong>要点</strong>" in li, li

    # 旧双语笔记的英文对照写法:停机并报 MD 行号;围栏里的、正常中英混排不拦
    for old in ("> **EN:** e.", "> *EN:* e.", "> *EN: e.*", '  > EN — *"said."*', "> EN - said",
                "中文。 *EN: e.*", "*EN: e.*", "中文。<br>*EN: e.*", "| 中文。 *EN: e.* | 乙 |", "|*EN: e*|"):
        try:
            refuse_old_bilingual(["中文。", old])
            raise AssertionError(f"该停机却过了:{old}")
        except SystemExit as e:
            assert "第 2 行" in str(e) and "pre-slim-2026-12" in str(e), e
    refuse_old_bilingual(['> "The small cat sleeps on the chair."', "中文(English)。", "EN 是缩写。",
                          "> EN 1090 标准", "> EN-1090 标准", "写法是 `*EN: …*` 尾巴。", "**EN 1090**",
                          "```", "> **EN:** 源码", "```", "> ~~~", "> > EN — 源码", "> ~~~"])

    # q: 注释绑定:一题一条、紧贴题干、答案非空。以下每一种"像有题其实没有"都要停机 ——
    # 注释一旦透传,verify 就会把它当成"这个目标有题考"(v0.15.0 修的 fail-open)。
    ok = quiz_html(["<!-- q: tests:G1,G3 exam:E2 -->", "1. **真题干?**",
                    "   <details><summary>答案</summary>", "   真答案。", "   </details>"], "zh")
    assert 'class="quiz-item" data-exam="E2" data-tests="G1,G3"' in ok, ok
    assert "<!--" not in ok, "注释还在原样透传"
    assert quiz_html(["1. **没标注的题?**", "   <details><summary>答案</summary>", "   答案。",
                      "   </details>"], "zh").count('class="quiz-item"') == 1, "旧笔记的题也要成结构"
    q_bad = {
        "孤立注释": ["<!-- q: tests:G1 -->"],
        "注释后是散文": ["<!-- q: tests:G1 -->", "这不是编号题。", "1. 真题?",
                         "   <details><summary>答案</summary>", "   答。", "   </details>"],
        "连着两条注释": ["<!-- q: tests:G1 -->", "<!-- q: tests:G3 -->", "1. 只有一道题?",
                         "   <details><summary>答案</summary>", "   答。", "   </details>"],
        "空题干": ["<!-- q: tests:G1 -->", "1. ` `",
                   "   <details><summary>答案</summary>", "   答。", "   </details>"],
        "没有答案": ["<!-- q: tests:G1 -->", "1. **题干在?**"],
        "空答案": ["<!-- q: tests:G1 -->", "1. **题干在?**",
                   "   <details><summary>答案</summary>", "   ", "   </details>"],
        "空注释": ["<!-- q: -->", "1. **题干在?**",
                   "   <details><summary>答案</summary>", "   答。", "   </details>"],
    }
    for name, ls in q_bad.items():
        try:
            quiz_html(ls, "zh")
            assert False, f"{name} 该停机却过了"
        except SystemExit:
            pass
    # 练习节:同一条绑定规则,题渲染成 <li class="quiz-item">;别的节里出现 q: 一律停机
    ex = render(["<!-- q: tests:G1 exam:E2 -->", "1. 限时练习一题。"], "zh", quiz_ctx=True)
    assert '<li class="quiz-item" data-exam="E2" data-tests="G1">' in ex, ex
    for ls, ctx in ([["<!-- q: tests:G1 -->", "普通段落。"], True],
                    [["<!-- q: tests:G1 -->"], True],
                    [["<!-- q: tests:G1 -->", "1. 正文里的编号题。"], False]):
        try:
            render(ls, "zh", quiz_ctx=ctx)
            assert False, f"该停机却过了: {ls} quiz_ctx={ctx}"
        except SystemExit:
            pass

    # 小节锚:时间戳(音视频)与页码/章节号(幻灯片)都要从标题里摘出来进 .ts 徽标,
    # 留在标题文字里难看
    for anchor in ("00:12:34", "p.12", "p.3–5", "P. 7 - 9", "§3.2",
                   "p.14, p.15", "p.7, p.8, p.10", "p.6, p.27, p.28"):   # 逗号分页列表:语料里 17 处
        h = sec_summary(*parse_sec_head(f"### 1. 标题 [{anchor}]"), "", "zh")
        assert f'<span class="ts">{anchor}</span>' in h, (anchor, h)
        assert "标题<" in h.replace("</span>", "<"), (anchor, h)   # 锚不许留在标题文字里
    assert '<span class="ts">' not in sec_summary(*parse_sec_head("### 1. 没有锚的标题"), "", "zh")

    # 公式:构建期转 MathML。装了依赖才测转换,没装只测"无公式的笔记不碰依赖"。
    assert "<math" not in render(["普通段落,没有公式。"], "zh"), "无公式的笔记不该出现 <math>"
    try:
        import latex2mathml.converter  # noqa: F401
        has_math_dep = True
    except ImportError:
        has_math_dep = False
    if has_math_dep:
        inl = render([r"行内 \(E = mc^2\) 收尾。"], "zh")
        assert '<math' in inl and 'display="inline"' in inl, inl
        blk = render([r"$$\begin{aligned} a &= b \\ c &= d \end{aligned}$$"], "zh")
        assert 'display="block"' in blk and blk.count("<mtr") == 2, blk   # aligned 必须多行
        assert "<mtext>(" not in blk, "aligned 不该被加上 (1)(2) 编号"
        assert "math-block" in render([r"$$x^2$$"], "zh"), "块级公式要包在可横向滚的容器里"
        assert "<math" not in render(["源码展示:`$$x^2$$` 不该被渲染。"], "zh"), "代码里的公式不该渲染"
        # `\(…\)` 也是 Vim 正则的捕获组:纯符号内容不当公式(实测语料里真踩到过一处)
        assert "<math" not in render([r"Vim 里写 \(...\) 而 Python 写 (...)"], "zh"), "纯符号的 \\(…\\) 不该当公式"
        assert "<math" in render([r"希腊字母 \(\alpha\) 也是公式"], "zh"), "反斜杠命令开头的真公式不能被守卫误杀"
        for bad in (r"$$\begin{gather} a \\ b \end{gather}$$", r"$$\frac{a}{$$"):
            try:
                render([bad], "zh")
                assert False, f"这条该停机却过了: {bad}"
            except SystemExit:
                pass                               # 静默压行 / 语法错都必须 fail-loud
        # 多行 `\[` / 公式 / `\]` 与 `$$` 同等渲染(以前整块按段落原样漏成 <p>\[</p>)
        two = [r"\[", r"\begin{aligned} a &= b \\ c &= d \end{aligned} \tag{3}", r"\]"]
        assert render(two, "zh") == render(["$$", two[1], "$$"], "zh") and render(two, "zh").count("<mtr") == 2, render(two, "zh")
        assert r"\[" not in render(two, "zh") and "<mtext>(3)</mtext>" in render(two, "zh")

    # 出处微标三色
    for tag, cls in [("〔p.12〕","core"), ("〔补充源:某讲义 p.5〕","bridge"),
                     ("〔图源:p.17-20〕","bridge"), ("〔编者补写〕","editor")]:
        h = inline(f"一句话。{tag}", "zh")
        assert f'class="src src-{cls}"' in h, (tag, h)
    assert "src-" not in inline("源码展示:`〔编者补写〕` 不该上色", "zh"), "反引号里的标记不该上色"

    # 单元标注:透传给机器、不进正文,且**不能占掉一行要点的位置**
    ann = ["### 1. 标题 [p.1]", "<!-- unit: mechanism tier:T2 goal:G3 revisit:#s3 -->",
           "> 这节得出了什么。", "", "正文。"]
    import tempfile as _tf
    argv = sys.argv
    try:
        with _tf.TemporaryDirectory() as d:
            md = os.path.join(d, "n.md")
            open(md, "w", encoding="utf-8").write(
                "# T\n> 来源:自检\n\n## 📖 正文精读\n\n" + "\n".join(ann))
            sys.argv = ["md_to_fragments.py", md, os.path.join(d, "f")]
            main()
            got = open(os.path.join(d, "f", "main.html"), encoding="utf-8").read()
    finally:
        sys.argv = argv
    assert "<!-- unit: mechanism tier:T2 goal:G3 revisit:#s3 -->" in got, "单元标注没透传"
    assert 'class="sec-gist">这节得出了什么' in got, "标注把一行要点挤掉了"
    assert "tier:T2" not in re.sub(r"<!--.*?-->", "", got, flags=re.S), "tier 漏进正文"

    # 一行要点:模板教的裸引用行必须认(只认带标签写法 = 照模板写的笔记 gist 全空)
    assert gist_of("> **一行要点**：带标签的写法", "zh") == "带标签的写法"
    assert gist_of("> 裸引用行,模板教的就是这个", "zh") == "裸引用行,模板教的就是这个"

    # 目录不许断链:每条 href="#x" 都要在正文里找得到 id="x"。
    # 按 md-note-spec 模板写的最小笔记(缺任一可选节)都必须过 —— 这正是曾经的硬失败。
    import tempfile
    minimal = ["# 测试讲", "> 来源:自检", "> 读者:自检用", "", "## 📌 核心要点", "- 要点一", "",
               "## 📖 正文精读", "", "### 1. 小节标题", "> 这节得出了什么。", "", "正文。", "",
               "## 🧭 总结", "总结一句。"]          # 故意不写学习路径 / 读前须知 / 自测 / 附录
    argv = sys.argv
    try:
        with tempfile.TemporaryDirectory() as d:
            md = os.path.join(d, "n.md")
            open(md, "w", encoding="utf-8").write("\n".join(minimal))
            sys.argv = ["md_to_fragments.py", md, os.path.join(d, "frag")]
            main()
            frag = os.path.join(d, "frag")
            toc = open(os.path.join(frag, "toc.html"), encoding="utf-8").read()
            body = open(os.path.join(frag, "main.html"), encoding="utf-8").read()
    finally:
        sys.argv = argv
    ids = set(re.findall(r'\bid="([^"]+)"', body))
    dead = [h for h in re.findall(r'href="#([^"]+)"', toc) if h not in ids]
    assert not dead, f"目录断链: {dead}"
    assert 'class="sec-gist"' in body, "裸引用行的一行要点没进折叠态摘要"
    assert "prereq" not in toc, "没写读前须知,目录不该列它"

    # 写了读前须知就要出现,且目录跟着列 —— 可选节的两个方向都要测
    with_pre = minimal[:4] + ["## 🙋 读前须知", "**假定你已经会**:基础。", ""] + minimal[4:]
    argv = sys.argv
    try:
        with tempfile.TemporaryDirectory() as d:
            md = os.path.join(d, "n.md")
            open(md, "w", encoding="utf-8").write("\n".join(with_pre))
            sys.argv = ["md_to_fragments.py", md, os.path.join(d, "frag")]
            main()
            frag = os.path.join(d, "frag")
            toc2 = open(os.path.join(frag, "toc.html"), encoding="utf-8").read()
            body2 = open(os.path.join(frag, "main.html"), encoding="utf-8").read()
    finally:
        sys.argv = argv
    assert 'id="prereq"' in body2 and 'href="#prereq"' in toc2, "读前须知没进正文或目录"
    assert "读者:自检用" in re.sub(r"<[^>]+>", "", body2), "页首元信息里的读者行丢了"
    ids2 = set(re.findall(r'\bid="([^"]+)"', body2))
    assert not [h for h in re.findall(r'href="#([^"]+)"', toc2) if h not in ids2], "写了读前须知反而断链"

    # ── V2:未知 `##` 必须停机(以前整节静默丢弃)。--force 也不能绕。
    for args in ((), ("--force",)):
        try:
            run_note("\n".join(minimal + ["", "## 我的自创节", "这一节以前会被静默丢弃。"]), *args)
            assert False, f"未知二级标题该停机却过了(args={args})"
        except SystemExit as e:
            assert "我的自创节" in str(e) and f"第 {len(minimal) + 2} 行" in str(e), (args, e)

    # ── V3:本地图片 → data URI。缺图 / 缺 id / 外链 / 逃出资产根都要停机。
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    with_img = minimal[:len(minimal) - 2] + [
        "<!-- visual: U-V1-p05 source: L01 p.5 -->",
        "![示例折线图〔图源:L01 p.5〕](figures/a.png)", ""] + minimal[-2:]
    got = run_note("\n".join(with_img), assets={"figures/a.png": png})["main.html"]
    assert 'data-visual-id="U-V1-p05"' in got and 'data-source="L01 p.5"' in got, got[-400:]
    assert 'src="data:image/png;base64,' in got and "figures/a.png" not in got, "图没内嵌成 data URI"
    assert 'alt="示例折线图"' in got and "<figcaption>" in got, "alt / 图注丢了"
    # also:一张图认领同页重复登记的 id,落成 data-visual-also;逗号后可带空格
    got = run_note("\n".join(minimal[:len(minimal) - 2] + [
        "<!-- visual: S-p0002-audit-01 also: S-p0002-b001, S-p0002-b002 source: S p.2 -->",
        "![示例图甲〔图源:S p.2〕](figures/a.png)", ""] + minimal[-2:]),
        assets={"figures/a.png": png})["main.html"]
    assert ('data-visual-id="S-p0002-audit-01" data-source="S p.2" '
            'data-visual-also="S-p0002-b001,S-p0002-b002"') in got, got[-400:]
    assert "data-visual-also" not in run_note("\n".join(with_img), assets={"figures/a.png": png})[
        "main.html"], "没写 also 不该出 data-visual-also"
    bad = {
        "also 空 id": ("<!-- visual: V1 also: V2,,V3 source: p.1 -->\n![图注](figures/a.png)",
                       {"figures/a.png": png}, "空 id"),
        "also 空值": ("<!-- visual: V1 also: source: p.1 -->\n![图注](figures/a.png)",
                      {"figures/a.png": png}, "空 id"),
        "also 内重复": ("<!-- visual: V1 also: V2,V2 source: p.1 -->\n![图注](figures/a.png)",
                        {"figures/a.png": png}, "重复"),
        "also 同主 id": ("<!-- visual: V1 also: V1 source: p.1 -->\n![图注](figures/a.png)",
                         {"figures/a.png": png}, "与主 id 相同"),
        "also 跨图重复": ("<!-- visual: V1 source: p.1 -->\n![甲](figures/a.png)\n\n"
                          "<!-- visual: V2 also: V1 source: p.1 -->\n![乙](figures/a.png)",
                          {"figures/a.png": png}, "重复"),
        "also 写在 source 后": ("<!-- visual: V1 source: p.1 also: V2 -->\n![图注](figures/a.png)",
                                {"figures/a.png": png}, "之前"),
        "also 非法字符": ('<!-- visual: V1 also: V"2 source: p.1 -->\n![图注](figures/a.png)',
                          {"figures/a.png": png}, "非法字符"),
        "缺图": ("<!-- visual: V1 source: p.1 -->\n![图注](figures/missing.png)", {}, "读不到"),
        "缺标注": ("![图注〔图源:p.1〕](figures/a.png)", {"figures/a.png": png}, "visual 标注"),
        "外链": ("<!-- visual: V1 source: p.1 -->\n![图注](https://x.invalid/a.png)", {}, "本地相对路径"),
        "绝对路径": ("<!-- visual: V1 source: p.1 -->\n![图注](/etc/hosts.png)", {}, "绝对路径"),
        "逃根": ("<!-- visual: V1 source: p.1 -->\n![图注](../outside.png)", {}, "资产根"),
        "重复id": ("<!-- visual: V1 source: p.1 -->\n![甲](figures/a.png)\n\n"
                   "<!-- visual: V1 source: p.2 -->\n![乙](figures/a.png)",
                   {"figures/a.png": png}, "重复"),
        "假扩展名": ("<!-- visual: V1 source: p.1 -->\n![图注](figures/fake.png)",
                     {"figures/fake.png": b"GIF89a not a png"}, "不是 png"),
        "无来源": ("<!-- visual: V1 -->\n![没有图源标记的图注](figures/a.png)",
                   {"figures/a.png": png}, "没有来源"),
    }
    for name, (snippet, assets, want) in bad.items():
        note = "\n".join(minimal[:len(minimal) - 2] + [snippet, ""] + minimal[-2:])
        try:
            run_note(note, assets=assets)
            assert False, f"{name} 该停机却过了"
        except SystemExit as e:
            assert want in str(e), (name, e)
    # 概念图(自绘 SVG)照旧原样透传,可选地带 data-visual-id 进台账
    svg = render(['<figure class="diagram" data-visual-id="U-V2-redraw"><svg></svg>',
                  "<figcaption>重绘的结构图</figcaption></figure>"], "zh")
    assert 'data-visual-id="U-V2-redraw"' in svg and "<svg>" in svg, svg

    print("selfcheck ok" + ("" if has_math_dep else "(未装 latex2mathml,公式断言已跳过)"))


def run_note(md_text, *args, assets=None):
    """自检辅助:把一份 MD 跑完整条 main(),返回 {片段名: 内容}。"""
    import tempfile as _tf
    argv = sys.argv
    try:
        with _tf.TemporaryDirectory() as d:
            work = os.path.join(d, "work")            # 留一层,好测 `../` 逃根
            os.makedirs(work)
            for rel, blob in (assets or {}).items():
                p = os.path.join(work, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, "wb").write(blob)
            md = os.path.join(work, "n.md")
            open(md, "w", encoding="utf-8").write(md_text)
            frag = os.path.join(work, "frag")
            sys.argv = ["md_to_fragments.py", md, frag, *args]
            main()
            return {n: open(os.path.join(frag, n), encoding="utf-8").read()
                    for n in os.listdir(frag)}
    finally:
        sys.argv = argv


# 旧双语笔记的三种英文对照写法:`> **EN:** …` / `> *EN: …*` 对照行、`> EN — …` 讲者原话、行尾 `*EN: …*` 尾巴。
# `EN-1090` 一类标准号不算。
OLD_EN_RE = re.compile(r"^\s*(?:>\s*)+(?:\*{1,2}EN:|EN\s*(?:—|-(?!\d)))"
                       r"|(?:\s|<br\s*/?>|^|\|)\*EN:.+?\*\s*(?:\||$)")


def refuse_old_bilingual(lines):
    """围栏外出现旧双语写法就停机:照常转换会把英文当正文常驻显示。"""
    fence, bad = None, []
    for n, ln in enumerate(lines, 1):
        if (fm := FENCE_RE.match(re.sub(r"^[\s>]+", "", ln).rstrip())):
            mark, rest = fm.group(1), fm.group(2)
            if fence is None:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence) and not rest.strip():
                fence = None
        elif fence is None and OLD_EN_RE.search(ln):
            bad.append(n)
    if bad:
        raise SystemExit(f"MD 第 {'、'.join(map(str, bad[:8]))} 行{f'等 {len(bad)} 处' if len(bad) > 8 else ''}是英文对照写法"
                         f"(`> **EN:** …`、`> EN — …` 或行尾 `*EN: …*`)。旧双语笔记请用标签 pre-slim-2026-12 的脚本重建;"
                         f"新笔记删掉这些行,术语写成「中文(English)」;引讲者原话就去掉 `EN —`,用西文引号。")


def render(lines, lang, first_line=1, quiz_ctx=False):
    """一段 MD 行 → HTML 字符串。first_line 只用于报错时指回 MD 行号。

    `quiz_ctx=True`(练习节)才允许出现 `<!-- q: … -->`,且同样**绑定紧随其后的那道
    编号题**(练习题渲染成 `<li class="quiz-item" data-tests="…">`,答案不在题里)。
    别处出现 q: 注释一律停机 —— 那种注释谁也绑不上,只会让对齐闸误以为有题考。
    """
    b, i, pending, pend_q, pend_formula = Block(lang), 0, None, None, None
    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        lineno = first_line + i

        if (mf := FORMULA_RE.match(s)):
            if pend_formula is not None:
                raise SystemExit(
                    f"MD 第 {pend_formula[1]} 行与第 {lineno} 行连着两条 formula: 标记 —— "
                    "一条标记只突出紧随其后的一个块级公式"
                )
            pend_formula = (mf.group(1).lower(), lineno)
            i += 1
            continue
        if pend_formula is not None and not s.startswith(("$$", "\\[")):
            raise SystemExit(
                f"MD 第 {pend_formula[1]} 行的 formula: 标记后面不是块级公式"
                f"(第 {lineno} 行是 {s[:40]!r})—— 标记必须紧贴 `$$…$$`"
            )

        if (mq := Q_RE.match(s)):
            if not quiz_ctx:
                raise SystemExit(f"MD 第 {lineno} 行的 q: 注释在 `## 🧪 自测` / `## 📝 练习` "
                                 f"之外 —— 它只能紧贴自测题或练习题的题干上一行")
            if pend_q is not None:
                raise SystemExit(f"MD 第 {pend_q[1]} 行与第 {lineno} 行连着两条 q: 注释 —— "
                                 f"一条注释只标注紧随其后的那一道题。多个目标写 `tests:G1,G3`")
            pend_q = (quiz_attrs(mq.group(1), lineno), lineno)
            i += 1
            continue
        if pend_q is not None and s and not re.match(r"^\d+\.\s+\S", s):
            raise SystemExit(f"MD 第 {pend_q[1]} 行的 q: 注释后面不是编号题(第 {lineno} 行是"
                             f"{s[:40]!r})—— 注释必须紧贴它标注的那道 `N. 题干`")

        if not s:
            # 「紧贴上一行」是写进文档与报错文案的合同,那就真的按物理行判 ——
            # 空行放行的话,标注飘到哪张图上就成了运气(Codex 审查 P2-1)
            if pending is not None:
                raise SystemExit(f"MD 第 {pending[2]} 行的 visual 标注 {pending[0]!r} "
                                 f"后面是空行 —— 标注必须紧贴它描述的那张图")
            i += 1
            continue

        # 源图的 visual 标注:记下来,等下一行那张图用
        if (mv := VISUAL_RE.match(s)):
            if pending is not None:
                raise SystemExit(f"MD 第 {lineno} 行:上一个 visual 标注 "
                                 f"{pending[0]!r}(第 {pending[2]} 行)后面没有图片")
            pending = (mv.group(1), (mv.group(3) or "").strip(), lineno, mv.group(2))
            i += 1
            continue

        if (mi := IMG_RE.match(s)):
            b.raw(source_figure(mi.group(1), mi.group(2).strip(), pending, lineno, lang))
            pending = None
            i += 1
            continue

        if pending is not None:
            raise SystemExit(f"MD 第 {pending[2]} 行的 visual 标注 {pending[0]!r} "
                             f"后面不是图片行 —— 标注必须紧贴它描述的那张图")

        # 代码块
        if s.startswith("```"):
            code_lang, body = s[3:].strip(), []
            i += 1
            closed = False
            while i < len(lines):
                if lines[i].strip().startswith("```"):
                    closed = True
                    break
                body.append(lines[i])
                i += 1
            if not closed:
                # 静默吞掉后续小节比报错难查得多(总结/自测都会被吸进代码块)
                raise SystemExit(f"代码块未闭合(``` 缺配对),开头是: {s[:60]!r} —— 补上 ``` 再重跑")
            i += 1
            code = "\n".join(body)
            code = esc(code)
            # 行内注释上色（与既有产物一致）
            code = re.sub(r"(#[^\n]*)$", r'<span class="cmt">\1</span>', code, flags=re.M)
            cls = f' class="language-{attr(code_lang)}"' if code_lang else ""
            b.raw(f"<pre><code{cls}>{code}</code></pre>")
            continue

        # 块级公式:`$$…$$`,或行首的 `\[…\]`(LaTeX 惯用写法,同等渲染)。**必须在这里单独接**,
        # 不能只靠 inline() —— 多行公式(aligned / cases / 矩阵)会被逐行处理切成好几段,拼不回来。
        # 以前只认 `$$`,三行写的 `\[` / 公式 / `\]` 被当普通段落原样漏上页(课程 A 3C 25 处)。
        # 行首 `$$$` / `$$$$` 不是块级公式开头(DOLLARS2 同口径;Codex 审查 P2-2),留给 inline() 当散文
        if s.startswith("\\[") or re.match(DOLLARS2, s):
            op, cl = ("$$", "$$") if s.startswith("$$") else ("\\[", "\\]")
            if s.endswith(cl) and len(s) > 4:              # 单行 `$$x$$` / `\[x\]`
                tex = s[2:-2]
                i += 1
            else:                                          # 定界符独占一行开头
                buf = [s[2:]]
                i += 1
                while i < len(lines) and not lines[i].strip().endswith(cl):
                    # 块内另起一行的另一种定界符(`\[` 里写 `$$`,或反过来)不是公式,会原样漏上页且残留闸认不出(Codex 复测)
                    if re.match(DOLLARS2, lines[i].strip()) or lines[i].strip().startswith("\\["):
                        raise SystemExit(f"MD 第 {lineno} 行起的块级公式里混用了定界符({op} 块内出现 "
                                         f"{lines[i].strip()[:12]!r}),开头是: {s[:60]!r} —— 一个块只用一种定界符")
                    buf.append(lines[i])
                    i += 1
                if i >= len(lines):
                    raise SystemExit(f"MD 第 {lineno} 行的块级公式未闭合({op} 缺配对 {cl}),"
                                     f"开头是: {s[:60]!r} —— 补上 {cl} 再重跑")
                buf.append(lines[i].strip()[:-2])
                i += 1
                tex = "\n".join(buf)
            if pend_formula is not None:
                b.raw(
                    '<div class="math-block formula-key" data-formula-priority="key">'
                    f'{math_html(tex, "block")}</div>'
                )
                pend_formula = None
            else:
                b.raw(f'<div class="math-block">{math_html(tex, "block")}</div>')
            continue

        # 表格
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:\-|]+\|$", lines[i + 1].strip()):
            hdr = split_row(s)
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            th = "".join(f"<th>{inline(c, lang)}</th>" for c in hdr)
            tb = "".join("<tr>" + "".join(f"<td>{inline(c, lang)}</td>" for c in r) + "</tr>" for r in rows)
            b.raw(f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead><tbody>{tb}</tbody></table></div>')
            continue

        # 语义 callout:同一张卡片骨架,只换语义色与标题。
        if (mc := CALLOUT_RE.match(s)):
            tone = mc.group(1).lower()
            title = mc.group(2).strip() or T[lang].CALLOUT_LABELS[tone]
            callout_lines = []
            callout_first_line = lineno + 1
            i += 1
            while i < len(lines) and lines[i].strip().startswith(">"):
                callout_lines.append(re.sub(r"^>\s?", "", lines[i].strip()))
                i += 1
            inner = render(callout_lines, lang, callout_first_line) if callout_lines else ""
            if not visible(inner):
                raise SystemExit(
                    f"MD 第 {lineno} 行的 {tone} callout 没有正文 —— "
                    "标题下一行至少写一条连续的 `> 内容`"
                )
            b.raw(
                f'<div class="callout callout-{tone}" data-callout-tone="{tone}">'
                f'<div class="co-head">{inline(title, lang)}</div>{inner}</div>'
            )
            continue

        # 其它引用块（提示 / 注记）
        if s.startswith(">"):
            body = re.sub(r"^>\s?", "", s)
            # 每个 `>` 行各成一个 <blockquote>:跨行的 `$$` 被拆散、行首 `\[` 不渲染,源码裸漏在页上
            # (课程 F U2 一处提示框拆成 5 个引用块)。反引号里的 `$$` 是展示源码,「($$$)」不是定界符
            bare = re.sub(r"(`+)(.+?)\1", "", body)
            if len(re.findall(DOLLARS2, bare)) % 2 or bare.lstrip().startswith("\\["):
                raise SystemExit(
                    f"MD 第 {lineno} 行:引用块里的块级公式跨了行,或用了行首 `\\[`。引用块每个 `>` 行单独渲染,"
                    f"公式源码会原样留在页上。\n"
                    f"  改成行内 `\\(…\\)`;要块级公式就用 `> [!INFO] 标题` 这类 callout(里面能写多行 `$$`),"
                    f"或把公式移出引用块。")
            b.raw(f'<blockquote class="q">{inline(body, lang)}</blockquote>')
            i += 1
            continue

        # 行首 HTML(概念图 SVG、自测的 details、标注注释)原样透传,但只放行 RAW_TAGS 里的标签
        if s.startswith("<"):
            if bad := TagGate(RAW_TAGS, raw_attr_ok, comments=True).check(s):
                raise SystemExit(
                    f"MD 第 {lineno} 行的行首 HTML 不在透传白名单里:{bad}\n    {s[:120]}\n"
                    f"  只放行 RAW_TAGS 里的标签(概念图 SVG、details / summary、figure / figcaption、"
                    f"基本排版标签)和标注注释;事件属性(on…)、取外部资源的属性、非 http(s) 链接、"
                    f"样式里的 url() / @import、<use> 指向页外都不许。\n"
                    f"  要展示 HTML 源码,包反引号或放进代码块。")
            b.raw(ln.rstrip())
            i += 1
            continue

        # 列表
        m = re.match(r"^([-*]|\d+\.)\s+(.*)$", s)
        if m:
            ordered = bool(re.match(r"^\d+\.", m.group(1)))
            first_num = m.group(1).rstrip(".") if ordered else None
            items = []
            while i < len(lines):
                cur, cs = lines[i], lines[i].strip()
                mm = re.match(r"^\s*([-*]|\d+\.)\s+(.*)$", cur)
                if mm:
                    items.append(mm.group(2))
                    i += 1
                    continue
                if cs.startswith(">") and items:
                    items[-1] += " " + re.sub(r"^>\s?", "", cs)
                    i += 1
                    continue
                break
            lis = []
            for k, text in enumerate(items):
                li = inline(text, lang)
                # q: 注释绑第一项(它就是紧随其后的那道编号题),题干不能是空的
                cls = ""
                if k == 0 and pend_q is not None:
                    if not visible(li):
                        raise SystemExit(f"MD 第 {pend_q[1]} 行的 q: 注释标注的练习题题干是"
                                         f"空的 —— 空题干考不了任何目标")
                    cls, pend_q = f' class="quiz-item"{pend_q[0]}', None
                lis.append(f"<li{cls}>{li}</li>")
            if ordered:
                # 保留 MD 里的起始编号:有序列表被代码块打断后会重新从 1 数,
                # 让「练习 12」这类官方题号对不上。
                start = f' start="{first_num}"' if first_num and first_num != "1" else ""
                b.raw(f'<ol class="body-list"{start}>{"".join(lis)}</ol>')
            else:
                b.raw(f'<ul class="body-list">{"".join(lis)}</ul>')
            continue

        # 三 / 四级小标题（附录小节内部可能用 ###）
        m = re.match(r"^#{3,4}\s+(.*)$", s)
        if m:
            b.raw(f'<h4 class="subhead">{inline(m.group(1), lang)}</h4>')
            i += 1
            continue

        if s.startswith("---"):
            i += 1
            continue

        b.para(s)
        i += 1
    if pending is not None:
        raise SystemExit(f"MD 第 {pending[2]} 行的 visual 标注 {pending[0]!r} "
                         f"后面不是图片行 —— 标注必须紧贴它描述的那张图")
    if pend_q is not None:
        raise SystemExit(f"MD 第 {pend_q[1]} 行的 q: 注释后面没有编号题 —— 孤立注释不算题目,"
                         f"却会让「目标被题覆盖」变绿。补一道 `N. 题干`,或删掉注释")
    if pend_formula is not None:
        raise SystemExit(
            f"MD 第 {pend_formula[1]} 行的 formula: 标记后面没有块级公式 —— "
            "补上 `$$…$$`,或删掉标记"
        )
    return b.html()


# 小节标题末尾的锚:音视频是时间戳 `[00:12:34]`,幻灯片没有时间轴,用页码 `[p.12]`
# `[p.3–5]`(短横/连接号都行)或章节号 `[§3.2]`。不认这两种的话锚会留在标题文字里,不进 .ts 徽标。
# 一处页引用:`p.12` / `p.3–5`(短横、连接号、破折号都行)
_PG = r"[pP]\.\s*\d+(?:\s*[–—-]\s*\d+)?"
# 整个锚:时间戳 | 页引用(可逗号列出多处,后续的 `p.` 可省) | 章节号。英文笔记也只认 p.:取证据页的函数不认 pp.
SEC_ANCHOR = rf"\d[\d:]*|{_PG}(?:\s*,\s*(?:{_PG}|\d+(?:\s*[–—-]\s*\d+)?))*|§\s*[\d.]+"


def parse_sec_head(ln):
    """`### N. 标题 [锚]` → (编号, 标题, 锚) ;不是小节标题返回 None。"""
    m = re.match(rf"^###\s+(\d+)\.\s*(.*?)\s*(?:\[({SEC_ANCHOR})\])?\s*$", ln)
    return (m.group(1), m.group(2), m.group(3) or "") if m else None


def gist_of(ln, lang):
    """小节的「一行要点」。带标签写法优先,裸引用行也认 —— md-note-spec 的模板教的
    就是裸写法(`> <一行要点>`),只认带标签会让照模板写的笔记 gist 全空,收起态整页
    空白,"收起 = 摘要视图" 直接废掉。"""
    s = ln.strip()
    m = T[lang].GIST_RE.match(s)
    if m:
        return m.group(1).strip()
    m = re.match(r"^>\s*(.+)$", s)
    return m.group(1).strip() if m else None


def sec_summary(num, title, ts, gist, lang):
    tsh = f'<span class="ts">{esc(ts)}</span>' if ts else ""
    gh = f'<span class="sec-gist">{inline(gist, lang)}</span>' if gist else ""
    return (f'<summary><span class="sec-num">{esc(str(num))}</span>'
            f'<span class="sec-head"><span>{inline(title, lang)}{tsh}</span>{gh}</span>{CHEV}</summary>')


def split_chunks(lines, lang):
    """按二级标题切块,并**当场校验每个 `##` 都在识别集里**。

    返回 `[(标题或 None, 行列表, 起始行号)]`,第 0 项是页首 preamble。
    未知标题 fail-loud:converter 只渲染 SECTION_HEADS 里的节,漏掉的是整节内容 ——
    以前静默丢弃,笔记看着写了、页面上没有,而所有机检照样绿。
    """
    chunks, cur, head, head_ln = [], [], None, 1
    unknown, ambiguous, dup, seen = [], [], [], {}
    fence = None                       # (围栏字符, 长度, 起始行);None = 不在围栏里
    for n, ln in enumerate(lines, 1):
        # 围栏里的 `## …` 是被展示的 markdown 源码,不是本文的小节标题。老切块逻辑不看
        # 围栏,这种行会切出一个假 chunk(静默把后文搬走);现在既不切也不误报。
        # `~~~` 与 `~~~~` 都是 CommonMark 合法围栏 —— 只认三反引号会把它们漏成真标题。
        if (fm := FENCE_RE.match(ln.strip())):
            mark, rest = fm.group(1), fm.group(2)
            if fence is None:
                fence = (mark[0], len(mark), n)
            elif mark[0] == fence[0] and len(mark) >= fence[1] and not rest.strip():
                fence = None            # 闭合围栏:同字符、不短于开头、后面不许带信息串
            cur.append(ln)
            continue
        if fence is None and (m := HEAD_RE.match(ln)):
            chunks.append((head, cur, head_ln))
            head, cur, head_ln = m.group(1).strip(), [], n + 1
            roles = head_roles(head)
            if not roles:
                unknown.append((n, head))
            elif len(roles) > 1:
                ambiguous.append((n, head))
            elif (r := roles.pop()) in seen:
                dup.append((n, head, seen[r]))
            else:
                seen[r] = n
        else:
            cur.append(ln)
    chunks.append((head, cur, head_ln))

    bad = []
    if unknown:
        allowed = " / ".join(keys[T[lang].HEAD_NAME] for keys in SECTION_HEADS)
        listed = "\n".join(f"    MD 第 {n} 行: ## {h}" for n, h in unknown)
        bad.append(f"这些二级标题不在 converter 的识别集里,转换时会**整节丢失**:\n{listed}\n"
                   f"  允许的二级标题:{allowed}\n"
                   f"  (每个都另认英文别名,见 references/md-note-spec.md「可选节」)\n"
                   f"  改用上面某一个;真要加新节,先加进 md_to_fragments.py 的 SECTION_HEADS/"
                   f"APPENDIX 并同步 md-note-spec.md —— 没有 --force 之类的放行开关。")
    if ambiguous:
        listed = "\n".join(f"    MD 第 {n} 行: ## {h}" for n, h in ambiguous)
        bad.append(f"这些二级标题同时像两种节,converter 无法判定该渲染成哪一种:\n{listed}\n"
                   f"  一个 `##` 只承担一个角色,拆成两节。")
    if dup:
        listed = "\n".join(f"    MD 第 {n} 行: ## {h}(同一种节已在第 {first} 行出现过)"
                           for n, h, first in dup)
        bad.append(f"这些二级节重复了 —— 同一种节只取第一个,后面那个**整节丢失**:\n{listed}\n"
                   f"  合并进第一个,或改成别的节名。")
    if fence is not None:
        bad.append(f"MD 第 {fence[2]} 行的代码围栏 `{fence[0] * fence[1]}` 没有闭合 —— "
                   f"后面所有 `##` 都会被当成围栏内容,整份笔记的结构在这里断掉。")
    if bad:
        raise SystemExit("\n".join(bad))
    return chunks


def main():
    argv, force, asset_root = [], False, None
    it = iter(sys.argv[1:])
    for a in it:
        if a == "--force":
            force = True
        elif a == "--asset-root":
            asset_root = next(it, None)
        else:
            argv.append(a)
    if len(argv) != 2 or (asset_root is not None and not asset_root):
        raise SystemExit("usage: md_to_fragments.py <note.md> <fragments_dir> "
                         "[--asset-root DIR] [--force]")
    md_path, out_dir = argv
    with open(md_path, encoding="utf-8") as stream:
        md_text = stream.read()
    lang = of_md(md_path, md_text)
    t = T[lang]
    # 旧笔记里的 gap 注释没有用处,先去掉:写在正文同一行、引用块、表格里的会变成页面上的可见文字
    lines = re.sub(r"<!--\s*gap\s*[:：].*?-->", "", md_text, flags=re.I).split("\n")
    # 未知 `##` 校验在续传判定**之前** —— 片段是新的也不放行,否则一次跳过就把整节丢失
    # 的 MD 洗成"已完成"。这一步不写任何文件,失败时不会留下半套 fragments。
    chunks = split_chunks(lines, lang)
    refuse_old_bilingual(lines)
    if (why := mismatch(md_text, lang)):
        raise SystemExit(f"⛔ {md_path}:{why}")

    # 源图的资产根:默认只放行 MD 所在目录(相对路径的自然边界),别处的图显式 --asset-root
    _ASSETS["root"] = os.path.dirname(os.path.abspath(md_path)) or "."
    roots = [os.path.realpath(_ASSETS["root"])]
    if asset_root:
        roots.append(os.path.realpath(asset_root))
    _ASSETS["roots"] = tuple(roots)
    _ASSETS["seen"] = {}

    # 续传:四个片段都在、是从这一版 MD 转的、也不比 MD 旧,才跳过(SKILL「已存在就跳过」的脚本级兑现)。
    # 版本不算空白,拆段、补空行只看得出修改时间;还原来的 MD 修改时间很旧,只看得出版本 —— 所以两样都比。
    from note_sections import version  # noqa: PLC0415  note_sections 顶层导入本文件,只能在这里导
    # MD 版本也留给 verify_html:改了 MD 没重新转网页时,忠实性核的是新 MD,页面上却还是旧句子
    stamp = f"<!-- md: {version(md_text)} -->"
    outs = [os.path.join(out_dir, n) for n in ("title.txt", "tbtitle.txt", "toc.html", "main.html")]
    if not force and all(os.path.exists(p) for p in outs) \
            and os.path.getmtime(outs[-1]) >= os.path.getmtime(md_path) \
            and open(outs[-1], encoding="utf-8").read().endswith(stamp):
        print(f"[md_to_fragments] 片段已是这一版 MD 转的,跳过(重建加 --force 或删 {out_dir})")
        return
    os.makedirs(out_dir, exist_ok=True)

    preamble = chunks[0][1]
    title = next((l[2:].strip() for l in preamble if l.startswith("# ")), t.PAGE_SUFFIX)
    meta_lines = [l for l in preamble if l.startswith(">")]

    def find(keys):
        """按**角色**取节,与 split_chunks 的校验同一套判据(以前这里是子串匹配,
        两套规则不一致 = 校验放行的节 find 取不到,又变回静默丢失)。"""
        role = SECTION_HEADS.index(keys)
        for h, body, ln0 in chunks:
            if h and role in head_roles(h):
                return body, ln0, h
        return None, 0, ""

    parts = [] if lang == "zh" else [f"<!-- lang: {lang} -->"]          # build_html 从第一行读语言
    parts.append(f"<h1>{inline(title, lang)}</h1>")
    if meta_lines:
        parts.append(f'<div class="callout core callout-accent" data-callout-tone="accent">'
                     f'<div class="co-head">{t.H_INFO}</div>'
                     f"{render(meta_lines, lang)}</div>")

    p, p_ln, _ = find(SEC_PATH)
    if p is not None:
        parts.append(f'<section class="block" id="path"><div class="learnpath">'
                     f'<div class="lp-title">{t.H_PATH}</div>'
                     f"{render(p, lang, p_ln)}</div></section>")

    # 读前须知:读者语言版的基线(假定你已经会 / 这里会从头讲 / 容易先入为主的地方)
    pre, pre_ln, _ = find(SEC_PREREQ)
    if pre is not None:
        parts.append(f'<section class="block" id="prereq">'
                     f'<div class="callout callout-info" data-callout-tone="info">'
                     f'<div class="co-head">{t.H_PREREQ}</div>'
                     f"{render(pre, lang, pre_ln)}</div></section>")

    c, c_ln, _ = find(SEC_CORE)
    if c is not None:
        parts.append(f'<section class="block" id="core">'
                     f'<div class="callout core callout-accent" data-callout-tone="accent">'
                     f'<div class="co-head">{t.H_CORE}</div>'
                     f"{render(c, lang, c_ln)}</div></section>")

    # 正文小节
    body, body_ln, _ = find(SEC_BODY)
    body = body or []
    parts.append(f'<div class="section-label reading">{t.H_BODY}</div>')
    parts.append(f'<div class="controls-bar"><button id="expandAll">{t.EXPAND}</button>'
                 f'<button id="collapseAll">{t.COLLAPSE}</button>'
                 '<span style="color:var(--text-muted);font-size:13px;">'
                 f'{t.VIEW_HINT}</span></div>')
    secs, cur_sec = [], None
    for off, ln in enumerate(body):
        if (h := parse_sec_head(ln)):
            cur_sec = {"num": h[0], "title": h[1], "ts": h[2], "gist": "", "lines": [],
                       "unit": "", "ln": body_ln + off + 1}
            secs.append(cur_sec)
        elif cur_sec is not None and (u := re.match(r"^\s*(<!--\s*unit:(?:(?!--).)*-->)\s*$", ln)):
            # 单元标注:原样带进 <section> 供 verify 读,但**不进正文行流** ——
            # 进了就会占掉"第一条非空行"的位置,把它后面那行一行要点挤成正文。
            # 留一个空行占位:render 按「首行号 + 下标」报 MD 行号,少一行后面的报错就全偏 1。
            cur_sec["unit"] = u.group(1)
            cur_sec["lines"].append("")
        elif cur_sec is not None:
            # 一行要点只可能是小节的第一条非空行(模板如此),之后的引用块一律是正文
            first = not cur_sec["gist"] and not any(l.strip() for l in cur_sec["lines"])
            if first and (g := gist_of(ln, lang)):
                cur_sec["gist"] = g
                cur_sec["lines"].append("")            # 同上,占位保行号
            else:
                cur_sec["lines"].append(ln)
    for sc in secs:
        parts.append(f'<section class="block" id="s{sc["num"]}">{sc["unit"]}<details class="sec" open>'
                     f'{sec_summary(sc["num"], sc["title"], sc["ts"], sc["gist"], lang)}'
                     f'<div class="sec-body reading">{render(sc["lines"], lang, sc["ln"])}'
                     f"</div></details></section>")

    # 附录小节（emoji 徽标，不计入颗粒度检查）
    for badge, sid, keys in APPENDIX:
        blk, blk_ln, htitle = find(keys)
        if blk is None:
            continue
        # 练习节与自测节一样可以带 q: 标注(md-note-spec:练习侧两处任选其一)
        with section_links(secs if sid == "exercises" else []):
            inner = render(blk, lang, blk_ln, quiz_ctx=(sid == "exercises"))
        parts.append(f'<section class="block" id="{sid}"><details class="sec" open>'
                     f'<summary><span class="sec-num">{badge}</span>'
                     f'<span class="sec-head"><span>{inline(htitle, lang)}</span></span>{CHEV}</summary>'
                     f'<div class="sec-body reading">{inner}</div></details></section>')

    s, s_ln, _ = find(SEC_SUMMARY)
    if s is not None:
        parts.append(f'<section class="block reading" id="summary">'
                     f'<h4 class="subhead" style="font-size:1.25rem;">{t.H_SUMMARY}</h4>'
                     f"{render(s, lang, s_ln)}</section>")

    q, q_ln, _ = find(SEC_QUIZ)
    if q is not None:
        with section_links(secs):
            quiz = quiz_html(q, lang, q_ln)
        parts.append(f'<section class="block" id="quiz">'
                     f'<h4 class="subhead" style="font-size:1.25rem;color:var(--key);'
                     f'border-bottom:1px solid var(--key);">{t.H_QUIZ}</h4>'
                     f'<p style="color:var(--text-muted);font-size:14.5px;">{t.QUIZ_HINT}</p>'
                     f'<div class="quiz">{quiz}</div></section>')

    # 上面每一节都是按需生成的(见各处的 find),目录必须跟着按需列 —— 少一个条件就是
    # 一条断链,而 verify_html 把目录断链判为**硬失败**。总结/自测曾经是无条件加的,
    # 照 md-note-spec 模板写(当时模板里没有自测节)的笔记因此必然验收不过。
    toc = []
    if p is not None:
        toc.append(f'<li><a href="#path">{t.TOC_PATH}</a></li>')
    if pre is not None:
        toc.append(f'<li><a href="#prereq">{t.TOC_PREREQ}</a></li>')
    if c is not None:
        toc.append(f'<li><a href="#core">{t.TOC_CORE}</a></li>')
    toc.append('<hr class="toc-divider">')
    for sc in secs:
        toc.append(f'<li class="toc-sub"><a href="#s{sc["num"]}">'
                   f'<span class="num">{sc["num"]}</span>{inline(short(sc["title"], lang, t.TOC_CUT), lang)}</a></li>')
    toc.append('<hr class="toc-divider">')
    for badge, sid, keys in APPENDIX:
        if find(keys)[0] is not None:
            toc.append(f'<li><a href="#{sid}">{badge} {keys[t.HEAD_NAME]}</a></li>')
    if s is not None:
        toc.append(f'<li><a href="#summary">{t.TOC_SUMMARY}</a></li>')
    if q is not None:
        toc.append(f'<li><a href="#quiz">{t.TOC_QUIZ}</a></li>')

    main_html = scope_svg_styles("\n".join(parts))
    # build_html 把这两个片段原样拼进 <title> 和顶栏,所以写出前就转义成 HTML 文本
    write(out_dir, "title.txt", esc(f"{short(title, lang, len(title))} · {t.PAGE_SUFFIX}"))
    write(out_dir, "tbtitle.txt", esc(short(title, lang, t.BAR_CUT)))
    write(out_dir, "toc.html", "\n".join("        " + t for t in toc))
    main_html += "\n" + stamp
    write(out_dir, "main.html", main_html)
    # 字节数先落变量再进 f-string —— f-string 表达式里写 '\n' 是 3.12 才有的语法,
    # 会让 setup.md 承诺的 Python 3.9–3.11 在解析期就 SyntaxError(P0)。
    nbytes = len(main_html.encode("utf-8"))
    print(f"[md_to_fragments] {len(secs)} 个正文小节 · main.html {nbytes} bytes → {out_dir}")


def quiz_html(lines, lang, first_line=1):
    """自测块:MD 里已是 `N. 问题` + `<details><summary>答案</summary>…</details>`。

    `<!-- q: … -->` **一题一条、紧贴题干**,绑成 `<details class="quiz-item"
    data-tests="…">`。孤立注释 / 连着两条注释 / 空题干 / 缺答案或空答案一律停机 ——
    这些形态以前照样透传,而 verify 从注释里收集「被题覆盖的目标」,于是"页里零道题"
    也能显示目标全覆盖(v0.15.0 修的 fail-open)。
    """
    out, n, pend = [], 0, None
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        lineno = first_line + i
        if (mq := Q_RE.match(s)):
            if pend is not None:
                raise SystemExit(f"MD 第 {pend[1]} 行与第 {lineno} 行连着两条 q: 注释 —— "
                                 f"一条注释只标注紧随其后的那一道题,一道题也只能有一条。"
                                 f"要考多个目标就写成 `tests:G1,G3`")
            pend = (quiz_attrs(mq.group(1), lineno), lineno)
            i += 1
            continue
        m = re.match(r"^\d+\.\s+(.*)$", s)
        if pend is not None and s and not m:
            raise SystemExit(f"MD 第 {pend[1]} 行的 q: 注释后面不是编号题(第 {lineno} 行是"
                             f"{s[:40]!r})—— 注释必须紧贴它标注的那道 `N. 题干`")
        if m:
            n += 1
            i += 1
            # summary 的字面文案别写死("答案" / "看答案" 两种都在用),否则漏剥的
            # <details> 会被 esc 成正文里的 &lt;details&gt;。<details> 之前的续行属于题目,之后的才是答案。
            q = m.group(1)
            ans, in_answer = [], False
            while i < len(lines) and not re.match(r"^\d+\.\s+", lines[i].strip()):
                raw = lines[i].strip()
                in_answer = in_answer or "<details" in raw
                # 答案在 </details> 就结束。只拿「下一道题」当终止条件的话,最后一题
                # 会把后面的 `---` 等收尾行也吞进答案。
                closed = "</details>" in raw
                a = re.sub(r"^<details>\s*<summary>.*?</summary>\s*", "", raw)
                a = re.sub(r"\s*</details>\s*$", "", a)
                if a and not a.startswith(">"):
                    if in_answer:
                        ans.append(a)
                    else:
                        q += " " + a
                i += 1
                if closed:
                    break
            qh = inline(q, lang)
            ah = inline(" ".join(ans), lang)
            attrs, q_ln = pend or ("", 0)
            pend = None
            if attrs:
                # 标注过的题必须真的是一道题。这三条以前无人把关 —— 而只要注释在,
                # verify 就认为"这个目标有题考了"。
                if not visible(qh):
                    raise SystemExit(f"MD 第 {q_ln} 行的 q: 注释标注的第 {n} 题题干是空的 —— "
                                     f"空题干考不了任何目标")
                if not in_answer:
                    raise SystemExit(f"MD 第 {q_ln} 行的 q: 注释标注的第 {n} 题没有答案 —— "
                                     f"自测题要写 `<details><summary>答案</summary>…</details>`")
                if not visible(ah):
                    raise SystemExit(f"MD 第 {q_ln} 行的 q: 注释标注的第 {n} 题答案可见文本为空"
                                     f" —— 检索练习要求「先自己答、再展开核对」,得有核对物"
                                     f"(答案行别以 `>` 开头,会被当引用行丢弃)")
            out.append(f'<details class="quiz-item"{attrs}><summary><span class="qn">{n}</span>'
                       f'<span>{qh}</span><span class="reveal">{T[lang].REVEAL}</span></summary>'
                       f'<div class="self-a">{ah}</div></details>')
        else:
            i += 1
    if pend is not None:
        raise SystemExit(f"MD 第 {pend[1]} 行的 q: 注释后面没有编号题 —— 孤立注释不算题目,"
                         f"却会让「目标被题覆盖」变绿。补一道 `N. 题干` + 折叠答案,或删掉注释")
    return "".join(out)


def write(d, name, content):
    with open(os.path.join(d, name), "w", encoding="utf-8") as f:
        f.write(content)


if __name__ == "__main__":
    demo() if sys.argv[1:2] == ["--selfcheck"] else main()
