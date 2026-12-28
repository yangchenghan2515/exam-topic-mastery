#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""Generate a self-contained course index.html (overview + per-lecture cards) from a manifest.

Usage:  build_index.py <manifest.json> <out_index.html>

每讲条目可写 `md`:总览卡「源 .md」相对 index.html 的路径(slides 多单元项目的 MD 由 assemble_note 写在
modules/<U>/,不在 notes/,课程 B 实测链成 404);不写就照旧链 <notes_dir>/<stem>_学习笔记.md。

出完总览逐页打印一行验收状态(见 acceptance),只打印,不拦。

视觉与讲页同一套**墨绿**:调色板在**构建时从
templates/base.html 切出注入** —— 单一事实源,改 base.html 的 :root 就同时换掉讲页和
总览的皮;本文件只写总览特有的组件样式,全部用那套 CSS 变量表达。
Self-contained: zero external resource loads (the only http links are reference links).
"""
import sys, os, json, re
import html as html_lib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
from add_course_nav import enhance_course, page_path
from lang import T, LangError, mismatch, of_config, on_disk, ui
from md_to_fragments import safe_url
from note_sections import _load
from verify_html import page_sha256


def esc(s):
    """course.json 的每个字段都是从课程网页 / 视频标题抓来的外部文本:进 HTML 一律按属性级转义
    (2026-11-02 安全审核 A1:标题里一段 <script> 曾原样进总览页与每个讲页的导航)。"""
    return html_lib.escape(str(s), quote=True)


def link(url, what):
    """外链只许 http(s):javascript: 等协议直接拒,和正文链接(md_to_fragments.safe_url)同一判据。"""
    if not isinstance(url, str) or not safe_url(url) or not re.match(r"(?i)https?://", url):
        raise SystemExit(f"course.{what} 必须是 http(s) 网址:{url!r}")
    return esc(url)

# 与 build_html.py 同一套模板定位:只用脚本旁边那份
TPL = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "templates", "base.html"))
# 令牌切片锚点(fail-loud,同 build_html 的 TOC 锚做法):从内嵌字体到调色板结束
TOKENS_START = "  /* ============ 墨绿调色板"
TOKENS_END = "  * { box-sizing: border-box; }"


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def ensure_learning_records(out, course):
    """Create one course-level record file, or validate and preserve the existing one."""
    project = course.get("slug") or course.get("title") or "course"
    index_dir = Path(out).resolve().parent
    course_root = index_dir.parent if index_dir.name.lower() in {"studypages", "study-pages"} else index_dir
    configured_dir = course.get("learning_records_dir")
    if configured_dir is None:
        data_dir = course_root / "learning-data"
    elif not isinstance(configured_dir, str) or not configured_dir.strip() or Path(configured_dir).is_absolute():
        raise SystemExit("course.learning_records_dir 必须是相对目录")
    else:
        data_dir = (index_dir / configured_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)

    filename = course.get("learning_records_file", "learning-records.json")
    if not isinstance(filename, str) or not filename.strip() or Path(filename).name != filename or not filename.endswith(".json"):
        raise SystemExit("course.learning_records_file 必须是单个 .json 文件名(不允许路径穿越)")
    target = data_dir / filename

    # 兼容早期 <course>-learning-records.json;有唯一旧库就复用,禁止重建并分叉数据。
    if not target.exists() and filename == "learning-records.json":
        legacy = sorted(data_dir.glob("*learning-records.json"))
        if len(legacy) == 1:
            target = legacy[0]
        elif len(legacy) > 1:
            raise SystemExit("learning-data 中有多份 *learning-records.json;请在 course.learning_records_file 明确指定")

    if target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SystemExit(f"已有学习记录无法读取: {target}: {exc}")
        if not isinstance(data, dict) or data.get("schema") != 1:
            raise SystemExit(f"已有学习记录 schema 无效: {target}")
        if data.get("project") != project:
            raise SystemExit(f"已有学习记录 project={data.get('project')!r},与课程 {project!r} 不符")
        if not isinstance(data.get("pages"), dict) or not isinstance(data.get("events"), list):
            raise SystemExit(f"已有学习记录 pages/events 结构无效: {target}")
        print(f"[learning_records] reuse {target} (preserved)")
        return target

    now = _utc_now()
    data = {"schema": 1, "project": project, "created_at": now, "updated_at": now,
            "pages": {}, "events": []}
    # x 模式保证不会因竞态覆盖已有学习记录。
    with target.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"[learning_records] created {target}")
    return target


def load_reports(root, notes_dir):
    """verify_html 写的验收报告,旧的在前。报告放在项目根、notes/、output/ 或 modules/<单元>/。"""
    root = Path(root)
    files = {f.resolve() for d in (root, root / notes_dir, root / "output", *root.glob("modules/*"))
             for f in d.glob("*验证报告*.json")}
    reports = [_load(f) for f in sorted(files, key=lambda f: f.stat().st_mtime)]
    return [r for r in reports if r.get("generated_by") == "verify_html.py"]


def acceptance(page, reports):
    """一张成品页的验收状态,取指向它的最新一份报告;路径对不上(项目挪过位置)就按文件名对。"""
    hit = ([r for r in reports if os.path.realpath(r.get("file", "")) == os.path.realpath(page)]
           or [r for r in reports if os.path.basename(r.get("file", "")) == os.path.basename(page)])
    if not hit:
        return "没找到验收报告"
    r = hit[-1]
    if r.get("status") == "failed":
        return "failed"
    if not r.get("text_sha256"):
        return "旧报告，没法比"
    if r["text_sha256"] != page_sha256(Path(page).read_text(encoding="utf-8")):
        return "验收后又改过"
    return r.get("status") + ("(--spec-level 0)" if (r.get("profile") or {}).get("spec_level") == 0 else "")   # 0 档少查一半


def design_tokens() -> str:
    css = open(TPL, encoding="utf-8").read()
    i, j = css.find(TOKENS_START), css.find(TOKENS_END)
    if i < 0 or j < 0 or j <= i:
        raise SystemExit("ERROR: design-token anchors not found in templates/base.html —— "
                         "总览页拿不到墨绿调色板(base.html 的调色板区被改动?先对齐锚点)")
    return css[i:j].rstrip()


TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; font-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'none'; form-action 'none'; base-uri 'none'">
<title>@@TITLE@@ · 学习笔记</title>
<style>
@@TOKENS@@
  * { box-sizing: border-box; }
  body { margin:0; background-color:var(--bg);
    color:var(--text); line-height:1.7; font-family:var(--body); font-size:16.5px;
    -webkit-font-smoothing:antialiased; text-rendering:optimizeLegibility; }
  .wrap { max-width:1080px; margin:0 auto; padding:40px 24px 90px; }
  .topbar { display:flex; align-items:center; justify-content:space-between; margin-bottom:22px; }
  /* 按钮:圆角、按下去略沉(与讲页同一套手势) */
  .backbtn { appearance:none; cursor:pointer; font-size:13.5px; font-family:var(--body);
    background:var(--surface); color:var(--text-soft); border:1px solid var(--border-strong);
    border-radius:8px; padding:7px 14px; box-shadow:var(--btn-lift); }
  .backbtn:hover { color:var(--accent-text); }
  .backbtn:active { transform:translateY(1px); box-shadow:none; }
  header.top { margin-bottom:30px; }
  .eyebrow { color:var(--accent); font-weight:600; font-size:11px; letter-spacing:2.8px; text-transform:uppercase; }
  h1 { font-family:var(--serif); font-weight:600; font-size:2.05rem; line-height:1.35; margin:8px 0 10px; letter-spacing:-.6px; }
  h1 .sub { display:block; font-family:var(--body); font-size:1.02rem; color:var(--text-muted); font-weight:500; letter-spacing:0; margin-top:6px; }
  .intro { color:var(--text-soft); max-width:72ch; margin:0 0 6px; }
  .meta-links { color:var(--text-muted); font-size:14px; margin-top:10px; }
  .meta-links a { color:var(--accent-text); }
  /* 小节标 = 左侧绿竖线 + 衬线标题 */
  h2.sec { font-family:var(--serif); font-size:1.3rem; font-weight:600;
    margin:38px 0 4px; border-left:3px solid var(--accent); padding-left:10px; }
  .map { background:var(--surface); border:1px solid var(--border); border-radius:12px;
    box-shadow:var(--shadow); padding:18px 20px; margin:14px 0 6px; }
  .band { display:flex; align-items:center; gap:16px; flex-wrap:wrap; }
  .band-label { min-width:128px; } .bl-cn { display:block; font-weight:700; color:var(--accent-text); }
  .bl-en { display:block; font-size:11px; color:var(--text-muted); letter-spacing:.04em; text-transform:uppercase; }
  .pills { display:flex; gap:9px; flex-wrap:wrap; }
  a.pill { display:inline-flex; align-items:center; gap:8px; text-decoration:none; color:var(--text);
    background:var(--surface-2); border:1px solid var(--border-strong); border-radius:999px;
    padding:5px 14px 5px 6px; font-size:14px; }
  a.pill:hover { border-color:var(--accent); color:var(--accent-text); background:var(--accent-soft); }
  .pill .pn { display:inline-flex; align-items:center; justify-content:center; width:22px; height:22px;
    background:var(--accent-soft); color:var(--accent-text); border-radius:50%; font-size:12px; font-weight:700; }
  .band-arrow { color:var(--text-muted); font-size:18px; margin:7px 0 7px 52px; }
  .map-note { color:var(--text-muted); font-size:13px; margin:14px 2px 0; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(300px,1fr)); gap:20px; margin-top:14px; }
  /* 讲次卡:圆角柔影;整卡可点用 stretched-link(a.go::after 铺满),
     .md 抬 z-index 独立可点 —— 别回到嵌套 <a> 的写法,那是非法 HTML */
  .card { display:block; position:relative; color:inherit; background:var(--surface);
    border:1px solid var(--border); border-radius:12px; padding:18px 20px 14px;
    box-shadow:var(--shadow); transition:transform .12s, border-color .12s; }
  .card:hover { transform:translateY(-2px); border-color:var(--accent); }
  .card-num { display:inline-block; font-size:12px; font-weight:700;
    color:var(--accent-text); background:var(--accent-soft); border-radius:999px; padding:2px 9px; }
  .card-date { float:right; color:var(--text-muted); font-size:12px; }
  .card-cn { font-family:var(--serif); font-weight:600; font-size:1.2rem; margin:12px 0 2px; line-height:1.35; }
  .card-en { color:var(--text-muted); font-size:12.5px; margin:0 0 8px; }
  .card-comp { font-size:13.5px; color:var(--text-soft); margin:0 0 12px; line-height:1.55; }
  .comp-k { font-size:11.5px; font-weight:700; color:var(--accent-text); background:var(--accent-soft); border-radius:4px; padding:1px 6px; margin-right:6px; }
  .card-foot { display:flex; align-items:center; justify-content:space-between; border-top:1px solid var(--border); padding-top:10px; }
  a.go { color:var(--accent-text); font-weight:700; font-size:14px; text-decoration:none; }
  a.go::after { content:""; position:absolute; inset:0; }
  .md { position:relative; z-index:1; border-radius:6px; color:var(--text-muted); font-size:12px;
    text-decoration:none; border:1px solid var(--border-strong); background:var(--surface-2);
    padding:2px 8px; box-shadow:var(--btn-lift); }
  .md:hover { color:var(--accent-text); border-color:var(--accent); }
  .md:active { transform:translateY(1px); box-shadow:none; }
  .missing { font-size:.6em; font-weight:700; font-family:var(--body); border-radius:999px; color:var(--warn);
    background:var(--warn-soft); border:1px solid var(--warn-border); padding:1px 6px; margin-left:8px; vertical-align:middle; }
  footer.note { margin-top:40px; color:var(--text-muted); font-size:13.5px; border-top:1px solid var(--border); padding-top:16px; max-width:74ch; }
  /* 各讲的「没搞懂 / 批注 / 荧光重点」统计(读讲页写的 localStorage) */
  .badge { display:inline-block; margin-right:7px; border-radius:999px; font-size:11px; font-weight:700; padding:1px 8px; white-space:nowrap; }
  .badge.c { color:var(--doubt); background:var(--doubt-soft); border:1px solid var(--doubt); }
  .badge.n { color:var(--memo-ink); background:var(--memo-bg); border:1px solid var(--memo-bar); }
  .badge.h { color:var(--example); background:var(--example-soft); border:1px solid var(--example); }
  .card.hasc { border-left:4px solid var(--doubt); }
  .lm { margin:0 0 10px; min-height:0; }
  /* 汇总条:和讲页的汇总条同一张白卡 */
  #marksum { margin:14px 0 0; padding:9px 13px; background:var(--surface); border:1px solid var(--border-strong); border-radius:8px;
    font-size:14px; display:none; gap:10px; align-items:center; flex-wrap:wrap; }
  #marksum.show { display:flex; }
  #marksum b { color:var(--doubt); }
  #marksum a { color:var(--doubt); cursor:pointer; text-decoration:none; border-bottom:1px dotted; margin-left:auto; }
</style></head>
<body data-project="@@PROJECT@@" data-page="index">
<div class="wrap">
  <div class="topbar">
    <button class="backbtn" type="button" onclick="history.back()" title="返回上一页">← 返回上一页</button>
  </div>
  <header class="top">
    <div class="eyebrow">@@EYEBROW@@</div>
    <h1>@@TITLE@@<span class="sub">@@SUBTITLE@@</span></h1>
    <p class="intro">@@INTRO@@</p>
    @@METALINKS@@
    <div id="marksum"></div>
  </header>
@@MAP@@
  <h2 class="sec">全部讲次</h2>
  <main class="grid">
@@CARDS@@
  </main>
  <footer class="note">@@FOOTER@@</footer>
</div>
<script>
/* 总览页不放标注按钮,只把各讲页写进 localStorage 的标记数汇总出来 */
(function(){
  /* 讲页每页存一份(ownKey);没升级的旧讲页还写在全课共用的 MK 里,两边都数 */
  var PROJ=document.body.dataset.project, MK="mtsn-marks:"+PROJ, ALL=read(MK);
  var cards=document.querySelectorAll(".card[data-page]");
  function read(key){try{return JSON.parse(localStorage.getItem(key))||{};}catch(e){return {};}}
  function ownKey(card){return "mtsn-marks-page:"+PROJ+":"+card.dataset.page;}
  function len(a){return Array.isArray(a)?a.length:0;}
  var totC=0,totN=0,totH=0;
  cards.forEach(function(card){
    var m=Object.assign({},ALL[card.dataset.page],read(ownKey(card))),c=0,n=0,h=0;
    Object.keys(m).forEach(function(k){if(!m[k])return;if(m[k].c)c++;if((m[k].n||"").trim())n++;h+=len(m[k].h)+len(m[k].nh);});
    totC+=c;totN+=n;totH+=h;
    var line=card.querySelector(".lm");if(!line||(!c&&!n&&!h))return;
    function badge(cls,txt){var b=document.createElement("span");b.className="badge "+cls;b.textContent=txt;line.appendChild(b);}
    if(c){card.classList.add("hasc");badge("c","🔴 "+c+" 处没搞懂");}
    if(n)badge("n","✎ "+n+" 条批注");
    if(h)badge("h","🖍 "+h+" 处重点");
  });
  var bar=document.getElementById("marksum");
  if(bar&&(totC||totN||totH)){
    var t=[];
    if(totC)t.push("全部标了 <b>"+totC+"</b> 处没搞懂");
    if(totN)t.push("写了 <b>"+totN+"</b> 条批注");
    if(totH)t.push("划了 <b>"+totH+"</b> 处重点");
    bar.className="show";
    bar.innerHTML="<span>"+t.join(" · ")+"</span><a id='clrall'>清除全部标记</a>";
    document.getElementById("clrall").onclick=function(){
      if(!confirm("清除全部讲次的「没搞懂」、批注和荧光重点？此操作不可撤销。"))return;
      /* 只清有卡片的讲:MK 里可能还有同项目的冲刺页,它的标记没数在上面 */
      var all=read(MK);
      cards.forEach(function(card){localStorage.removeItem(ownKey(card));delete all[card.dataset.page];});
      localStorage.setItem(MK,JSON.stringify(all));location.reload();};
  }
})();
</script>
</body></html>
"""


