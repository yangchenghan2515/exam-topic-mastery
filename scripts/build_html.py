#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""Generalized learning-HTML builder: splice per-lecture content fragments into
the exam-topic-mastery base.html template (same machinery validated on L1).

Usage:  build_html.py <fragments_dir> <out_html> [--project P] [--page Q]
  --project / --page fill <body data-project data-page> (学习标记的存储键;模板里是占位,verify 见占位硬失败)。
  缺省从输出文件名推:`<stem>_学习版.html` → stem,其他 → 去扩展名的文件名;两项都用它。
  course mode 之后 add_course_nav.py 会按 course.json 覆盖这两项,不冲突。(2026-11-03 审核 M-1:以前单页不填,verify 必败)
  <fragments_dir> must contain:
    title.txt    -> browser <title> text (one line)
    tbtitle.txt  -> mobile top-bar short title (one line)
    toc.html     -> inner <li> items for the sidebar TOC (replaces template example)
    main.html    -> entire inner content of <main class="content"> ... </main>
"""
import argparse, os, re, sys
from html import escape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lang import T, declared, page_stem, ui  # noqa: E402

# 只用脚本旁边的 templates/。以前找不到就退回安装位那份,出来的页用的是另一份模板,不报错。
TEMPLATES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "templates")
TPL = os.path.normpath(os.path.join(TEMPLATES, "base.html"))
RECORDS_RUNTIME = os.path.normpath(os.path.join(TEMPLATES, "learning-records-runtime.js"))
MEMO_LATEX_RUNTIME = os.path.normpath(os.path.join(TEMPLATES, "memo-latex-runtime.html"))
RECORDS_TOKEN = "<!-- MTSN_LEARNING_RECORDS_RUNTIME -->"
BODY_OLD = '<body data-project="[项目名 / 这批笔记的短名]" data-page="[本页短名]">'
MEMO_LATEX_TOKEN = "<!-- MTSN_MEMO_LATEX_RUNTIME -->"

# 通用 CSS（代码块 / callout / 学习路径卡）已并入 templates/base.html；此处不再注入。
# 英文只有一条:「← Overview」比「← 总览」宽 36px,会盖住顶栏标题的开头和(目录展开时的)进度标签,两样往右让。
EXTRA_CSS = {"zh": "", "en": "  @media (min-width:921px) { body.toc-collapsed:has(#home) #topbar .tb-title { margin-left:116px; } body:not(.toc-collapsed):has(#home) #progressLabel { left:194px; } }"}

TOC_OLD = """        <li><a href="#core">📌 核心要点</a></li>
        <hr class="toc-divider">
        <li class="toc-sub"><a href="#s1"><span class="num">1</span>[小节 1 标题]</a></li>
        <li class="toc-sub"><a href="#s2"><span class="num">2</span>[小节 2 标题]</a></li>
        <li class="toc-sub"><a href="#s3"><span class="num">3</span>[小节 3 标题]</a></li>
        <!-- …按需继续添加 #s4, #s5 … -->
        <hr class="toc-divider">
        <li><a href="#glossary">🔑 关键概念</a></li>
        <li><a href="#summary">🧭 总结</a></li>
        <li><a href="#quiz">🧪 章末自测</a></li>"""


def translate(html, lang):
    """模板的界面文字换成 lang。四处占位和示例正文先换成不含汉字的记号、套完表再放回去,后面照中文页同一条路填:
    正文在套表之后才进页,正文里合法的汉字不会被换、也不会误停。"""
    i, end = html.find('<main class="content">'), "</main>"
    spots = ["<title>[页面标题] · 学习版</title>", '<span class="tb-title">[短标题]</span>', BODY_OLD, TOC_OLD, html[i:html.find(end) + len(end)]]
    if i < 0 or any(html.count(s) != 1 for s in (end, *spots)):
        raise SystemExit("ERROR: 模板的占位或示例正文区不是恰好各一处,没法换界面语言")
    for n, s in enumerate(spots):
        html = html.replace(s, f"@@MTSN{n}@@")
    html = ui(html, lang)
    for n, s in enumerate(spots):
        html = html.replace(f"@@MTSN{n}@@", s)
    return html


def build(frag_dir, out_path, project=None, page=None):
    html = open(TPL, encoding="utf-8").read()
    title = open(f"{frag_dir}/title.txt", encoding="utf-8").read().strip()
    tb = open(f"{frag_dir}/tbtitle.txt", encoding="utf-8").read().strip()
    toc = open(f"{frag_dir}/toc.html", encoding="utf-8").read().strip()
    main = open(f"{frag_dir}/main.html", encoding="utf-8").read()
    lang = declared(main) or "zh"            # md_to_fragments 写在第一行;下面剥注释时一起去掉

    if lang != "zh":
        html = translate(html, lang)
    html = html.replace('<html lang="zh-CN">', f'<html lang="{T[lang].HTML_LANG}">', 1)
    html = html.replace("</style>", EXTRA_CSS[lang] + "\n</style>", 1)
    html = html.replace("<title>[页面标题] · 学习版</title>", f"<title>{title}</title>")
    html = html.replace('<span class="tb-title">[短标题]</span>', f'<span class="tb-title">{tb}</span>')
    stem = page_stem(out_path)
    if BODY_OLD not in html:
        raise SystemExit("ERROR: <body data-project data-page> placeholder not found in template")
    html = html.replace(BODY_OLD, '<body data-project="%s" data-page="%s">'
                        % (escape(project or stem, quote=True), escape(page or stem, quote=True)), 1)
    if TOC_OLD not in html:
        raise SystemExit("ERROR: TOC anchor not found in template")
    html = html.replace(TOC_OLD, toc)

    pre, rest = html.split('<main class="content">', 1)
    _, post = rest.split("</main>", 1)
    html = pre + '<main class="content">\n' + main.strip() + "\n  </main>" + post

    if html.count(MEMO_LATEX_TOKEN) != 1:
        raise SystemExit("ERROR: memo LaTeX runtime anchor missing/duplicated in template")
    memo_latex_runtime = ui(open(MEMO_LATEX_RUNTIME, encoding="utf-8").read().strip(), lang)
    html = html.replace(MEMO_LATEX_TOKEN, memo_latex_runtime)

    if html.count(RECORDS_TOKEN) != 1:
        raise SystemExit("ERROR: learning-records runtime anchor missing/duplicated in template")
    runtime = ui(open(RECORDS_RUNTIME, encoding="utf-8").read().strip(), lang)
    html = html.replace(RECORDS_TOKEN, "<script>\n" + runtime + "\n</script>")

    # strip the template's instructional HTML comments (after splices that rely on them)
    # 例外:`<!-- unit: … -->`、`<!-- q: … -->`、`<!-- md: … -->`(MD 版本)是给 verify_html 读的标注。它有意做成注释 ——
    # 对读者不可见(tier 不许渲染进正文),对机器可读。一起剥掉的话标注等于没写。
    html = re.sub(r"<!--(?!\s*(?:unit|q|md):).*?-->", "", html, flags=re.DOTALL)

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[build_html] wrote {out_path} ({len(html.encode('utf-8'))} bytes)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="片段 → 自包含学习页(拼进 templates/base.html)")
    ap.add_argument("frag_dir")
    ap.add_argument("out_html")
    ap.add_argument("--project", help="<body data-project>;缺省 = 输出文件名去掉 _学习版.html")
    ap.add_argument("--page", help="<body data-page>;缺省同上")
    a = ap.parse_args()
    build(a.frag_dir, a.out_html, a.project, a.page)
