#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""正文引语反向核验:笔记里带引号的英文原句必须真的出自源材料。

为什么存在:实测正文 47 处英文引语零机检 —— 有一处把课件里「可以考虑做」的说法引成「可能有必要做」,
语气被加强,正文后续论证又恰好靠这句误引站住;由 critic 碰巧读图才发现。
`critique_anchor_check` 只查 critic 报告的引语,正文这一侧一直是盲区,本脚本补上。

用法:
    python3 scripts/body_quote_check.py sections/*.md --ingest ingest/S5-L18-slides \
        --ingest ingest/S5-notes-pca
    python3 scripts/body_quote_check.py modules/U1/sections/*.md --source-set U1_source_set.json
    python3 scripts/body_quote_check.py 全册.md --ingest ingest/<sid> …
    python3 scripts/body_quote_check.py --selftest

比对池 = 各源 pages/*.txt(原始层)+ page-cards 的 claims/inspection_note/verified
(乱码源的 raw 不可信,worker 从图重建的文本兜底)。
`--source-set` 按源集合取池:已摄取的源(`<项目根>/work/ingest/<sid>/`)照上面取,没摄取的 PDF
(作业、习题课)用 pdftotext 文字层,转录稿读原文;同项目根的其他 `*_source_set.json` 一并进池(正文会引
别的单元的讲者原话),只在那里找到的算命中,另打印一行命中的源 id;项目根有 `*_考点图谱.json`(exam 模式)时再加
真题与官方解答 PDF 原文。课程 B 3C:池里只有已摄取源时 118 条引语命中 19 条,其余都出自这几类材料。
题目 JSON(`work/exam/*_questions.json`)不进池:官方答案是转写过的,还有 traps / uncertain 一类批注,
正文把整理稿当原话引用,要判找不到(实测有一处英文引语只在 JSON 的转述里)。
归一化只抹平排版差异(连字 ﬁ、全角 ASCII、大小写、空白、撇号与破折号的写法;双引号整个去掉,作者引用时
常省掉原文的内层引号)。不用通用的 NFKC:它会把 x² 折成 x2、ℝ 折成 R。其余照字面比,而且引语要在同一页
(或同一份转录稿、同一条页卡字段)里按整词出现:缩写拆开(They're → are)、can't 写成 cannot、标点改动、
截掉半个词(cannot → can)、跨页拼出来的句子都算不逐字。含公式的引语(\\( \\[ $ 反斜杠命令 _ ^,非 ASCII
数学符号、上下标、prime、ℝ 一类字母式符号)不做逐字比对,单列「人工核」:公式在 LaTeX、Unicode 与 PDF 文字层
之间没有可靠的逐字对应,0.39.10–0.39.11 两次放宽归一化各漏一类误引。找不到与含公式的都计入 exit 1。
**违规 = 发布前人工裁决点**:引语可能改写自源,人确认后要么修正文、要么在留档里说明出处。
行尾断词(源里 con-<换行>verges)接回成一词再比,同时保留带连字符的接法(two-<换行>stage 仍认 two-stage)。
英文笔记没有「」,引用本页别的小节也写成 the "标题" section:引号里正好是一个小节标题(在这次给的文件里找)就放行。
已知限制:跨页续写的原句判找不到;跨行、全角外引号、超过 400 字的
引语不抽取,不在核验范围内。
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lang import of_md  # noqa: E402
from note_sections import sections  # noqa: E402
from verify_html import read_transcript  # noqa: E402  同目录:逐字稿去 SRT 序号与时间轴

# 只审英文原句引用:≥ min-words 个英文词、字母占比高。中文引号强调、单词术语不在此列。
QUOTE_RE = re.compile(r'["“]([^"“”\n]{3,400}?)["”]')
FENCE_RE = re.compile(r"^\s*(```|~~~)")
# 含公式的引语:不做逐字比对,交人工核(LaTeX 标记;Unicode 数学字符见 has_formula)
FORMULA_RE = re.compile(r"\\[(\[]|\$|\\[A-Za-z]+|[_^]")
# 排版折叠只收两类:连字、全角 ASCII(含全角空格)。数学字符一律原样,公式检测也在折叠之后做(＄ 先变 $)
FOLD = str.maketrans({**{chr(c): chr(c - 0xFEE0) for c in range(0xFF01, 0xFF5F)}, "\u3000": " ", "ﬀ": "ff",
                      "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"})


def norm(text):
    """只抹平排版差异;缩写、公式、其余标点照字面比。prime(′ ″)是数学字符,不当撇号或引号;
    减号 − 与连字符只差排版(two−stage 与 two-stage),一并统一成 -。含这些字符的引语另由 has_formula 转人工。"""
    text = str(text).translate(FOLD).lower()
    text = re.sub(r"[\"“”„‟«»]", "", text)
    text = re.sub(r"[‘’‚‛]", "'", text)
    text = re.sub(r"[‐‑‒–—―−]", "-", text)
    return re.sub(r"\s+", " ", text).strip()


# 行尾断词:字母、连字符、换行(-layout 两侧可有空格)、字母。引语是单行抽取的,只有源文本会命中
BREAK = re.compile(r"(\w)[-‐‑][ \t]*\n[ \t]*(\w)")


def variants(text):
    """一段源文本的比对形态。有行尾断词时出两份:接成一词(con-\nverges → converges)与保留连字符
    (two-\nstage → two-stage);不接的话换行变空格,两种引语都比不上。
    ponytail: 同一段里两类断词并存时,跨两处的引语仍比不上;出现实例再逐处枚举。"""
    if not BREAK.search(text):
        return [norm(text)]
    return [norm(BREAK.sub(r"\1\2", text)), norm(BREAK.sub(r"\1-\2", text))]


def has_formula(quote):
    q = str(quote).translate(FOLD)
    return bool(FORMULA_RE.search(q)) or any(
        (unicodedata.category(c) == "Sm" and ord(c) > 0x7F) or c in "¹²³′″‴⁗"      # ≤ − ⇔ ∑ 等,上标,prime
        or 0x2070 <= ord(c) <= 0x209F or 0x2100 <= ord(c) <= 0x214F               # 上下标区、ℝ 一类字母式符号
        or 0x1D400 <= ord(c) <= 0x1D7FF for c in q)                               # 数学字母


def _wordch(c):
    return bool(c) and c.isalnum() and not "一" <= c <= "鿿"     # 中英文之间常不留空格,中文不算词内字符


def word_hit(q, seg):
    """q 在 seg 里按整词出现:q 首尾是字母数字时,紧邻的字不能还在同一个词里(防 cannot、can't 截成 can)。"""
    i = seg.find(q)
    while i >= 0:
        before, after = seg[max(0, i - 2):i], seg[i + len(q):i + len(q) + 2]
        inside_l = _wordch(before[-1:]) or (before[-1:] == "'" and _wordch(before[:1]))   # 撇号夹在字母间也算词内
        inside_r = _wordch(after[:1]) or (after[:1] == "'" and _wordch(after[1:2]))
        if not ((_wordch(q[:1]) and inside_l) or (_wordch(q[-1:]) and inside_r)):
            return True
        i = seg.find(q, i + 1)
    return False


def english_words(text):
    return re.findall(r"[A-Za-z][A-Za-z'-]*", text)


def is_english_quote(text, min_words):
    words = english_words(text)
    if len(words) < min_words:
        return False
    letters = sum(len(w) for w in words)
    alnum = len(re.sub(r"[^0-9A-Za-z一-鿿]", "", text))
    return alnum > 0 and letters / alnum >= 0.8


def body_quotes(md_text, min_words):
    """逐行抽引语;跳过代码围栏与 raw 透传行(`<` 开头,figure/svg 通道)。"""
    quotes, fenced = [], False
    for ln, line in enumerate(md_text.splitlines(), 1):
        if FENCE_RE.match(line):
            fenced = not fenced
            continue
        if fenced or line.lstrip().startswith("<"):
            continue
        for m in QUOTE_RE.finditer(line):
            if is_english_quote(m.group(1), min_words):
                quotes.append((ln, m.group(1)))
    return quotes


def source_pool(ingest_dirs):
    """原始层 + page card 文本字段,一页、一条字段各成一段(不拼接,免得跨页、跨字段拼出假原句)。"""
    parts = []
    for root in ingest_dirs:
        for path in sorted(glob.glob(os.path.join(root, "pages", "p*.txt"))):
            parts.append(open(path, encoding="utf-8").read())
        for path in sorted(glob.glob(os.path.join(root, "page-cards", "p*.json"))):
            try:
                card = json.loads(open(path, encoding="utf-8").read())
            except ValueError:
                continue
            parts += [str(c) for c in card.get("claims") or []]
            parts.append(str(card.get("inspection_note") or ""))
            for item in (card.get("semantic_review") or {}).get("items", []) or []:
                parts.append(str(item.get("verified") or ""))
    return [v for p in parts for v in variants(p) if v]


def pdf_text(path):
    """PDF 文字层;读不出就在 stderr 报一行、返回空串(池少了这份,出自它的引语会被判找不到)。"""
    try:
        r = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout
    except OSError:
        pass
    print(f"⚠ 读不出 PDF 文字层:{path}", file=sys.stderr)
    return ""


def source_set_pool(source_set, exam_map=None):
    """按源集合取池:返回 (已摄取源的 ingest 目录, 其余材料的原文列表, {别的单元的源 id: 文本段})。项目根 = 源集合所在目录。
    同项目根的其他 `*_source_set.json` 一并进池:正文会逐字引别的单元的讲者原话(课程 B U1 引 U2 的
    lecture-04 转录,旧池判找不到)。逐字核验问的是「源材料里有没有这句」,归属哪个单元只提示不判死。"""
    root = os.path.dirname(os.path.abspath(source_set))
    sets = [source_set] + [p for p in sorted(glob.glob(os.path.join(root, "*_source_set.json")))
                           if os.path.realpath(p) != os.path.realpath(source_set)]
    ingest, texts, other, seen = [], [], {}, set()
    for ss in sets:
        real = os.path.dirname(os.path.realpath(ss))     # 源集合里的相对 path 相对它真实所在的目录
        for s in json.load(open(ss, encoding="utf-8")).get("sources", []):
            if s.get("source_id") in seen:
                continue
            seen.add(s.get("source_id"))
            if ss == source_set:
                _add_source(s, root, real, ingest, texts)
            else:
                _add_source(s, root, real, i := [], t := [])
                other[s.get("source_id")] = segments(i, t)
    maps = [exam_map] if exam_map else sorted(glob.glob(os.path.join(root, "*_考点图谱.json")))
    for m in maps:
        for p in json.load(open(m, encoding="utf-8")).get("papers", []):
            for f in {p.get("file"), p.get("official_solution")} - {None, ""}:
                texts.append(pdf_text(os.path.join(root, f)))
    return ingest, texts, other


def _add_source(s, root, real, ingest, texts):
    """一条源进池:已摄取的取 ingest 目录,没摄取的 PDF 取文字层,转录稿读原文。"""
    d = os.path.join(root, "work", "ingest", str(s.get("source_id")))
    path = s.get("abs_path") or os.path.join(real, s.get("path", ""))
    if glob.glob(os.path.join(d, "pages", "p*.txt")):
        ingest.append(d)
    elif s.get("kind") == "pdf":
        texts.append(pdf_text(path))
    elif os.path.isfile(path):
        texts.append(read_transcript(path))
    else:
        print(f"⚠ 源集合里的 {s.get('source_id')} 找不到文件:{path}", file=sys.stderr)


def segments(ingest_dirs, texts):
    """PDF 文字层按换页符 \\f 分页;转录稿整份一段。"""
    return source_pool(ingest_dirs) + [v for t in texts for p in t.split("\f") for v in variants(p) if v]


def check(md_paths, ingest_dirs, min_words, texts=(), other=None):
    if missing := [p for p in md_paths if not os.path.isfile(p)]:
        print(f"⛔ 输入 Markdown 不存在:{', '.join(map(str, missing))}", file=sys.stderr)
        return 2
    pool, other = segments(ingest_dirs, texts), other or {}
    if not pool and not any(other.values()):
        print("⛔ 比对池为空 —— --ingest 目录里没有 pages/*.txt、源集合里也读不出文字,路径给错了?",
              file=sys.stderr)
        return 2
    violations, formulas, total = [], [], 0
    notes = [(mp, open(mp, encoding="utf-8").read()) for mp in md_paths]
    titles = {norm(s["title"]) for mp, text in notes if of_md(mp, text) == "en" for s in sections(text) if s["title"]}
    for mp, text in notes:
        for ln, quote in body_quotes(text, min_words):
            if norm(quote) in titles:
                continue
            total += 1
            where = f"{mp}:{ln}: \"{quote}\""
            if has_formula(quote):
                formulas.append(where)
            elif any(word_hit(norm(quote), seg) for seg in pool):
                continue
            elif sids := [sid for sid, segs in other.items() if any(word_hit(norm(quote), seg) for seg in segs)]:
                print(f"→ 命中在别的单元的源 {'、'.join(sids)}:{where}")
            else:
                violations.append(where)
    for v in violations:
        print(f"✗ 源材料里找不到:{v}")
    for v in formulas:
        print(f"◇ 含公式,不做逐字比对,人工核:{v}")
    bad = len(violations) + len(formulas)
    print(f"quote check {'✅' if not bad else '⛔'} {total - bad}/{total} 条引语命中源池"
          f"({len(violations)} 条找不到、{len(formulas)} 条含公式,待人工裁决)")
    return 1 if bad else 0


def selftest():
    # 标定用例(自造):池里是原句,正文引的是加强版 → 必须抓
    pool_src = 'May need to „rotate” the chart: R′ = R − RS'
    pool = norm(pool_src)                                     # 断言用整串包含;check() 另按整词、按段比
    assert norm("might have to rotate") not in pool          # 误引 → 抓
    assert norm("need to rotate the chart") in pool         # 忠实引用(省掉内层引号) → 放行
    md = ('好句 "need to rotate the chart" 一条\n'
          '坏句 "might have to rotate" 一条\n'
          '术语 "PCA" 太短不审\n'
          '中文引号「居中」不审\n'
          '```\n代码里的 "quoted english words here" 不审\n```\n'
          '<figure> 里的 "raw channel english words" 不审\n')
    got = body_quotes(md, 3)
    assert [q for _, q in got] == ["need to rotate the chart", "might have to rotate"], got
    assert is_english_quote("three english words", 3)
    assert not is_english_quote("两个 english words 夹中文太多 里面 字母 占比 不够", 3)
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "pages"))
        open(os.path.join(d, "pages", "p0001.txt"), "w", encoding="utf-8").write(pool_src)
        mp = os.path.join(d, "note.md")
        open(mp, "w", encoding="utf-8").write(md)
        assert check([mp], [d], 3) == 1                      # 有误引 → exit 1
        open(mp, "w", encoding="utf-8").write('只有 "need to rotate the chart"\n')
        assert check([mp], [d], 3) == 0
        assert check([mp], [os.path.join(d, "nonexistent")], 3) == 2   # 空池 fail-loud
        assert check([os.path.join(d, "no-such.md")], [d], 3) == 2     # 输入不存在:一行错、rc=2,不 traceback
        # 行尾断词:接成一词与保留连字符两种都认;行内连字符不动
        open(os.path.join(d, "pages", "p0002.txt"), "w", encoding="utf-8").write(
            "the algorithm con-\nverges quickly\na two-\n  stage method\nwell-known result")
        for good in ("the algorithm converges quickly", "a two-stage method", "well-known result"):
            open(mp, "w", encoding="utf-8").write(f'引 "{good}"\n')
            assert check([mp], [d], 3) == 0, good
        # 已知边界:两种接法都在池里,把 two-stage 误写成 twostage 也会命中;为了不漏认 converges 接受这一点
        open(mp, "w", encoding="utf-8").write('引 "a twostage method"\n')
        assert check([mp], [d], 3) == 0
    print("selftest ✅")
    return 0


def main():
    ap = argparse.ArgumentParser(description="正文英文引语 × 源材料池 反向核验")
    ap.add_argument("markdown", nargs="*", help="section 或整册 Markdown 文件")
    ap.add_argument("--ingest", action="append", default=[],
                    help="源摄取目录(含 pages/ 与 page-cards/),可重复")
    ap.add_argument("--source-set", help="按源集合取池(<项目根>/<unit>_source_set.json);"
                                         "项目根有考点图谱时另加真题与官方解答 PDF")
    ap.add_argument("--exam-map", help="考点图谱 JSON;默认 <项目根>/*_考点图谱.json")
    ap.add_argument("--min-words", type=int, default=3,
                    help="英文词数下限(默认 3),更短的引用不审")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.markdown or not (args.ingest or args.source_set):
        ap.error("需要至少一个 Markdown 文件,外加 --ingest 目录或 --source-set")
    ingest, texts, other = list(args.ingest), [], {}
    if args.source_set:
        more, texts, other = source_set_pool(args.source_set, args.exam_map)
        ingest += more
    return check(args.markdown, ingest, args.min_words, texts, other)


if __name__ == "__main__":
    sys.exit(main())
