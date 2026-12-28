#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""语义解析闸组：拿 raw 文本层当独立证人，逐页给 parsed 层挑毛病。

存在理由（`references/pdf-parser-evaluation.md` 2026-08-26 晋升门评估）：MinerU 的
21 页 gold 里 57% 含 fatal 错误，**但错误形态多数可机械检出**。所以它不能无闸做唯一
parsed 来源，配上闸组才允许晋升。闸是「这页 parsed 不可信，送 Vision 复核」，
不是「这页错了」—— 它只增加核验义务，从不删除任何东西。

四闸（判据与实测见 references/pdf-parser-evaluation.md）：
  frame-gap        raw 有 frame 左下标、parsed 没保住同样多 —— 扫描面**含 text 块内联数学**
  charset-anomaly  parsed 出现 U+FFFD 或非拉丁/希腊的怪异字母（乱码、异文字冒充数学符号）
  repetition-loop  同一 token 连续复读，或字面递增枚举 —— 幻觉的典型形态
  mass-deficit     raw 与 parsed 的高信号数学字符逐页对账，parsed 欠账即报警

**闸不是全覆盖**：矩阵行堆叠与符号粘连两轴没有独立机械信号，靠 Gate C
（`formula_review_policy=gate-and-dense` 的公式密度仲裁）兜底。

用法:
    semantic_gates.py <ingest-dir>            # 重跑闸，写 semantic_gates.json
    semantic_gates.py --selftest
