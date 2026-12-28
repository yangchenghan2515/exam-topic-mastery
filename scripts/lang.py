#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""输出语言:项目用哪种语言、检查认哪些词、脚本往页面里写哪些字。中文(zh)是默认,没写过语言的项目一律按中文。

语言记在三处:项目根 course.json 顶层的 "language"、笔记第一行的 `<!-- lang: en -->`(中文不写)、页面的 <html lang>。
要分语言的函数都显式收一个 lang 参数,从 T[lang] 取词表;不设全局变量:同一个进程里先后跑两种语言会互相串。
用法:from lang import T;T[lang].SPEC_JARGON。词表按语言二选一,不合并:合并会改变旧项目的判定。

**这个文件有两份,内容相同**:exam-topic-mastery/scripts/lang.py 和 last-minute-exam-prep/engine/scripts/lang.py。改一份就把另一份一起换掉。
只有冲刺版用的骨架字样(考试定位、最小代表题……)在它自己的 scripts/common.py。
"""
from __future__ import annotations

import functools
import json
import os
import re
from html import unescape as html_unescape
from pathlib import Path


class LangError(SystemExit):
    """语言写错或对不上:停机。是 SystemExit 的子类,没人接就打印这句话、退出码 1;要别的退出码的脚本自己接。"""


# ---------- 词表 ----------
class zh:
    HTML_LANG = "zh-CN"

    # 文件名
    NOTE_MD, NOTE_HTML = "_学习笔记.md", "_学习版.html"
    EXAM_MD, EXAM_HTML = "_备考版.md", "_备考版.html"
    MASTERY_MD, MASTERY_HTML = "_学习理解版.md", "_学习理解版.html"     # both 模式单篇的兄弟命名(objective-profiles §12)

    # verify_html(冲刺版 lint_part 也用前两条和 AI_DEP_RE)
    # 规范内部术语:生成侧的工作语言，学习者不认识，一个都不许漏进产物
    SPEC_JARGON = ["闭包", "开集", "承重缺口", "终端缺口", "单元型", "source_core",
                   "editorial_bridge", "blocked_gap", "覆盖基准", "闭包源"]
    # 本体断言:「是不是门槛」是外在属性，对甲是门槛对乙不是
    ONTOLOGY_CLAIMS = ["门槛概念是", "本学科的门槛"]
    # T2 小节禁用语:把卡住归因为读者笨，会把人推向死记硬背而不是真理解
    T2_BANNED = ["很简单", "其实不难", "显而易见", "一看就懂", "只要记住"]
    # 题面禁忌:「以上皆是」无区分度;否定题干容易考成阅读理解
    QUIZ_BANNED = ["以上皆是", "以上都对", "以上都不", "哪个不是", "下列不属于"]
    # 页覆盖台账行(slides):「内容页 N + 弃页 M = 总页数 P」,机器可读格式钉在 slides-mode §2
    LEDGER_RE = re.compile(r"内容页\s*(\d+)\s*[+＋]\s*弃页\s*(\d+)\s*[=＝]\s*(?:总页数\s*)?(\d+)")
    # 页锚里的页码:`p.27` / `p.3–5`。逗号、顿号后面接着的页码也算(p.3、7);数字后面还有字的不算(p.4、2024 年 …)
    PAGE_NUM_RE = re.compile(r"[pPｐＰ][.．]\s*\d+(?:\s*[–—~-]\s*\d+)?(?:\s*[、,，]\s*\d+(?:\s*[–—~-]\s*\d+)?(?!\s*[\w-]))*|第\s*\d+\s*页")
    # 节号:「第 N 节」,一项里可以是并列或区间(第 9、17 节;第 6–8 节)。「第 12 节课」是课次,不算
    _SEC_ITEM = r"第\s*\d+(?:\s*[、,，和与及或–—\-~至到/]\s*(?:第\s*)?\d+)*\s*节(?!课)"
    # 几项并列成一串,项后可以带括号或冒号说明:「U2a 第 5 节：核;第 10 节」「U9a 第 3–5 节（甲）、第 8 节」
    SEC_REF_RE = re.compile(rf"{_SEC_ITEM}(?:\s*(?:（[^（）]*）|[:：][^。；;]*)?\s*[；;、,，和与及或–—\-~至到/]\s*{_SEC_ITEM})*")
    # 一串的第一项前面紧跟单元名、讲、章、书名:说的是别处的节,整串都不算
    SEC_ELSEWHERE_RE = re.compile(r"(?:U\d+[a-z]?|L\d+|(?<!本)讲(?![者过到])|(?<!本)章|书|教材|》)[^。；;，,]{0,6}$")
    # 备考版声明:页首 `> 目标:备考版…`。窗口只给 4 个字(容得下「应试」「「」这类短前缀),**不能放宽** ——
    # 放宽到十几个字,`目标:学习理解版(另有备考版见 …)` 这种交叉引用就会把 mastery 页误判成备考版。
    EXAM_DECL_RE = re.compile(r"目标\s*[:：]\s*[^。\n]{0,4}备考版")
    # 「回头问 AI」不是合法的缺口处理:产物必须能独立学习(objective-profiles §2.3)。
    # 只认**指向读者的祈使/建议**句式 —— 讲 AI 的课程本身会大量出现 "ChatGPT",不能一见就判死。
    AI_DEP_RE = re.compile(
        r"(?:可以|建议|不妨|请|自行|需要|记得)\s*(?:去|再)?\s*(?:问|询问|请教)\s*(?:一下)?\s*"
        r"(?:AI|GPT|ChatGPT|Claude|大模型|语言模型|对话式\s*AI)"
        r"|(?:让|请)\s*(?:AI|ChatGPT|Claude|大模型)\s*(?:帮你|替你|给你|解释给你)"
        r"|\bask\s+(?:an?\s+|the\s+)?(?:AI|LLM|ChatGPT|Claude)\b", re.I)
    TERM_MAX = 24                               # 术语最长几个字符,超过的不进先用后定义检查
    # 图注照抄视觉台账 note 开头的摄取审计字样(课程 F 实测:改写前 306 条,读者看到坐标与文件名)。
    # 硬词只在摄取审计里出现:全机 1605 条源图图注 0 命中 → spec-level 1 判硬失败。
    # 软词也有正当用法(「整页版比裁剪图多了标题」说的是页上相邻两张图)→ 只报警告。
    # 英文词的边界只看 ASCII 字母:`\b` 把中文也算词字符,「以DPI为单位」会漏(Codex 审查 P2-2)。
    # bbox 的两段空白不重叠,未闭合的〔不跨〔扫描,都是为了线性时间(P2-4)。
    CAPTION_AUDIT_SOFT = re.compile(r"裁剪图(?!像)|逐张查看|整页图上|文本层")
    CAPTION_AUDIT_HARD = re.compile(
        r"xref|bbox[\s:：=]*(?:[\[(（［]\s*)?\d|放置框|padded\s*(?:到|to(?![a-z]))|crops?/|(?<![a-z])crop\s+p\d{4}|"
        r"p\d{4}-b\d{3}|MinerU|PyMuPDF|(?<![a-z])dpi(?![a-z])|picture\s?[块框]|占页\s*\d|smask|活帧|嵌入位图|"
        r"coverage_audit|formula_blocks", re.I)
    SUPP_TAG_RE = re.compile(r"〔补充源[^〕]*〕")   # 里面的页码指覆盖集之外的材料,不算越界
    READER_RE = re.compile(r"读者|Reader")
    ERASE_HINT = "擦除已开启：点击要清除的色带附近"        # base.html 里的提示句,交互合同查它在不在

    # slot_check:成分 → 认的标记词(正则,对去掉 HTML 注释后的正文匹配)。改这里要同步改 templates/writer_spec_digest.md G 节
    MARK = {
        "例题": r"例题|走一遍|算一遍",
        "真题型变体": r"变体|变式",
        "常见错误": r"常见错误|易错|丢分",
        "停想": r"停一下|想一想",
        "边界条件": r"边界|适用范围|什么时候不成立|失效",
        "误解卡": r"误以为|误解|先入为主",
        "日常义": r"日常义",
        "分步": r"第\s*[1-9一二三四五]\s*步|分步",
        "具名策略框": r"^\s*>\s*\[!(?i:ACCENT|INFO)\]",   # 与 converter 同口径:先去缩进、类型不分大小写(读审 Fable N7)
        "怎么想": r"怎么想",
        "结果合理吗": r"合理吗|结果合理|核对|检验",
        "fading": r"留白|自己补|你来",
        "对比表": r"^\|[^\n]*\|\s*$",
    }
    CLOSING_RE = re.compile(r"^你现在应该能[:：]", re.M)
    CLOSING = "你现在应该能："
    BODY_WRAP, AUX_WRAP = "# T\n\n## 正文精读\n\n", "# T\n\n"   # 单节过 converter 时套的外壳;辅助节自带 ## 标题
    # 未完成标记:草稿里留着它就说明这一节还没写完,拼进成品会被当成正文读。
    # **别用 `\b`** —— 「这里TODO补一段推导」里 TODO 紧贴中文,`\bTODO\b` 在 CJK 邻接时不匹配
    # (中文不是 \w 边界的另一侧),最常见的写法反而漏检。
    UNFINISHED_RE = re.compile(r"(?<![A-Za-z])(TODO|TBD|FIXME|XXX)(?![A-Za-z])|<!--\s*draft\s*-->|待补写|【待补】", re.I)

    # review_tasks / review_exam_tasks
    CARRY_RE = re.compile(r"沿用(?!自测)|同上|上面的|上题|上一组")  # 同文件回指才接旧题干;「沿用自测题组 X」跨文件且自带参数,当新题干
    FIRST_RE = re.compile(r"^(题组|第\s*\d|第[一二三四五六七八九十]+组|\*\*)")   # 文件第一段只有像题组设定时才算题干,否则是导语
    FAMILY_INDEX, FAMILY = "题型族索引", "题型族"
    # 剥掉折叠块以后,题面里还有这些字样就是答案写在了外面(915 道真实题扫过,0 命中)
    ANSWER_LEAK = re.compile(r"(?:答案|解答|解析)\s*(?:\*\*)?\s*[:：]|故选")
    SUPPLEMENT_RE = re.compile(r"〔补充源[:：]?([^〕]*)〕")      # 组 1 = 名字和页码
    NOT_TESTED_RE = re.compile(r"没有?(?:单独)?考过|套卷[^。]{0,12}没有")
    READER_LINE_RE = re.compile(r"(?m)^>\s*(读者\s*[:：].*)$")   # 单篇笔记的读者声明行

    # course_jobs:任务书里点名的标题,写作者照抄进正文
    HEAD_PATH, HEAD_PREREQ, HEAD_CORE, HEAD_BODY = "## 🧭 学习路径", "## 🙋 读前须知", "## 📌 核心要点", "## 📖 正文精读"
    SUPP_SECTION = "补充："                     # 只用补充源写的小节,标题以它开头

    # md_to_fragments:标题双语照旧(取 HEADS 的中文名进目录),别的字样
    HEAD_NAME = 0                               # SECTION_HEADS 每项的第几个名字进目录
    GIST_RE = re.compile(r"^>\s*\*\*一行要点\*\*[：:]\s*(.+)$")
    FIG_SOURCE_RE = re.compile(r"〔\s*图源\s*[:：]\s*([^〕]+)〕")
    TITLE_OPEN, TITLE_CLOSE, TITLE_SECTION = "「", "」", "一节"   # 自测、练习里引别的小节:「标题」一节
    SRC_EDITOR, SRC_BRIDGE = ("编者",), ("补充源", "图源")      # 出处微标分三色
    CALLOUT_LABELS = {"accent": "📌 重点", "info": "ℹ️ 说明", "example": "🧩 例子", "success": "✓ 结论", "warning": "⚠️ 注意"}
    PAGE_SUFFIX = "学习版"                       # 浏览器标题「… · 学习版」;没写 # 标题时也叫它
    H_INFO, H_PATH = "📋 本讲信息 / About this lecture", "🧭 学习路径 / Learning path"
    H_PREREQ, H_CORE = "🙋 读前须知 / Before you read", "📌 核心要点 / Key Takeaways"
    H_BODY, H_SUMMARY, H_QUIZ = "正文精读 / Detailed notes", "🧭 总结 / Summary", "🧪 章末自测 / Self-check"
    EXPAND, COLLAPSE, VIEW_HINT = "⊞ 全部展开", "⊟ 全部收起", "全部收起 = 摘要视图 · 全部展开 = 精读视图"
    QUIZ_HINT, REVEAL = "先自己回答，再点开核对。答案严格依据本页内容。", "点击看答案 ▸"
    TOC_PATH, TOC_PREREQ, TOC_CORE, TOC_SUMMARY, TOC_QUIZ = "🧭 学习路径", "🙋 读前须知", "📌 核心要点", "🧭 总结", "🧪 章末自测"
    TOC_CUT, BAR_CUT = 22, 18                   # 目录、手机顶栏的短标题最长几个字符
    PRACTICE_HEAD = "📝 本节练习"                # 冲刺版 build 写的 #### 小标题,转换器认它

    # enhance / build_index
    NAV_PREV, NAV_NEXT = "← 第%s讲 %s", "第%s讲 %s →"
    NAV_FIRST, NAV_LAST, NAV_HOME = "← 已是第一讲", "已是最后一讲 →", "⌂ 课程总览"
    EDGE_PREV, EDGE_NEXT = "上一讲：%s %s", "下一讲：%s %s"
    CARD_NUM, CARD_GO, CARD_MD, CARD_MISSING, CARD_COMP = "第 %s 讲", "打开学习页 →", "源 .md", "未生成", "学完能"
    MAP_TITLE, MAP_NOTE = "课程地图 · 建议学习路径", "建议按顺序学习。"
    META_BY, META_SITE, META_VIDEO, META_SEP = "主讲 ", "官方课程：", "视频：", " ｜ "
    INDEX_INTRO, INDEX_FOOTER = "课程学习笔记。", "中文为主；页面零外部资源加载、可离线打开；正文外链为在线参考。"


_AI = r"(?:AI(?:\s+(?:assistant|tutor|model|chatbot))?|LLM|GPT|ChatGPT|Claude|Gemini|Copilot|chatbot|language\s+model)\b"
_ART = r"(?:an?\s+|the\s+|your\s+)?"


class en:
    HTML_LANG = "en"

    NOTE_MD, NOTE_HTML = "_notes.md", "_study.html"
    EXAM_MD, EXAM_HTML = "_exam_prep.md", "_exam_prep.html"
    MASTERY_MD, MASTERY_HTML = "_mastery.md", "_mastery.html"

    # 只收词组:closure、open set 是正常数学词。按整词比、不分大小写(见 hits)
    SPEC_JARGON = ["closure source", "load-bearing gap", "terminal gap", "source_core", "editorial_bridge", "blocked_gap", "coverage baseline"]
    ONTOLOGY_CLAIMS = ["the threshold concept of", "threshold concepts of", "is a threshold concept", "are threshold concepts"]
    # 25 万词英文讲义里扫过:trivially 都是「base case 平凡成立」,obviously 有「most obviously」,所以不收单词,只收评价句
    T2_BANNED = ["is obviously", "are obviously", "it is obvious that", "it is easy to see", "just remember"]
    QUIZ_BANNED = ["all of the above", "none of the above", "which of the following is not", "which of the following is false",
                   "which of these is not", "which statement is false", "which statement is not"]
    LEDGER_RE = re.compile(r"content pages\s*(\d+)\s*\+\s*dropped pages\s*(\d+)\s*=\s*(?:total pages\s*)?(\d+)", re.I)
    # 「Content pages 3 + dropped pages 1 = total pages 4」是台账行:两份源时总页数大于单份的页数,当页锚查就误报越界
    PAGE_NUM_RE = re.compile(r"(?:\bpp?[.．]\s*|(?<!content )(?<!dropped )(?<!total )\bpages?\s+)\d+(?:\s*[–—~-]\s*\d+)?(?:\s*,\s*\d+(?:\s*[–—~-]\s*\d+)?(?!\s*[\w-]))*", re.I)
    # 「Section 3.2」是书里的编号;「Section 12 of the textbook」说的是别处
    _SEC_ITEM = r"(?i:\b(?:sections?|secs?\.)\s*\d+\b(?!\.\d)(?:\s*(?:,|and|or|to|&|[–—-])\s*\d+\b(?!\.\d))*)"
    SEC_REF_RE = re.compile(_SEC_ITEM + r"(?!\s*(?:of|in|from)\s+(?:the\s+|that\s+)?(?:\w+\s+)?(?:textbook|book|notes|script|paper|lecture|chapter|handout|slides?|course)\b)", re.I)
    # 「Chapter 3, Section 12」中间有逗号,编号后面放行一个;this lecture 说的就是本页,不算别处
    SEC_ELSEWHERE_RE = re.compile(r"(?:\bU\d+[a-z]?,?|\bL\d+,?|(?<!this )\b(?:lecture|chapter|book|textbook|paper|notes|script|slides?|handout)\b(?:\s+\d+[a-z]?,)?)[^.;,]{0,12}$", re.I)
    EXAM_DECL_RE = re.compile(r"\bgoal\s*[:：]\s*[^.\n]{0,4}exam[- ]prep", re.I)
    # 只认对读者说的祈使和建议:句首,或跟在 you can / please 这类词后面。讲 AI 的课会写「we ask the LLM to …」
    AI_DEP_RE = re.compile(
        r"(?:^|[.!?;:,(>]|\b(?:you(?:\s+(?:can|could|may|might|should)(?:\s+(?:also|always|just|simply))?)?|please|try|just|simply|then|or))\s*"
        rf"(?:(?:ask|consult)\s+{_ART}{_AI}|use\s+{_ART}{_AI}\s+to\s+(?:explain|solve|check|help|fill|look|understand|finish|derive|answer)|check\s+(?:it\s+|this\s+|your\s+\w+\s+)?with\s+{_ART}{_AI}"
        rf"|paste\s+(?:it|this|that|(?:the|your)\s+\w+)\s+into\s+{_ART}{_AI}"
        rf"|(?:have|let)\s+{_ART}{_AI}\s+(?:explain|solve|check|help|walk|summari[sz]e|derive))", re.I | re.M)
    TERM_MAX = 60
    CAPTION_AUDIT_SOFT = re.compile(r"\bcropped (?:image|figure|version)\b|\bfull-page (?:render|view|image)\b|\btext layer\b", re.I)
    CAPTION_AUDIT_HARD = re.compile(zh.CAPTION_AUDIT_HARD.pattern + r"|\bplacement box|\bpicture block|\bembedded bitmap|\bfills?\s+\d+\s*%\s+of the page", re.I)
    SUPP_TAG_RE = re.compile(r"〔Supplementary source[^〕]*〕", re.I)
    READER_RE = re.compile(r"\b(?:Readers?|Audience)\b")
    ERASE_HINT = "Erase is on: click near the highlight you want to remove"      # 和 templates/ui.en.json 里那句相同,测试对账

    # 成分名(键)是代号,英文笔记的 slot-skip 也写中文代号
    MARK = {
        "例题": r"(?i:\bworked example|\bwork(?:ing)? through\b)",
        "真题型变体": r"(?i:\bvariants?\b|\bexam-style variation)",
        "常见错误": r"(?i:\bcommon (?:mistake|error|slip)s?\b|\bloses? marks\b)",
        "停想": r"(?i:\b(?:pause|stop) and think\b)",
        "边界条件": r"(?i:\bwhen (?:it|this) (?:fails|breaks)\b|\bfails when\b|\b(?:holds|valid) only\b|\bbreaks down\b|\bdoes not hold\b|\bno longer holds\b)",
        "误解卡": r"(?i:\bmisconceptions?\b|\byou might think\b|\btempting to think\b)",
        "日常义": r"(?i:\beveryday meaning\b)",
        "分步": r"(?i:\bstep\s+[1-9]\b|\bstep by step\b)",
        "具名策略框": zh.MARK["具名策略框"],
        "怎么想": r"(?i:\bhow to (?:approach|think)\b)",
        "结果合理吗": r"(?i:\bsanity check\b|\bdoes (?:the|this) (?:result|answer) make sense\b)",
        "fading": r"(?i:\byour turn\b|\bfill in\b)",
        "对比表": zh.MARK["对比表"],
    }
    CLOSING_RE = re.compile(r"^You should now be able to\s*[:：]", re.M | re.I)
    CLOSING = "You should now be able to:"
    BODY_WRAP, AUX_WRAP = "<!-- lang: en -->\n# T\n\n## Detailed Notes\n\n", "<!-- lang: en -->\n# T\n\n"
    UNFINISHED_RE = re.compile(r"(?<![A-Za-z])(TODO|TBD|FIXME|XXX)(?![A-Za-z])|<!--\s*draft\s*-->|\[placeholder\]", re.I)

    SUPPLEMENT_RE = re.compile(r"〔Supplementary source\s*[:：]?([^〕]*)〕", re.I)
    NOT_TESTED_RE = re.compile(r"\b(?:never|not)\s+(?:yet\s+)?(?:been\s+)?(?:tested|examined|asked)\b|\bnever\s+(?:appeared|come up)\b|\bhas(?:n't| not)\s+(?:yet\s+)?(?:appeared|come up)\b", re.I)
    READER_LINE_RE = re.compile(r"(?mi)^>\s*((?:readers?|audience)\s*[:：].*)$")
    CARRY_RE = re.compile(r"\b(?:same )?as (?:above|before)\b|\bcontinu(?:e|es|ing) (?:with|from)\b(?! (?:the )?self-check)|\b(?:previous|preceding) (?:question|item|set|part)\b"
                          r"|\bthe (?:same )?(?:setting|setup|problem|figure|table) above\b|\bsame (?:setting|setup)\b", re.I)
    FIRST_RE = re.compile(r"^(?:question set|set\s+[\dA-Z]\b|group\s+[\dA-Z]\b|question\s+\d|\*\*)", re.I)
    FAMILY_INDEX, FAMILY = "Question families", "Question famil"
    # 只认行首和句末标点后面的:题面里的 `Write your answer: A, B or C.`、`**Final answer**: ____` 是正常写法
    ANSWER_LEAK = re.compile(r"(?:^|[.?!)]\s)[\s>*_-]*(?:answer|solution|explanation)\s*(?:\*\*)?\s*[:：]", re.I | re.M)

    HEAD_NAME = 1
    HEAD_PATH, HEAD_PREREQ = "## 🧭 Learning path", "## 🙋 Before you read"
    HEAD_CORE, HEAD_BODY, SUPP_SECTION = "## 📌 Key Takeaways", "## 📖 Detailed Notes", "Supplement: "
    TITLE_OPEN, TITLE_CLOSE, TITLE_SECTION = '"“', '"”', " section"      # see the "Title" section;直引号、弯引号都认
    GIST_RE = re.compile(r"^>\s*\*\*Key point(?::\*\*|\*\*\s*[:：])\s*(.+)$", re.I)
    FIG_SOURCE_RE = re.compile(r"〔\s*(?:Figure )?source\s*[:：]\s*([^〕]+)〕", re.I)
    SRC_EDITOR, SRC_BRIDGE = ("Editor",), ("Supplementary source", "Source:", "Figure source")
    CALLOUT_LABELS = {"accent": "📌 Key", "info": "ℹ️ Note", "example": "🧩 Example", "success": "✓ Result", "warning": "⚠️ Watch out"}
    PAGE_SUFFIX = "Study page"
    H_INFO, H_PATH, H_PREREQ, H_CORE = "📋 About this page", "🧭 Learning path", "🙋 Before you read", "📌 Key takeaways"
    H_BODY, H_SUMMARY, H_QUIZ = "Detailed notes", "🧭 Summary", "🧪 Self-check"
    EXPAND, COLLAPSE, VIEW_HINT = "⊞ Expand all", "⊟ Collapse all", "Collapsed = summary view · Expanded = full text"
    QUIZ_HINT, REVEAL = "Answer first, then open to check. The answers rely only on this page.", "Show answer ▸"
    TOC_PATH, TOC_PREREQ, TOC_CORE, TOC_SUMMARY, TOC_QUIZ = "🧭 Learning path", "🙋 Before you read", "📌 Key takeaways", "🧭 Summary", "🧪 Self-check"
    TOC_CUT, BAR_CUT = 45, 30
    PRACTICE_HEAD = "📝 Practice"

    NAV_PREV, NAV_NEXT = "← Lecture %s %s", "Lecture %s %s →"
    NAV_FIRST, NAV_LAST, NAV_HOME = "This is the first lecture", "This is the last lecture", "⌂ Course overview"
    EDGE_PREV, EDGE_NEXT = "Previous: Lecture %s %s", "Next: Lecture %s %s"
    CARD_NUM, CARD_GO, CARD_MD, CARD_MISSING, CARD_COMP = "Lecture %s", "Open study page →", "Source .md", "Not built yet", "Goal"
    MAP_TITLE, MAP_NOTE = "Course map · Suggested order", "Follow the order shown."
    META_BY, META_SITE, META_VIDEO, META_SEP = "Taught by ", "Course site: ", "Videos: ", " | "
    INDEX_INTRO, INDEX_FOOTER = "Study notes for this course.", "Pages load no external resources and open offline. Links in the text are optional references."


T = {"zh": zh, "en": en}


# ---------- 这个项目 / 这份笔记 / 这张页是什么语言 ----------
def check(value, where) -> str:
    """配置里的取值 → 语言。没写就是中文;写了别的值,停机。"""
    if value in (None, "zh", "zh-CN", "zh-primary-with-terms"):      # 最后一个是旧项目自己写过的
        return "zh"
    if value != "en":
        raise LangError(f"⛔ {where} 的 language 只能写 \"zh\" 或 \"en\",现在是 {value!r}")
    return value


def of_config(data, where) -> str:
    """清单(course.json、crash.json)顶层的 language → 语言。键写成 lang 就停:笔记第一行写的是 lang,容易写混,不停会静默按中文走。"""
    data = data if isinstance(data, dict) else {}
    if "language" not in data and (wrong := [k for k in data if k.lower() in ("lang", "language")]):
        raise LangError(f"⛔ {where} 里写的是 {wrong[0]!r},输出语言的键名要写 \"language\"")
    return check(data.get("language"), where)


def of_project(path) -> str | None:
    """从 path 往上找最近的 course.json,取它的 language;一路都没有就返回 None。
    不按「plan 往上两级」算:课程模式的 plan 在 raw/drafts/L05/,往上两级是 raw/。旁边有 course-备考.json(both 模式)就一起读,值不同就停。"""
    p = Path(os.path.abspath(path))
    for d in [p, *p.parents]:
        if not (d / "course.json").is_file():
            continue
        got = {}
        for f in (d / "course.json", d / "course-备考.json"):
            if f.is_file():
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError) as e:
                    raise LangError(f"⛔ 读不了 {f},不知道输出语言:{e}") from None
                got[f.name] = of_config(data, f)
        if len(set(got.values())) > 1:
            raise LangError(f"⛔ {d} 的两份清单 language 不一样:{got};改成同一个值")
        return got["course.json"]
    return None


DECL_RE = re.compile(r"^[ \t]*<!--\s*lang:\s*(.*?)\s*-->[ \t]*$", re.M)


def declared(md_text: str) -> str | None:
    """笔记第一行的 `<!-- lang: en -->`;没写返回 None。写在别处就停:写作者以为声明了,脚本却会按中文查。"""
    md_text = md_text.lstrip("\ufeff")          # 有的编辑器存盘时在开头加 BOM,不去掉第一行就对不上
    if not (m := DECL_RE.search(md_text)):
        return None
    if md_text[:m.start()].strip():
        raise LangError("⛔ `<!-- lang: … -->` 要写在笔记第一行")
    return check(m.group(1), "笔记第一行")


def of_md(path, text: str | None = None) -> str:
    """一份笔记的语言:第一行声明,或它所在项目的 course.json;两处都有而不一样就停;都没有按中文。"""
    d, p = declared(Path(path).read_text(encoding="utf-8") if text is None else text), of_project(path)
    if d and p and d != p:
        raise LangError(f"⛔ {path} 第一行写的语言是 {d},项目 course.json 是 {p}(没写就是 zh);改成一样")
    return d or p or "zh"


def of_html(html: str) -> str:
    """页面的语言,看 <html lang>。旧页一律是 zh-CN。"""
    m = re.search(r"<html\b[^>]*?\slang\s*=\s*[\"']?([A-Za-z]+)", re.sub(r"<!--.*?-->", "", html, flags=re.S), re.I)
    return "en" if m and m.group(1).lower() == "en" else "zh"


# ---------- 文件名 ----------
def on_disk(folder, stem: str, kind: str, lang: str) -> str:
    """stem 加上这类文件的后缀(kind 是 NOTE_MD 这样的键名)。中文项目只认中文名。英文项目两种后缀都认:
    命令示例里写的是中文名,照抄也找得到;以盘上有的为准,两份都在就停(不知道哪份是新的),都没有就按英文起名。"""
    if lang == "zh":
        return stem + getattr(T[lang], kind)
    got = [n for t in T.values() if os.path.isfile(os.path.join(folder, n := stem + getattr(t, kind)))]
    if len(got) > 1:
        raise LangError(f"⛔ {'、'.join(os.path.join(folder, n) for n in got)} 都在,不知道该用哪一份:留一份")
    return got[0] if got else stem + getattr(T[lang], kind)


def page_stem(path) -> str:
    """成品页文件名 → 去掉后缀的主干,两种语言的后缀都认;都不是就去扩展名。"""
    name = os.path.basename(str(path))
    return next((name[:-len(t.NOTE_HTML)] for t in T.values() if name.endswith(t.NOTE_HTML)), os.path.splitext(name)[0])


# ---------- 两种语言做法不同的小函数 ----------
def short(title: str, lang: str, n: int) -> str:
    """目录、顶栏里的短标题。中文标题按「中文 / English」取前半;英文不切斜杠,超过 n 个字符就在空格处断、末尾加省略号。"""
    if lang == "zh":
        return re.split(r"\s*/\s*", title)[0][:n]
    title = title.strip()
    if len(title) <= n:
        return title
    cut = title[:n - 1]
    if title[n - 1] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    if cut.count("(") > cut.count(")"):          # 括号里可能是原文名,只剩半边会被当成正文里的汉字
        cut = cut[:cut.rindex("(")]
    return cut.rstrip(" ,;:/–—-") + "…"


def find_term(term: str, text: str, lang: str, plural: bool = False):
    """在可见文本里找术语,返回 match 或 None。中文按子串;英文不分大小写、按整词,词间的空白和连字符不分(unit-step input 算 unit step),plural 允许词尾加 s / es。"""
    if lang == "zh":
        return re.search(re.escape(term), text)
    pat = r"[\s-]+".join(map(re.escape, re.split(r"[\s-]+", term.strip())))
    return re.search(rf"(?<![A-Za-z0-9_]){pat}{'(?:e?s)?' if plural else ''}(?![A-Za-z0-9_])", text, re.I)


def hits(words, text: str, lang: str) -> list[str]:
    """词表里哪些词出现了,按词表的顺序。英文词尾的 s / es 也算:load-bearing gaps 和 load-bearing gap 是同一个词。"""
    return [w for w in words if find_term(w, text, lang, plural=True)]


# ---------- 声明和正文对不对得上(设计 4.4)。几条规则用同一套剥法 ----------
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_WORD = re.compile(r"[A-Za-z][A-Za-z'-]*")
_READ_ATTR = re.compile(r"""\b(?:aria-label|title|alt|placeholder)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
# 英文页里允许出现汉字的两种写法:西文引号里的逐字原句、半角括号里的原文名(Kalman gain (卡尔曼增益))
_HAN_OK = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”|\([^()\n]*\)")
# JS / CSS 里的注释和字符串一起从左往右扫,谁先开始谁赢:字符串里的 // 不是注释
_CODE = re.compile(r"/\*.*?\*/|(?<![:\"'\\])//[^\n]*|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`", re.S)


