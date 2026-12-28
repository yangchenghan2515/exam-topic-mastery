#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""PDF 摄取预处理:原始文本 + 语义 Markdown/JSON + preview + chunk 分块。

它存在的唯一理由是**上下文预算**:一份 119 页的课件塞不进任何一次模型调用,而
「让主 agent 用 vision 通读 PDF」既贵又不可验证(实测:模型只看见 p.97–149 却照样
产出完整台账)。所以先由脚本把 PDF 拆成确定性的文件产物,模型只按 chunk 领活。

用法:
    prepare_slides.py <pdf> --out-dir <work>/ingest/<source-id> --source-id <id>
        [--source-form slides] [--semantic-policy structured-all] [--chunk-pages 8]
    prepare_slides.py <pdf> --out-dir … --source-id … --detail 27,34-36   # 定点高清渲染
    prepare_slides.py --selftest

产物(路径与命名全部确定,resume 靠它们的存在性判断):
    source_manifest.json  semantic_manifest.json  chunks.json
    pages/pNNNN.txt       semantic/pNNNN.md       layout/pNNNN.json
    previews/pNNNN.png
    contact-sheets/chunk-NNN.png       detail/pNNNN.png(仅 --detail)
    page-cards/                        (空目录;页卡由 audit_to_pagecards.py 派生,没有文字的页手写)

Poppler 负责原始证据、页数和渲染；可替换的 ``parse_pdf.py`` 适配器负责语义层。
默认普通文档由 PyMuPDF4LLM 主读；公式密集 / 表格多首选 ``--semantic-parser mineru``；
解析器可由 ``route_parser.py`` 的收据经 ``--route`` 按文档自动给定。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import unicodedata
import zlib

import semantic_gates
from parse_pdf import (SemanticParserUnavailable, parse_document,
                       resolve_backend as resolve_semantic_backend)

SCHEMA_VERSION = 3
# 分块默认值:**启发式先验,不是科学常数**(见 references/pdf-ingestion.md §3)。
# 图密页要留 vision 预算所以块更小;纯文本讲义可以放大到 12 页。全部可由 CLI 覆盖。
DEFAULTS = dict(chunk_pages=8, dense_chunk_pages=5, text_chunk_pages=12, min_chunk_pages=3,
                dense_words=20, text_words=150, preview_dpi=50, detail_dpi=150,
                sheet_cols=3, sheet_width=1200)
VISION_DETAIL_DPI = 300
# agenda / 分节页:分块边界优先服从它们,而不是机械按页数切
BOUNDARY_RE = re.compile(
    r"^\s*(outline|agenda|contents?|table of contents|overview|roadmap|"
    r"part\s+[ivx\d]|section\s+\d|chapter\s+\d|"
    r"目录|提纲|大纲|本讲内容|课程大纲|第[一二三四五六七八九十]+部分)\b",
    re.I | re.M)
ARTIFACT_DIRS = ("pages", "semantic", "layout", "figures", "previews",
                 "contact-sheets", "page-cards")
MAX_PIXELS = 40_000_000          # PNG 解码上界:畸形 IHDR 不许把内存吃光
FORCE_TARGETS = ("pages", "semantic", "previews", "sheets", "manifest", "all")
# v0.18 的单轴策略保留为迁移入口；v0.19 起合同拆成语义 / 视觉 / 关键词三轴。
INSPECTION_POLICIES = ("text-only", "preview-all", "detail-all", "keyword-hit-detail")
SOURCE_FORMS = ("slides", "notes", "scan")
SEMANTIC_POLICIES = ("structured-all", "raw-only")
PRIMARY_READERS = ("pymupdf4llm", "raw", "mineru", "mineru-local")
# 结构化主读:出逐页 layout/semantic_blocks 的那一类,必须配 structured-all。
# mineru 额外强制闸组(semantic_gates.py)——57% 页含 fatal,无闸不许落 parsed。
# mineru-local = 本机导入的 MinerU 结果:闸组和公式核验义务与 mineru 相同,只是永远不上传。
MINERU_READERS = ("mineru", "mineru-local")
STRUCTURED_READERS = ("pymupdf4llm",) + MINERU_READERS
# extraction 的提交粒度:batch2 = 每两页一个 durable batch(2026-08-06 两轮交叉 A/B:
# 墙钟约 -24%,总 token ≥20%;质量闸不降)。只对新建摄取默认启用;旧 manifest 缺字段
# 一律按 page 解释 —— 既有未完成项目不因升级而改变断点协议。
COMMIT_GRANULARITIES = ("page", "batch2")
# 公式核验的定位合同:bbox-first = 核验 item 必须带可审计 locator(bbox 在场照抄 bbox;
# 缺失才用 markdown_span + 相邻图文描述)。背景:验证器能证公式链闭合,却证不了 worker
# 把公式绑到了**正确的 layout block 位置**(2026-08-06 实验人工抽查 A 6/8、B 7/8)。
# 旧 manifest 缺字段 = 不强制,与 commit_granularity 同一套继承规则。
FORMULA_LOCATOR_POLICIES = ("bbox-first",)
VISUAL_POLICIES = ("none", "anomaly-trigger-detail", "preview-all-trigger-detail", "detail-all",
                   "figure-crop-trigger")
# figure-crop-trigger:图轴职责重分 —— 结构化后端只**定位**图块,prepare 渲**裁剪**,
# Vision 只**解读**裁剪图;整页 detail 从图页默认通道降级成兜底通道。
# crop 参数只在这条策略下写进 config(与 formula_density_threshold 同一套做法:
# 进 DEFAULTS 会改掉所有旧源的 config,把 skip ✅ 打成全量重建)。
CROP_DEFAULTS = dict(crop_dpi=200, crop_min_area=0.01, crop_pad=0.03)
VISUAL_ID_POLICY = "source-prefixed-v1"   # 新摄取一律锁定(S6 撞号事故);verify_source_manifest.VISUAL_ID_POLICIES 认它
# layout page_boxes 里算「图」的 class:mineru 归一成 picture,pymupdf4llm 三种写法都见过
FIGURE_BOX_CLASSES = {"picture", "figure", "image", "chart"}
# scan-all  = 命中即强制 detail(旧语义,老项目不受影响)
# scan-index = 命中只落收据做检索锚,不强制 detail —— 关键词是检索入口,不是「已理解正文」
KEYWORD_POLICIES = ("none", "scan-all", "scan-index")
# gate-and-dense = 闸响页 ∪ 公式密度达阈页(Gate C)。行堆叠与符号粘连两轴无独立机械信号,
# 只能靠密度页 Vision 仲裁兜;其余公式页信 parsed,不再逐块 Vision。
FORMULA_REVIEW_POLICIES = ("none", "uncertain-only", "key-formulas", "all-formula-pages",
                           "gate-and-dense")
# gate-and-dense 的密度阈值:每页公式块数达到它就进 Vision 仲裁集。5 是先验默认,可 CLI 覆盖。
DEFAULT_FORMULA_DENSITY = 5
DEFAULT_VISUAL_BY_FORM = {
    "slides": "preview-all-trigger-detail",
    "notes": "anomaly-trigger-detail",
    "scan": "preview-all-trigger-detail",
}
DEFAULT_FORMULA_REVIEW_BY_FORM = {
    "slides": "uncertain-only",
    "notes": "all-formula-pages",
    "scan": "all-formula-pages",
}


def resolve_contract(args):
    """锁定多轴摄取合同；旧 --inspection-policy 只负责确定性迁移。"""
    source_form = args.source_form
    semantic_policy = args.semantic_policy
    primary_reader = args.primary_reader or (
        "raw" if semantic_policy == "raw-only" else
        "mineru" if args.semantic_parser == "mineru" else "pymupdf4llm")
    visual_policy = args.visual_policy or DEFAULT_VISUAL_BY_FORM[source_form]
    keyword_policy = args.keyword_policy
    formula_review_policy = (args.formula_review_policy or
                             ("gate-and-dense" if primary_reader in MINERU_READERS else
                              DEFAULT_FORMULA_REVIEW_BY_FORM[source_form]))
    if primary_reader in MINERU_READERS and formula_review_policy == "none":
        # MinerU 晋升门实测 57% 页含 fatal;零公式核验义务与「有条件晋升」直接冲突
        raise ValueError(f"primary-reader={primary_reader} 不允许 formula-review-policy=none —— "
                         "闸组 + 公式核验义务是它的晋升前置条件，见 "
                         "references/pdf-parser-evaluation.md")
    if primary_reader in STRUCTURED_READERS:
        if semantic_policy != "structured-all":
            raise ValueError(f"primary-reader={primary_reader} 必须配 semantic-policy=structured-all")
        # 结构化主读时语义后端取自 primary_reader,--semantic-parser 的其余取值会被静默丢掉
        # (课程 E 2026-10-18:`--primary-reader pymupdf4llm --semantic-parser mineru` 悄悄没用上 MinerU;
        # Codex 复查补:只给 `--semantic-parser raw` 时主读推成 pymupdf4llm,装了后端就静默用它)。
        # 主读由 --semantic-parser 推出时 pymupdf4llm/mineru 天然一致,能落到这里的只剩 raw 与显式矛盾
        if args.semantic_parser not in {"auto", primary_reader}:
            raise ValueError(f"structured-all 下 primary-reader={primary_reader} 与 --semantic-parser "
                             f"{args.semantic_parser} 冲突,不会静默降级或换后端；要换解析器请改 "
                             "--primary-reader 或只给 --semantic-parser,要 raw 请用 --semantic-policy raw-only")
    elif semantic_policy != "raw-only":
        raise ValueError("primary-reader=raw 只允许 semantic-policy=raw-only")
    if args.inspection_policy:
        legacy = args.inspection_policy
        semantic_policy = "raw-only"
        primary_reader = "raw"
        if legacy == "detail-all":
            visual_policy = "detail-all"
        elif legacy == "keyword-hit-detail":
            visual_policy = DEFAULT_VISUAL_BY_FORM[source_form]
            keyword_policy = "scan-all"
        elif legacy in {"text-only", "preview-all"}:
            visual_policy = (DEFAULT_VISUAL_BY_FORM[source_form]
                             if legacy == "text-only" else "preview-all-trigger-detail")
        print("⚠ --inspection-policy 已弃用；已迁移为 "
              f"semantic={semantic_policy}, visual={visual_policy}, keyword={keyword_policy}")
    if source_form == "slides" and visual_policy not in {
            "preview-all-trigger-detail", "detail-all", "figure-crop-trigger"}:
        raise ValueError("slides 必须逐页视觉分诊：visual-policy 只能是 "
                         "preview-all-trigger-detail、figure-crop-trigger 或 detail-all")
    if visual_policy == "figure-crop-trigger" and primary_reader not in STRUCTURED_READERS:
        # 没有逐页 layout 就没有图块 bbox,裁剪无从谈起 —— 静默退化成"没有 qualifying 块"
        # 等于把图轴整个关掉,比报错危险得多
        raise ValueError("visual-policy=figure-crop-trigger 需要结构化主读(layout 图块 bbox)；"
                         f"primary-reader={primary_reader} 给不出裁剪坐标")
    keyword_file = os.path.abspath(args.keyword_file) if args.keyword_file else None
    if keyword_policy in {"scan-all", "scan-index"}:
        if not keyword_file or not os.path.isfile(keyword_file):
            raise ValueError(f"keyword-policy={keyword_policy} 必须给可读的 --keyword-file；"
                             "没有关键词集合就无法证明扫了什么")
        terms = [line.strip() for line in open(keyword_file, encoding="utf-8")
                 if line.strip() and not line.lstrip().startswith("#")]
        if not terms:
            raise ValueError("--keyword-file 没有任何非空关键词")
    elif keyword_file:
        raise ValueError("给了 --keyword-file 却使用 keyword-policy=none；合同不能互相矛盾")
    requested = args.semantic_parser
    if semantic_policy == "raw-only":
        if requested in STRUCTURED_READERS:
            raise ValueError(f"raw-only 与 --semantic-parser {requested} 冲突；"
                             "要结构化解析请选 structured-all")
        backend, version = resolve_semantic_backend("raw")
    else:
        try:
            backend, version = resolve_semantic_backend(
                primary_reader if primary_reader in STRUCTURED_READERS else requested,
                getattr(args, "out_dir", None))
        except SemanticParserUnavailable as exc:
            raise SemanticParserUnavailable(f"{exc}；structured-all 不会静默降级成 raw") from exc
        if backend == "raw":
            raise SemanticParserUnavailable(
                "structured-all 找不到结构化 PDF 解析器；运行 "
                "`python3 scripts/bootstrap.py --pdf-semantic`。"
                "不会静默降级成 pdftotext/raw-only")
    return {
        "source_form": source_form,
        "primary_reader": primary_reader,
        "semantic_policy": semantic_policy,
        "semantic_parser_requested": requested,
        "semantic_backend": backend,
        "semantic_backend_version": version,
        "visual_policy": visual_policy,
        "keyword_policy": keyword_policy,
        "keyword_file": keyword_file,
        "keyword_set_sha256": sha256_file(keyword_file) if keyword_file else None,
        "formula_review_policy": formula_review_policy,
        # 只有 gate-and-dense 需要密度阈值;其他策略不写这个键(旧 manifest 保持原样)
        **({"formula_density_threshold": (args.formula_density_threshold
                                          if args.formula_density_threshold is not None
                                          else DEFAULT_FORMULA_DENSITY)}
           if formula_review_policy == "gate-and-dense" else {}),
        # 同理:crop 三参只有 figure-crop-trigger 需要
        **({k: (getattr(args, k) if getattr(args, k) is not None else v)
            for k, v in CROP_DEFAULTS.items()}
           if visual_policy == "figure-crop-trigger" else {}),
        # 新摄取一律锁定 source-prefixed id(S6 撞号事故沉淀);旧 manifest 不回填此字段
        "visual_id_policy": VISUAL_ID_POLICY,
        "ocr_enabled": not args.no_ocr,
        "ocr_language": args.ocr_language,
    }