"""
import argparse
import collections
import hashlib
import json
import os
import re
import sys
import unicodedata

SCHEMA_VERSION = 1
GATE_REASONS = ("frame-gap", "charset-anomaly", "repetition-loop", "mass-deficit")

# ---- frame 闸 ---------------------------------------------------------------
# frame 记号的判据是**签名**不是字母表:frame 字母 F + 紧跟的符号 + 该符号自己的下标以 F 开头
#   {}_{A} r_{AB} → raw 里是 "A r AB";{}_{W} θ_{WP} → "W θWP"
# 只按「大写字母后跟符号」判会把句首的大写冠词、MATLAB 的 `D_grid` 一类变量名全吃进来
# (2026-08-26 实测:松判据在 9 个 ok 页上误伤 3 页;加上尾部回指后误伤 0)。
_FRAME_RE = re.compile(r'(?<![A-Za-z0-9])([A-Z])[\s_{}]*([A-Za-z@])[\s_{},]*\1(?![a-z])')
# LaTeX 字形包装:只是换字体,里面的字母才是内容,拆掉才能和 raw 对齐
_WRAPPER_RE = re.compile(
    r'\\(?:math(?:cal|bf|rm|it|sf|bb)|vec|dot|ddot|hat|tilde|bar|pmb|boldsymbol|'
    r'widetilde|widehat|text|operatorname)\s*')
_CMD_RE = re.compile(r'\\[a-zA-Z]+')
_NON_ASCII_RE = re.compile(r'[^\x00-\x7f]')
_IMG_RE = re.compile(r'!\[[^\]]*\]\([^)]*\)')

# ---- raw 侧净化 -------------------------------------------------------------
# `<latexit sha1_base64="AAAC...">…</latexit>` 是 LaTeX-in-SVG 工作流塞进文本层的元数据,
# 页面上看不见它。base64 载荷会同时喂坏两个闸:padding 的 `=` 冒充数学等号(exnotes 源里
# 86% 的 raw `=` 来自 blob),`AAAC…` 的大写连跑被 _FRAME_RE 读成 frame 前缀 `AA`。
# 2026-08-26 U2 实测:不剥离时 exnotes 源 4/4 页假报 frame-gap + mass-deficit,
# 真信号被淹没;剥离后与同批干净源同一量级。raw 是闸的**证人**,证人得先说人话。
_LATEXIT_RE = re.compile(r'<latexit\b[^>]*>.*?</latexit>', re.S | re.I)

# ---- 复读闸 -----------------------------------------------------------------
_TOKEN_RE = re.compile(r'\\[a-zA-Z]+|\$\$|[A-Za-z]+|\d+|[^\s\\A-Za-z0-9]')

# ---- 质量守恒闸(Gate B) -----------------------------------------------------
# **不含数字**:数字在 raw 里噪声极大(页码、坐标、代码行号),实测会在正常页上假报
# (U2-ex-2b p.3:raw 98 个数字 / parsed 48 个,页本身完全正确)。
_MASS_CLASSES = {
    "equals": re.compile(r'='),
    "plusminus": re.compile(r'[±∓]'),
    "greek": re.compile(r'[\u0370-\u03ff]'),
    "bigops": re.compile(r'[∑∏∫√∂∇]'),
}
_GREEK_CMD_RE = re.compile(
    r'\\(?:alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|vartheta|iota|kappa|'
    r'lambda|mu|nu|xi|pi|rho|sigma|tau|upsilon|phi|varphi|chi|psi|omega|'
    r'Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Upsilon|Phi|Psi|Omega)\b')
_BIGOP_CMD_RE = re.compile(r'\\(?:sum|prod|int|sqrt|partial|nabla)\b')
_PM_CMD_RE = re.compile(r'\\(?:pm|mp)\b')

DEFAULTS = {
    # 复读:gold 实测正常页最高 5 连(S3-p35 的 'c'),幻觉页 101 连 —— 8 是宽松的分界
    "repeat_tokens": 8,
    # 字面递增枚举:正常页最高 4(章节号),幻觉页 99
    "enum_run": 10,
    # 质量守恒:raw 该类字符 ≥6 且 parsed 不足其一半才报 —— 宁可漏不可吵
    "mass_min": 6,
    "mass_ratio": 0.5,
}


def strip_text_layer_noise(raw):
    """PDF 文本层里的非内容噪声。闸组与 parse_pdf 的质量信号共用这一份定义。"""
    return _LATEXIT_RE.sub(' ', raw or "")


def _skeleton(latex):
    """LaTeX → 字母骨架，让 parsed 与 raw 可比。

    字形包装拆掉保留字母；其余命令(\\omega 之类)压成单个 ``@`` —— 它仍算一个符号，
    但永远不会被当成 frame 字母。
    """
    text = _WRAPPER_RE.sub(' ', latex or '')
    text = _CMD_RE.sub('@', text)
    text = re.sub(r'[{}$\\^,]', ' ', text)
    return re.sub(r'\s+', ' ', text)


def _frame_pairs(text):
    return collections.Counter(_FRAME_RE.findall(text or ""))


def gate_frame(raw, parsed):
    """raw 保有而 parsed 没保住的 (frame 字母, 符号) 对。"""
    # raw 侧的希腊字母压成 @，与 parsed 侧 \omega→@ 对齐
    want = _frame_pairs(_NON_ASCII_RE.sub('@', raw or ""))
    got = _frame_pairs(_skeleton(parsed))
    deficit = {"%s%s" % k: v - got.get(k, 0) for k, v in want.items() if v > got.get(k, 0)}
    if not deficit:
        return None
    return {"reason": "frame-gap", "detail": deficit,
            "note": "raw 有 %d 个 frame 前缀 parsed 没保住" % sum(deficit.values())}


def gate_charset(parsed):
    """U+FFFD 与「不该出现在本材料里的字母」。

    埃塞俄比亚文冒充导数点这类错误就长这样：是合法 Unicode 字母，只是没有任何理由
    出现在英文 + 希腊 + 数学字母的材料里。
    """
    bad = collections.Counter()
    for ch in parsed or "":
        code = ord(ch)
        if ch == "\ufffd":
            bad[ch] += 1
            continue
        # ASCII/Latin-1/拉丁扩展/IPA/修饰符/组合符/希腊 + 音标扩展(ᵀ)/拉丁附加(ẋ):正常。
        # 别放宽成 `< 0x2000`:那会把埃塞俄比亚文(ሶ U+1236)、僧伽罗文整段放行
        if code < 0x400 or 0x1d00 <= code <= 0x1eff:
            continue
        if 0x4e00 <= code <= 0x9fff or 0x3040 <= code <= 0x30ff:      # CJK/假名:正常
            continue
        if 0x1d400 <= code <= 0x1d7ff or 0x2100 <= code <= 0x214f:    # 数学字母:正常
            continue
        if unicodedata.category(ch).startswith("L"):
            bad[ch] += 1
    if not bad:
        return None
    return {"reason": "charset-anomaly",
            "detail": {"U+%04X" % ord(c): n for c, n in bad.most_common(10)},
            "note": "parsed 出现 %d 个异常字符" % sum(bad.values())}


def gate_repetition(parsed, cfg):
    tokens = _TOKEN_RE.findall(parsed or "")
    best, best_token, run = 1, None, 1
    for i in range(1, len(tokens)):
        if tokens[i] == tokens[i - 1]:
            run += 1
            if run > best:
                best, best_token = run, tokens[i]
        else:
            run = 1
    numbers = [int(x) for x in re.findall(r'(?<![\w.])\d{1,4}(?![\w.])', parsed or "")]
    enum, enum_run = 1, 1
    for i in range(1, len(numbers)):
        enum_run = enum_run + 1 if numbers[i] == numbers[i - 1] + 1 else 1
        enum = max(enum, enum_run)
    hits = {}
    if best >= cfg["repeat_tokens"]:
        hits["repeated_token"] = [best_token, best]
    if enum >= cfg["enum_run"]:
        hits["increasing_enumeration"] = enum
    if not hits:
        return None
    return {"reason": "repetition-loop", "detail": hits,
            "note": "parsed 出现复读/枚举幻觉"}


def _mass(text, latex):
    if latex:
        text = _GREEK_CMD_RE.sub('α', text or "")
        text = _BIGOP_CMD_RE.sub('∑', text)
        text = _PM_CMD_RE.sub('±', text)
    return {name: len(rx.findall(text or "")) for name, rx in _MASS_CLASSES.items()}


def gate_mass(raw, parsed, cfg):
    """高信号数学字符的逐页对账：raw 有、parsed 大幅缺失 = 有东西掉进图片通道了。"""
    want, got = _mass(raw, False), _mass(parsed, True)
    deficit = {k: [want[k], got[k]] for k in _MASS_CLASSES
               if want[k] >= cfg["mass_min"] and got[k] < want[k] * cfg["mass_ratio"]}
    if not deficit:
        return None
    return {"reason": "mass-deficit", "detail": deficit,
            "note": "parsed 的高信号数学字符相对 raw 欠账"}


def gate_page(raw, parsed, cfg=None):
    """一页的全部闸命中；parsed 传 semantic markdown（worker 看见的那一面）。"""
    cfg = dict(DEFAULTS, **(cfg or {}))
    raw = strip_text_layer_noise(raw)            # 文本层里的 base64 元数据,页面上并不存在
    parsed = _IMG_RE.sub(' ', parsed or "")      # 图片链接是哈希文件名,对闸是纯噪声
    findings = [gate_frame(raw, parsed), gate_charset(parsed),
                gate_repetition(parsed, cfg), gate_mass(raw, parsed, cfg)]
    return [f for f in findings if f]


def run_gates(out_dir, page_rows, cfg=None):
    """逐页跑闸，返回收据。page_rows: [{page, text, semantic_markdown}, ...]"""
    cfg = dict(DEFAULTS, **(cfg or {}))
    pages, counts = [], collections.Counter()
    for row in page_rows:
        page = row["page"]
        raw = _read(os.path.join(out_dir, row.get("text") or ""))
        parsed = _read(os.path.join(out_dir, row.get("semantic_markdown") or ""))
        findings = gate_page(raw, parsed, cfg)
        for f in findings:
            counts[f["reason"]] += 1
        if findings:
            pages.append({"page": page, "reasons": [f["reason"] for f in findings],
                          "findings": findings})
    return {"schema_version": SCHEMA_VERSION, "generated_by": "semantic_gates.py",
            "config": cfg, "gates": list(GATE_REASONS),
            "pages_scanned": len(page_rows), "pages_flagged": len(pages),
            "hits_by_gate": {g: counts.get(g, 0) for g in GATE_REASONS},
            "per_page": pages}


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def receipt_reasons(receipt):
    """收据 → {page: [reason, ...]}，供 detail_candidates 合并。"""
    return {row["page"]: sorted(set(row["reasons"]))
            for row in (receipt or {}).get("per_page") or []}


def write_receipt(out_dir, receipt):
    path = os.path.join(out_dir, "semantic_gates.json")
    blob = json.dumps(receipt, ensure_ascii=False, indent=2) + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(blob)
    return "semantic_gates.json", hashlib.sha256(blob.encode()).hexdigest()


def selftest():
    # frame 闸:真 frame 记号丢了要报,普通英文/MATLAB 标识符不许报
    assert gate_frame("W θWP = 5a", "\\mathbf {\\theta} _ {\\mathcal {WP}}")["reason"] == "frame-gap"
    assert gate_frame("W θWP", "\\mathcal {W} \\mathbf {\\theta} _ {\\mathcal {WP}}") is None
    for benign in ("B stands for a set of", "D grid = zeros(2,2)",
                   "D f grid = [1 2; 3 4]", "A commonly used method"):
        assert gate_frame(benign, "") is None, benign
    # 扫描面必须含 text 块内联数学(实测踩过):行内 $…$ 里的 frame 同样算保有
    assert gate_frame("A r AB", "prose with $\\mathcal {A} \\mathbf {r} _ {A B}$ inline") is None
    assert gate_charset("x = \ufffd + 1")["reason"] == "charset-anomaly"
    assert gate_charset("ω = 2πf, 中文正常, 𝐀𝐁")is None
    # 异文字冒充导数点,同页没有 U+FFFD 也必须报(pymupdf quiz-S5-p5 实测漏检)
    assert gate_charset("xሶ = f(x)")["detail"] == {"U+1236": 1}
    assert gate_charset("Aᵀ ẋ é ñ θ̂") is None
    cfg = dict(DEFAULTS)
    assert gate_repetition("- " * 60, cfg)["reason"] == "repetition-loop"
    assert gate_repetition(" ".join(str(i) for i in range(1, 40)), cfg)["reason"] == "repetition-loop"
    assert gate_repetition("normal prose with some $x$ and $y$ symbols", cfg) is None
    assert gate_mass("= = = = = = = =", "no math here", cfg)["reason"] == "mass-deficit"
    assert gate_mass("= = = = = = = =", "= = = = = = = =", cfg) is None
    # 数字不参与质量守恒(raw 里噪声太大,实测会在正确页上假报)
    assert "digit" not in _MASS_CLASSES and gate_mass("1 2 3 4 5 6 7 8 9", "1 2", cfg) is None
    assert gate_page("plain prose", "plain prose") == []
    # raw 里的 <latexit> base64 元数据不是证据:padding `=` 与 `AAAC…` 不许喂闸
    blob = ('- compute the output <latexit sha1_base64="AbA0==">' + 'AbA0' * 12 + '=' * 8 + '</latexit> value')
    assert gate_page(blob, "- compute the output value") == [], "latexit blob 不该触发任何闸"
    # 净化后只剩可见正文:parse_pdf 的 semantic-size-disagreement 也吃这一份
    assert strip_text_layer_noise(blob).split() == "- compute the output value".split()
    r = run_gates("/nonexistent", [{"page": 1, "text": "a", "semantic_markdown": "b"}])
    assert r["pages_scanned"] == 1 and r["pages_flagged"] == 0
    assert receipt_reasons({"per_page": [{"page": 3, "reasons": ["frame-gap"]}]}) == {3: ["frame-gap"]}
    assert set(GATE_REASONS) == {"frame-gap", "charset-anomaly", "repetition-loop", "mass-deficit"}
    print("selftest ✅")
    return 0


def main():
    ap = argparse.ArgumentParser(description="语义解析闸组")
    ap.add_argument("ingest_dir", nargs="?")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.ingest_dir:
        ap.error("需要 ingest 目录")
    manifest = json.load(open(os.path.join(args.ingest_dir, "source_manifest.json"),
                              encoding="utf-8"))
    receipt = run_gates(args.ingest_dir, manifest.get("page_index") or [])
    rel, digest = write_receipt(args.ingest_dir, receipt)
    print("闸组 ✅ %d/%d 页命中 · %s" % (receipt["pages_flagged"], receipt["pages_scanned"],
                                    receipt["hits_by_gate"]))
    print("  → %s/%s (sha256 %s)" % (args.ingest_dir, rel, digest[:12]))
    for row in receipt["per_page"]:
        print("    p%d:%s" % (row["page"], ",".join(row["reasons"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