def reader_text(text: str, svg: bool) -> str:
    """Markdown 或 HTML → 读者看得见的文字:剥掉注释、代码、公式、脚本样式和标签;aria-label、title、alt、placeholder 的值留下。
    svg=True 把自绘图里的字也留下(查汉字用:图上的字读者看得见);数字数、算比例时不算它。"""
    t = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    t = re.sub(r"<(script|style|math|pre|code)\b.*?</\1\s*>", " ", t, flags=re.S | re.I)
    t = re.sub(r"^[ \t>]*(`{3,}|~{3,}).*?^[ \t>]*\1", " ", t, flags=re.S | re.M)
    t = re.sub(r"`[^`\n]*`", " ", t)
    t = re.sub(r"\$\$.*?\$\$|\\\[.*?\\\]|\\\(.*?\\\)", " ", t, flags=re.S)
    if not svg:
        t = re.sub(r"<svg\b.*?</svg>", " ", t, flags=re.S | re.I)
    t = re.sub(r"</?[A-Za-z](?:[^>\"']|\"[^\"]*\"|'[^']*')*>",
               lambda m: "\n" + "\n".join(a or b for a, b in v) + "\n" if (v := _READ_ATTR.findall(m[0])) else " ", t)
    return re.sub(r"\]\([^)\n]*\)", "]", html_unescape(t))


