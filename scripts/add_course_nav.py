#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""Apply learning-page enhancements to a built lecture HTML, driven by a course manifest.

Adds (all self-contained, zero external resources):
  1. prev / next / overview navigation (top + bottom + fixed edge buttons)
  2. one-click copy button on every <pre> (runtime JS, file://-safe fallback)
  3. cross-lecture references → local pages (each page's own source link stays external)

Usage:  add_course_nav.py <html_file> <manifest.json>

The HTML filename must be "<stem>_学习版.html". `stem` may include a relative directory
(for example `S1/S1`); links are computed relative to the current page. Idempotent:
re-running on an already-enhanced file is a no-op.

Manifest shape (see examples/):
  {"course": {"lecture_url_prefix": "https://…/2026/", "index_href": "../index.html"},
   "lectures": [{"num": 1, "stem": "L01-…", "short": "第一讲", "slug": "lecture-one"}, …]}
"""
import sys, os, re, json, html as html_lib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lang import T, LangError, of_config, of_html, on_disk, page_stem, ui  # noqa: E402
from md_to_fragments import safe_url  # noqa: E402  网址判据只此一份

# 导航和复制按钮的 CSS 在 templates/base.html。

JS = r"""
<script>
(function(){
  "use strict";
  /* 代码块一键复制（file:// 安全降级） */
  function done(b){ b.textContent="已复制 ✓"; b.classList.add("done"); setTimeout(function(){ b.textContent="复制"; b.classList.remove("done"); },1500); }
  function fallback(txt,b){ var ta=document.createElement("textarea"); ta.value=txt; ta.style.position="fixed"; ta.style.opacity="0"; document.body.appendChild(ta); ta.focus(); ta.select(); try{ document.execCommand("copy"); done(b);}catch(e){} document.body.removeChild(ta); }
  document.querySelectorAll("pre").forEach(function(pre){
    var b=document.createElement("button"); b.className="copy-btn"; b.type="button"; b.textContent="复制"; b.setAttribute("aria-label","复制代码");
    b.addEventListener("click", function(ev){ ev.preventDefault();
      var code=pre.querySelector("code"); var txt=(code? code.innerText : pre.innerText);
      if(navigator.clipboard && navigator.clipboard.writeText){ navigator.clipboard.writeText(txt).then(function(){done(b);}, function(){fallback(txt,b);}); }
      else fallback(txt,b);
    });
    pre.appendChild(b);
  });
})();
</script>
"""


def local_href(current_path, target_path):
    return os.path.relpath(target_path, os.path.dirname(os.path.abspath(current_path))).replace(os.sep, "/")


def page_path(manifest_path, manifest, lecture, lang):
    notes_dir = manifest.get("course", {}).get("notes_dir", "notes")
    folder = os.path.join(os.path.dirname(os.path.abspath(manifest_path)), notes_dir)
    return os.path.join(folder, on_disk(folder, lecture["stem"], "NOTE_HTML", lang))


def esc(s):
    """manifest 字段(讲次号、短标题、index_href)来自抓取的课程网页,进 HTML 一律转义(2026-11-02 安全审核 A1)。"""
    return html_lib.escape(str(s), quote=True)


def navbar(lecs, idx, cls, current_path, manifest_path, manifest, index_href, lang):
    t = T[lang]
    p = lecs[idx-1] if idx > 0 else None
    n = lecs[idx+1] if idx < len(lecs)-1 else None
    link = lambda l, label: '<a href="%s">%s</a>' % (   # noqa: E731
        esc(local_href(current_path, page_path(manifest_path, manifest, l, lang))), label % (esc(l["num"]), esc(l.get("short", ""))))
    prev_html = link(p, t.NAV_PREV) if p else '<span class="nav-dis">%s</span>' % t.NAV_FIRST
    nxt_html = link(n, t.NAV_NEXT) if n else '<span class="nav-dis">%s</span>' % t.NAV_LAST
    home = '<a class="home" href="%s">%s</a>' % (esc(index_href), t.NAV_HOME)
    return '<nav class="lecnav %s">%s<span class="nav-sp"></span>%s<span class="nav-sp"></span>%s</nav>' % (cls, prev_html, home, nxt_html)


def edge_navigation(lecs, idx, current_path, manifest_path, manifest, lang):
    previous = lecs[(idx - 1) % len(lecs)]
    following = lecs[(idx + 1) % len(lecs)]
    prev_label = esc(T[lang].EDGE_PREV % (previous["num"], previous.get("short", "")))
    next_label = esc(T[lang].EDGE_NEXT % (following["num"], following.get("short", "")))
    return ('<a class="chapnav prev" href="%s" title="%s" aria-label="%s">❮</a>\n'
            '<a class="chapnav next" href="%s" title="%s" aria-label="%s">❯</a>' % (
                esc(local_href(current_path, page_path(manifest_path, manifest, previous, lang))), prev_label, prev_label,
                esc(local_href(current_path, page_path(manifest_path, manifest, following, lang))), next_label, next_label))


def update_navigation(html, lecs, idx, path, manifest_path, manifest, index_href, lang):
    """Replace prior generated navigation so a growing course never keeps stale links."""
    top = navbar(lecs, idx, "top", path, manifest_path, manifest, index_href, lang)
    bottom = navbar(lecs, idx, "bottom", path, manifest_path, manifest, index_href, lang)
    if '<nav class="lecnav top">' in html:
        html = re.sub(r'<nav class="lecnav top">.*?</nav>', lambda m: top, html, count=1, flags=re.S)
    else:
        html = html.replace('<main class="content">\n', '<main class="content">\n' + top + "\n", 1)
    if '<nav class="lecnav bottom">' in html:
        html = re.sub(r'<nav class="lecnav bottom">.*?</nav>', lambda m: bottom, html, count=1, flags=re.S)
    else:
        html = html.replace("\n  </main>", "\n" + bottom + "\n  </main>", 1)
    html = re.sub(r'(<a id="home" href=")[^"]*(")', lambda m: m.group(1) + esc(index_href) + m.group(2), html, count=1)
    html = re.sub(r'<a class="chapnav (?:prev|next)"[^>]*>.*?</a>\s*', '', html)
    html = re.sub(r'<a class="course-nav-btn course-nav-(?:prev|next)"[^>]*>.*?</a>\s*', '', html)
    if len(lecs) > 1:
        html = html.replace("</body>", edge_navigation(lecs, idx, path, manifest_path, manifest, lang) + "\n</body>", 1)
    return html


def enhance(path, manifest, manifest_path=None):
    course = manifest.get("course", {})
    lecs = manifest.get("lectures")
    if not isinstance(lecs, list) or not all(isinstance(l, dict) for l in lecs):   # 顶层 null 以前是 traceback(Astra P2-4)
        raise SystemExit("manifest.lectures 必须是对象数组")
    stem2idx = {l["stem"]: i for i, l in enumerate(lecs)}
    if len(stem2idx) != len(lecs):
        raise SystemExit("manifest 里有重复的 lecture stem —— dict 会静默相互覆盖,先修 course.json")
    lang = of_config(manifest, manifest_path or "课程清单")
    stem = os.path.basename(path).replace(T[lang].NOTE_HTML, "") if lang == "zh" else page_stem(path)
    matches = [i for i, l in enumerate(lecs) if l["stem"] == stem or os.path.basename(l["stem"]) == stem]
    if len(matches) != 1:
        raise SystemExit("stem not uniquely matched in manifest: " + stem)
    idx = matches[0]
    manifest_path = manifest_path or path
    index_href = course.get("index_href")
    if index_href in (None, ""):
        index_href = local_href(path, os.path.join(os.path.dirname(os.path.abspath(manifest_path)), "index.html"))
    # 总览链接只许相对路径:协议、`//` 外站、绝对路径都拒;控制字符也拒——浏览器解析前会删掉 tab / 换行,
    # `java\tscript:` 光查协议名查不出来(2026-11-02 执行型审查 P1-1,浏览器实测会执行)
    if not isinstance(index_href, str) or not safe_url(index_href) or index_href.startswith("/"):
        raise SystemExit(f"course.index_href 必须是相对路径:{index_href!r}")
    prefix = course.get("lecture_url_prefix", "")
    own_slug = lecs[idx].get("slug")

    html = open(path, encoding="utf-8").read()
    if (page := of_html(html)) != lang:
        raise LangError(f"⛔ {path} 是 {page} 页面,课程清单的 language 是 {lang}(没写就是 zh);改成一样再跑")
    # 幂等判据用 enhancer 专属的 body 属性;旧版页面没有属性,认注入过的导航条或旧导航按钮。
    # 正文里可能有同名 id,不拿按钮 id 当判据。
    previously_enhanced = 'data-mtsn-enhanced' in html or '<nav class="lecnav top">' in html
    legacy_navigation = 'class="course-nav-btn course-nav-prev"' in html
    # cross-lecture refs -> local pages (only other lectures' slugs, only inside href="")
    if prefix:
        for l in lecs:
            slug = l.get("slug")
            if not slug or slug == own_slug:
                continue
            url = prefix.rstrip("/") + "/" + slug + "/"
            pat = r'href="' + re.escape(url) + r'(?:#[A-Za-z0-9\-]*)?"'
            # 替换串用 lambda 给:stem 里的引号要转义(Astra P1-1 属性注入),反斜杠不能当正则替换转义(P2-5)
            target = 'href="%s"' % esc(local_href(path, page_path(manifest_path, manifest, l, lang)))
            html = re.sub(pat, lambda m, t=target: t, html)
    # 标记层的两级存储键 + 常驻「← 总览」的 href（都从 manifest 来，不靠模板里的占位）
    proj = course.get("slug") or course.get("title") or "course"
    aliases = lecs[idx].get("page_restore_aliases", [])
    if isinstance(aliases, str):
        aliases = [aliases]
    aliases = [str(alias) for alias in aliases if str(alias).strip()]
    alias_attr = (' data-page-restore-aliases="%s"' % html_lib.escape(",".join(aliases), quote=True)) if aliases else ""
    body_tag = '<body data-project="%s" data-page="%s"%s data-mtsn-enhanced="1">' % (
        esc(proj), esc(lecs[idx].get("page", lecs[idx]["stem"])), alias_attr)
    html = re.sub(r'<body data-project="[^"]*" data-page="[^"]*"(?: data-page-restore-aliases="[^"]*")?(?: data-mtsn-enhanced="1")?>',
                  lambda m: body_tag, html, count=1)   # lambda:标题里的 \U \q 不能当正则替换转义(Astra P2-5)
    if "data-mtsn-enhanced" not in html:      # body 结构非标准时兜底打章,保证幂等
        html = html.replace("<body", '<body data-mtsn-enhanced="1"', 1)
    html = update_navigation(html, lecs, idx, path, manifest_path, manifest, index_href, lang)
    if previously_enhanced or legacy_navigation:
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
        print("[enhance] %s: navigation synchronized ✓" % os.path.basename(path))
        return
    html = html.replace("</body>", ui(JS, lang) + "\n</body>", 1)

    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    print("[enhance] %s: nav + copy + local-refs ✓" % os.path.basename(path))


def enhance_course(manifest_path, manifest):
    """Synchronize navigation among completed pages, preserving a useful provisional index."""
    lang = of_config(manifest, manifest_path)
    completed = [lecture for lecture in manifest["lectures"]
                 if os.path.isfile(page_path(manifest_path, manifest, lecture, lang))]
    active = dict(manifest)
    active["lectures"] = completed
    for lecture in completed:
        enhance(page_path(manifest_path, manifest, lecture, lang), active, manifest_path)
    print("[enhance] navigation synchronized for %d/%d completed lecture pages" %
          (len(completed), len(manifest["lectures"])))
    return len(completed)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: add_course_nav.py <html_file> <manifest.json>")
    with open(sys.argv[2], encoding="utf-8") as f:
        manifest = json.load(f)
    # 单页命令保留显式调用者的完整 manifest 语义；增量课程同步由
    # build_index.py -> enhance_course() 负责，它只传入已经落盘的页面。
    enhance(sys.argv[1], manifest, sys.argv[2])