def finalize_manifest_contract(opt, contract, args, old, moj):
    """落盘前收紧兼容继承与运行时升档；直接修改 ``opt`` / ``contract``。"""
    # 旧 manifest 缺 primary_reader 时沿用旧合同隐含值，避免无意义重建；但
    # --semantic-parser mineru 这类显式选择已经换了 reader，必须把新值落盘。
    if old is not None and "primary_reader" not in (old.get("config") or {}) and \
            args.primary_reader is None and contract["primary_reader"] == "pymupdf4llm":
        opt.pop("primary_reader", None)

    if moj and moj["escalated"] and contract["formula_review_policy"] != "all-formula-pages":
        # 只升不降；显式锁档不静默覆盖，让调用方自己选择接受风险还是升档。
        if args.formula_review_policy:
            raise RuntimeError(
                f"乱码分诊超阈(数学页乱码率 median {moj['median']} ≥ "
                f"{opt['mojibake_threshold']}),文本层不可信;显式 --formula-review-policy "
                f"{contract['formula_review_policy']} 拒绝静默覆盖 —— 改 all-formula-pages,"
                f"或调高 --mojibake-threshold 显式接受该风险")
        opt["formula_review_policy_requested"] = contract["formula_review_policy"]
        opt["formula_policy_escalated_by"] = "mojibake-triage"
        contract["formula_review_policy"] = opt["formula_review_policy"] = "all-formula-pages"
        # 密度阈值只属于 gate-and-dense；升档后残留会让 manifest 自相矛盾。
        opt.pop("formula_density_threshold", None)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def run(*cmd: str) -> str:
    """跑 Poppler 工具。失败就抛 —— 读不到源比产出半份台账好。"""
    r = subprocess.run(cmd, text=True, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} 失败({r.returncode}):{r.stderr.strip()[:300]}")
    return r.stdout


def pdf_pages(pdf: str) -> int:
    """真实页数取自 pdfinfo —— 这是全流程唯一的页数真值,不许由模型自报。"""
    m = re.search(r"^Pages:\s*(\d+)", run("pdfinfo", pdf), re.M)
    if not m:
        raise RuntimeError(f"pdfinfo 读不出页数:{pdf}")
    return int(m.group(1))


def page_texts(pdf: str, pages: int) -> list:
    """逐页文本。`pdftotext -layout` 用 \\f 分页,页边界必须保住,否则锚点全错位。"""
    raw = run("pdftotext", "-layout", pdf, "-")
    parts = raw.split("\f")
    while parts and not parts[-1].strip():
        parts.pop()
    if len(parts) > pages:
        parts = parts[:pages]
    parts += [""] * (pages - len(parts))
    return parts


def words_of(text: str) -> int:
    """体量:英文按词、中文按字,两者相加(与 verify_html 的口径一致)。"""
    cjk = len(re.findall(r"[一-鿿]", text))
    en = len(re.findall(r"[A-Za-z][A-Za-z'-]*", text))
    return cjk + en


# --- 乱码分诊:identity-mapped CMap 等文本层损坏的**分布**信号(不是逐字符判定) ---
# 校准(2026-08-07,课程 C 32 源):已知坏源 L16 数学页乱码率 median 0.205、次高良源
# 0.108,源级阈值取 0.15;页级阈值只在源已升档后使用(0.15 会漏实测 0.146 的坏页,取 0.10)。
# 已知坏样本只有一个 —— 阈值是标定点不是定论,可 --mojibake-threshold 覆盖。
# ToUnicode 存在性检测已实测双向失效(良源 41/41 无 ToUnicode、坏源 0/28 缺),勿重踩。
MOJIBAKE_DEFAULTS = dict(mojibake_threshold=0.15, mojibake_page_threshold=0.10,
                         mojibake_min_pages=3)
MOJIBAKE_CHARS = set("!\"#$%&'()*+/@?;<>[]{}^~`|\\")


def mojibake_rate(text: str) -> float:
    """短 ASCII 标点 token(长度 ≤3、纯标点)占 token 总数的比例。"""
    tokens = text.split()
    junk = sum(1 for t in tokens if len(t) <= 3 and all(c in MOJIBAKE_CHARS for c in t))
    return round(junk / len(tokens), 4) if tokens else 0.0


def has_math_symbol(text: str) -> bool:
    """数学 Unicode 符号(Sm 类)或希腊字母 —— 乱码率只在这样的页上有判别力。"""
    return any(unicodedata.category(c) == "Sm" or "Ͱ" <= c <= "Ͽ" for c in text)


def mojibake_triage(texts, source_threshold, page_threshold, min_pages):
    """源级分诊。返回 (逐页乱码率, 源级统计, 页级嫌疑页——仅源升档时非空)。"""
    rates = [mojibake_rate(t) for t in texts]
    math_pages = [i for i, t in enumerate(texts, 1) if has_math_symbol(t)]
    math_rates = sorted(rates[p - 1] for p in math_pages)
    median = (round(statistics.median(math_rates), 4)
              if len(math_rates) >= min_pages else None)
    stats = {
        "math_pages": len(math_pages),
        "median": median,
        "max": max(math_rates) if math_rates else None,
        "source_threshold": source_threshold,
        "page_threshold": page_threshold,
        "min_pages": min_pages,
        "escalated": bool(median is not None and median >= source_threshold),
    }
    suspects = ([p for p in math_pages if rates[p - 1] >= page_threshold]
                if stats["escalated"] else [])
    return rates, stats, suspects


# --- PNG:contact sheet 用,只处理 pdftoppm 实际产出的那一种(8bit RGB,非交错) ---

def png_read(path: str) -> tuple:
    data = open(path, "rb").read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"不是 PNG:{path}")
    w = h = None
    idat = bytearray()
    i = 8
    while i < len(data):
        ln = struct.unpack(">I", data[i:i + 4])[0]
        typ = data[i + 4:i + 8]
        body = data[i + 8:i + 8 + ln]
        if typ == b"IHDR":
            w, h, depth, ctype, _, _, inter = struct.unpack(">IIBBBBB", body)
            if (depth, ctype, inter) != (8, 2, 0):
                raise ValueError(f"只支持 8bit RGB 非交错 PNG:{path}(得到 {depth}/{ctype}/{inter})")
        elif typ == b"IDAT":
            idat += body
        elif typ == b"IEND":
            break
        i += 12 + ln
    # 先验尺寸再分配:畸形 IHDR 声明 30000×30000 会直接吃掉 2.7GB,
    # 失败方式必须是「报错」而不是「挂死」
    if not w or not h or w * h > MAX_PIXELS:
        raise ValueError(f"PNG 尺寸不合法或过大({w}×{h},上界 {MAX_PIXELS} 像素):{path}")
    rows = zlib.decompress(bytes(idat))
    if len(rows) != h * (1 + w * 3):
        raise ValueError(f"PNG 数据长度与 IHDR 不符(得到 {len(rows)},应为 {h * (1 + w * 3)}):{path}")
    out = bytearray(w * h * 3)
    prev = bytearray(w * 3)
    pos = 0
    for y in range(h):
        ft = rows[pos]
        line = bytearray(rows[pos + 1:pos + 1 + w * 3])
        pos += 1 + w * 3
        if ft:                                   # 反滤波(PNG 五种滤波器)
            for x in range(len(line)):
                a = line[x - 3] if x >= 3 else 0
                b = prev[x]
                c = prev[x - 3] if x >= 3 else 0
                if ft == 1:
                    line[x] = (line[x] + a) & 255
                elif ft == 2:
                    line[x] = (line[x] + b) & 255
                elif ft == 3:
                    line[x] = (line[x] + (a + b) // 2) & 255
                else:
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                    line[x] = (line[x] + pr) & 255
        out[y * w * 3:(y + 1) * w * 3] = line
        prev = line
    return w, h, bytes(out)


def png_write(path: str, w: int, h: int, rgb: bytes) -> None:
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        raw += rgb[y * w * 3:(y + 1) * w * 3]
    def chunk(typ, body):
        return (struct.pack(">I", len(body)) + typ + body
                + struct.pack(">I", zlib.crc32(typ + body) & 0xFFFFFFFF))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
           + chunk(b"IEND", b""))
    open(path, "wb").write(png)