def mismatch(text: str, lang: str) -> str | None:
    """正文和声明的语言对不上 → 一句话;对得上返回 None。Markdown 和 HTML 都能查。"""
    if lang != "zh":
        left = _HAN_OK.sub(" ", reader_text(text, svg=True))
        hit = [l.strip() for l in left.splitlines() if _HAN.search(l)]
        if not hit:
            return None
        return (f"输出语言是 {lang},读者看得见的文字里却有汉字({len(hit)} 处),如:{'；'.join(h[:40] for h in hit[:3])}"
                " —— 改写成英文;逐字原句放进西文引号,人名、书名的原文放进半角括号")
    vis = reader_text(text, svg=False)
    han, words = len(_HAN.findall(vis)), len(_WORD.findall(vis))
    if words >= 80 and han / (han + words) < 0.2:
        return (f"没有声明输出语言(按中文查),正文却几乎都是英文(汉字 {han}、英文词 {words})。英文项目在 course.json"
                "(冲刺版是 crash.json)顶层写 \"language\": \"en\";单篇笔记在第一行写 <!-- lang: en -->")
    return None


def code_han(code: str) -> list[str]:
    """脚本或样式里注释以外的汉字所在行。按钮文字大半在 JS 字符串里、全带着引号,mismatch 查不到。"""
    bare = _CODE.sub(lambda m: "\n" * m[0].count("\n") if m[0].startswith("/") else m[0], code)
    return [l.strip()[:80] for l in bare.splitlines() if _HAN.search(l)]


