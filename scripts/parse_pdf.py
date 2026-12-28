#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""PDF 语义摄取适配层：逐页 Markdown + layout JSON，不替代原始 PDF 证据。

默认后端 ``auto`` 优先使用 PyMuPDF4LLM；没有可用结构化后端时只允许显式
``raw-only`` 合同使用内置 raw 后端。调用方不得把 raw fallback 冒充结构化解析成功。

本脚本也可独立运行，但主流程由 ``prepare_slides.py`` 调用 ``parse_document``，从而复用
已经按页切好的 ``pdftotext`` 原始文本。
"""
import argparse
import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import os
import re
import subprocess
import sys

import semantic_gates

SCHEMA_VERSION = 2
BACKENDS = ("auto", "pymupdf4llm", "raw", "mineru", "mineru-local")   # mineru-local 只读导入的缓存,不上传
SEMANTIC_STATUS = {"ok", "empty", "degraded", "error"}

# MinerU content_list 块类型 → 现有 layout schema 的 page_boxes class。
# 只有 equation/table 会进 semantic_blocks(与 pymupdf4llm 一致);正文块留在 page_boxes ——
# _lite() 逐字节复制 semantic_blocks,把正文塞进去等于整页文本重复两遍,正好毁掉 lite 的存在理由。
MINERU_BOX_CLASS = {
    "text": "text", "header": "header", "footer": "footer",
    "page_number": "page-number", "page_footnote": "footnote", "ref_text": "text",
    "equation": "formula", "table": "table", "image": "picture", "chart": "picture",
    "code": "code",
}
MINERU_TEXT_KEYS = ("text", "table_body", "code_body", "content")

FORMULA_PATTERNS = (
    re.compile(r"\$\$(.+?)\$\$", re.S),
    re.compile(r"\\\[(.+?)\\\]", re.S),
    re.compile(r"\\\((.+?)\\\)", re.S),
    re.compile(r"\\begin\{(equation\*?|align\*?|aligned|cases|[bpvBV]?matrix)\}"
               r"(.+?)\\end\{\1\}", re.S),
    re.compile(r"(?<!\\)(?<!\$)\$([^$\n]+?)\$(?!\$)")
)
# equation 块"看上去是数学"的最低判据:任一 LaTeX 定界符在场
_MATH_DELIM_RE = re.compile(r"\$|\\\(|\\\)|\\\[|\\\]|\\begin\{|\\end\{")


class SemanticParserUnavailable(RuntimeError):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _jsonable(value):
    """把 Rect / tuple / Path 等后端对象规整成稳定 JSON 值。"""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    try:
        return [_jsonable(v) for v in value]
    except TypeError:
        return str(value)


def resolve_backend(requested="auto", out_dir=None):
    """返回 (后端, 版本)。``out_dir`` 是摄取目录:MinerU 的版本要看缓存是云端来的还是本机导入的。"""
    if requested not in BACKENDS:
        raise ValueError("未知语义解析器 %r；可选 %s" % (requested, BACKENDS))
    if requested == "raw":
        return "raw", "builtin"
    # auto 不解析成 mineru(向后兼容硬约束):mineru 由 route_parser 收据经 --route 按文档选
    # (默认允许上云,--no-cloud 关;用户 2026-11-02 定),或 --semantic-parser mineru 指定。
    # 它是要花钱的云端调用,而且**必须配闸组**才允许落 parsed(见 semantic_gates.py)。
    if requested in ("mineru", "mineru-local"):
        import mineru_client
        return requested, mineru_client.backend_version(os.path.join(out_dir or "", "mineru"))
    available = importlib.util.find_spec("pymupdf4llm") is not None
    if requested == "pymupdf4llm" and not available:
        raise SemanticParserUnavailable(
            "缺少 pymupdf4llm；运行 `python3 scripts/bootstrap.py --pdf-semantic`，"
            "或显式选择 `--semantic-policy raw-only --semantic-parser raw`。"
            "raw fallback 不算 structured-all 成功")
    if available:
        try:
            version = importlib.metadata.version("pymupdf4llm")
        except importlib.metadata.PackageNotFoundError:
            version = "unknown"
        return "pymupdf4llm", version
    return "raw", "builtin"


def _bbox(block):
    value = block.get("bbox") if isinstance(block, dict) else None
    if isinstance(value, (list, tuple)) and len(value) == 4:
        return _jsonable(value)
    return None


def _math_syntax_signals(markdown):
    """只报可确定的结构异常，不伪造概率式 confidence。"""
    text = markdown or ""
    signals = []
    unescaped_dollars = re.findall(r"(?<!\\)\$", text)
    if len(unescaped_dollars) % 2:
        signals.append("math-delimiter-unbalanced")
    for left, right, name in ((r"\(", r"\)", "inline-math"),
                              (r"\[", r"\]", "display-math")):
        if text.count(left) != text.count(right):
            signals.append(name + "-delimiter-unbalanced")
    begins = re.findall(r"\\begin\{([^}]+)\}", text)
    ends = re.findall(r"\\end\{([^}]+)\}", text)
    if sorted(begins) != sorted(ends):
        signals.append("latex-environment-unbalanced")
    if "\ufffd" in text:
        signals.append("replacement-character")
    return sorted(set(signals))


def _formula_spans(markdown):
    """返回互不重叠的公式片段；位置是 Markdown 字符偏移，便于稳定回溯。"""
    found = []
    for pattern in FORMULA_PATTERNS:
        for match in pattern.finditer(markdown or ""):
            start, end = match.span()
            if any(not (end <= a or start >= b) for a, b, _ in found):
                continue
            found.append((start, end, match.group(0).strip()))
    return sorted(found)


def _semantic_blocks(page, markdown, page_boxes):
    formula_boxes = [b for b in page_boxes if isinstance(b, dict) and any(
        token in str(b.get("class", "")).lower() for token in ("formula", "equation", "math"))]
    blocks = []
    spans = _formula_spans(markdown)
    for n, (start, end, parsed) in enumerate(spans, 1):
        bbox = _bbox(formula_boxes[n - 1]) if n <= len(formula_boxes) else None
        signals = ["formula-present"]
        if bbox is None:
            signals.append("formula-missing-bbox")
        if _math_syntax_signals(parsed):
            signals += _math_syntax_signals(parsed)
        blocks.append({
            "id": "p%04d-f%03d" % (page, n),
            "kind": "formula",
            "parsed_text": parsed,
            "markdown_span": [start, end],
            "bbox": bbox,
            "signals": sorted(set(signals)),
        })
    # markdown 无 span 而 layout 有 formula box = 公式被后端栅格化成图(旧 LaTeX PDF 常见)。
    # 不补发块的话 formula_blocks 恒为 0,连 all-formula-pages 都一页不触发(死代码)。
    # 补发的块 parsed 可为空,核验只能走 detail 图,verified 从图重建。
    for n, box in enumerate(formula_boxes[len(spans):], len(spans) + 1):
        parsed = str(box.get("text") or "")
        bbox = _bbox(box)
        signals = {"formula-present", "formula-not-in-markdown"}
        if bbox is None:
            signals.add("formula-missing-bbox")
        signals |= set(_math_syntax_signals(parsed))
        blocks.append({
            "id": "p%04d-f%03d" % (page, n),
            "kind": "formula",
            "parsed_text": parsed,
            "markdown_span": None,
            "bbox": bbox,
            "signals": sorted(signals),
        })
    tables = [b for b in page_boxes if isinstance(b, dict)
              and str(b.get("class", "")).lower() == "table"]
    for n, block in enumerate(tables, 1):
        bbox = _bbox(block)
        signals = ["table-present"] + (["table-missing-bbox"] if bbox is None else [])
        blocks.append({
            "id": "p%04d-t%03d" % (page, n),
            "kind": "table",
            "parsed_text": str(block.get("text") or ""),
            "markdown_span": None,
            "bbox": bbox,
            "signals": signals,
        })
    return blocks


def _mineru_page_sizes(cache_dir, total):
    """逐页 (宽, 高)，PDF 点。

    content_list 的 bbox 是 **×1000 归一化**（实测 616/1920 → 320）；layout.json 的
    ``page_size`` 实测就是 PDF MediaBox 点值（A4 [595,841]、16:9 幻灯 [1920,1080]，
    与 pdfinfo 一致）。用它反归一化，bbox 才与 pymupdf4llm 同坐标系、也才对得上 detail 渲染图。
    缺 layout.json 直接报错：留着归一化坐标冒充点值 = 静默给出错误 locator。
    **非法 page_size(≤0 / 非数值)与缺 layout.json 同待遇**：拿 [0,0] 反归一化，
    每个 bbox 都会算成 [0,0,0,0] —— 一整份"定位器齐全"的假台账，比报错难查得多。
    """
    path = os.path.join(cache_dir, "layout.json")
    if not os.path.isfile(path):
        raise RuntimeError("MinerU 结果缺 layout.json，拿不到 page_size —— "
                           "bbox 无法反归一化成 PDF 点。删掉 %s 重新解析" % cache_dir)
    with open(path, encoding="utf-8") as f:
        info = (json.load(f) or {}).get("pdf_info") or []
    sizes, bad = [], []
    for index, page in enumerate(info, 1):
        size = (page or {}).get("page_size")
        sizes.append(tuple(size) if _valid_size(size) else None)
        if size is not None and sizes[-1] is None:
            bad.append((index, size))
    if bad:
        raise RuntimeError("MinerU layout.json 的 page_size 非法(必须是两个正数)：%s —— "
                           "反归一化会静默产出错误 locator。删掉 %s 重新解析"
                           % (bad[:5], cache_dir))
    fallback = next((s for s in sizes if s), None)
    if fallback is None:
        raise RuntimeError("MinerU layout.json 没有任何 page_size")
    return [(sizes[i] if i < len(sizes) and sizes[i] else fallback) for i in range(total)]


def _valid_size(size):
    return (isinstance(size, (list, tuple)) and len(size) == 2 and
            all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
                for v in size))


def _mineru_bbox(value, size):
    """×1000 归一化 bbox → PDF 点；几何上不可能的框一律作废(返回 None)。

    负坐标、零/负面积、越出页面的框都是解析器出错的证据。留着它比丢掉更糟：
    裁剪轴会照着这个窗口裁一张空图或错图送给 Vision，而"有 locator"看上去是干净的。
    作废后走 ``*-missing-bbox`` / ``invalid-bbox`` 信号把该页推去人工核验。
    """
    if not (isinstance(value, (list, tuple)) and len(value) == 4):
        return None
    w, h = size
    try:
        box = [round(float(value[0]) / 1000 * w), round(float(value[1]) / 1000 * h),
               round(float(value[2]) / 1000 * w), round(float(value[3]) / 1000 * h)]
    except (TypeError, ValueError):
        return None
    # 1pt 余量吸收反归一化取整(gold 15 源 4513 框实测零越界,余量只为真实数据留刻度)
    if box[0] < 0 or box[1] < 0 or box[2] <= box[0] or box[3] <= box[1] or \
            box[2] > w + 1 or box[3] > h + 1:
        return None
    return box


def _mineru_markdown(item):
    """一个 content_list 块的 Markdown 呈现。equation 的 text 自带 ``$$…$$``，原样留着 ——
    现有 parsed_text 形制就是含定界符的（见 selftest 的 ``"$x+y$"``）。"""
    kind = item.get("type")
    if kind == "equation":
        return str(item.get("text") or "").strip()
    if kind == "table":
        caption = " ".join(str(c) for c in (item.get("table_caption") or []))
        body = str(item.get("table_body") or "").strip()
        return (caption + "\n\n" + body).strip() if caption else body
    if kind == "code":
        return "```%s\n%s\n```" % (item.get("sub_type") or "",
                                   str(item.get("code_body") or "").rstrip())
    if kind in {"image", "chart"}:
        caption = " ".join(str(c) for c in (item.get(kind + "_caption") or []))
        body = str(item.get("content") or "").strip()
        parts = ["![%s](%s)" % (caption, item.get("img_path") or "")]
        if body:
            parts.append(body)
        return "\n\n".join(parts)
    text = str(item.get("text") or "").strip()
    level = item.get("text_level")
    if kind == "text" and isinstance(level, int) and 1 <= level <= 6:
        return "#" * level + " " + text
    return text


def _mineru_render(page, items, size):
    """一页 content_list 块 → (markdown, page_boxes, semantic_blocks)。

    markdown_span 在拼装时同步记账，因此是精确字符偏移 —— 不像栅格化补发块那样只能给 None。
    """
    chunks, boxes, blocks = [], [], []
    offset = 0
    counts = {"formula": 0, "table": 0}
    for index, item in enumerate(items):
        text = _mineru_markdown(item)
        kind = item.get("type")
        raw_bbox = item.get("bbox")
        bbox = _mineru_bbox(raw_bbox, size)
        box = {"index": index, "class": MINERU_BOX_CLASS.get(kind, kind or "text"),
               "bbox": bbox,
               "text": next((str(item[k]) for k in MINERU_TEXT_KEYS if item.get(k)), "")}
        if bbox is None and isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
            # 后端给了框但它几何上不可能 —— 记下来,页级 `invalid-bbox` 信号靠它派生
            box["bbox_invalid"] = True
        if kind in {"image", "chart"}:
            # 图块的 caption 只活在 `<kind>_caption` 里,不在 MINERU_TEXT_KEYS 的任何一个键中。
            # 裁剪收据要带它(crop 脱离了整页上下文,没有 caption 就只剩一张无名图)。
            box["caption"] = " ".join(str(c) for c in (item.get(kind + "_caption") or [])).strip()
        boxes.append(box)
        span = None
        if text:
            span = [offset, offset + len(text)]
            chunks.append(text)
            offset += len(text) + 2          # "\n\n"
        if kind in {"equation", "table"}:
            sem = "formula" if kind == "equation" else "table"
            counts[sem] += 1
            parsed = text
            signals = {sem + "-present"}
            if bbox is None:
                signals.add(sem + "-missing-bbox")
            if sem == "formula":
                if span is None:
                    signals.add("formula-not-in-markdown")
                if not _MATH_DELIM_RE.search(parsed):
                    # 后端标了 equation 却没给定界符:parsed_text 原样存(它可能是对的),
                    # 但渲染面会把它当普通文本 —— 这页的公式要人看一眼
                    signals.add("formula-no-delimiter")
                signals |= set(_math_syntax_signals(parsed))
            blocks.append({
                "id": "p%04d-%s%03d" % (page, sem[0], counts[sem]),
                "kind": sem, "parsed_text": parsed, "markdown_span": span,
                "bbox": bbox, "signals": sorted(signals)})
    return "\n\n".join(chunks), boxes, blocks


def _mineru_document(pdf, out_dir, total, backend):
    """云端解析（或吃缓存）→ 逐页 (markdown, page_boxes, semantic_blocks)。mineru-local 只吃缓存，不上传。"""
    import mineru_client
    cache_dir = os.path.join(out_dir, "mineru")
    if backend == "mineru-local":
        path = mineru_client.read_local(pdf, cache_dir)
    else:
        path = mineru_client.fetch(pdf, cache_dir,
                                   data_id="m2sn_" + sha256_file(pdf)[:24])
    with open(path, encoding="utf-8") as f:
        content = json.load(f)
    if not isinstance(content, list):
        raise RuntimeError("MinerU content_list.json 不是数组：%s" % path)
    by_page = {}
    for item in content:
        if isinstance(item, dict) and isinstance(item.get("page_idx"), int):
            by_page.setdefault(item["page_idx"] + 1, []).append(item)
    extra = sorted(p for p in by_page if not 1 <= p <= total)
    if extra:
        raise RuntimeError("MinerU 返回了超出 %d 页范围的页号 %s —— 页对齐不成立，"
                           "拒绝把解析结果错挂到别的页上" % (total, extra[:5]))
    sizes = _mineru_page_sizes(cache_dir, total)
    return {p: _mineru_render(p, by_page.get(p, []), sizes[p - 1])
            for p in range(1, total + 1)}


def _semantic_status(markdown, signals):
    """degraded 的判据在两个后端间共用一份定义。"""
    serious = {"semantic-empty-vs-raw", "semantic-size-disagreement",
               "replacement-character", "math-delimiter-unbalanced",
               "inline-math-delimiter-unbalanced", "display-math-delimiter-unbalanced",
               "latex-environment-unbalanced",
               # 几何上不可能的 bbox = 解析器与页面尺寸互相矛盾,与 parse-disagreement 同族
               "invalid-bbox"}
    if serious & set(signals):
        return "degraded"
    return "ok" if (markdown or "").strip() else "empty"


def _ocr_participated(chunk):
    """只有后端结果明确留下 OCR 痕迹才标记；use_ocr=True 本身不代表实际 OCR。"""
    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if "ocr" in str(key).lower() and item not in (None, False, 0, "", "none"):
                    return True
                if walk(item):
                    return True
        elif isinstance(value, list):
            return any(walk(item) for item in value)
        return False
    return walk(chunk)


def _quality_signals(markdown, raw_text, semantic_blocks, ocr_used=False, page_boxes=()):
    signals = _math_syntax_signals(markdown)
    # raw 是对照证人,先净化再比 —— `<latexit>` base64 元数据页面上并不存在,
    # 却全是 \w 字符,会把 raw_units 灌到 20 倍(U2-exnotes-04 p2:8238 → 396),
    # 于是每一页都假报 semantic-size-disagreement → degraded → parse-disagreement。
    # 判据与闸组共用同一份定义(semantic_gates 只依赖标准库,导入无代价)。
    raw_text = semantic_gates.strip_text_layer_noise(raw_text)
    if raw_text.strip() and not (markdown or "").strip():
        signals.append("semantic-empty-vs-raw")
    if not raw_text.strip() and (markdown or "").strip():
        signals.append("semantic-recovered-content")
    raw_units = len(re.findall(r"[\w\u4e00-\u9fff]", raw_text or ""))
    md_units = len(re.findall(r"[\w\u4e00-\u9fff]", markdown or ""))
    if max(raw_units, md_units) >= 40 and min(raw_units, md_units) / max(raw_units, md_units) < .35:
        signals.append("semantic-size-disagreement")
    if ocr_used:
        signals.append("ocr-used")
    signals += [signal for block in semantic_blocks for signal in block.get("signals", [])
                if signal.endswith("missing-bbox") or
                signal in {"formula-not-in-markdown", "formula-no-delimiter"}]
    if any(isinstance(b, dict) and b.get("bbox_invalid") for b in page_boxes):
        signals.append("invalid-bbox")
    return sorted(set(signals))


def _flags(markdown, page_boxes, raw_text, semantic_blocks=None, ocr_used=False):
    classes = {str(b.get("class", "")).lower() for b in page_boxes if isinstance(b, dict)}
    flags = []
    for name in sorted(classes):
        if name:
            flags.append("has-" + name.replace("_", "-"))
    semantic_blocks = semantic_blocks or []
    if any(b.get("kind") == "formula" for b in semantic_blocks) or \
            re.search(r"(?:\$[^$]+\$|\\\(|\\\[|\\begin\{)", markdown or ""):
        flags.append("has-formula")
    signals = _quality_signals(markdown, raw_text, semantic_blocks, ocr_used, page_boxes)
    flags += signals
    if any(s.startswith("math-") or s.startswith("latex-") or
           s in {"replacement-character", "formula-missing-bbox",
                 "formula-not-in-markdown", "formula-no-delimiter"} for s in signals):
        flags.append("formula-uncertain")
    if "table-missing-bbox" in signals:
        flags.append("table-uncertain")
    return sorted(set(flags))


def _lite(layout):
    """worker 面的 layout 投影:去掉与 semantic md 重复的整页正文,保留裁决所需结构。

    semantic_blocks 必须与完整 layout **逐字节相同**——它是 parsed 原样复制与 locator
    照抄的来源,commit 校验器仍按完整 layout 对账,lite 漂移会在提交时被拒。
    boxes 只留 class/bbox(块集合比对、弃页裁决用),不带任何 text 字段。
    """
    boxes = [{"index": b.get("index"), "class": b.get("class"), "bbox": _bbox(b)}
             for b in layout.get("page_boxes") or [] if isinstance(b, dict)]
    lite = {"schema_version": 1, "page": layout.get("page"),
            "backend": layout.get("backend"), "boxes": boxes,
            "semantic_blocks": layout.get("semantic_blocks") or [],
            "semantic_signals": layout.get("semantic_signals") or []}
    if layout.get("error"):
        lite["error"] = layout["error"]
    return lite


def _write_page(out_dir, page, markdown, layout):
    md_rel = "semantic/p%04d.md" % page
    js_rel = "layout/p%04d.json" % page
    lite_rel = "layout_lite/p%04d.json" % page
    with open(os.path.join(out_dir, md_rel), "w", encoding="utf-8") as f:
        f.write((markdown or "").rstrip() + "\n")
    with open(os.path.join(out_dir, js_rel), "w", encoding="utf-8") as f:
        f.write(json.dumps(_jsonable(layout), ensure_ascii=False, indent=2) + "\n")
    with open(os.path.join(out_dir, lite_rel), "w", encoding="utf-8") as f:
        f.write(json.dumps(_jsonable(_lite(layout)), ensure_ascii=False, indent=2) + "\n")
    return md_rel, js_rel, lite_rel


def parse_document(pdf, out_dir, raw_texts, requested_backend="auto",
                   use_ocr=True, ocr_language="eng"):
    """解析一份 PDF，返回可嵌入 source manifest 的语义层清单。"""
    pdf = os.path.abspath(pdf)
    os.makedirs(os.path.join(out_dir, "semantic"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "layout"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "layout_lite"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "figures"), exist_ok=True)
    backend, version = resolve_backend(requested_backend, out_dir)
    total = len(raw_texts)
    rows = []

    if backend == "raw":
        for page, raw in enumerate(raw_texts, 1):
            status = "degraded" if raw.strip() else "empty"
            page_boxes = ([{"index": 0, "class": "raw-text", "bbox": None,
                            "text": raw}] if raw.strip() else [])
            semantic_blocks = _semantic_blocks(page, raw, page_boxes)
            signals = _quality_signals(raw, raw, semantic_blocks, page_boxes=page_boxes)
            flags = _flags(raw, page_boxes, raw, semantic_blocks)
            layout = {
                "schema_version": SCHEMA_VERSION,
                "page": page,
                "backend": "raw",
                "structured": False,
                "page_boxes": page_boxes,
                "semantic_blocks": semantic_blocks,
                "semantic_signals": signals,
            }
            md_rel, js_rel, lite_rel = _write_page(out_dir, page, raw, layout)
            rows.append({"page": page, "status": status, "markdown": md_rel,
                         "layout": js_rel, "layout_lite": lite_rel,
                         "flags": sorted(set(["raw-only"] + flags)),
                         "blocks": len(layout["page_boxes"]), "figures": 0,
                         "tables": 0,
                         "formula_blocks": sum(b["kind"] == "formula" for b in semantic_blocks),
                         "semantic_signals": signals})
    elif backend in ("mineru", "mineru-local"):
        pages = _mineru_document(pdf, out_dir, total, backend)
        for page, raw in enumerate(raw_texts, 1):
            markdown, boxes, semantic_blocks = pages[page]
            signals = _quality_signals(markdown, raw, semantic_blocks, page_boxes=boxes)
            flags = _flags(markdown, boxes, raw, semantic_blocks)
            layout = {
                "schema_version": SCHEMA_VERSION,
                "page": page,
                "backend": backend,
                "backend_version": version,
                "structured": True,
                "page_boxes": boxes,
                "semantic_blocks": semantic_blocks,
                "semantic_signals": signals,
            }
            md_rel, js_rel, lite_rel = _write_page(out_dir, page, markdown, layout)
            classes = [b["class"] for b in boxes]
            rows.append({"page": page, "status": _semantic_status(markdown, signals),
                         "markdown": md_rel, "layout": js_rel, "layout_lite": lite_rel,
                         "flags": flags, "blocks": len(boxes),
                         "figures": sum(c == "picture" for c in classes),
                         "tables": sum(c == "table" for c in classes),
                         "formula_blocks": sum(b["kind"] == "formula" for b in semantic_blocks),
                         "semantic_signals": signals})
    else:
        module = importlib.import_module("pymupdf4llm")
        chunks = module.to_markdown(
            pdf, page_chunks=True, write_images=True,
            image_path=os.path.join(out_dir, "figures"), force_text=True,
            use_ocr=bool(use_ocr), ocr_language=ocr_language,
            show_progress=False)
        if not isinstance(chunks, list):
            raise RuntimeError("pymupdf4llm page_chunks=True 未返回逐页列表")
        numbered = []
        for index, chunk in enumerate(chunks, 1):
            meta = chunk.get("metadata") if isinstance(chunk, dict) else {}
            page = meta.get("page_number", index) if isinstance(meta, dict) else index
            if isinstance(page, int):
                numbered.append((page, chunk))
        # 后端版本可能把 page_number 表示成 0-based 或 1-based；整份观测后统一归一化。
        shift = 1 if numbered and {p for p, _ in numbered} == set(range(total)) else 0
        by_page = {page + shift: chunk for page, chunk in numbered}
        for page, raw in enumerate(raw_texts, 1):
            chunk = by_page.get(page)
            if not isinstance(chunk, dict):
                layout = {"schema_version": SCHEMA_VERSION, "page": page,
                          "backend": backend, "error": "missing page chunk"}
                md_rel, js_rel, lite_rel = _write_page(out_dir, page, "", layout)
                rows.append({"page": page, "status": "error", "markdown": md_rel,
                             "layout": js_rel, "layout_lite": lite_rel,
                             "flags": ["missing-page-chunk"],
                             "blocks": 0, "figures": 0, "tables": 0})
                continue
            markdown = chunk.get("text") or ""
            boxes = chunk.get("page_boxes") or []
            semantic_blocks = _semantic_blocks(page, markdown, boxes)
            ocr_used = _ocr_participated(chunk)
            signals = _quality_signals(markdown, raw, semantic_blocks, ocr_used, boxes)
            flags = _flags(markdown, boxes, raw, semantic_blocks, ocr_used)
            status = _semantic_status(markdown, signals)
            normalized = _jsonable(chunk)
            normalized.update({"schema_version": SCHEMA_VERSION, "page": page,
                               "backend": backend, "backend_version": version,
                               "semantic_blocks": semantic_blocks,
                               "semantic_signals": signals})
            md_rel, js_rel, lite_rel = _write_page(out_dir, page, markdown, normalized)
            classes = [str(b.get("class", "")).lower() for b in boxes if isinstance(b, dict)]
            rows.append({"page": page, "status": status, "markdown": md_rel,
                         "layout": js_rel, "layout_lite": lite_rel,
                         "flags": flags, "blocks": len(boxes),
                         "figures": sum(c in {"picture", "figure", "image"} for c in classes),
                         "tables": sum(c == "table" for c in classes),
                         "formula_blocks": sum(b["kind"] == "formula" for b in semantic_blocks),
                         "semantic_signals": signals})

    result = {
        "schema_version": SCHEMA_VERSION,
        "generated_by": "parse_pdf.py schema %d" % SCHEMA_VERSION,
        "source_sha256": sha256_file(pdf),
        "pages": total,
        "requested_backend": requested_backend,
        "resolved_backend": backend,
        "backend_version": version,
        "structured": backend != "raw",
        "ocr": {"enabled": bool(use_ocr), "language": ocr_language},
        "page_index": rows,
        "status": "error" if any(r["status"] == "error" for r in rows) else "ok",
    }
    path = os.path.join(out_dir, "semantic_manifest.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result


def _run(*cmd):
    r = subprocess.run(cmd, text=True, capture_output=True)
    if r.returncode:
        raise RuntimeError("%s 失败：%s" % (cmd[0], r.stderr.strip()[:300]))
    return r.stdout


def _standalone_raw_texts(pdf):
    info = _run("pdfinfo", pdf)
    match = re.search(r"^Pages:\s*(\d+)", info, re.M)
    if not match:
        raise RuntimeError("pdfinfo 读不出页数")
    total = int(match.group(1))
    parts = _run("pdftotext", "-layout", pdf, "-").split("\f")
    while parts and not parts[-1].strip():
        parts.pop()
    return (parts[:total] + [""] * total)[:total]


def _selftest_mineru():
    # 反归一化:content_list 的 ×1000 坐标 → PDF 点(A4)
    assert _mineru_bbox([320, 201, 473, 331], (595, 841)) == [190, 169, 281, 278]
    assert _mineru_bbox(None, (595, 841)) is None
    items = [
        {"type": "text", "text": "Section", "text_level": 2, "bbox": [0, 0, 500, 50]},
        {"type": "text", "text": "$x$ is a number", "bbox": [0, 60, 500, 90]},
        {"type": "equation", "text": "$$\nx=1\n$$", "text_format": "latex",
         "bbox": [100, 100, 400, 200]},
        {"type": "table", "table_body": "<table><tr><td>a</td></tr></table>",
         "table_caption": [], "bbox": [0, 300, 500, 400]},
        {"type": "image", "img_path": "images/x.jpg", "image_caption": [],
         "content": "", "bbox": [0, 500, 500, 900]},
    ]
    md, boxes, blocks = _mineru_render(6, items, (1000, 1000))
    assert md.startswith("## Section"), md
    # 行内数学留在正文里 —— frame 闸的扫描面必须能在 text 块上看见它(实测踩过)
    assert "$x$ is a number" in md
    assert [b["class"] for b in boxes] == ["text", "text", "formula", "table", "picture"]
    assert [b["id"] for b in blocks] == ["p0006-f001", "p0006-t001"]
    formula = blocks[0]
    # parsed_text 保留 $$ 定界符,与 pymupdf4llm 分支同形制
    assert formula["parsed_text"] == "$$\nx=1\n$$"
    assert formula["bbox"] == [100, 100, 400, 200]
    assert md[formula["markdown_span"][0]:formula["markdown_span"][1]] == formula["parsed_text"]
    assert blocks[1]["parsed_text"].startswith("<table>")
    assert "formula-not-in-markdown" not in formula["signals"]
    assert "formula-no-delimiter" not in formula["signals"]
    # 空页不炸
    assert _mineru_render(1, [], (595, 841)) == ("", [], [])
    # 几何上不可能的 bbox 一律作废,并把整页推去 parse-disagreement(status=degraded)
    for bad in ([-100, -20, 200, 300], [900, 900, 1200, 1300], [50, 10, 50, 90],
                [10, 90, 90, 10], ["a", "b", "c", "d"]):
        assert _mineru_bbox(bad, (600, 800)) is None, bad
    assert _mineru_bbox([0, 0, 1000, 1000], (600, 800)) == [0, 0, 600, 800]
    _md, _boxes, _ = _mineru_render(
        1, [{"type": "image", "img_path": "x.png", "bbox": [-100, -20, 200, 300]}],
        (600, 800))
    assert _boxes[0]["bbox"] is None and _boxes[0]["bbox_invalid"] is True
    assert "invalid-bbox" in _quality_signals(_md, "raw", [], page_boxes=_boxes)
    assert _semantic_status(_md, _quality_signals(_md, "raw", [], page_boxes=_boxes)) == "degraded"
    # 非法 page_size 与缺 layout.json 同待遇:硬失败,不静默产出 [0,0,0,0] 定位器
    import tempfile as _tf
    for evil in ([0, 0], [-1, 5], ["a", "b"], [595]):
        with _tf.TemporaryDirectory() as _d:
            with open(os.path.join(_d, "layout.json"), "w") as _f:
                json.dump({"pdf_info": [{"page_size": evil}]}, _f)
            try:
                _mineru_page_sizes(_d, 1)
            except RuntimeError:
                pass
            else:
                raise AssertionError("非法 page_size %r 没有 fail-loud" % (evil,))
    # equation 没定界符:parsed_text 原样存,但该页要打 formula-uncertain
    _md2, _b2, _blk2 = _mineru_render(
        1, [{"type": "equation", "text": "x+y", "bbox": [10, 10, 90, 90]}], (100, 100))
    assert _blk2[0]["parsed_text"] == "x+y"
    assert "formula-no-delimiter" in _blk2[0]["signals"]
    assert "formula-uncertain" in _flags(_md2, _b2, "x+y", _blk2)


def selftest():
    _selftest_mineru()
    assert set(BACKENDS) == {"auto", "pymupdf4llm", "raw", "mineru", "mineru-local"}
    # 旧项目 manifest 的缓存键:云端版本号变了,所有已摄取的 MinerU 源会整层重建
    assert resolve_backend("mineru", "/nonexistent") == ("mineru", "api-v4/vlm")
    assert resolve_backend("raw") == ("raw", "builtin")
    # 向后兼容硬约束:auto 永远不会解析成 mineru(走不走 MinerU 由路由收据或 --semantic-parser 定)
    assert resolve_backend("auto")[0] in {"pymupdf4llm", "raw"}
    assert _jsonable((1, 2, {"x": (3, 4)})) == [1, 2, {"x": [3, 4]}]
    blocks = _semantic_blocks(7, "$x+y$", [{"class": "formula", "bbox": [1, 2, 3, 4]}])
    assert blocks == [{"id": "p0007-f001", "kind": "formula", "parsed_text": "$x+y$",
                       "markdown_span": [0, 5], "bbox": [1, 2, 3, 4],
                       "signals": ["formula-present"]}]
    flags = _flags("$x+y$", [{"class": "picture"}, {"class": "table"}], "raw", blocks)
    assert {"has-formula", "has-picture", "has-table"} <= set(flags)
    assert "math-delimiter-unbalanced" in _math_syntax_signals("$x")
    rastered = _semantic_blocks(7, "prose without any span",
                                [{"class": "formula", "bbox": [1, 2, 3, 4], "text": "x+y"}])
    assert rastered[0]["id"] == "p0007-f001" and rastered[0]["markdown_span"] is None
    assert "formula-not-in-markdown" in rastered[0]["signals"]
    assert "formula-uncertain" in _flags(
        "prose without any span", [{"class": "formula", "bbox": [1, 2, 3, 4]}],
        "raw", rastered)
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        pdf = os.path.join(d, "x.pdf")
        with open(pdf, "wb") as f:
            f.write(b"not parsed by raw backend")
        got = parse_document(pdf, d, ["alpha $x+y$", ""], "raw", False)
        assert got["structured"] is False and got["pages"] == 2
        assert got["page_index"][0]["status"] == "degraded"
        assert os.path.exists(os.path.join(d, "semantic/p0001.md"))
        assert os.path.exists(os.path.join(d, "layout/p0002.json"))
        assert got["page_index"][0]["layout_lite"] == "layout_lite/p0001.json"
        full = json.load(open(os.path.join(d, "layout/p0001.json")))
        lite = json.load(open(os.path.join(d, "layout_lite/p0001.json")))
        # lite 合同:semantic_blocks 与完整 layout 逐字节一致(parsed 复制来源),
        # boxes 不携带 text(不重复整页正文)。
        assert lite["semantic_blocks"] == full["semantic_blocks"]
        assert lite["semantic_blocks"], "lite 丢失公式块"
        assert all("text" not in b for b in lite["boxes"])
    print("selftest ✅")
    return 0


def main():
    ap = argparse.ArgumentParser(description="PDF → 逐页 Markdown / layout JSON 适配层")
    ap.add_argument("pdf", nargs="?")
    ap.add_argument("--out-dir")
    ap.add_argument("--backend", choices=BACKENDS, default="auto")
    ap.add_argument("--ocr-language", default="eng")
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.pdf or not args.out_dir:
        ap.error("需要 pdf 与 --out-dir")
    try:
        rows = _standalone_raw_texts(args.pdf)
        got = parse_document(args.pdf, args.out_dir, rows, args.backend,
                             not args.no_ocr, args.ocr_language)
        print("semantic ✅ %d 页 · backend=%s@%s · structured=%s" % (
            got["pages"], got["resolved_backend"], got["backend_version"],
            got["structured"]))
        return 0
    except (OSError, RuntimeError, ValueError, SemanticParserUnavailable) as exc:
        print("⛔ %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