def build(manifest, out):
    c = manifest.get("course", {})
    groups = manifest.get("groups", [])
    lecs = manifest.get("lectures")
    if not isinstance(lecs, list) or not all(isinstance(l, dict) for l in lecs):   # 顶层 null 以前是 traceback(Astra P2-4)
        raise SystemExit("manifest.lectures 必须是对象数组")
    if len({l["stem"] for l in lecs}) != len(lecs) or len({l["num"] for l in lecs}) != len(lecs):
        raise SystemExit("manifest 里有重复的 lecture stem/num —— dict 会静默相互覆盖,先修 course.json")
    by_num = {l["num"]: l for l in lecs}
    notes_dir = c.get("notes_dir", "notes")
    title = c.get("title", "Course")
    project = c.get("slug") or c.get("title") or "course"
    lang = of_config(manifest, manifest.get("_manifest_path", out))
    t = T[lang]
    enhance_course(manifest.get("_manifest_path", out), manifest)
    ensure_learning_records(out, c)

    folder = os.path.join(os.path.dirname(os.path.abspath(out)), notes_dir)

    def href(name):
        return quote(f"{notes_dir}/{name}")

    def page_href(l):
        return href(on_disk(folder, l["stem"], "NOTE_HTML", lang))

    def md_href(l):
        md = l.get("md")
        if md is None:
            return href(on_disk(folder, l["stem"], "NOTE_MD", lang))
        if not isinstance(md, str) or not md or os.path.isabs(md) or re.match(r"[A-Za-z][A-Za-z0-9+.\-]*:", md):
            raise SystemExit(f"第 {l['num']} 讲的 md 必须是相对 index.html 的路径:{md!r}")
        return quote(md)

    bands = []
    for g in groups:
        pills = []
        for num in g.get("lectures") or []:
            l = by_num.get(num)
            if not l:
                continue
            pills.append('<a class="pill" href="' + page_href(l) + '"><span class="pn">' + esc(l["num"]) + '</span>' + esc(l["cn"]) + '</a>')
        bands.append('      <div class="band"><div class="band-label"><span class="bl-cn">' + esc(g.get("name", "")) +
                     '</span><span class="bl-en">' + esc(g.get("sub", "")) + '</span></div><div class="pills">' + "".join(pills) + '</div></div>')
    bands_html = '\n      <div class="band-arrow">↓</div>\n'.join(bands)
    map_block = ""
    if bands_html:
        map_block = ('  <h2 class="sec">' + t.MAP_TITLE + '</h2>\n  <div class="map">\n' + bands_html +
                     '\n    <p class="map-note">' + esc(c.get("path_note", t.MAP_NOTE)) + '</p>\n  </div>\n')

    cards = []
    for l in lecs:
        exists = os.path.exists(os.path.join(folder, on_disk(folder, l["stem"], "NOTE_HTML", lang)))
        badge = "" if exists else '<span class="missing">' + t.CARD_MISSING + '</span>'
        comp = ('<p class="card-comp"><span class="comp-k">' + t.CARD_COMP + '</span>' + esc(l["competency"]) + '</p>') if l.get("competency") else ""
        cards.append(
            '      <article class="card" data-page="' + esc(l.get("page", l["stem"])) + '">\n'
            '        <div class="card-num">' + t.CARD_NUM % esc(l["num"]) + '</div><div class="card-date">' + esc(l.get("date", "")) + '</div>\n'
            '        <h2 class="card-cn">' + esc(l["cn"]) + badge + '</h2>\n'
            '        <p class="card-en">' + esc(l.get("en", "")) + '</p>\n'
            '        <div class="lm"></div>\n'
            '        ' + comp + '\n'
            '        <div class="card-foot"><a class="go" href="' + page_href(l) + '">' + t.CARD_GO + '</a>'
            '<a class="md" href="' + md_href(l) + '">' + t.CARD_MD + '</a></div>\n'
            '      </article>')
    cards_html = "\n".join(cards)

    meta_links = ""
    bits = []
    if c.get("instructors"):
        bits.append(t.META_BY + esc(c["instructors"]))
    # 只有 None / 空串算「没配」;[] / {} / 0 / False 这类假值不是网址,照样进 link() 被拒(Astra P2-6)
    if c.get("site") not in (None, ""):
        bits.append(t.META_SITE + '<a href="' + link(c["site"], "site") + '">' + esc(c["site"]) + '</a>')
    if c.get("video_channel") not in (None, ""):
        bits.append(t.META_VIDEO + '<a href="' + link(c["video_channel"], "video_channel") + '">' + esc(c["video_channel"]) + '</a>')
    if bits:
        meta_links = '<p class="meta-links">' + t.META_SEP.join(bits) + "</p>"

    repl = {
        "@@TOKENS@@": design_tokens(),
        "@@TITLE@@": esc(title),
        # 必须与 add_course_nav.py 写进各讲页的 data-project 一致,否则总览读不到讲页的标记
        "@@PROJECT@@": esc(project),
        "@@EYEBROW@@": esc(c.get("eyebrow", title)),
        "@@SUBTITLE@@": esc(c.get("subtitle", "")),
        "@@INTRO@@": esc(c.get("intro", t.INDEX_INTRO)),
        "@@METALINKS@@": meta_links,
        "@@MAP@@": map_block,
        "@@CARDS@@": cards_html,
        "@@FOOTER@@": esc(c.get("footer", t.INDEX_FOOTER)),
    }
    html = ui(TEMPLATE, lang).replace('<html lang="zh-CN">', f'<html lang="{t.HTML_LANG}">', 1)
    for k, v in repl.items():
        html = html.replace(k, v)
    # 总览不过 verify_html。清单里大标题的字段名叫 cn,英文课程也容易照名字填中文
    if lang != "zh" and (why := mismatch(html, lang)):
        raise LangError(f"⛔ 总览页没写:{why}。这些字来自课程清单(title、cn、en、short、competency、groups、intro、footer 等)")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print("[build_index] wrote %s (%d bytes, 配色取自 %s)" % (out, len(html.encode("utf-8")), os.path.basename(TPL)))
    manifest_path = os.path.abspath(manifest.get("_manifest_path", out))
    reports = load_reports(os.path.dirname(manifest_path), notes_dir)
    for l in lecs:
        if os.path.isfile(page := page_path(manifest_path, manifest, l, lang)):
            print(f"  验收 {l['stem']}：{acceptance(page, reports)}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: build_index.py <manifest.json> <out_index.html>")
    with open(sys.argv[1], encoding="utf-8") as f:
        manifest = json.load(f)
    manifest["_manifest_path"] = sys.argv[1]
    build(manifest, sys.argv[2])