def page_code_han(html: str) -> list[str]:
    """整张页面的 <script>、<style> 里注释以外的汉字。"""
    return [x for m in re.finditer(r"<(script|style)\b[^>]*>(.*?)</\1\s*>", html, re.S | re.I) for x in code_han(m[2])]


def all_english(s: str) -> bool:
    """一个汉字都没有、英文词不少于 8 个:英文项目里判官的笔记不许这样写(去重、引语池都靠它是中文)。公式里的字母不算词。"""
    return not _HAN.search(s) and len(_WORD.findall(re.sub(r"\$\$.*?\$\$|\$[^$\n]+\$|\\\[.*?\\\]|\\\(.*?\\\)", " ", s, flags=re.S))) >= 8


# ---------- 页面模板的替换表 ----------
def ui(text: str, lang: str) -> str:
    """把模板片段里的界面文字换成 lang。中文原样返回。一次扫描换完,长的优先,换过的不再换;
    注释以外还剩汉字就停:模板加了新的中文、表里没跟上。"""
    if lang == "zh":
        return text
    table = _ui_table(lang)
    out = re.sub("|".join(map(re.escape, sorted(table, key=len, reverse=True))), lambda m: table[m[0]], text)
    left = code_han(re.sub(r"<!--.*?-->", " ", out, flags=re.S))
    if left:
        raise LangError(f"⛔ 模板里有 {len(left)} 行中文没有译文,补进 templates/ui.{lang}.json:{left[:3]}")
    return out


@functools.lru_cache
def _ui_table(lang: str) -> dict:
    return json.loads((Path(__file__).resolve().parent.parent / f"templates/ui.{lang}.json").read_text(encoding="utf-8"))