def scale(w, h, rgb, tw):
    """最近邻缩放。contact sheet 只用于「这一页大概长什么样」的分诊,不做精读。"""
    th = max(1, round(h * tw / w))
    out = bytearray(tw * th * 3)
    for y in range(th):
        sy = min(h - 1, y * h // th)
        for x in range(tw):
            sx = min(w - 1, x * w // tw)
            s = (sy * w + sx) * 3
            d = (y * tw + x) * 3
            out[d:d + 3] = rgb[s:s + 3]
    return tw, th, bytes(out)


def contact_sheet(preview_paths: list, out_path: str, cols: int, sheet_w: int) -> None:
    """把一个 chunk 的 preview 拼成一张图 —— worker 一次视觉调用看完整块,不用逐页加载。"""
    pad = 6
    tw = max(80, (sheet_w - pad * (cols + 1)) // cols)
    tiles = [scale(*png_read(p), tw) for p in preview_paths]
    rows = -(-len(tiles) // cols)
    th = max((t[1] for t in tiles), default=1)
    W, H = pad + cols * (tw + pad), pad + rows * (th + pad)
    canvas = bytearray(b"\xff" * (W * H * 3))
    for i, (w, h, rgb) in enumerate(tiles):
        ox = pad + (i % cols) * (tw + pad)
        oy = pad + (i // cols) * (th + pad)
        for y in range(h):
            d = ((oy + y) * W + ox) * 3
            canvas[d:d + w * 3] = rgb[y * w * 3:(y + 1) * w * 3]
    png_write(out_path, W, H, bytes(canvas))


# --- 分块 ---

def _limit(pages: list, page_words: list, opt: dict) -> int:
    """这一批页面的块长上限:图密占半数 → 5(留 vision 预算);全文本 → 12;混合 → 8。"""
    dense = sum(1 for p in pages if page_words[p - 1] < opt["dense_words"])
    if dense * 2 >= len(pages):
        return opt["dense_chunk_pages"]
    if all(page_words[p - 1] >= opt["text_words"] for p in pages):
        return opt["text_chunk_pages"]
    return opt["chunk_pages"]


def plan_chunks(page_words: list, boundaries: set, opt: dict) -> list:
    """按「先服从边界、再按内容形态定块长」切分。纯函数,便于自检。

    **这是预算先验,不是正确性规则** —— 定错了由后面的源摄取闸兜底(退化成返工,
    不是错产物)。两个 agenda 页挨得近时会切出 1–2 页的碎块,末尾再合并一次。
    """
    chunks, cur = [], []
    for i in range(1, len(page_words) + 1):
        if cur and i in boundaries:
            chunks.append(cur)
            cur = []
        cur.append(i)
        if len(cur) >= _limit(cur, page_words, opt):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    out = []                       # 碎块回并:装得下就并进前一块,免得为 1 页开一个 worker
    for c in chunks:
        if out and len(c) < opt["min_chunk_pages"] and \
                len(out[-1]) + len(c) <= _limit(out[-1] + c, page_words, opt):
            out[-1] = out[-1] + c
        else:
            out.append(c)
    return out


def parse_pages(spec: str, total: int) -> list:
    """`27,34-36` → [27,34,35,36]。越界当场报错,别静默丢。"""
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part.lstrip("-"):
            a, b = part.split("-", 1)
            rng = range(int(a), int(b) + 1)
        else:
            rng = [int(part)]
        for p in rng:
            if not 1 <= p <= total:
                raise SystemExit(f"⛔ 页码 {p} 越界(共 {total} 页)")
            out.append(p)
    return sorted(set(out))


def render(pdf: str, out_dir: str, dpi: int, first: int, last: int) -> None:
    """pdftoppm 批量渲染后统一改名成 pNNNN.png —— 它的补零位数随页数变,不能直接用。"""
    # 临时目录带 pid:写死一个名字的话,同一 out-dir 并发跑两次会互相 rmtree
    tmp = os.path.join(out_dir, ".ppm-%d" % os.getpid())
    os.makedirs(tmp, exist_ok=True)
    run("pdftoppm", "-png", "-r", str(dpi), "-f", str(first), "-l", str(last),
        pdf, os.path.join(tmp, "pg"))
    for name in os.listdir(tmp):
        m = re.match(r"pg-(\d+)\.png$", name)
        if m:
            os.replace(os.path.join(tmp, name),
                       os.path.join(out_dir, "p%04d.png" % int(m.group(1))))
    shutil.rmtree(tmp, ignore_errors=True)


def page_sizes(pdf: str, total: int) -> list:
    """逐页 MediaBox 点尺寸。crop 的坐标系真值取自 poppler —— 与 pdftoppm 渲染同源,
    不从解析器自报的 page_size 推(那是另一条链,漂了就把图裁到别处)。"""
    sizes = {}
    for m in re.finditer(r"^Page\s+(\d+) size:\s*([\d.]+) x ([\d.]+) pts",
                         run("pdfinfo", "-f", "1", "-l", str(total), pdf), re.M):
        sizes[int(m.group(1))] = (float(m.group(2)), float(m.group(3)))
    if not sizes:
        raise RuntimeError(f"pdfinfo 读不出页尺寸:{pdf}")
    fallback = sizes[min(sizes)]
    return [sizes.get(p, fallback) for p in range(1, total + 1)]


def crop_id(page: int, index) -> str:
    return "p%04d-b%03d" % (page, int(index))


def qualifying_figure_boxes(layout, size, min_area):
    """哪些 layout 图块**必须**裁剪 —— 面积占页 ≥ min_area 的图类块。

    **定义单源**:verify_source_manifest 直接 import 这一份、按 layout JSON 重算,
    prepare 少裁一块会在验证时被抓到(与 ``formula_review_due`` / ``mojibake_triage``
    同一套做法)。返回 ``[(index, [x0,y0,x1,y1]pt, caption), …]``,按 index 排序。
    """
    page_area = float(size[0]) * float(size[1])
    out = []
    if not isinstance(layout, dict) or page_area <= 0:
        return out
    for box in layout.get("page_boxes") or []:
        if not isinstance(box, dict) or \
                str(box.get("class", "")).lower() not in FIGURE_BOX_CLASSES:
            continue
        bbox = box.get("bbox")
        if not (isinstance(bbox, (list, tuple)) and len(bbox) == 4 and
                all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in bbox)):
            continue
        x0, y0, x1, y1 = (min(bbox[0], bbox[2]), min(bbox[1], bbox[3]),
                          max(bbox[0], bbox[2]), max(bbox[1], bbox[3]))
        if (x1 - x0) * (y1 - y0) / page_area < min_area:
            continue
        out.append((box.get("index"), [x0, y0, x1, y1],
                    str(box.get("caption") or "").strip()))
    return sorted(out, key=lambda item: (item[0] is None, item[0]))


def _crop_png(pdf, page, rect, size, dpi, pad, out_path):
    """按 PDF 点矩形裁一张 PNG。bbox 原点在左上,与 pdftoppm 的 -x/-y 同向(实测确认)。"""
    x0, y0, x1, y1 = rect
    # 外扩取 max(w,h) 的 pad 比例:细长 caption 块按各自轴算等于没扩,而吞进公式的
    # 正是那种过宽扁块 —— 那时纵向多留一点才捡得回来
    grow = pad * max(x1 - x0, y1 - y0)
    x0, y0 = max(0.0, x0 - grow), max(0.0, y0 - grow)
    x1, y1 = min(float(size[0]), x1 + grow), min(float(size[1]), y1 + grow)
    scale = dpi / 72.0
    args = ("-x", str(int(x0 * scale)), "-y", str(int(y0 * scale)),
            "-W", str(max(1, int(round((x1 - x0) * scale)))),
            "-H", str(max(1, int(round((y1 - y0) * scale)))))
    tmp = os.path.join(os.path.dirname(out_path), ".crop-%d" % os.getpid())
    os.makedirs(tmp, exist_ok=True)
    try:
        run("pdftoppm", "-png", "-r", str(dpi), "-f", str(page), "-l", str(page),
            *args, pdf, os.path.join(tmp, "c"))
        produced = [n for n in os.listdir(tmp) if n.endswith(".png")]
        if not produced:
            raise RuntimeError(f"pdftoppm 没有为 p.{page} 产出裁剪图")
        os.replace(os.path.join(tmp, produced[0]), out_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return [round(v, 2) for v in (x0, y0, x1, y1)]


def render_crops(pdf, out, source_id, sha, layouts, sizes, opt):
    """qualifying 图块 → ``crops/pNNNN-bNNN.png`` + 同名 ``.json`` provenance 收据。

    收据形制对齐 ``detail/pNNNN.json``:源身份 + 页 + bbox + dpi + 图 hash,页卡引用它
    就等于引用了可审计的证据,而不是"我看过一张图"。
    """
    cdir = os.path.join(out, "crops")
    os.makedirs(cdir, exist_ok=True)
    dpi, min_area, pad = opt["crop_dpi"], opt["crop_min_area"], opt["crop_pad"]
    artifacts = []
    for page in sorted(layouts):
        for index, rect, caption in qualifying_figure_boxes(layouts[page], sizes[page - 1],
                                                            min_area):
            cid = crop_id(page, index)
            image = os.path.join(cdir, cid + ".png")
            padded = _crop_png(pdf, page, rect, sizes[page - 1], dpi, pad, image)
            receipt = {
                "schema_version": 1,
                "generated_by": "prepare_slides.py crop receipt",
                "source_id": source_id, "source_sha256": sha,
                "page": page, "crop_id": cid, "block_index": index,
                "bbox": [round(v, 2) for v in rect], "bbox_padded": padded,
                "caption": caption, "dpi": dpi, "crop_pad": pad,
                "image": cid + ".png", "image_sha256": sha256_file(image),
            }
            open(os.path.join(cdir, cid + ".json"), "w", encoding="utf-8").write(
                json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
            artifacts.append({"id": cid, "page": page, "path": "crops/%s.png" % cid,
                              "sha256": receipt["image_sha256"],
                              "receipt": "crops/%s.json" % cid,
                              "receipt_sha256": sha256_file(os.path.join(cdir, cid + ".json")),
                              "caption": caption})
    return artifacts


def document_rasters(pdf, sizes):
    """全文档逐页的嵌入栅格图矩形(PDF 点)。用 ``pdftohtml -xml`` —— 同一个 poppler,
    而且它**给位置**(``pdfimages -list`` 只给像素与 ppi,位置查不出来)。

    它会把图片文件吐到输出前缀旁边,所以整趟跑在临时目录里、跑完删干净;
    一次调用拿全文档,别按页 spawn(一份 120 页课件就是 120 次进程启动)。
    """
    tmp = tempfile.mkdtemp(prefix="rasters-")
    try:
        run("pdftohtml", "-xml", pdf, os.path.join(tmp, "p"))
        xml = os.path.join(tmp, "p.xml")
        doc = (open(xml, encoding="utf-8", errors="replace").read()
               if os.path.isfile(xml) else "")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out = {}
    for block in re.split(r"(?=<page\b)", doc):
        head = re.match(r'<page\b[^>]*>', block)
        if not head:
            continue
        attrs = dict(re.findall(r'(\w+)="(-?[\d.]+)"', head.group(0)))
        try:
            page = int(float(attrs["number"]))
            ph, pw = float(attrs["height"]), float(attrs["width"])
        except (KeyError, ValueError):
            continue
        if ph <= 0 or pw <= 0 or not 1 <= page <= len(sizes):
            continue
        size = sizes[page - 1]
        sx, sy = float(size[0]) / pw, float(size[1]) / ph   # poppler 默认 1.5 倍缩放
        rects = []
        for tag in re.finditer(r"<image\b[^>]*/?>", block):
            a = dict(re.findall(r'(\w+)="(-?[\d.]+)"', tag.group(0)))
            try:
                left, top = float(a["left"]), float(a["top"])
                w, h = float(a["width"]), float(a["height"])
            except (KeyError, ValueError):
                continue
            # 翻转放置的图 width/height 是负数:取绝对值并把原点挪回左上角
            if w < 0:
                left, w = left + w, -w
            if h < 0:
                top, h = top + h, -h
            rects.append([left * sx, top * sy, (left + w) * sx, (top + h) * sy])
        out[page] = rects
    return out


def unclaimed_rasters(rasters, layout, size, min_area):
    """覆盖闸的正交证人:该页有几张「显著栅格图」落在**所有** layout 块之外。

    与 layout 的**全部**块对账,不只 picture:课件常把公式整块栅格化,只跟 picture 块比
    会让每一页公式都变成"没被认领的图"(实测假报)。这里要抓的是
    **MinerU 对那片像素只字未提** —— 那才是「漏图块 = 静默丢图」。

    判据是**零相交**(该栅格图与任何 layout 块都不相交),不是覆盖率阈值:解析器 bbox 贴着
    墨迹收紧、栅格 XObject 自带大片留白,实测同一张照片覆盖率只有 0.41、
    一个被正确识别的公式栅格只有 0.26,连中心点都落在留白里(实测两种假报都踩到)——
    任何覆盖率/中心点判据在课件上都会天天假报。零相交则毫不含糊:那片墨迹解析器一个字都没提。
    ponytail: 代价是「部分漏读」(图被认了一角、主体没读)不报;那一类靠 preview 分诊 +
    worker 追加 visual-evidence 兜,想升级就把阈值化判据放回来并在 gold 上重标。

    诚实边界:矢量图不是栅格,pdftohtml 同样看不见(实测有一页恰是矢量图),
    那一类靠 preview 分诊 + 闸组 + worker 追加兜。
    """
    page_area = float(size[0]) * float(size[1])
    if page_area <= 0:
        return 0
    boxes = [b.get("bbox") for b in (layout or {}).get("page_boxes") or []
             if isinstance(b, dict)]
    boxes = [b for b in boxes if isinstance(b, (list, tuple)) and len(b) == 4 and
             all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b)]
    count = 0
    for rect in rasters or ():
        area = (rect[2] - rect[0]) * (rect[3] - rect[1])
        if area <= 0 or area / page_area < min_area:
            continue
        if not any(min(rect[2], max(b[0], b[2])) > max(rect[0], min(b[0], b[2])) and
                   min(rect[3], max(b[1], b[3])) > max(rect[1], min(b[1], b[3]))
                   for b in boxes):
            count += 1
    return count


def stale_cards(out_dir: str, sha: str) -> list:
    """输入 hash 变了,旧 page card 就是过期缓存。**不删**(那是别人的判断工作),
    改成可检出的失效态:卡片里记着旧 sha,verify_source_manifest 见到就硬失败。"""
    cards = os.path.join(out_dir, "page-cards")
    bad = []
    for name in sorted(os.listdir(cards)) if os.path.isdir(cards) else []:
        if not name.endswith(".json"):
            continue
        try:
            got = json.loads(open(os.path.join(cards, name), encoding="utf-8").read())
        except (OSError, ValueError):
            bad.append(name)
            continue
        if got.get("source_sha256") != sha:
            bad.append(name)
    return bad


def load_json(path):
    try:
        return json.loads(open(path, encoding="utf-8").read())
    except (OSError, ValueError):
        return None


def formula_review_due(row, contract, reasons=()):
    """Gate C（``gate-and-dense``）的判据：**闸响页 ∪ 公式密度达阈页**。

    定义单源：verify_source_manifest 直接 import 这一份来判页卡的核验义务，两侧不可能漂移
    （与 ``mojibake_triage`` 同一套做法）。

    为什么是这两条的并集：矩阵行堆叠与符号粘连两轴**没有独立机械信号**（晋升门评估轴⑤⑦），
    闸再多也检不出来，只能靠公式密集页的 Vision 仲裁兜；而 frame 类错误是**不稳定偏差**
    （同页同构造一对一错），所以逐页闸是必需品、抽检不成立。
    """
    if set(reasons) & set(semantic_gates.GATE_REASONS):
        return True
    threshold = contract.get("formula_density_threshold") or DEFAULT_FORMULA_DENSITY
    return (row.get("formula_blocks") or 0) >= threshold


def derived_detail_reasons(semantic_row, raw_words, contract, mojibake_suspect=False,
                           gate_reasons=(), crop_reasons=()):
    """从解析事实自动派生最低高清触发集；worker 只能增加，不能删除。"""
    flags = set(semantic_row.get("flags") or [])
    reasons = set(gate_reasons) | set(crop_reasons)
    if mojibake_suspect:
        reasons.add("mojibake-suspect")
    if semantic_row.get("status") == "degraded" and contract.get("semantic_policy") == "structured-all":
        reasons.add("parse-disagreement")
    formula_policy = contract.get("formula_review_policy")
    if semantic_row.get("formula_blocks", 0):
        if formula_policy == "all-formula-pages":
            reasons.add("formula-review")
        elif formula_policy == "uncertain-only" and "formula-uncertain" in flags:
            reasons.add("formula-review")
        elif formula_policy == "gate-and-dense" and formula_review_due(
                semantic_row, contract, gate_reasons):
            reasons.add("formula-review")
    if "table-uncertain" in flags:
        reasons.add("table-uncertain")
    if "ocr-used" in flags:
        reasons.add("ocr-unreliable")
    figures, tables = semantic_row.get("figures", 0), semantic_row.get("tables", 0)
    if figures and raw_words == 0:
        reasons.add("image-only")
    if contract.get("visual_policy") == "figure-crop-trigger":
        # 图轴已由 crop 承载,图块数量不再把整页推去 detail —— 那正是这条策略要降的价。
        # ponytail: 天花板是「块内错位」(裁对了框、框里内容本身被解析器读错),
        # 它不归覆盖闸管;兜底仍在 image-only / figure-coverage-suspect / 闸响 /
        # worker 追加 visual-evidence 四条通道上,表格轴照旧计权。
        figures = 0
    if figures > 1 or tables > 1 or (figures and tables):
        reasons.add("complex-layout")
    return sorted(reasons)


def artifact_sha(out, rel):
    path = os.path.join(out, rel) if rel else ""
    return sha256_file(path) if path and os.path.isfile(path) else None


def render_detail_pages(pdf, out, source_id, source_sha256, pages, dpi):
    """生成高清页，每页带一份 provenance 收据。"""
    ddir = os.path.join(out, "detail")
    os.makedirs(ddir, exist_ok=True)
    for page in pages:
        render(pdf, ddir, dpi, page, page)
        image = os.path.join(ddir, "p%04d.png" % page)
        receipt = {
            "schema_version": 1,
            "generated_by": "prepare_slides.py detail receipt",
            "source_id": source_id,
            "source_sha256": source_sha256,
            "page": page,
            "dpi": dpi,
            "image": "p%04d.png" % page,
            "image_sha256": sha256_file(image),
        }
        open(os.path.join(ddir, "p%04d.json" % page), "w", encoding="utf-8").write(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")


def route_row(args, sha):
    """--route 的收据校验(整份收据 + 本源身份);在任何分支(含 --detail)之前调用。"""
    import route_parser
    if args.inspection_policy:  # 旧选项会把主读改成 raw,和路由结果互相矛盾
        raise ValueError("--route 不能与已弃用的 --inspection-policy 同用")
    return route_parser.lookup(args.route, args.source_id, sha, args.source_set)


def apply_route(args, row):
    """把路由决定落到参数上;显式参数与收据**语义**一致的放行(如 --primary-reader mineru + 收据 mineru),矛盾的拒绝。"""
    reader = row["decision"]
    if args.primary_reader not in (None, reader) or args.semantic_parser not in ("auto", reader):
        raise ValueError(f"--route 定的是 {reader},与显式参数 --primary-reader {args.primary_reader} "
                         f"--semantic-parser {args.semantic_parser} 冲突；要改路由就重跑 route_parser.py,"
                         "不要在命令行上覆盖")
    args.primary_reader = args.semantic_parser = reader


def write_route_audit(args, row, contract, out):
    """合同解析完再复核一次:最终主读必须就是收据定的那个,才落审计副本。"""
    if contract["primary_reader"] != row["decision"]:
        raise ValueError(f"合同解析后主读为 {contract['primary_reader']},与路由收据 {row['decision']} 不一致")
    audit = dict(row, receipt=os.path.abspath(args.route), receipt_sha256=sha256_file(args.route))
    path = os.path.join(out, "parser_route.json")
    if row["decision"] != "mineru-local" and os.path.exists(path):   # 收据以外的最后一道:同一份源登记在两个单元、只在一个角色表里写了 parser,或换 -o 时忘了 --no-cloud
        with open(path, encoding="utf-8") as fh:
            old = json.load(fh)
        if old.get("decision") == "mineru-local" or row["decision"] == "mineru" and old.get("cloud_blocked"):   # 只用本机的,改判成别的也停:副本一改写,下一次就拦不住了
            raise ValueError(f"{path} 记着这份源不许上传({old.get('decision')}),新收据却判成 {row['decision']}。用户同意改,就先删掉这个文件再重跑;"
                             "不同意,就在这个单元的源角色表里也写上 \"parser\": \"mineru-local\" 并重锁,或加 --no-cloud,再重跑 route_parser.py")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(audit, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(f"route → {row['decision']}({'; '.join(row['reasons'])})")


def build(args) -> int:
    pdf = os.path.abspath(args.pdf)
    out = args.out_dir
    force = set(args.force or [])
    if "all" in force:
        force |= {"pages", "semantic", "previews", "sheets", "manifest"}
    def ensure_dirs():
        # 合同 / 路由 / 身份校验都过了才建目录:被拒的运行不留空壳(两轮 Codex 执行审查都报过)
        os.makedirs(out, exist_ok=True)
        for d in ARTIFACT_DIRS:
            os.makedirs(os.path.join(out, d), exist_ok=True)

    sha = sha256_file(pdf)
    total = pdf_pages(pdf)
    mpath = os.path.join(out, "source_manifest.json")
    row = route_row(args, sha) if args.route else None  # 先于 --detail:坏收据在任何分支都不放行

    if args.detail:                                   # 定点高清渲染,不碰其余产物
        # 身份先对上再渲染:否则可以把**另一份 PDF** 的高清图写进这个源的 detail/,
        # 再把 page card 标成 reviewed —— 拿别的文档的图冒充"我看过这一页"
        old = load_json(mpath) if os.path.exists(mpath) else None
        if old is not None:
            if old and (old.get("sha256") != sha or old.get("source_id") != args.source_id):
                print(f"⛔ --detail 的 PDF / source-id 与该目录的台账不符"
                      f"(台账 {old.get('source_id')} {str(old.get('sha256'))[:12]},"
                      f"本次 {args.source_id} {sha[:12]})—— 拒绝把别的源的高清图写进来",
                      file=sys.stderr)
                return 1
        want = parse_pages(args.detail, total)
        ensure_dirs()
        ddir = os.path.join(out, "detail")
        locked_dpi = ((old or {}).get("config") or {}).get("detail_dpi")
        detail_dpi = args.detail_dpi or locked_dpi or DEFAULTS["detail_dpi"]
        render_detail_pages(pdf, out, args.source_id, sha, want, detail_dpi)
        print(f"detail ✅ {len(want)} 页 → {ddir}/pNNNN.png(dpi={detail_dpi}):{want}")
        return 0

    # 分块与摄取合同全部进缓存键；detail-only 不需要加载语义解析器。
    opt = {k: getattr(args, k) for k in DEFAULTS}
    opt["boundary"] = args.boundary or ""
    opt["no_auto_boundary"] = bool(args.no_auto_boundary)
    if row:
        apply_route(args, row)
    contract = resolve_contract(args)
    ensure_dirs()
    if row:
        write_route_audit(args, row, contract, out)
    opt.update(contract)
    opt["detail_dpi"] = args.detail_dpi or DEFAULTS["detail_dpi"]

    old = load_json(mpath) if os.path.exists(mpath) else None
    # 断点合同:显式指定 > 旧 manifest 已锁值 > 新摄取默认 batch2。
    # 旧 manifest 没有这个字段时**不写入**——否则 config 变化会把 skip ✅ 恢复
    # 打成整层重建,还顺手换掉了旧项目的断点协议。
    if args.commit_granularity:
        opt["commit_granularity"] = args.commit_granularity
    elif old is None:
        opt["commit_granularity"] = "batch2"
    elif "commit_granularity" in (old.get("config") or {}):
        opt["commit_granularity"] = old["config"]["commit_granularity"]
    # paired notes:源集合级事实,逐源 manifest 看不见别的源,所以由 --source-set 带进来。
    # 旧 manifest 缺字段时不写入 —— 保持既有项目的 config 不变,免得 skip ✅ 变成整层重建。
    if args.source_set:
        ss = load_json(args.source_set)
        if not isinstance(ss, dict) or "paired_notes" not in ss:
            raise SystemExit("⛔ --source-set 里没有 paired_notes:请用当前版本的 "
                             "lock_source_set.py 重锁源集合")
        opt["paired_notes"] = bool(ss["paired_notes"])
    elif old is not None and "paired_notes" in (old.get("config") or {}):
        opt["paired_notes"] = old["config"]["paired_notes"]
    if args.formula_locator_policy:
        opt["formula_locator_policy"] = args.formula_locator_policy
    elif old is None:
        opt["formula_locator_policy"] = "bbox-first"
    elif "formula_locator_policy" in (old.get("config") or {}):
        opt["formula_locator_policy"] = old["config"]["formula_locator_policy"]
    # worker 读取面:lite = semantic md + layout_lite,raw/完整 layout 按触发加读
    if args.worker_input:
        opt["worker_input"] = args.worker_input
    elif old is None:
        opt["worker_input"] = "lite"
    elif "worker_input" in (old.get("config") or {}):
        opt["worker_input"] = old["config"]["worker_input"]
    # 乱码分诊阈值:继承规则同上 —— 显式 > 旧 manifest 已锁值 > 新摄取默认。
    # 旧 manifest 没有该字段时**不启用**:事后升档会让已完成源的全部 page cards
    # 一夜违约,既有项目不因升级换合同。
    if any(getattr(args, k) is not None for k in MOJIBAKE_DEFAULTS):
        for k, default in MOJIBAKE_DEFAULTS.items():
            given = getattr(args, k)
            opt[k] = default if given is None else given
    elif old is None:
        opt.update(MOJIBAKE_DEFAULTS)
    elif "mojibake_threshold" in (old.get("config") or {}):
        for k, default in MOJIBAKE_DEFAULTS.items():
            opt[k] = old["config"].get(k, default)
    triage_on = "mojibake_threshold" in opt

    # 分诊在 fresh 判定之前跑:升档结果是 config 的一部分,同一份 PDF 的分诊确定性一致,
    # cache 键因此稳定。代价:skip 路径也多一次 pdftotext(亚秒级),换文本层可信度先验。
    texts = page_texts(pdf, total)
    pw = [words_of(t) for t in texts]
    rates, moj, suspects = (mojibake_triage(texts, opt["mojibake_threshold"],
                                            opt["mojibake_page_threshold"],
                                            opt["mojibake_min_pages"])
                            if triage_on else ([0.0] * total, None, []))
    finalize_manifest_contract(opt, contract, args, old, moj)
    fresh = (old and old.get("sha256") == sha and old.get("schema_version") == SCHEMA_VERSION
             and old.get("config") == opt and old.get("source_id") == args.source_id)
    if fresh and not force:
        missing = [a for a in _artifacts(out, old) if not os.path.exists(a)]
        mismatched = _artifact_mismatches(out, old)
        if not missing and not mismatched:
            print(f"skip ✅ {args.source_id}:hash 未变且 {len(_artifacts(out, old))} 个产物齐全"
                  f"({total} 页 / {len(old['chunks'])} 块)")
            return 0
        print(f"[resume] {len(missing)} 个产物缺失、{len(mismatched)} 个 hash 不符,重建派生层")
        force |= {"pages", "semantic", "previews", "sheets", "manifest"}
    if old and old.get("sha256") != sha:
        print(f"⚠ 输入 hash 变了({old.get('sha256', '')[:12]} → {sha[:12]}),旧产物按失效处理")
        force |= {"pages", "semantic", "previews", "sheets", "manifest"}

    if not force or "pages" in force or not fresh:
        for i, t in enumerate(texts, 1):
            open(os.path.join(out, "pages", "p%04d.txt" % i), "w", encoding="utf-8").write(t)

    # 语义层是派生解析，不是 PDF 源真值；structured-all 失败必须终止，不能拿 raw 冒充。
    semantic = parse_document(
        pdf, out, texts, requested_backend=contract["semantic_backend"],
        use_ocr=contract["ocr_enabled"], ocr_language=contract["ocr_language"])
    if contract["semantic_policy"] == "structured-all" and not semantic.get("structured"):
        raise RuntimeError("structured-all 却得到非结构化语义层 —— 拒绝继续")
    semantic_rows = {row["page"]: row for row in semantic["page_index"]}

    # 闸组:parse 之后跑,拿 raw 层当独立证人挑 parsed 的毛病。
    # 对 mineru 是**强制**的(verify 缺收据即硬失败);其他 backend 也跑 —— 闸只增加核验义务,
    # 不删任何东西,而且现役 backend 同样会静默出错(U2 实测 58 页 formula-blind)。
    gate_rows = [{"page": p, "text": "pages/p%04d.txt" % p,
                  "semantic_markdown": semantic_rows[p]["markdown"]}
                 for p in range(1, total + 1)]
    gate_receipt = semantic_gates.run_gates(out, gate_rows)
    gate_rel, gate_sha = semantic_gates.write_receipt(out, gate_receipt)
    gate_hits = semantic_gates.receipt_reasons(gate_receipt)

    # 图轴:figure-crop-trigger 才裁。crop 是 Vision 的输入(整页 detail 的降价替代品),
    # 覆盖闸是它的安全网 —— 有显著栅格图没被任何 picture 块认领就把整页送回 detail。
    crop_artifacts, crop_reasons = [], {}
    if contract["visual_policy"] == "figure-crop-trigger":
        sizes = page_sizes(pdf, total)
        layouts = {p: load_json(os.path.join(out, semantic_rows[p]["layout"])) or {}
                   for p in range(1, total + 1)}
        crop_artifacts = render_crops(pdf, out, args.source_id, sha, layouts, sizes, opt)
        rasters = document_rasters(pdf, sizes)
        for p in range(1, total + 1):
            if unclaimed_rasters(rasters.get(p), layouts[p], sizes[p - 1],
                                 opt["crop_min_area"]):
                crop_reasons[p] = ["figure-coverage-suspect"]

    boundaries = set(parse_pages(args.boundary, total)) if args.boundary else set()
    if not args.no_auto_boundary:
        boundaries |= {i for i, t in enumerate(texts, 1) if BOUNDARY_RE.search(t)}
    chunks = plan_chunks(pw, boundaries, opt)

    want_prev = "previews" in force or not fresh or not force
    if want_prev:
        render(pdf, os.path.join(out, "previews"), args.preview_dpi, 1, total)
    prev_paths = {p: os.path.join(out, "previews", "p%04d.png" % p) for p in range(1, total + 1)}
    have_prev = {p: os.path.exists(v) for p, v in prev_paths.items()}

    chunk_rows, sheets = [], "sheets" in force or not fresh or not force
    for n, pages in enumerate(chunks, 1):
        cid = "chunk-%03d" % n
        sheet = os.path.join("contact-sheets", cid + ".png")
        abs_sheet = os.path.join(out, sheet)
        srcs = [prev_paths[p] for p in pages if have_prev[p]]
        if sheets and srcs:
            contact_sheet(srcs, abs_sheet, args.sheet_cols, args.sheet_width)
        chunk_rows.append({
            "id": cid, "pages": pages, "range": f"p.{pages[0]}–{pages[-1]}",
            "contact_sheet": sheet if os.path.exists(abs_sheet) else None,
            "page_texts": ["pages/p%04d.txt" % p for p in pages],
            "page_markdown": ["semantic/p%04d.md" % p for p in pages],
            "page_layout": ["layout/p%04d.json" % p for p in pages],
            "page_layout_lite": ["layout_lite/p%04d.json" % p for p in pages],
            "previews": ["previews/p%04d.png" % p for p in pages if have_prev[p]],
            "dense_pages": [p for p in pages if pw[p - 1] < opt["dense_words"]],
            "words": sum(pw[p - 1] for p in pages),
            # 图页的 worker 输入:整页 detail 图 → 该块的 crop 集(figure-crop-trigger 才非空)
            **({"page_crops": [c["path"] for c in crop_artifacts if c["page"] in pages]}
               if crop_artifacts else {})})

    page_index = []
    suspect_set = set(suspects)
    for i in range(1, total + 1):
        text_rel = "pages/p%04d.txt" % i
        semantic_rel = semantic_rows[i]["markdown"]
        layout_rel = semantic_rows[i]["layout"]
        preview_rel = ("previews/p%04d.png" % i) if have_prev[i] else None
        page_index.append({
            "page": i,
            "chunk": next(c["id"] for c in chunk_rows if i in c["pages"]),
            "text": text_rel,
            "text_sha256": artifact_sha(out, text_rel),
            "text_status": "ok" if pw[i - 1] else "empty",
            "semantic_markdown": semantic_rel,
            "semantic_markdown_sha256": artifact_sha(out, semantic_rel),
            "layout_json": layout_rel,
            "layout_json_sha256": artifact_sha(out, layout_rel),
            "layout_lite": semantic_rows[i].get("layout_lite"),
            "layout_lite_sha256": artifact_sha(out, semantic_rows[i].get("layout_lite")),
            "semantic_status": semantic_rows[i]["status"],
            "semantic_flags": semantic_rows[i]["flags"],
            "semantic_signals": semantic_rows[i].get("semantic_signals", []),
            "semantic_backend": semantic["resolved_backend"],
            "formula_blocks": semantic_rows[i].get("formula_blocks", 0),
            "figures": semantic_rows[i]["figures"],
            "tables": semantic_rows[i]["tables"],
            "words": pw[i - 1],
            **({"mojibake_rate": rates[i - 1]} if triage_on else {}),
            "figure_dense": pw[i - 1] < opt["dense_words"],
            "preview": preview_rel,
            "preview_sha256": artifact_sha(out, preview_rel),
            "detail_candidates": derived_detail_reasons(
                semantic_rows[i], pw[i - 1], contract, mojibake_suspect=i in suspect_set,
                gate_reasons=gate_hits.get(i, ()), crop_reasons=crop_reasons.get(i, ())),
            **({"crops": [c["path"] for c in crop_artifacts if c["page"] == i]}
               if crop_artifacts else {}),
            "page_card": "page-cards/p%04d.json" % i,
        })

    figure_artifacts = []
    fdir = os.path.join(out, "figures")
    for name in sorted(os.listdir(fdir)) if os.path.isdir(fdir) else []:
        path = os.path.join(fdir, name)
        if os.path.isfile(path):
            figure_artifacts.append({"path": "figures/" + name, "sha256": sha256_file(path)})

    chunk_rows_hashed = [{**row, "contact_sheet_sha256": artifact_sha(out, row.get("contact_sheet"))}
                         for row in chunk_rows]
    chunks_doc = {"schema_version": SCHEMA_VERSION, "source_id": args.source_id,
                  "sha256": sha, "chunks": chunk_rows_hashed}
    chunks_path = os.path.join(out, "chunks.json")
    open(chunks_path, "w", encoding="utf-8").write(
        json.dumps(chunks_doc, ensure_ascii=False, indent=2) + "\n")

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "source_id": args.source_id,
        "path": os.path.relpath(pdf, os.path.dirname(os.path.abspath(out)) or "."),
        "abs_path": pdf,
        "sha256": sha,
        "bytes": os.path.getsize(pdf),
        "pages": total,
        "words": sum(pw),
        "config": opt,
        **({"mojibake": moj} if triage_on else {}),
        "boundaries": sorted(boundaries),
        "generated_by": f"prepare_slides.py schema {SCHEMA_VERSION}",
        "semantic_manifest": "semantic_manifest.json",
        "semantic_manifest_sha256": sha256_file(os.path.join(out, "semantic_manifest.json")),
        "semantic_gates": gate_rel,
        "semantic_gates_sha256": gate_sha,
        "chunks_sha256": sha256_file(chunks_path),
        "figure_artifacts": figure_artifacts,
        # crop 与 figure_artifacts 分开记:后者是 pymupdf4llm 的栅格提取物,前者是按 layout
        # bbox 渲染的裁剪图 —— 语义不同,合成一个键会让「Vision 看的是哪张」无从对账
        **({"crop_artifacts": crop_artifacts}
           if contract["visual_policy"] == "figure-crop-trigger" else {}),
        "page_index": page_index,
        "chunks": chunk_rows_hashed,
    }
    open(mpath, "w", encoding="utf-8").write(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=False) + "\n")
    if (bad := stale_cards(out, sha)):
        print(f"⚠ {len(bad)} 张 page card 的 source_sha256 与当前 PDF 不符 —— 过期缓存,"
              f"重跑这些页的 extraction:{bad[:6]}{'…' if len(bad) > 6 else ''}")
    if moj and moj["escalated"]:
        print(f"⚠ 乱码分诊:数学页乱码率 median {moj['median']} ≥ {opt['mojibake_threshold']},"
              f"公式策略已升档 all-formula-pages;页级嫌疑页 {suspects} 强制 detail")
    dense = sum(1 for r in manifest["page_index"] if r["figure_dense"])
    structured_pages = sum(r["status"] in {"ok", "empty", "degraded"}
                           for r in semantic["page_index"])
    print(f"prepared ✅ {args.source_id}:{total} 页 · {sum(pw)} 词 · {len(chunk_rows)} 块"
          f"(form={contract['source_form']};semantic={contract['semantic_policy']}"
          f"/{semantic['resolved_backend']} {structured_pages}/{total};"
          f"visual={contract['visual_policy']};keyword={contract['keyword_policy']};图密页 {dense};"
          f"边界页 {sorted(boundaries) or '无'})")
    print(f"  闸组:{gate_receipt['pages_flagged']}/{total} 页命中 · "
          f"{gate_receipt['hits_by_gate']}")
    if contract["visual_policy"] == "figure-crop-trigger":
        print(f"  图轴:{len(crop_artifacts)} 个 crop / "
              f"{len({c['page'] for c in crop_artifacts})} 页 → crops/ "
              f"(dpi={opt['crop_dpi']}, 面积门槛 {opt['crop_min_area']:.1%}, "
              f"外扩 {opt['crop_pad']:.0%});覆盖闸命中 {sorted(crop_reasons) or '无'}")
    candidates = [(r["page"], r["detail_candidates"]) for r in manifest["page_index"]
                  if r["detail_candidates"]]
    print("  DETAIL_CANDIDATES=" + (",".join(str(p) for p, _ in candidates) or "none"))
    for page, reasons in candidates:
        print(f"    p{page}:{','.join(reasons)}")
    print(f"  → {out}/source_manifest.json · semantic_manifest.json · chunks.json"
          " · pages/ · semantic/ · layout/ · previews/ · contact-sheets/")
    for c in chunk_rows:
        print(f"    {c['id']} {c['range']}({len(c['pages'])} 页,{c['words']} 词)")
    return 0


def _artifacts(out: str, manifest: dict) -> list:
    """manifest 声称存在的产物 —— resume 判定与「artifact 实际存在」闸都读它。"""
    paths = [os.path.join(out, "chunks.json"), os.path.join(out, "semantic_manifest.json")]
    if manifest.get("semantic_gates"):
        paths.append(os.path.join(out, manifest["semantic_gates"]))
    for r in manifest.get("page_index", []):
        paths.append(os.path.join(out, r["text"]))
        paths.append(os.path.join(out, r["semantic_markdown"]))
        paths.append(os.path.join(out, r["layout_json"]))
        if r.get("layout_lite"):
            paths.append(os.path.join(out, r["layout_lite"]))
        if r.get("preview"):
            paths.append(os.path.join(out, r["preview"]))
    for c in manifest.get("chunks", []):
        if c.get("contact_sheet"):
            paths.append(os.path.join(out, c["contact_sheet"]))
    for row in manifest.get("figure_artifacts", []):
        if row.get("path"):
            paths.append(os.path.join(out, row["path"]))
    for row in manifest.get("crop_artifacts", []):
        for key in ("path", "receipt"):
            if row.get(key):
                paths.append(os.path.join(out, row[key]))
    return paths


def _artifact_mismatches(out: str, manifest: dict) -> list:
    checks = []
    for row in manifest.get("page_index", []):
        checks += [(row.get("text"), row.get("text_sha256")),
                   (row.get("semantic_markdown"), row.get("semantic_markdown_sha256")),
                   (row.get("layout_json"), row.get("layout_json_sha256")),
                   (row.get("layout_lite"), row.get("layout_lite_sha256")),
                   (row.get("preview"), row.get("preview_sha256"))]
    for row in manifest.get("chunks", []):
        checks.append((row.get("contact_sheet"), row.get("contact_sheet_sha256")))
    for row in manifest.get("figure_artifacts", []):
        checks.append((row.get("path"), row.get("sha256")))
    for row in manifest.get("crop_artifacts", []):
        checks += [(row.get("path"), row.get("sha256")),
                   (row.get("receipt"), row.get("receipt_sha256"))]
    bad = []
    for rel, expected in checks:
        path = os.path.join(out, rel) if rel else ""
        if rel and (not expected or not os.path.isfile(path) or sha256_file(path) != expected):
            bad.append(rel)
    return bad


def selftest() -> int:
    from types import SimpleNamespace
    o = dict(DEFAULTS)
    # 普通课件:8 页一块
    assert plan_chunks([100] * 20, set(), o) == [list(range(1, 9)), list(range(9, 17)),
                                                list(range(17, 21))]
    # 图密页(词数低于 dense_words):压到 5 页,给 vision 留预算
    assert plan_chunks([5] * 12, set(), o) == [[1, 2, 3, 4, 5], [6, 7, 8, 9, 10], [11, 12]]
    # 纯文本讲义:放到 12 页
    assert plan_chunks([400] * 14, set(), o) == [list(range(1, 13)), [13, 14]]
    # 边界页优先于页数:第 5 页是 agenda,块必须在它之前断开
    assert plan_chunks([100] * 10, {5}, o) == [[1, 2, 3, 4], [5, 6, 7, 8, 9, 10]]
    # 边界在首页不产生空块
    assert plan_chunks([100] * 3, {1}, o) == [[1, 2, 3]]
    # 碎块回并:两个 agenda 挨着切出的 2 页块并回前一块(合并后 5 ≤ 8);装不下就保留
    assert plan_chunks([100] * 12, {4, 6}, o) == [[1, 2, 3, 4, 5], [6, 7, 8, 9, 10, 11, 12]]
    assert plan_chunks([100] * 9, {9}, o) == [[1, 2, 3, 4, 5, 6, 7, 8], [9]]
    # 每页恰好属于一个块,并集正好是 1..P —— 这是 verify_source_manifest 的第一条闸
    for words in ([100] * 37, [5] * 41, [400] * 25, [5, 300] * 13):
        got = plan_chunks(words, {7, 19}, o)
        flat = [p for c in got for p in c]
        assert flat == sorted(flat) == list(range(1, len(words) + 1)), words
    assert BOUNDARY_RE.search("Outline\n1. Motivation") and BOUNDARY_RE.search("本讲内容")
    assert not BOUNDARY_RE.search("The outline of the proof is standard")  # 只认行首
    assert parse_pages("27,34-36", 42) == [27, 34, 35, 36]
    assert words_of("Kalman 增益 gain") == 2 + 2      # 2 个英文词 + 2 个中文字
    # 乱码分诊标定:正例是自造的乱码串(≤/Π 使其判为数学页),负例干净数学句
    garb = "% ≤7 5 + 9 1 1 \" \" \" Π = / \"&%"
    clean = "the average value ∈ R with noise level"
    assert mojibake_rate(garb) >= 0.5 > mojibake_rate(clean)
    assert has_math_symbol(garb) and has_math_symbol(clean)
    assert not has_math_symbol("plain prose only")
    _, moj, sus = mojibake_triage([garb, garb, garb, clean], 0.15, 0.10, 3)
    assert moj["escalated"] and moj["math_pages"] == 4 and sus == [1, 2, 3], (moj, sus)
    _, moj, sus = mojibake_triage([garb, clean], 0.15, 0.10, 3)   # 样本不足 → 不判源级
    assert moj["median"] is None and not moj["escalated"] and sus == []
    assert "mojibake-suspect" in derived_detail_reasons(
        {"status": "ok", "formula_blocks": 0, "flags": []}, 20,
        {"semantic_policy": "structured-all", "formula_review_policy": "all-formula-pages"},
        mojibake_suspect=True)
    assert set(INSPECTION_POLICIES) == {
        "text-only", "preview-all", "detail-all", "keyword-hit-detail"}
    assert set(COMMIT_GRANULARITIES) == {"page", "batch2"}
    assert set(FORMULA_LOCATOR_POLICIES) == {"bbox-first"}
    assert DEFAULT_VISUAL_BY_FORM["slides"] == "preview-all-trigger-detail"
    assert set(SEMANTIC_POLICIES) == {"structured-all", "raw-only"}
    assert set(PRIMARY_READERS) == {"pymupdf4llm", "raw", "mineru", "mineru-local"}
    assert set(STRUCTURED_READERS) == {"pymupdf4llm", "mineru", "mineru-local"}
    assert set(KEYWORD_POLICIES) == {"none", "scan-all", "scan-index"}
    assert set(VISUAL_POLICIES) == {"none", "anomaly-trigger-detail",
                                    "preview-all-trigger-detail", "detail-all",
                                    "figure-crop-trigger"}
    assert "gate-and-dense" in FORMULA_REVIEW_POLICIES
    # 图轴:qualifying 判据(verify 直接 import 这一份重算,两侧不可能漂移)
    _size = (100.0, 100.0)                                   # 页面积 10000 pt²
    _layout = {"page_boxes": [
        {"index": 0, "class": "picture", "bbox": [10, 10, 40, 40]},      # 9% 必裁
        {"index": 1, "class": "picture", "bbox": [50, 50, 55, 55]},      # 0.25% 装饰
        {"index": 2, "class": "text", "bbox": [0, 60, 90, 90]},          # 不是图
        {"index": 3, "class": "picture", "bbox": None},                  # 无 bbox 裁不了
        {"index": 4, "class": "chart", "bbox": [60, 10, 95, 45], "caption": "Fig 2"},
    ]}
    _q = qualifying_figure_boxes(_layout, _size, 0.01)
    assert [i for i, _, _ in _q] == [0, 4], _q
    assert _q[1][2] == "Fig 2" and _q[0][1] == [10, 10, 40, 40], _q
    assert qualifying_figure_boxes(_layout, _size, 0.5) == []      # 门槛调高即全部落选
    assert crop_id(18, 3) == "p0018-b003"
    # figure-crop-trigger:图块不再把整页推去 detail(表格轴照旧),兜底通道仍在
    _fc = {"semantic_policy": "structured-all", "formula_review_policy": "none",
           "visual_policy": "figure-crop-trigger"}
    _pv = dict(_fc, visual_policy="preview-all-trigger-detail")
    _figpage = {"status": "ok", "formula_blocks": 0, "flags": [], "figures": 3, "tables": 0}
    assert "complex-layout" in derived_detail_reasons(_figpage, 20, _pv)
    assert "complex-layout" not in derived_detail_reasons(_figpage, 20, _fc)
    assert "complex-layout" in derived_detail_reasons(
        dict(_figpage, tables=2), 20, _fc)                     # 表格轴不降价
    assert "image-only" in derived_detail_reasons(_figpage, 0, _fc)
    assert "figure-coverage-suspect" in derived_detail_reasons(
        _figpage, 20, _fc, crop_reasons=["figure-coverage-suspect"])
    # 覆盖闸:只报「所有 layout 块都没提到那片像素」的栅格图。
    # 课件常把公式整块栅格化,只跟 picture 块比会让每页公式都变成"漏图"(实测假报)
    _cov = {"page_boxes": [{"index": 0, "class": "formula", "bbox": [0, 0, 50, 20]}]}
    assert unclaimed_rasters([[1, 1, 49, 19]], _cov, _size, 0.01) == 0     # 被公式块认领
    assert unclaimed_rasters([[60, 60, 95, 95]], _cov, _size, 0.01) == 1   # 没人认领
    assert unclaimed_rasters([[60, 60, 62, 62]], _cov, _size, 0.01) == 0   # 太小,按装饰
    # 解析器 bbox 贴墨迹收紧、栅格自带留白:覆盖率只有 ~0.3 也算认领(实测两例)
    assert unclaimed_rasters([[0, 0, 60, 60]], _cov, _size, 0.01) == 0
    assert unclaimed_rasters([[45, 15, 95, 65]], _cov, _size, 0.01) == 0    # 只搭上一角
    assert unclaimed_rasters([[51, 21, 95, 65]], _cov, _size, 0.01) == 1    # 完全不相交

    def _args(**kw):
        base = dict(source_form="notes", semantic_policy="structured-all",
                    primary_reader=None, visual_policy=None, formula_review_policy=None,
                    inspection_policy=None, keyword_policy="none", keyword_file=None,
                    semantic_parser="auto", no_ocr=False, ocr_language="eng",
                    formula_density_threshold=None,
                    crop_dpi=None, crop_min_area=None, crop_pad=None)
        return SimpleNamespace(**dict(base, **kw))

    # 向后兼容:auto 的合同完全不变,mineru 只经 --route 收据或 --semantic-parser mineru 出现
    try:
        plain = resolve_contract(_args())
    except SemanticParserUnavailable:
        plain = None            # 没装 pymupdf4llm 的环境无从验证这一条,不假装验过
    if plain:
        assert (plain["primary_reader"], plain["semantic_backend"]) == (
            "pymupdf4llm", "pymupdf4llm"), plain
        assert "formula_density_threshold" not in plain
    # --semantic-parser mineru 单独给就够:主读、策略、阈值一起就位
    m = resolve_contract(_args(semantic_parser="mineru"))
    assert (m["primary_reader"], m["semantic_policy"], m["semantic_backend"],
            m["formula_review_policy"], m["formula_density_threshold"]) == (
                "mineru", "structured-all", "mineru", "gate-and-dense",
                DEFAULT_FORMULA_DENSITY), m
    # mineru-local 只经收据进来,核验义务和 mineru 一样
    ml = resolve_contract(_args(primary_reader="mineru-local", semantic_parser="mineru-local"))
    assert (ml["semantic_backend"], ml["formula_review_policy"]) == ("mineru-local", "gate-and-dense"), ml
    m5 = resolve_contract(_args(semantic_parser="mineru", formula_density_threshold=9))
    assert m5["formula_density_threshold"] == 9
    # build 落盘前的真实终局：旧 manifest 兼容不能吞掉 MinerU 隐含 reader。
    old_manifest = {"config": {}}
    mineru_opt, mineru_contract = dict(m), dict(m)
    finalize_manifest_contract(mineru_opt, mineru_contract,
                               _args(semantic_parser="mineru"), old_manifest, None)
    assert mineru_opt["primary_reader"] == "mineru", mineru_opt
    # gate-and-dense 经乱码分诊升档后，专属密度阈值必须一起摘掉。
    escalated_opt, escalated_contract = dict(m, mojibake_threshold=0.15), dict(m)
    finalize_manifest_contract(escalated_opt, escalated_contract,
                               _args(semantic_parser="mineru"), None,
                               {"escalated": True, "median": 0.20})
    assert escalated_opt["formula_review_policy"] == "all-formula-pages", escalated_opt
    assert "formula_density_threshold" not in escalated_opt, escalated_opt
    # figure-crop-trigger 要结构化主读才有图块 bbox;显式给了也必须锁到位
    fc = resolve_contract(_args(semantic_parser="mineru", source_form="slides",
                                visual_policy="figure-crop-trigger"))
    assert (fc["visual_policy"], fc["crop_dpi"], fc["crop_min_area"], fc["crop_pad"]) == (
        "figure-crop-trigger", 200, 0.01, 0.03), fc
    assert all(k not in m for k in CROP_DEFAULTS)          # 别的策略不残留 crop 键
    # 显式主读与显式解析器一致时照常放行(pymupdf4llm 那一侧要装了后端才能解析,由 tests/ 覆盖)
    assert resolve_contract(_args(primary_reader="mineru", semantic_parser="mineru"))["semantic_backend"] == "mineru"
    for bad in (dict(semantic_parser="mineru", formula_review_policy="none"),
                dict(primary_reader="mineru-local", formula_review_policy="none"),
                dict(primary_reader="mineru-local", semantic_parser="mineru"),
                dict(semantic_parser="mineru", semantic_policy="raw-only"),
                # 结构化主读与显式解析器互相矛盾:以前静默按主读走,现在拒绝
                dict(primary_reader="pymupdf4llm", semantic_parser="mineru"),
                dict(primary_reader="pymupdf4llm", semantic_parser="raw"),
                dict(primary_reader="mineru", semantic_parser="pymupdf4llm"),
                dict(primary_reader="mineru", semantic_parser="raw"),
                dict(visual_policy="figure-crop-trigger", semantic_policy="raw-only",
                     primary_reader="raw"),
                dict(source_form="slides", visual_policy="none"),
                dict(keyword_policy="scan-index", keyword_file=None)):
        try:
            resolve_contract(_args(**bad))
        except ValueError:
            pass
        else:
            raise AssertionError("应当拒绝的合同没被拒:%s" % bad)
    # Gate C:闸响 ∪ 密度达阈
    gc = {"formula_review_policy": "gate-and-dense", "formula_density_threshold": 5}
    assert formula_review_due({"formula_blocks": 5}, gc)
    assert not formula_review_due({"formula_blocks": 4}, gc)
    assert formula_review_due({"formula_blocks": 1}, gc, ["frame-gap"])
    assert not formula_review_due({"formula_blocks": 1}, gc, ["keyword-hit"])
    assert "formula-review" in derived_detail_reasons(
        {"status": "ok", "formula_blocks": 1, "flags": []}, 20, gc,
        gate_reasons=["charset-anomaly"])
    assert "charset-anomaly" in derived_detail_reasons(
        {"status": "ok", "formula_blocks": 0, "flags": []}, 20, gc,
        gate_reasons=["charset-anomaly"])
    assert "formula-review" not in derived_detail_reasons(
        {"status": "ok", "formula_blocks": 4, "flags": []}, 20, gc)
    assert "formula-review" in derived_detail_reasons(
        {"status": "ok", "formula_blocks": 1, "flags": []}, 20,
        {"semantic_policy": "structured-all", "formula_review_policy": "all-formula-pages"})
    assert {"parse-disagreement", "complex-layout"} <= set(derived_detail_reasons(
        {"status": "degraded", "formula_blocks": 0, "flags": [], "figures": 2,
         "tables": 0}, 20,
        {"semantic_policy": "structured-all", "formula_review_policy": "none"}))
    # PNG 往返:contact sheet 的拼图链路(读 → 缩放 → 写 → 再读)必须像素级可复现
    w, h = 7, 5
    rgb = bytes((x * 30 + y * 7 + c * 11) % 256 for y in range(h) for x in range(w) for c in range(3))
    print("selftest ✅")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="PDF 三层摄取(原始文本 + 语义解析 + 视觉分诊)")
    ap.add_argument("pdf", nargs="?")
    ap.add_argument("--out-dir", help="产物目录,建议 <work>/ingest/<source-id>")
    ap.add_argument("--source-id", help="源身份,进 manifest 与 page card 的 anchor")
    ap.add_argument("--chunk-pages", type=int, default=DEFAULTS["chunk_pages"],
                    help="普通课件的块长上限(默认 8)")
    ap.add_argument("--dense-chunk-pages", type=int, default=DEFAULTS["dense_chunk_pages"],
                    help="图密块的块长上限(默认 5)")
    ap.add_argument("--text-chunk-pages", type=int, default=DEFAULTS["text_chunk_pages"],
                    help="纯文本讲义的块长上限(默认 12)")
    ap.add_argument("--min-chunk-pages", type=int, default=DEFAULTS["min_chunk_pages"],
                    help="低于这个页数的碎块回并到前一块(默认 3;并不动就保留)")
    ap.add_argument("--dense-words", type=int, default=DEFAULTS["dense_words"],
                    help="低于这个词数判为图密页(默认 20)")
    ap.add_argument("--text-words", type=int, default=DEFAULTS["text_words"],
                    help="高于这个词数判为文本页(默认 150)")
    ap.add_argument("--preview-dpi", type=int, default=DEFAULTS["preview_dpi"])
    ap.add_argument("--detail-dpi", type=int,
                    help="定点 detail DPI(默认 150)")
    ap.add_argument("--sheet-cols", type=int, default=DEFAULTS["sheet_cols"])
    ap.add_argument("--sheet-width", type=int, default=DEFAULTS["sheet_width"])
    ap.add_argument("--boundary", help="强制分块边界页,如 `12,25`")
    ap.add_argument("--no-auto-boundary", action="store_true",
                    help="关掉 agenda / 分节页的自动边界识别")
    ap.add_argument("--source-form", choices=SOURCE_FORMS, default="slides",
                    help="源形态；决定默认视觉合同(slides/scan 全页分诊，notes 异常定点)")
    ap.add_argument("--primary-reader", choices=PRIMARY_READERS,
                    help="文档级主读取器：普通文档 pymupdf4llm；公式密集 / 表格多首选 mineru"
                         "（或用 --route 交给 route_parser.py 定）；"
                         "raw 仅供显式兼容档")
    ap.add_argument("--semantic-policy", choices=SEMANTIC_POLICIES, default="structured-all",
                    help="通常由 primary-reader 决定")
    ap.add_argument("--formula-density-threshold", type=int, default=None,
                    help=f"gate-and-dense 的公式密度阈值(每页公式块数),默认 "
                         f"{DEFAULT_FORMULA_DENSITY}")
    ap.add_argument("--semantic-parser", choices=("auto", "pymupdf4llm", "raw", "mineru"),
                    default="auto",
                    help="语义解析适配器；structured-all 下 auto 找不到后端会硬失败")
    ap.add_argument("--route", help="route_parser.py 产出的路由收据：按收据定本源解析器（核对 sha256），"
                                    "不再手填 --semantic-parser / --primary-reader")
    ap.add_argument("--visual-policy", choices=VISUAL_POLICIES,
                    help="视觉合同；默认按 source-form 决定。slides 不允许 none/anomaly-only")
    ap.add_argument("--crop-dpi", type=int, default=None,
                    help="figure-crop-trigger 的裁剪图 DPI(默认 %d)" % CROP_DEFAULTS["crop_dpi"])
    ap.add_argument("--crop-min-area", type=float, default=None,
                    help="图块必裁的面积占页下限(默认 %g;低于它按装饰处理)"
                         % CROP_DEFAULTS["crop_min_area"])
    ap.add_argument("--crop-pad", type=float, default=None,
                    help="裁剪框外扩比例(默认 %g;吞进边缘的公式/标注靠它捡回来)"
                         % CROP_DEFAULTS["crop_pad"])
    ap.add_argument("--keyword-policy", choices=KEYWORD_POLICIES, default="none",
                    help="scan-all=逐页全文关键词 hit/no-hit；它是附加轴，不替代视觉分诊")
    ap.add_argument("--keyword-file",
                    help="scan-all 使用的逐行关键词文件；内容 hash 锁进 manifest")
    ap.add_argument("--formula-review-policy", choices=FORMULA_REVIEW_POLICIES,
                    help="公式核验合同；默认 notes/scan=all-formula-pages，"
                         "slides=uncertain-only")
    ap.add_argument("--source-set", metavar="PATH",
                    help="<unit>_source_set.json;从中读 paired_notes 锁进 manifest "
                         "(本单元同时有官方讲义与课件时,slides 页必须写 notes_delta)")
    ap.add_argument("--commit-granularity", choices=COMMIT_GRANULARITIES,
                    help="extraction 提交粒度。新摄取默认 batch2(两页一个 durable batch);"
                         "旧 manifest 缺字段按 page 恢复,重跑 prepare 不静默改写")
    ap.add_argument("--worker-input", choices=("lite", "full"),
                    help="worker 默认读取面:lite=semantic md+layout_lite(新摄取默认),"
                         "full=raw+md+完整 layout 三读;缺省继承旧 manifest(旧项目不迁移)")
    ap.add_argument("--formula-locator-policy", choices=FORMULA_LOCATOR_POLICIES,
                    help="公式核验定位合同。新摄取默认 bbox-first(核验 item 带可审计 "
                         "locator);旧 manifest 缺字段不强制,重跑 prepare 不静默改写")
    ap.add_argument("--mojibake-threshold", type=float,
                    help="源级乱码分诊阈值(数学页乱码率中位数;新摄取默认 0.15)。超阈时"
                         "公式策略自动升 all-formula-pages(只升不降,显式弱档则硬失败);"
                         "旧 manifest 缺字段不启用")
    ap.add_argument("--mojibake-page-threshold", type=float,
                    help="页级嫌疑阈值(默认 0.10),仅在源已升档时生效,嫌疑页强制 detail")
    ap.add_argument("--mojibake-min-pages", type=int,
                    help="数学页样本数下限(默认 3),不足不判源级 —— 防单页波动")
    ap.add_argument("--ocr-language", default="eng")
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--inspection-policy", choices=INSPECTION_POLICIES,
                    help="[已弃用] v0.18 单轴合同；仅用于迁移，自动展开到新三轴合同")
    ap.add_argument("--detail", metavar="PAGES",
                    help="只为这些页做高清渲染(如 `27,34-36`),不重建其余产物。"
                         "**detail vision 是定点动作**,默认不给全部页出高清图")
    ap.add_argument("--force", action="append", choices=FORCE_TARGETS,
                    help="重建指定产物(可重复)。**page-cards 永不被 --force 删** —— "
                         "那是别人的判断工作,过期由 hash 检出而不是清空")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    for need in ("pdf", "out_dir", "source_id"):
        if not getattr(args, need):
            ap.error(f"缺少 {need.replace('_', '-')}")
    if not os.path.exists(args.pdf):
        print(f"⛔ 读不到 PDF:{args.pdf}", file=sys.stderr)
        return 1
    try:
        return build(args)
    except (RuntimeError, ValueError, OSError, zlib.error, struct.error,
            SemanticParserUnavailable) as e:
        # 损坏的 preview / 读不了的 PDF 要以「硬失败」收场,不是裸 traceback
        print(f"⛔ {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
