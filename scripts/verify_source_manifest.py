#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""源摄取台账验证器:证明**每一页都有与当前源绑定的产物、读取记录与裁决**。

它与 `--visual-manifest` 分工互不重叠,两条闸各关一类事故:

  * **源摄取台账**(本脚本)关「漏页、缺读取记录、重复页、过期缓存」——
    页集合与 `pdfinfo` 的真值对账,而不是采信模型自报的「内容页 N + 弃页 M」。
  * **视觉台账**(`verify_html.py --visual-manifest`)关「承重视觉没进成品」。

用法:
    verify_source_manifest.py <source_manifest.json> [更多 manifest…]
        [--stage writing --source-set <unit>_source_set.json] [--unit U3]
        [--emit <unit>_源摄取台账.json(必带 --source-set)]
        [--emit-evidence <unit>_证据索引.json] [--emit-visual <unit>_视觉台账.json [--no-dedupe]]
    verify_source_manifest.py --selftest

退出码:1 = 硬失败;2 = 参数错(含 --stage writing 不带 --source-set);0 = 通过或仅有警告。
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

SCHEMA_VERSION = 1                 # emitted ledger
SOURCE_SCHEMA_VERSION = 3
PAGE_CARD_SCHEMA_VERSION = 3
TEXT_STATUS = {"ok", "empty", "error"}
SEMANTIC_STATUS = {"ok", "empty", "degraded", "error"}
PREVIEW_STATUS = {"reviewed", "skipped", "missing"}
DETAIL_VISION = {"not-needed", "required", "reviewed", "blocked"}
SOURCE_FORMS = {"slides", "notes", "scan"}
SEMANTIC_POLICIES = {"structured-all", "raw-only"}
PRIMARY_READERS = {"pymupdf4llm", "raw", "mineru", "mineru-local"}
# 结构化主读:出逐页 layout/semantic_blocks 的那一类,必须锁 structured-all
# mineru-local = 本机导入的 MinerU 结果,闸组义务与 mineru 相同
MINERU_READERS = {"mineru", "mineru-local"}
STRUCTURED_READERS = {"pymupdf4llm"} | MINERU_READERS
VISUAL_POLICIES = {"none", "anomaly-trigger-detail", "preview-all-trigger-detail", "detail-all",
                   "figure-crop-trigger"}
# figure-crop-trigger:逐页 preview 分诊照旧,但图页的 Vision 输入从整页 detail 换成
# 按 layout bbox 裁出的 crop;整页 detail 只留给兜底触发。qualifying crop 必须被页卡闭合。
CROP_POLICIES = {"figure-crop-trigger"}
# scan-index:命中只做检索锚,不强制 detail(scan-all 的旧语义原样保留)
KEYWORD_POLICIES = {"none", "scan-all", "scan-index"}
KEYWORD_SCAN = {"not-applicable", "pending", "scanned-no-hit", "scanned-hit"}
KEYWORD_SCANNING = {"scan-all", "scan-index"}
# gate-and-dense = 闸响页 ∪ 公式密度达阈页;判据从 prepare_slides.formula_review_due 单源导入
FORMULA_REVIEW_POLICIES = {"none", "uncertain-only", "key-formulas", "all-formula-pages",
                           "gate-and-dense"}
# 提交粒度:旧 manifest 缺字段 = page(逐页语义不变);batch2 只在新 manifest 里显式锁定
COMMIT_GRANULARITIES = {"page", "batch2"}
# 公式定位合同:bbox-first 要求核验 item 带可审计 locator(bbox 照抄;缺 bbox 才
# markdown_span+相邻描述)。旧 manifest 缺字段 = 不强制迁移。
FORMULA_LOCATOR_POLICIES = {"bbox-first"}
# worker 读取面:lite = semantic md + layout_lite(去正文重复投影),raw/完整 layout 按触发加读;
# full/缺省 = 旧三读流程。公式真值链不经过 lite —— parsed 对账仍按完整 layout。
WORKER_INPUTS = {"lite", "full"}
# visual id 命名合同:source-prefixed-v1 要求 figures[].id = <source_id>-pNNNN-<slug>
# (源前缀防跨源撞号、页命名空间防同源跨页撞号;S6 撞号事故的沉淀)。
# 旧 manifest 缺字段 = 不强制,仅 warning;新摄取由 prepare_slides 落盘锁定。
# 反重言闸的样本下限:见 check_source 里那段推导(已裁决语料的单值源最大 n=2)。
BRIDGE_ACTION_MIN_SAMPLE = 8
VISUAL_ID_POLICIES = {"source-prefixed-v1"}
VISUAL_ID_SLUG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SEMANTIC_REVIEW_STATUS = {"not-needed", "confirmed", "corrected", "unresolved"}
SEMANTIC_REVIEW_RESULTS = {"confirmed", "corrected", "unresolved"}
# postwrite(references/page-audit.md)的派生卡:唯一合法生产者
# 与证据落点。桥从这里 import,两侧不会漂移。
POSTWRITE_BRIDGE = "audit_to_pagecards.py"
POSTWRITE_AUDIT_DIR = "page-cards/audit"
AUDIT_ROW_FIELDS = ("latex_draft", "latex_final", "verdict", "repair_trigger", "diff")
MERGE_RECEIPT_GENERATOR = "merge_audits.py"
WINDOW_DIR_RE = re.compile(r"w\d{4}-\d{4}\Z")
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
SLIDE_ROLES = {"content", "visual-evidence", "agenda", "admin", "duplicate"}
COVERAGE_RELATIONS = {"source-content", "visual-evidence", "content-delta", "redundant",
                      "admin-decorative"}
PAGE_TYPES = {"admin", "text", "formula", "simple-table", "complex-table", "flow-diagram",
              "geometry", "data-plot", "simulation", "screenshot", "image-only", "mixed",
              "duplicate"}
# 闸组(semantic_gates.py)派生的四个触发理由；与其余理由同权:worker 只能加不能删
GATE_DETAIL_REASONS = {"frame-gap", "charset-anomaly", "repetition-loop", "mass-deficit"}
DETAIL_REASONS = {"visual-evidence", "complex-layout", "formula-uncertain", "table-uncertain",
                  "parse-disagreement", "image-only", "ocr-unreliable", "small-labels",
                  "keyword-hit", "formula-review", "key-formula", "mojibake-suspect",
                  "figure-coverage-suspect"} | GATE_DETAIL_REASONS
DETAIL_PAGE_TYPES = {"complex-table", "flow-diagram", "geometry", "data-plot", "simulation",
                     "screenshot", "image-only", "mixed"}
DECISIONS = {"expanded", "compressed", "appendix", "dropped"}
# 必须写理由的裁决 / 角色:舍弃与「课务页 / 重复页」都是判断,判断要留下理由
NEEDS_REASON_DECISION = {"dropped"}
NEEDS_REASON_ROLE = {"admin", "duplicate"}
CARD_KEYS = ("schema_version", "source_id", "source_sha256", "page", "text_status",
             "semantic_status", "semantic_flags", "preview_status", "detail_vision",
             "detail_required_by", "page_type", "slide_role", "coverage_relation",
             "decision", "blocking", "semantic_review")
# 必须是数组的字段:写成字符串会被逐字符展开进台账("读不清" → 3 条 unresolved),
# 统计与阻断判定一起变成假的
CARD_LISTS = ("blocking", "unresolved", "claims", "terms", "figures", "semantic_flags",
              "detail_required_by", "notes_delta", "gaps", "anchors", "key_formula_blocks")
# 页数上界:畸形台账写 pages=1e8 会让 set(range()) 把验证器挂死 —— 挂起等于闸没跑
MAX_PAGES = 100_000

errors: list = []
warnings: list = []


def fail(msg):
    errors.append(msg)


def warn(msg):
    warnings.append(msg)


def bad_version(value, expected):
    """严格整型版本闸。JSON 的 `true` 与 `1.0` 在 Python 里都 == 1,只写 `!=` 等于没闸
    (Codex 对抗审查在 batch 闸发现,存量六处同类同修)。"""
    return not isinstance(value, int) or isinstance(value, bool) or value != expected


def visible(value):
    """非空字符串判定:必须有至少一个可见字符。不用 `.strip()` —— 零宽空格 U+200B 等
    格式字符不算空白,视觉为空却能冒充"写了理由/写了记录"。"""
    return isinstance(value, str) and any(ch.isprintable() and not ch.isspace()
                                          for ch in value)


def load(path, what):
    try:
        return json.loads(open(path, encoding="utf-8").read())
    except OSError as e:
        fail(f"{what} 读不到:{e}")
    except ValueError as e:
        fail(f"{what} 不是合法 JSON:{e}")
    return None


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def pdf_pages(path):
    """真实页数 —— 台账页数必须对上它,而不是对上模型自己数出来的那个数。"""
    try:
        out = subprocess.run(["pdfinfo", path], text=True, capture_output=True)
    except OSError as e:
        fail(f"跑不了 pdfinfo({e}) —— 页数真值取不到,漏页闸没跑")
        return None
    if out.returncode != 0:
        fail(f"pdfinfo 读不了源文件 {path}:{out.stderr.strip()[:200]}")
        return None
    m = re.search(r"^Pages:\s*(\d+)", out.stdout, re.M)
    if not m:
        fail(f"pdfinfo 输出里没有页数:{path}")
        return None
    return int(m.group(1))


def resolve_declared_path(row, set_path):
    path = row.get("abs_path") or row.get("path") or ""
    if os.path.isabs(path):
        return path
    return os.path.realpath(os.path.join(set_dir(set_path), path))


def set_dir(set_path):
    """源集合里的相对路径相对它**真实所在**的目录(lock_source_set 按落盘位置写 relpath)。项目根常放一个
    软链指向 work/notes/roles/ 里的真文件,按软链目录解析会落空(课程 A v2 keyword_file,DEVLOG 课程 A 第 3 条)。"""
    return os.path.dirname(os.path.realpath(set_path))


def load_source_set(path):
    data = load(path, f"source set {path}")
    if not isinstance(data, dict) or bad_version(data.get("schema_version"), 1) or \
            not str(data.get("generated_by", "")).startswith("lock_source_set.py"):
        fail("source set 必须由 lock_source_set.py 生成且 schema_version=1")
        return None
    rows = data.get("sources")
    if not isinstance(rows, list) or not rows:
        fail("source set 的 sources 必须是非空数组")
        return None
    seen_ids, seen_hashes, seen_paths = set(), set(), set()
    for row in rows:
        if not isinstance(row, dict):
            fail("source set 含非对象条目")
            continue
        sid, digest = row.get("source_id"), row.get("sha256")
        source = resolve_declared_path(row, path)
        if sid in seen_ids or digest in seen_hashes or source in seen_paths:
            fail(f"source set 有重复 source_id/hash/path:{sid!r}")
        seen_ids.add(sid); seen_hashes.add(digest); seen_paths.add(source)
        if not os.path.isfile(source):
            fail(f"source set 的源文件不存在:{source}")
        elif sha256_file(source) != digest:
            fail(f"source set 的源 hash 已变化:{sid}")
    keyword_rel = data.get("keyword_file")
    keyword_digest = data.get("keyword_set_sha256")
    if keyword_rel or keyword_digest:
        keyword_path = (keyword_rel if os.path.isabs(str(keyword_rel or "")) else
                        os.path.realpath(os.path.join(set_dir(path), str(keyword_rel or ""))))
        if not keyword_rel or not keyword_digest or not os.path.isfile(keyword_path):
            fail(f"source set 的 keyword_file/hash 不完整"
                 f"(file={keyword_rel!r}, hash={bool(keyword_digest)}, resolved={keyword_path!r})")
        elif sha256_file(keyword_path) != keyword_digest:
            fail("source set 的 keyword_file hash 已变化")
    return data


def check_source_set_bijection(source_set, manifests, receipts):
    """预期源 ↔ PDF manifests / transcript receipts 必须双向一一对应。"""
    if not source_set:
        return
    required = [row for row in source_set.get("sources", []) if row.get("required")]
    required_pdf = {row.get("source_id"): row for row in required if row.get("kind") == "pdf"}
    allowed_pdf = {row.get("source_id"): row for row in source_set.get("sources", [])
                   if row.get("kind") == "pdf"}
    actual_pdf = {m.get("source_id"): m for _, m in manifests if isinstance(m, dict)}
    missing_pdf = set(required_pdf) - set(actual_pdf)
    extra_pdf = set(actual_pdf) - set(allowed_pdf)
    if missing_pdf or extra_pdf:
        fail("source set 与 manifests 不闭合:缺=%s,多=%s" %
             (sorted(missing_pdf), sorted(extra_pdf)))
    for sid in sorted(set(allowed_pdf) & set(actual_pdf)):
        if allowed_pdf[sid].get("sha256") != actual_pdf[sid].get("sha256"):
            fail(f"source set 与 manifest 的 hash 不同:{sid}")
    all_transcripts = {row.get("source_id"): row for row in source_set.get("sources", [])
                       if row.get("kind") == "transcript"}
    expected_transcripts = {sid: row for sid, row in all_transcripts.items() if row.get("required")}
    locked_keyword = source_set.get("keyword_set_sha256")
    # 只有锁了词表的源集合才要求转录稿的全文扫描收据。
    for sid, row in (all_transcripts.items() if locked_keyword else ()):
        receipt = receipts.get(sid)
        if not receipt and sid not in expected_transcripts:
            continue
        if not isinstance(receipt, dict) or receipt.get("source_kind") != "transcript" or \
                not str(receipt.get("generated_by", "")).startswith("scan_keywords.py"):
            fail(f"source set 中必需转录稿 {sid} 没有 scan_keywords.py 全文扫描收据")
            continue
        scope = receipt.get("scan_scope") or {}
        if receipt.get("source_sha256") != row.get("sha256") or \
                scope.get("characters") != row.get("characters") or \
                scope.get("scanned_characters") != row.get("characters") or \
                receipt.get("hit_action") != "read-context-window" or \
                receipt.get("keyword_set_sha256") != locked_keyword:
            fail(f"转录稿 {sid} 的关键词收据未覆盖全文或 hash/hit_action 不符")
    if locked_keyword:
        for sid, receipt in receipts.items():
            if receipt.get("keyword_set_sha256") != locked_keyword:
                fail(f"关键词收据 {sid} 与 source set 锁定的关键词集不同")
    allowed_receipts = set(all_transcripts) | set(actual_pdf)
    if extras := sorted(set(receipts) - allowed_receipts):
        fail(f"关键词收据不属于 source set / manifest 集合:{extras}")


def source_path(manifest, mpath):
    """源文件位置:优先 abs_path,其次按 manifest 所在目录的父级解析相对路径。"""
    p = manifest.get("abs_path")
    if p and os.path.exists(p):
        return p
    rel = manifest.get("path") or ""
    base = os.path.dirname(os.path.abspath(mpath))
    for cand in (os.path.join(base, rel), os.path.join(os.path.dirname(base), rel),
                 os.path.join(os.path.dirname(os.path.dirname(base)), rel), rel):
        if cand and os.path.exists(cand):
            return cand
    return p or rel


def manifest_contract(manifest, mpath):
    """多轴读取合同必须由 prepare_slides 落盘，验证时不许临时换档。"""
    cfg = manifest.get("config")
    cfg = cfg if isinstance(cfg, dict) else {}
    fields = {
        "source_form": SOURCE_FORMS,
        "semantic_policy": SEMANTIC_POLICIES,
        "visual_policy": VISUAL_POLICIES,
        "keyword_policy": KEYWORD_POLICIES,
        "formula_review_policy": FORMULA_REVIEW_POLICIES,
    }
    contract = {}
    for key, allowed in fields.items():
        value = cfg.get(key)
        if value not in allowed:
            fail(f"{mpath} 缺合法的 config.{key}(得到 {value!r})—— "
                 f"必须在 prepare 阶段锁定为 {sorted(allowed)}")
        contract[key] = value
    contract["semantic_backend"] = cfg.get("semantic_backend")
    primary_reader = cfg.get("primary_reader")
    if primary_reader is None:  # v0.31 前 manifest：从旧合同确定性迁移，不改旧缓存。
        primary_reader = ("raw" if contract["semantic_policy"] == "raw-only" else
                          "pymupdf4llm")
    if primary_reader not in PRIMARY_READERS:
        fail(f"{mpath} 的 config.primary_reader={primary_reader!r} 非法 —— "
             f"允许 {sorted(PRIMARY_READERS)}；重跑 route_parser.py 定解析器再摄取"
             "(文字层坏、又不许上传的源，它会停机并给出三条出路)")
    contract["primary_reader"] = primary_reader
    contract["keyword_set_sha256"] = cfg.get("keyword_set_sha256")
    granularity = cfg.get("commit_granularity", "page")
    if granularity not in COMMIT_GRANULARITIES:
        fail(f"{mpath} 的 config.commit_granularity={granularity!r} 非法 —— "
             f"允许 {sorted(COMMIT_GRANULARITIES)};缺省按 page(旧 manifest 逐页语义)")
    contract["commit_granularity"] = granularity
    locator_policy = cfg.get("formula_locator_policy")
    if locator_policy is not None and locator_policy not in FORMULA_LOCATOR_POLICIES:
        fail(f"{mpath} 的 config.formula_locator_policy={locator_policy!r} 非法 —— "
             f"允许 {sorted(FORMULA_LOCATOR_POLICIES)};缺省不强制(旧 manifest 不迁移)")
    contract["formula_locator_policy"] = locator_policy
    vid_policy = cfg.get("visual_id_policy")
    if vid_policy is not None and vid_policy not in VISUAL_ID_POLICIES:
        fail(f"{mpath} 的 config.visual_id_policy={vid_policy!r} 非法 —— "
             f"允许 {sorted(VISUAL_ID_POLICIES)};缺省不强制(旧 manifest 不迁移,仅 warning)")
    contract["visual_id_policy"] = vid_policy
    worker_input = cfg.get("worker_input")
    if worker_input is not None and worker_input not in WORKER_INPUTS:
        fail(f"{mpath} 的 config.worker_input={worker_input!r} 非法 —— "
             f"允许 {sorted(WORKER_INPUTS)};缺省不强制(旧 manifest 三读流程)")
    contract["worker_input"] = worker_input
    if contract["semantic_policy"] == "structured-all" and contract["semantic_backend"] in {None, "raw"}:
        fail(f"{mpath}:structured-all 必须锁定非 raw 的 semantic_backend")
    if contract["semantic_policy"] == "raw-only" and contract["semantic_backend"] != "raw":
        fail(f"{mpath}:raw-only 必须锁定 semantic_backend=raw")
    if primary_reader in STRUCTURED_READERS and (
            contract["semantic_policy"] != "structured-all" or
            contract["semantic_backend"] != primary_reader):
        fail(f"{mpath}:primary_reader={primary_reader} 必须锁 "
             f"structured-all/{primary_reader}")
    if contract["semantic_backend"] in MINERU_READERS and contract["formula_review_policy"] == "none":
        fail(f"{mpath}:semantic_backend={contract['semantic_backend']} 却 formula_review_policy=none —— "
             "晋升门实测 57% 页含 fatal，零公式核验义务与「有条件晋升」冲突")
    if primary_reader == "raw" and contract["semantic_policy"] != "raw-only":
        fail(f"{mpath}:primary_reader=raw 必须锁 semantic_policy=raw-only")
    if contract["source_form"] == "slides" and contract["visual_policy"] not in {
            "preview-all-trigger-detail", "detail-all"} | CROP_POLICIES:
        fail(f"{mpath}:slides 的 visual_policy={contract['visual_policy']!r} 不合法 —— "
             "slides 必须全页视觉分诊；关键词扫描不能替代它")
    if contract["visual_policy"] in CROP_POLICIES and primary_reader not in STRUCTURED_READERS:
        fail(f"{mpath}:visual_policy={contract['visual_policy']} 需要结构化主读才有图块 bbox，"
             f"却锁了 primary_reader={primary_reader}")
    crop_cfg = {k: cfg.get(k) for k in ("crop_dpi", "crop_min_area", "crop_pad")}
    if contract["visual_policy"] in CROP_POLICIES:
        if not (isinstance(crop_cfg["crop_dpi"], int) and not isinstance(crop_cfg["crop_dpi"], bool)
                and crop_cfg["crop_dpi"] >= 72):
            fail(f"{mpath}:{contract['visual_policy']} 必须锁合法的 config.crop_dpi"
                 f"(得到 {crop_cfg['crop_dpi']!r}，≥72)")
        for key in ("crop_min_area", "crop_pad"):
            value = crop_cfg[key]
            if not (isinstance(value, (int, float)) and not isinstance(value, bool)
                    and 0 <= value < 1):
                fail(f"{mpath}:{contract['visual_policy']} 必须锁合法的 config.{key}"
                     f"(得到 {value!r}，0 ≤ x < 1)—— 裁剪门槛定义图轴的核验边界，"
                     "不能靠默认值随版本漂移")
        contract.update(crop_cfg)      # 旧 manifest 不凭空多出 crop_* 键(台账形制不变)
    elif any(v is not None for v in crop_cfg.values()):
        fail(f"{mpath}:visual_policy={contract['visual_policy']} 却写了 crop 参数 "
             f"{sorted(k for k, v in crop_cfg.items() if v is not None)} —— 合同不能互相矛盾")
    if contract["keyword_policy"] in KEYWORD_SCANNING and not contract["keyword_set_sha256"]:
        fail(f"{mpath}:keyword_policy={contract['keyword_policy']} 却没有锁定 keyword_set_sha256")
    if contract["keyword_policy"] == "none" and contract["keyword_set_sha256"]:
        fail(f"{mpath}:keyword_policy=none 却残留 keyword_set_sha256")
    density = cfg.get("formula_density_threshold")
    if contract["formula_review_policy"] == "gate-and-dense":
        if not (isinstance(density, int) and not isinstance(density, bool) and density >= 1):
            fail(f"{mpath}:gate-and-dense 必须锁定合法的 config.formula_density_threshold"
                 f"(得到 {density!r})—— 阈值定义核验义务的边界，不能靠默认值随版本漂移")
    elif density is not None:
        fail(f"{mpath}:formula_review_policy={contract['formula_review_policy']} 却写了 "
             f"formula_density_threshold —— 合同不能互相矛盾")
    contract["formula_density_threshold"] = density
    return contract


def check_gate_receipt(m, root, sid, contract):
    """闸组收据对账。

    **`semantic_backend=mineru` 时闸组不是可选项**:晋升门实测 57% 页含 fatal，
    「有条件晋升」的条件就是闸组在场（`references/pdf-parser-evaluation.md`）。缺收据、
    收据对不上 hash、或者闸命中页没进 detail_candidates，一律硬失败。

    **收据是缓存/审计,不是真值**:hash 只能证明"收据没被手改",证不了"收据是真跑出来的"
    —— 伪造一份零命中的收据再重算 SHA-256 就能骗过纯 hash 对账（Codex 执行审查实证）。
    所以这里**直接 import `semantic_gates` 的判据重跑一遍闸**（确定性文本操作，成本与
    prepare 侧同量级），逐页与收据对比，不一致即硬失败；核验义务按「收据 ∪ 重算」取并集
    —— 闸只增加义务，两边任一说命中就算命中。判据单源自 `semantic_gates.py`，与
    `check_crop_artifacts` 直接 import `qualifying_figure_boxes` 是同一套做法。

    其他 backend 缺收据不报 —— 与 commit_granularity 同一套迁移规则:旧 manifest 不因升级违约。
    """
    rel = m.get("semantic_gates")
    required = contract.get("semantic_backend") in MINERU_READERS
    if not rel:
        if required:
            fail(f"{sid}:semantic_backend={contract['semantic_backend']} 却没有闸组收据 —— 闸组是它的晋升前置条件，"
                 f"重跑 prepare 或 `semantic_gates.py {root}`")
        return
    path = os.path.join(root, rel)
    if not os.path.isfile(path) or m.get("semantic_gates_sha256") != sha256_file(path):
        fail(f"{sid}:{rel} 的 hash 与 manifest.semantic_gates_sha256 不一致 —— "
             "闸收据不许手改")
        return
    receipt = load(path, f"{sid} 闸组收据")
    if not isinstance(receipt, dict) or not str(
            receipt.get("generated_by", "")).startswith("semantic_gates.py"):
        fail(f"{sid}:闸组收据不是 semantic_gates.py 产出")
        return
    declared = m.get("pages")
    if receipt.get("pages_scanned") != declared:
        fail(f"{sid}:闸组只扫了 {receipt.get('pages_scanned')} 页 / 共 {declared} 页 —— "
             "逐页闸是必需品，抽检不成立（frame 错误是不稳定偏差）")
    declared = {r["page"]: sorted(set(r.get("reasons") or []))
                for r in receipt.get("per_page") or []
                if isinstance(r, dict) and isinstance(r.get("page"), int)}
    rows = m.get("page_index") or []
    from semantic_gates import receipt_reasons, run_gates
    recomputed = receipt_reasons(run_gates(root, rows))
    if drift := sorted(p for p in set(declared) | set(recomputed)
                       if declared.get(p, []) != recomputed.get(p, [])):
        fail(f"{sid}:闸组收据与现算结果在 p.{drift[:5]}"
             f"{'…' if len(drift) > 5 else ''} 不一致（共 {len(drift)} 页）—— "
             "收据只是缓存,闸判据以 semantic_gates.py 现算为准;"
             f"重跑 `semantic_gates.py {root}` 并更新 semantic_gates_sha256")
    for row in rows:
        hits = set(declared.get(row.get("page")) or []) | \
            set(recomputed.get(row.get("page")) or [])
        if bad := sorted(hits - GATE_DETAIL_REASONS):
            fail(f"{sid}:p.{row.get('page')} 闸收据有未知闸名 {bad}")
        if missing := sorted(hits - set(row.get("detail_candidates") or [])):
            fail(f"{sid}:p.{row.get('page')} 闸命中 {missing} 却不在 detail_candidates —— "
                 "闸只能增加核验义务，不许被抹掉")


def check_crop_artifacts(m, root, sid, contract):
    """裁剪工件对账,返回 ``{crop_path: (page, sha256)}``(供页卡闭合检查用);
    非裁剪策略返回 ``None`` —— 页卡侧据此判断这条闸在不在场。

    与闸组同一套逻辑:**qualifying 图块由 prepare 的判据重算**(直接 import
    ``qualifying_figure_boxes``,两侧不可能漂移),少裁一块就是静默丢图,硬失败。
    图与收据都按 hash 对账 —— crop 是 Vision 的**唯一**输入,拿别的图冒充等于没看过这块。
    """
    declared = m.get("crop_artifacts")
    if contract.get("visual_policy") not in CROP_POLICIES:
        if declared:
            fail(f"{sid}:visual_policy={contract.get('visual_policy')} 却有 crop_artifacts —— "
                 "产物与合同漂移")
        return None
    if not isinstance(declared, list):
        fail(f"{sid}:visual_policy={contract.get('visual_policy')} 却没有 crop_artifacts 列表 —— "
             "重跑 prepare_slides.py")
        return {}
    from prepare_slides import crop_id, page_sizes, qualifying_figure_boxes
    by_id, pages = {}, {}
    for n, row in enumerate(declared, 1):
        if not isinstance(row, dict) or not isinstance(row.get("page"), int) or \
                not row.get("id") or not row.get("path") or not row.get("receipt"):
            fail(f"{sid}:crop_artifacts[{n}] 缺 id/page/path/receipt")
            continue
        rel, cid = row["path"], row["id"]
        if cid in by_id:
            fail(f"{sid}:crop id 重复 {cid}")
        by_id[cid] = row
        pages[rel] = (row["page"], row.get("sha256"))
        image = os.path.join(root, rel)
        receipt_path = os.path.join(root, row["receipt"])
        if not os.path.isfile(image) or sha256_file(image) != row.get("sha256"):
            fail(f"{sid}:{rel} 缺失或 hash 与 crop_artifacts 不符 —— stale/手改裁剪图不得通过")
            continue
        if not os.path.isfile(receipt_path) or sha256_file(receipt_path) != row.get("receipt_sha256"):
            fail(f"{sid}:{row['receipt']} 缺失或 hash 不符 —— crop provenance 不许手改")
            continue
        receipt = load(receipt_path, f"{sid} crop receipt {cid}") or {}
        expected = {"source_id": m.get("source_id"), "source_sha256": m.get("sha256"),
                    "page": row["page"], "crop_id": cid,
                    "dpi": contract.get("crop_dpi"),
                    "image_sha256": row.get("sha256")}
        for key, value in expected.items():
            if receipt.get(key) != value:
                fail(f"{sid}:crop receipt {cid} 的 {key}={receipt.get(key)!r} 与当前合同 "
                     f"{value!r} 不符 —— 旧裁剪图不得冒充当前页证据")
                break
    # 覆盖对账:prepare 必须把每个 qualifying 图块都裁出来(判据单源自 prepare_slides)
    pdf = source_path(m, os.path.join(root, "source_manifest.json"))
    min_area = contract.get("crop_min_area")
    if pdf and os.path.isfile(pdf) and isinstance(min_area, (int, float)):
        try:
            sizes = page_sizes(pdf, m.get("pages") or 0)
        except (RuntimeError, OSError) as exc:
            fail(f"{sid}:读不到页尺寸,无法核对裁剪覆盖({exc})")
            return pages
        for row in m.get("page_index") or []:
            p = row.get("page")
            if not isinstance(p, int) or not 1 <= p <= len(sizes):
                continue
            layout = load(os.path.join(root, row.get("layout_json") or ""),
                          f"{sid} layout p.{p}") or {}
            want = {crop_id(p, index)
                    for index, _, _ in qualifying_figure_boxes(layout, sizes[p - 1], min_area)}
            if missing := sorted(want - set(by_id)):
                fail(f"{sid}:p.{p} 的 qualifying 图块 {missing} 没有裁剪图 —— "
                     "漏图块就是静默丢图,重跑 prepare_slides.py")
            declared_here = {c for c, r in by_id.items() if r.get("page") == p}
            if extra := sorted(declared_here - want):
                fail(f"{sid}:p.{p} 的 crop {extra} 不对应任何 qualifying 图块 —— "
                     "台账不能记 layout 里不存在的裁剪")
    return pages


def check_mojibake(m, root, sid):
    """乱码分诊对账:manifest 的 mojibake 统计必须与 pages/*.txt 重算一致。

    重算走原始文本这条独立路径,不信任 manifest 自报;度量函数从 prepare_slides 导入,
    定义单源。旧 manifest(config 无 mojibake_threshold)不强制 —— 与 commit_granularity
    同一套迁移规则:事后升档会让既有 page cards 全部违约,既有项目不因升级换合同。
    """
    cfg = m.get("config") or {}
    if "mojibake_threshold" not in cfg:
        if "mojibake" in m:
            fail(f"{sid}:manifest 有 mojibake 统计却没锁分诊阈值 —— config 与统计必须同源")
        return
    thr, pthr = cfg.get("mojibake_threshold"), cfg.get("mojibake_page_threshold")
    minp = cfg.get("mojibake_min_pages")
    if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and 0 < x < 1
               for x in (thr, pthr)) or not (
            isinstance(minp, int) and not isinstance(minp, bool) and minp >= 1):
        fail(f"{sid}:mojibake 阈值配置非法(threshold={thr!r}, page={pthr!r}, "
             f"min_pages={minp!r})")
        return
    from prepare_slides import mojibake_triage
    rows = sorted((r for r in m.get("page_index") or [] if isinstance(r.get("page"), int)),
                  key=lambda r: r["page"])
    texts = []
    for r in rows:
        path = os.path.join(root, r.get("text") or "")
        if not os.path.isfile(path):
            return    # 缺产物已由 artifact 闸单独报过,这里不重复计数
        texts.append(open(path, encoding="utf-8").read())
    rates, moj, suspects = mojibake_triage(texts, thr, pthr, minp)
    if m.get("mojibake") != moj:
        fail(f"{sid}:mojibake 统计与 pages/*.txt 重算不一致(台账 {m.get('mojibake')!r},"
             f"重算 {moj!r})—— 分诊结果不许手改")
        return
    for i, r in enumerate(rows):
        if r.get("mojibake_rate") != rates[i]:
            fail(f"{sid}:p.{r['page']} 的 mojibake_rate={r.get('mojibake_rate')!r} "
                 f"与重算 {rates[i]} 不符")
            break
    if moj["escalated"]:
        if cfg.get("formula_review_policy") != "all-formula-pages":
            fail(f"{sid}:乱码分诊已超阈(median {moj['median']})但公式策略仍是 "
                 f"{cfg.get('formula_review_policy')!r} —— 文本层不可信时必须 "
                 f"all-formula-pages(只升不降)")
        by_page = {r["page"]: r for r in rows}
        for p in suspects:
            if "mojibake-suspect" not in (by_page.get(p, {}).get("detail_candidates") or []):
                fail(f"{sid}:p.{p} 乱码率超页级阈值却不在 detail_candidates —— "
                     f"嫌疑页必须强制高清核验")
                break


def check_detail_receipt(root, page, manifest, contract, tag):
    image = os.path.join(root, "detail", "p%04d.png" % page)
    receipt_path = os.path.join(root, "detail", "p%04d.json" % page)
    if not os.path.isfile(image) or not os.path.isfile(receipt_path):
        fail(f"page card {tag} 标了 detail reviewed,但 detail 图片或 provenance receipt 不存在")
        return None
    receipt = load(receipt_path, f"detail receipt {tag}") or {}
    expected = {"source_id": manifest.get("source_id"), "source_sha256": manifest.get("sha256"),
                "page": page, "dpi": (manifest.get("config") or {}).get("detail_dpi")}
    for key, value in expected.items():
        if receipt.get(key) != value:
            fail(f"detail receipt {tag} 的 {key}={receipt.get(key)!r} 与当前合同 {value!r} 不符 —— "
                 "旧高清图不得冒充当前页证据")
    if receipt.get("image_sha256") != sha256_file(image):
        fail(f"detail receipt {tag} 的图片 hash 与 detail/p{page:04d}.png 不一致")
    return "detail/p%04d.png" % page


def layout_formula_blocks(root, page_row, tag):
    rel = page_row.get("layout_json") or ""
    if not rel:
        fail(f"layout JSON {tag} 缺路径 —— 读不到不等于没有公式")
        return {}
    path = os.path.join(root, rel)
    if not os.path.isfile(path):
        fail(f"layout JSON {tag} 不存在:{rel} —— 读不到不等于没有公式")
        return {}
    data = load(path, f"layout JSON {tag}")
    if not isinstance(data, dict):
        return {}
    if "semantic_blocks" not in data:
        fail(f"layout JSON {tag} 缺 semantic_blocks 键 —— schema 错误不许兜成 0 个公式块")
        return {}
    blocks = data["semantic_blocks"]
    if not isinstance(blocks, list):
        fail(f"layout JSON {tag} 的 semantic_blocks 必须是数组")
        return {}
    result = {}
    for block in blocks:
        if isinstance(block, dict) and block.get("kind") == "formula" and block.get("id"):
            result[block["id"]] = block
    return result


def formula_ledger(manifest_paths):
    """派发前的**正向**公式块台账(任务书白名单照抄它)。

    公式块这个事实在流水线里被算过两次:parse 时写进 manifest 的 `formula_blocks`,
    verify 时又由 check_semantic_review 逐页重算——唯独**派发那一刻**取不到。于是编排侧
    只能自己去扒 layout 现算,键名写错就被 `.get(k, [])` 静默兜成"0 个公式块",整源被写成
    `not-needed`,而任务书里"这些页不需要公式处理"这句**负向**指令又让 worker 不去看那些页、
    因而无法反驳,错误一路撑到 verify 才炸(2026-08-06 课程 C S4:L11 14 块 → 5 chunk 返工)。

    所以这里不新增判据,只是把已有的同一份事实提前到派发前,让白名单是**照抄**而不是手搓。
    """
    ledgers = []
    for mpath in manifest_paths:
        m = load(mpath, f"source manifest {mpath}")
        if not isinstance(m, dict):
            continue
        root = os.path.dirname(os.path.abspath(mpath))
        sid = m.get("source_id") or os.path.basename(root)
        rows, pages = m.get("page_index"), m.get("pages")
        if not isinstance(rows, list) or not isinstance(pages, int) or isinstance(pages, bool) or \
                pages <= 0 or len(rows) != pages:
            fail(f"[{sid}] manifest 的 pages/page_index 不完整,禁止据此派发")
            continue
        ids, declared = [], 0
        for row in rows:
            if not isinstance(row, dict):
                fail(f"[{sid}] page_index 含非对象条目,禁止据此派发")
                continue
            count = row.get("formula_blocks")
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                fail(f"[{sid}] p.{row.get('page')} 的 formula_blocks 非法:{count!r}")
                count = 0
            declared += count
            ids += sorted(layout_formula_blocks(root, row, f"{sid} p.{row.get('page')}"))
        if len(ids) != declared:
            fail(f"[{sid}] 公式块两路不一致:layout 实数 {len(ids)} ≠ manifest formula_blocks 合计 "
                 f"{declared} —— prepare 产物不可信,禁止据此派发")
        ledgers.append((sid, ids))
    if errors:
        return
    for sid, ids in ledgers:
        print(f"[{sid}] {len(ids)} 块  " + (" ".join(ids) if ids else
              "无(该源公式已栅格化或本就无公式 → semantic_review 写 not-needed,核验走 detail 图)"))
    if ledgers:
        print("\n以上为**按源**结论:某源为空不代表别的源也为空,禁止跨源外推。"
              "parser 主读任务书写正向白名单(哪些块要核验),不要写「哪些页不需要」——"
              "负向写法会让 worker 不看那些页,从而无法反驳你的判断。")


def receipt_inputs(pages):
    """merge 收据**必须**声明的输入键集 —— 由页窗唯一决定,不由收据自己说了算。

    只验"声明了的项"是不够的:删掉 `inputs["audit/pNNNN.json"]` 就等于把那一页的指纹
    悄悄摘掉,循环照样零告警地跑完。键集必须精确相等。
    """
    return {"notes.md", "formula_index.json", "coverage_report.json"} | \
           {"audit/p%04d.json" % p for p in pages}


def receipt_problems(ledger, need_pages=()):
    """merge 收据的形制闸(桥与页卡闸共用)。返回问题列表,空 = 形制合格。"""
    if not isinstance(ledger, dict):
        return ["merge 收据不是对象"]
    problems = []
    if ledger.get("generated_by") != MERGE_RECEIPT_GENERATOR:
        problems.append(f"generated_by={ledger.get('generated_by')!r} 不是 "
                        f"{MERGE_RECEIPT_GENERATOR}(要求精确相等)")
    if ledger.get("status") != "passed":
        problems.append(f"status={ledger.get('status')!r} 不是 passed —— merge 没跑通")
    pages = ledger.get("pages")
    if not isinstance(pages, list) or not pages or \
            any(not isinstance(p, int) or isinstance(p, bool) or p < 1 for p in pages) or \
            len(set(pages)) != len(pages) or sorted(pages) != pages:
        problems.append(f"pages={pages!r} 非法 —— 必须是递增、无重复的正整数页号列表")
        return problems
    if not set(need_pages) <= set(pages):
        problems.append(f"页窗 {pages} 不含 {sorted(set(need_pages) - set(pages))} —— "
                        "派生卡只能出自 merge PASS 过的窗口")
    inputs = ledger.get("inputs")
    if not isinstance(inputs, dict):
        problems.append("缺 `inputs` 输入指纹(旧版收据)—— 重跑 merge_audits.py")
        return problems
    want = receipt_inputs(pages)
    if set(inputs) != want:
        problems.append(f"`inputs` 键集与页窗对不上:少 {sorted(want - set(inputs))}、"
                        f"多 {sorted(set(inputs) - want)} —— 指纹项不许增删")
    bad = sorted(k for k, v in inputs.items() if not isinstance(v, str) or not SHA256_RE.match(v))
    if bad:
        problems.append(f"这些指纹不是 sha256 十六进制串:{bad}")
    return problems


def check_postwrite_audit(card, page, audit, root, detail_evidence, tag):
    """postwrite 派生卡的**换证**:parser 检出块不再定义核验义务(合同 invariant 4 —— 义务量
    由交付需求定义),代价是这张卡必须与一条完整、自洽、未被事后改动的证据链对得上:
    包在摄取目录里、页号对得上、证据图 hash 与本页 detail 逐字节相同、**审计行逐行**回对
    包里的原文,且 merge 收据(PASS 才落盘)覆盖本页并绑住这次 merge 的全部输入。
    缺一条就走不成这条分支,按普通页卡逐个公式块核验。

    这是**完整性与陈旧产物防护,不是身份认证**:`generated_by` 只是产物标签,能改文件的人
    也能改标签。它真正买到的是"merge 通过之后再改审计包 / 终稿 / index 就过不了闸"——
    收据里记着四类输入的 sha256,这里逐条复算;detail 图 hash 另外把包钉在当前渲染上。

    为什么不检查 arm 目录:摄取目录必须自足(别的闸全都这么假设),所以桥把包、收据、终稿与
    index 一并**拷进** `page-cards/audit/`,闸就地复算。
    """
    if not isinstance(audit, dict):
        fail(f"page card {tag} 的 postwrite_audit 必须是对象")
        return
    if card.get("generated_by") != POSTWRITE_BRIDGE:
        fail(f"page card {tag} 带 postwrite_audit 却不是 {POSTWRITE_BRIDGE} 派生的 —— "
             "手写卡不得自称 postwrite 来免掉逐块核验")
        return
    rel = "%s/p%04d.json" % (POSTWRITE_AUDIT_DIR, page)
    if audit.get("packet") != rel:
        fail(f"page card {tag} 的 postwrite_audit.packet={audit.get('packet')!r} 不是本页审计包 {rel}")
        return
    packet = load(os.path.join(root, rel), f"页级审计包 {tag}")
    if not isinstance(packet, dict):
        return
    if packet.get("page") != page:
        fail(f"页级审计包 {tag} 内 page={packet.get('page')!r} 与页号不符 —— 别页的包不作本页证据")
    evidence = packet.get("evidence") or {}
    if not detail_evidence or evidence.get("image") != detail_evidence:
        fail(f"页级审计包 {tag} 的 evidence.image={evidence.get('image')!r} 不是本页整页 detail "
             f"{detail_evidence!r} —— 审计包必须绑当前页证据")
    else:
        image = os.path.join(root, detail_evidence)
        if not os.path.isfile(image) or evidence.get("sha256") != sha256_file(image):
            fail(f"页级审计包 {tag} 记的图 hash 与磁盘上的 {detail_evidence} 不符 —— 旧图不得冒充证据")
    rows = packet.get("rows")
    if not isinstance(rows, list):
        fail(f"页级审计包 {tag} 的 rows 必须是数组")
        return
    check_audit_rows(card, audit, rows, tag)
    check_merge_receipt(page, root, tag, audit.get("window"))


def check_audit_rows(card, audit, rows, tag):
    """审计行**逐行**回对包里的原文。只比总数挡不住"换掉一行"与"重复一行凑数"——
    行号(1-based)是稳定 id,每行必须恰好出现一次,且五个字段与包里同号那行逐字相同。"""
    items = (card.get("semantic_review") or {}).get("items") or []
    unbound = audit.get("unbound_rows")
    if not isinstance(unbound, list):
        fail(f"page card {tag} 的 postwrite_audit.unbound_rows 必须是数组")
        return
    placed = {}
    for record in [i.get("audit") or {} for i in items] + unbound:
        n = record.get("row") if isinstance(record, dict) else None
        if not isinstance(n, int) or isinstance(n, bool):
            fail(f"page card {tag} 有审计记录缺 row 行号 —— 无行号就只能比总数,"
                 "换行/重复行都能蒙混过关")
            return
        if n in placed:
            fail(f"page card {tag} 的审计行 #{n} 出现两次 —— 重复一行凑总数不算覆盖")
            return
        placed[n] = record
    if sorted(placed) != list(range(1, len(rows) + 1)):
        fail(f"page card {tag} 的审计行去向对不上:包里 {len(rows)} 行,卡上记着 "
             f"{sorted(placed)} —— 行只能被核验或被留痕,不能消失也不能凭空多出")
        return
    for n, row in enumerate(rows, 1):
        if any(placed[n].get(k) != row.get(k) for k in AUDIT_ROW_FIELDS):
            fail(f"page card {tag} 的审计行 #{n} 与包里的原文不符 —— 派生卡不得改写审计裁决"
                 f"(包:{str({k: row.get(k) for k in AUDIT_ROW_FIELDS})[:120]})")


def audit_input_path(root, window, rel):
    """收据里的输入 → 摄取目录里的落点。

    逐页审计包是**全源共享**的扁平文件(`pNNNN` 天然不撞);`notes.md` / `formula_index.json`
    与两份收据是**页窗级**的,放 `w<start>-<end>/` 下 —— 整源多页窗时扁平存放会让后一个窗口
    的收据覆盖前一个,前面所有页卡当场失效(2026-08-28 派发前探针实测)。
    """
    base = os.path.join(root, POSTWRITE_AUDIT_DIR)
    return (os.path.join(base, os.path.basename(rel)) if rel.startswith("audit/")
            else os.path.join(base, window, rel))


def check_merge_receipt(page, root, tag, window):
    """merge 收据必须覆盖本页,并**绑住这次 merge 的输入**:逐条复算 `inputs` 里的 sha256。
    否则「merge 通过 → 改审计包/终稿/index → 跑桥」这条陈旧产物路径无人拦得住。"""
    if not isinstance(window, str) or not WINDOW_DIR_RE.match(window):
        fail(f"page card {tag} 的 postwrite_audit.window={window!r} 非法 —— 必须是 "
             "`wNNNN-MMMM` 形式的页窗收据目录名(整源多窗时收据按窗分放)")
        return
    audit_dir = os.path.join(root, POSTWRITE_AUDIT_DIR)
    ledger = load(os.path.join(audit_dir, window, "verify_ledger.json"), f"merge 收据 {tag}")
    if not isinstance(ledger, dict):
        return
    if problems := receipt_problems(ledger, [page]):
        for problem in problems:
            fail(f"merge 收据 {tag}:{problem}")
        return
    if window != "w%04d-%04d" % (ledger["pages"][0], ledger["pages"][-1]):
        fail(f"merge 收据 {tag} 放在 {window}/ 下,但它自报的页窗是 "
             f"{ledger['pages'][0]}-{ledger['pages'][-1]} —— 目录名必须由收据内容决定")
        return
    for rel, want in sorted(ledger["inputs"].items()):
        if os.path.basename(rel) != ("p%04d.json" % page) and rel.startswith("audit/"):
            continue                      # 别页的包不随本页卡进摄取目录,不在本页的对账面内
        path = audit_input_path(root, window, rel)
        if not os.path.isfile(path):
            fail(f"merge 收据 {tag} 记的输入 {rel} 不在 {POSTWRITE_AUDIT_DIR}/({window}) 里 "
                 "—— 桥没拷全或产物被删")
        elif sha256_file(path) != want:
            fail(f"{rel} 与 merge 时的内容不符({tag})—— merge 通过之后又被改过;"
                 "重跑 merge_audits.py 与 audit_to_pagecards.py(陈旧产物不得交付)")


def check_semantic_review(card, page, page_row, root, contract, detail_evidence, tag, stage):
    review = card.get("semantic_review")
    if not isinstance(review, dict):
        fail(f"page card {tag} 的 semantic_review 必须是对象")
        return
    status, items = review.get("status"), review.get("items")
    if status not in SEMANTIC_REVIEW_STATUS or not isinstance(items, list):
        fail(f"page card {tag} 的 semantic_review.status/items 无效")
        return
    formulas = layout_formula_blocks(root, page_row, tag)
    if len(formulas) != page_row.get("formula_blocks", 0):
        fail(f"page card {tag}:layout 公式块数 {len(formulas)} 与 manifest 的 "
             f"{page_row.get('formula_blocks', 0)} 不一致")
    policy = contract.get("formula_review_policy")
    key_blocks = card.get("key_formula_blocks") or []
    unknown_keys = sorted(set(key_blocks) - set(formulas))
    if unknown_keys:
        fail(f"page card {tag} 的 key_formula_blocks 不在 layout 中:{unknown_keys}")
    postwrite = card.get("postwrite_audit")
    if postwrite is not None:
        check_postwrite_audit(card, page, postwrite, root, detail_evidence, tag)
    required = set()
    if postwrite is not None:
        # 合同 invariant 4:义务量由交付需求定义,**不由 parser 检出数定义**。公式权威改为
        # 审计包 + merge 收据 + formula_index(见 check_postwrite_audit),parser 块只留痕不成义务。
        pass
    elif policy == "all-formula-pages":
        required = set(formulas)
    elif policy == "uncertain-only" and "formula-uncertain" in set(page_row.get("semantic_flags") or []):
        required = set(formulas)
    elif policy == "key-formulas":
        required = set(key_blocks)
    elif policy == "gate-and-dense":
        # 判据从 prepare_slides 单源导入 —— 两侧各写一份必然漂移(mojibake_triage 同一套做法)
        from prepare_slides import formula_review_due
        if formula_review_due(page_row, contract, page_row.get("detail_candidates") or []):
            required = set(formulas)
    if required and "formula-review" not in set(card.get("detail_required_by") or []) and \
            "key-formula" not in set(card.get("detail_required_by") or []):
        fail(f"page card {tag} 命中公式核验策略 {policy}，detail_required_by 缺 formula-review/key-formula")
    if required and status not in {"confirmed", "corrected", "unresolved"}:
        fail(f"page card {tag} 有 {len(required)} 个公式块必须核验，但 semantic_review={status!r}")
    if not required and status == "not-needed" and items:
        fail(f"page card {tag} 的 semantic_review=not-needed 却带 review items")
    seen, unresolved, corrected = set(), False, False
    for n, item in enumerate(items, 1):
        if not isinstance(item, dict):
            fail(f"page card {tag} 的 semantic_review.items[{n}] 不是对象")
            continue
        block_id, result = item.get("block_id"), item.get("result")
        if block_id not in formulas:
            fail(f"page card {tag} 的公式核验 block_id={block_id!r} 不在 layout JSON")
            continue
        if block_id in seen:
            fail(f"page card {tag} 的公式核验 block_id 重复:{block_id}")
        seen.add(block_id)
        if item.get("kind") != "formula" or result not in SEMANTIC_REVIEW_RESULTS:
            fail(f"page card {tag} 的公式核验 {block_id} kind/result 无效")
        parsed = item.get("parsed")
        verified = item.get("verified")
        if parsed != formulas[block_id].get("parsed_text"):
            fail(f"page card {tag} 的 {block_id}.parsed 与原始 layout 解析结果不一致 —— "
                 "不得覆盖或改写原始解析证据")
        if item.get("evidence") != detail_evidence or not detail_evidence:
            fail(f"page card {tag} 的 {block_id} 没有绑定当前 detail provenance evidence")
        # 定位合同:核验的「看哪里」必须与被验 block 的 layout 定位同一、可审计 ——
        # parsed_text 损坏时 worker 容易跳到页脚或另一条公式,内容对了位置错了
        if contract.get("formula_locator_policy") == "bbox-first":
            locator = item.get("locator")
            block = formulas[block_id]
            if not isinstance(locator, dict):
                fail(f"page card {tag} 的 {block_id} 缺 locator —— formula_locator_policy="
                     f"bbox-first 要求每个核验 item 声明与该 block 同一的可审计定位")
            elif block.get("bbox") is not None:
                if locator.get("strategy") != "bbox" or locator.get("bbox") != block["bbox"]:
                    fail(f"page card {tag} 的 {block_id} locator 必须按 layout 的 bbox 定位"
                         f"并原样照抄(layout {block['bbox']},卡里 {locator.get('bbox')!r})"
                         f" —— 不得因 parsed_text 损坏改到别的视觉区域")
            else:
                if locator.get("strategy") != "markdown-span" or \
                        locator.get("markdown_span") != block.get("markdown_span"):
                    fail(f"page card {tag} 的 {block_id} 无 bbox,locator 必须按 layout 的 "
                         f"markdown_span 定位并原样照抄"
                         f"(layout {block.get('markdown_span')},卡里 "
                         f"{locator.get('markdown_span')!r})")
                elif not visible(locator.get("neighbor")):
                    fail(f"page card {tag} 的 {block_id} markdown-span 定位必须写一句 "
                         f"neighbor(相邻图文区域,含可见字符)说明在页面上按什么定的位")
        if result == "confirmed" and (not isinstance(verified, str) or verified != parsed):
            fail(f"page card {tag} 的 {block_id} confirmed 必须保留与 parsed 相同的 verified")
        if result == "corrected":
            corrected = True
            if not visible(verified) or verified == parsed:
                fail(f"page card {tag} 的 {block_id} corrected 必须同时保存不同的 parsed/verified")
            if not visible(item.get("note")):
                fail(f"page card {tag} 的 {block_id} corrected 必须说明视觉差异")
        if result == "unresolved":
            unresolved = True
    if postwrite is not None:
        declared = (postwrite or {}).get("unreviewed_blocks")
        if not isinstance(declared, list) or sorted(declared) != sorted(set(formulas) - seen):
            fail(f"page card {tag} 的 postwrite_audit.unreviewed_blocks 必须逐条列出本页未核验的 "
                 f"parser 块(应为 {sorted(set(formulas) - seen)}) —— 不核验可以,瞒着不行")
    if missing := sorted(required - seen):
        fail(f"page card {tag} 还有公式块未逐块核验:{missing}")
    if status == "confirmed" and (corrected or unresolved):
        fail(f"page card {tag} 的 semantic_review.status=confirmed 与 items 结果冲突")
    if status == "corrected" and not corrected:
        fail(f"page card {tag} 的 semantic_review.status=corrected 但没有 corrected item")
    if status == "unresolved" or unresolved:
        if not card.get("blocking"):
            fail(f"page card {tag} 有 unresolved 公式但 blocking 为空")
        if stage == "writing":
            fail(f"page card {tag} 有 unresolved 公式 —— 不得进入写作阶段")


def visual_id_violation(vid, source_id, page):
    """figure/visual id 是台账↔页面对账的全册全局键。合规返回 None,违规返回描述。

    source-prefixed-v1:`<source_id>-pNNNN-<slug>`,页号必须等于卡页 —— 源前缀防跨源
    撞号,页命名空间防同源跨页撞号(同页重复由卡内去重拦)。slug 限 [A-Za-z0-9._-]、
    字母数字开头、≤64。此函数是唯一事实源:单源闸按 manifest 的 visual_id_policy
    分硬失败/警告,别在别处另写正则。
    """
    prefix = f"{source_id}-p{int(page):04d}-"
    if not str(vid).startswith(prefix):
        return f"必须是 {prefix}<slug>(<source_id>-pNNNN-<slug>,页号=卡页)"
    slug = str(vid)[len(prefix):]
    if not VISUAL_ID_SLUG_RE.fullmatch(slug):
        return f"slug {slug!r} 非法:限 [A-Za-z0-9._-]、字母数字开头、≤64 字符"
    return None


def check_card_figures(card, tag, source_id, page, vid_policy=None, crops=None, stage=None):
    """crops 非 None = figure-crop-trigger 在场:``{crop_rel: (page, sha256)}``。
    返回本页被引用到的 crop 相对路径集合(供 qualifying crop 零闭合检查用)。"""
    ids, cited = set(), set()
    for n, figure in enumerate(card.get("figures") or [], 1):
        if not isinstance(figure, dict):
            fail(f"page card {tag} 的 figures[{n}] 不是对象")
            continue
        if crops is not None:
            cited |= check_figure_evidence(figure, n, tag, page, crops)
            # page-detail 证据只在整页 detail 真的 reviewed 时合法 —— 没看过整页图却拿它
            # 当证据,比零闭合更糟(空头承诺换了个通道)
            ev = figure.get("evidence")
            if isinstance(ev, dict) and ev.get("kind") == "page-detail" \
                    and card.get("detail_vision") != "reviewed":
                fail(f"page card {tag} 的 figure #{n} 用 page-detail 证据,"
                     f"但 detail_vision={card.get('detail_vision')!r} —— 整页图未 reviewed 不得引用")
        for key in ("id", "kind", "action", "source", "note"):
            if not visible(figure.get(key)):
                fail(f"page card {tag} 的 figure #{n} 缺字符串字段 {key}")
        vid, kind, action = figure.get("id"), figure.get("kind"), figure.get("action")
        if vid in ids:
            fail(f"page card {tag} 的 figure id 重复:{vid}")
        ids.add(vid)
        if visible(vid) and (problem := visual_id_violation(vid, source_id, page)):
            if vid_policy in VISUAL_ID_POLICIES:
                fail(f"page card {tag} 的 figure id {vid!r} 违反 visual_id_policy={vid_policy}:{problem}")
            else:
                warn(f"page card {tag} 的 figure id {vid!r} 不合 source-prefixed 约定:{problem}"
                     "(旧 manifest 仅提示;新摄取应由 prepare 锁 visual_id_policy)")
        if action == "unjudged":
            # 审计包没声明视觉裁决,桥如实落 unjudged(不替判)。摄取阶段放行 —— 它是待回填的
            # 事实陈述,不是错误;写作阶段硬失败 —— 没裁决过就不知道该嵌、该画还是该弃。
            if stage == "writing":
                fail(f"page card {tag} 的 figure {vid!r} 从未做过视觉裁决(action=unjudged)——"
                     "按 slides-mode §4 四类补判后再进写作阶段")
        elif action not in {"embedded", "redrawn", "text-replaced", "dropped"}:
            fail(f"page card {tag} 的 figure {vid!r} action 非法")
        elif kind in {"evidence", "understanding"} and action not in {"embedded", "redrawn"}:
            fail(f"page card {tag} 的承重 figure {vid!r} 必须 embedded/redrawn，不能文字替代或舍弃")
        if action in {"text-replaced", "dropped"} and not visible(figure.get("reason")):
            fail(f"page card {tag} 的 figure {vid!r} action={action} 必须写 reason")
        if figure.get("source") and figure["source"] != f"{source_id} p.{page}":
            fail(f"page card {tag} 的 figure {vid!r} source={figure['source']!r} 与页身份不符")
    return cited


def check_figure_evidence(figure, n, tag, page, crops):
    """figure-crop-trigger 下每个 figure 必须绑定可审计视觉证据。

    ``kind=crop`` → 必须是**本页**已登记的裁剪图且 hash 相符(引用不存在的 crop 是硬失败:
    那正是"我看过一张图"的空头承诺);``kind=page-detail`` → 兜底通道,整页高清。
    """
    vid = figure.get("id")
    evidence = figure.get("evidence")
    if figure.get("action") in {"text-replaced", "dropped"} and evidence is None:
        return set()        # 没有落进笔记的图不强制绑证据(action 自己的 reason 闸管它)
    if not isinstance(evidence, dict):
        fail(f"page card {tag} 的 figure #{n}({vid!r})缺 evidence 对象 —— "
             "figure-crop-trigger 下视觉论断必须锚到 crop 或整页 detail")
        return set()
    kind, rel = evidence.get("kind"), evidence.get("path")
    if kind not in {"crop", "page-detail"}:
        fail(f"page card {tag} 的 figure {vid!r} evidence.kind={kind!r} 非法(crop/page-detail)")
        return set()
    if kind == "page-detail":
        if rel != "detail/p%04d.png" % page:
            fail(f"page card {tag} 的 figure {vid!r} page-detail 证据必须是本页整页高清图")
            return set()
        # covers_crop 通道(v1.1):整页 detail 已读时,可经 covers_crop **显式引用**本页某张
        # qualifying crop,由整页图满足其闭合义务 —— 审计链保持逐 crop 显式,只是省掉重复的
        # crop 图读取(crop 与整页 detail 是同一页面区域的两次渲染)。
        # 两个前提由**读图的那一方**判、闸只对账:①该区域在整页图上清晰可辨(crop 是 200 DPI
        # 局部图,区域小/字小/线细看不清时仍须读 crop 原图);②整页 detail 是别的义务触发的
        # —— 第②条由下面 check_card_figures 的 detail_vision 闸兜住。
        covers = evidence.get("covers_crop")
        if covers is None:
            return set()
        if covers not in crops:
            fail(f"page card {tag} 的 figure {vid!r} covers_crop={covers!r} 不在 "
                 "manifest.crop_artifacts —— 只能抵扣真实存在的裁剪图")
            return set()
        if crops[covers][0] != page:
            fail(f"page card {tag} 的 figure {vid!r} covers_crop 引用了 p.{crops[covers][0]} "
                 f"的 crop {covers!r} —— 不得拿别页的 crop 义务来抵")
            return set()
        return {covers}
    if rel not in crops:
        fail(f"page card {tag} 的 figure {vid!r} 引用了不存在的 crop {rel!r} —— "
             "裁剪图只能来自 manifest.crop_artifacts")
        return set()
    crop_page, crop_sha = crops[rel]
    if crop_page != page:
        fail(f"page card {tag} 的 figure {vid!r} 引用了 p.{crop_page} 的 crop {rel!r} —— "
             "拿别页的图当本页证据")
        return set()
    if evidence.get("sha256") != crop_sha:
        fail(f"page card {tag} 的 figure {vid!r} 的 crop hash 与 manifest 收据不符 —— "
             "旧裁剪图不得冒充当前证据")
    return {rel}


def check_bridge_action_diversity(bridge_actions, sid, stage):
    """反重言闸:桥产出的 figure 若整源只有一种 action,多半从没逐图裁决过。

    **为什么 `unjudged` 哨兵不够**:哨兵只拦「桥如实说不知道」的新卡;0.37.1 之前的桥
    **硬编码** kind=evidence/action=redrawn,产出的卡字段合法、枚举合法、与 kind 自洽,
    任何既有闸都拦不住 —— 课程 F 实测 27 源 1362 条带着编出来的裁决通过 --stage writing,
    其中 U5/U6 是 216/216 与 371/371 全量伪造。重过新桥会把它们变成 unjudged,
    但**没人会想到去重过**,除非有这条闸点名。

    阈值 8 是实测定的,不是拍脑袋:已正确逐图裁决的源里单值源最大只有 2 张图,≥3 张的
    一律 ≥2 种取值;按该语料的边缘分布(embedded .54 / dropped .36 / redrawn .10),
    8 张恰好全同的偶然概率 <1%。`unjudged` 不计入 —— 它已由 check_card_figures 逐张报过。
    """
    judged = [(a, ok) for a, ok in bridge_actions if a and a != "unjudged"]
    if len(judged) < BRIDGE_ACTION_MIN_SAMPLE or len({a for a, _ in judged}) != 1:
        return
    if all(ok for _, ok in judged):
        return          # 单值但每张都有判官 visual 背书:是判出来的,不是桥编的
    judged = [a for a, _ in judged]
    msg = (f"{sid}:桥产出的 {len(judged)} 张 figure 的 action 全部是 {judged[0]!r} —— "
           f"疑似从未逐图裁决(视觉四类判据见 slides-mode §4)。0.37.1 之前的桥硬编码 "
           f"evidence/redrawn,这种卡读起来完全合法但裁决是编的;"
           f"重跑 audit_to_pagecards.py 会把它们落成 unjudged,再逐图补判")
    fail(msg) if stage == "writing" else warn(msg)


def check_card(card, page, manifest, page_row, path, root, contract, stage,
               keyword_page=None, paired_notes=False, crops=None):
    """worker 输出的 schema 校验。字段缺失/枚举越界一律硬失败 —— 半张卡等于没裁决。"""
    tag = f"{manifest['source_id']} p.{page}"
    if not isinstance(card, dict):
        return fail(f"page card {path} 不是对象")
    for k in CARD_KEYS:
        if k not in card:
            fail(f"page card {tag} 缺字段 `{k}`")
    for k in CARD_LISTS:
        if k in card and not isinstance(card[k], list):
            fail(f"page card {tag} 的 `{k}` 必须是数组,现在是 {type(card[k]).__name__} —— "
                 f"字符串会被逐字符展开,统计与阻断判定跟着变假")
    if bad_version(card.get("schema_version"), PAGE_CARD_SCHEMA_VERSION):
        fail(f"page card {tag} 的 schema_version={card.get('schema_version')!r} 无效"
             f"(当前 {PAGE_CARD_SCHEMA_VERSION}) —— 版本对不上的缓存不许当有效裁决")
    if card.get("page") != page:
        fail(f"page card {path} 里写的页码是 {card.get('page')!r},文件名对应 p.{page} —— 错位")
    if card.get("source_id") != manifest["source_id"]:
        fail(f"page card {tag} 的 source_id={card.get('source_id')!r} 与 manifest 不符")
    # **过期缓存**:输入 PDF 换了版本,旧裁决就不再对应现在这一页
    if card.get("source_sha256") != manifest.get("sha256"):
        fail(f"page card {tag} 的 source_sha256 与当前 PDF 不符 —— 过期缓存,"
             f"重跑这一页的 extraction(hash 变了旧 page card 一律失效)")
    for key, allowed in (("text_status", TEXT_STATUS), ("preview_status", PREVIEW_STATUS),
                         ("detail_vision", DETAIL_VISION), ("slide_role", SLIDE_ROLES),
                         ("decision", DECISIONS), ("semantic_status", SEMANTIC_STATUS),
                         ("page_type", PAGE_TYPES),
                         ("coverage_relation", COVERAGE_RELATIONS)):
        v = card.get(key)
        if key in card and v not in allowed:
            fail(f"page card {tag} 的 {key}={v!r} 不在 {sorted(allowed)} 内")
    if "keyword_scan" in card and card.get("keyword_scan") not in KEYWORD_SCAN:
        fail(f"page card {tag} 的 keyword_scan={card.get('keyword_scan')!r} "
             f"不在 {sorted(KEYWORD_SCAN)} 内")
    if card.get("text_status") == "error":
        fail(f"page card {tag} 的 text_status=error —— 文本读取失败,不得冒充已扫过")
    if card.get("text_status") != page_row.get("text_status"):
        fail(f"page card {tag} 的 text_status 与 source manifest 不一致")
    if card.get("semantic_status") != page_row.get("semantic_status"):
        fail(f"page card {tag} 的 semantic_status={card.get('semantic_status')!r} 与 "
             f"semantic manifest 的 {page_row.get('semantic_status')!r} 不符")
    if card.get("semantic_flags") != page_row.get("semantic_flags"):
        fail(f"page card {tag} 的 semantic_flags 与 semantic manifest 不一致")
    relation = card.get("coverage_relation")
    if contract.get("source_form") == "slides":
        allowed_relations = {"visual-evidence", "content-delta", "redundant", "admin-decorative"}
        if relation not in allowed_relations:
            fail(f"page card {tag} 的 slides coverage_relation={relation!r} 不在双源裁决枚举内")
        if relation == "visual-evidence" and card.get("slide_role") != "visual-evidence":
            fail(f"page card {tag} 的 visual-evidence relation 必须对应 slide_role=visual-evidence")
        if relation == "redundant" and card.get("slide_role") != "duplicate":
            fail(f"page card {tag} 的 redundant relation 必须对应 slide_role=duplicate")
        if relation == "admin-decorative" and card.get("slide_role") not in {"admin", "agenda"}:
            fail(f"page card {tag} 的 admin-decorative relation 必须对应 admin/agenda")
        if paired_notes and relation in {"content-delta", "visual-evidence"} and not card.get("notes_delta"):
            fail(f"page card {tag} 与 notes 配对，却没有 notes_delta 说明这一页相对讲义的增量")
    elif relation not in {"source-content", "admin-decorative"}:
        fail(f"page card {tag} 的 {contract.get('source_form')} coverage_relation={relation!r} 非法")
    reasons = card.get("detail_required_by") if isinstance(card.get("detail_required_by"), list) else []
    if bad := sorted(set(reasons) - DETAIL_REASONS):
        fail(f"page card {tag} 的 detail_required_by 有未知原因 {bad}")
    has_reason = visible(card.get("decision_reason"))
    if card.get("decision") in NEEDS_REASON_DECISION and not has_reason:
        fail(f"page card {tag} 裁决为 {card['decision']} 却没写 decision_reason —— "
             f"舍弃是判断,判断必须留下理由")
    if card.get("slide_role") in NEEDS_REASON_ROLE and not has_reason:
        fail(f"page card {tag} 的 slide_role={card['slide_role']} 没写 decision_reason —— "
             f"课务页 / 重复页也要说清为什么这么判")
    if card.get("detail_vision") == "required":
        fail(f"page card {tag} 标了 detail_vision=required 但没完成 —— "
             f"跑 `prepare_slides.py --detail {page}` 看过这一页再把它改成 reviewed")
    # **reviewed 要有物证**:只查字面的话,把 required 改成 reviewed 就闭合了整条闸,
    # detail vision 可以一次都没跑过。高清图是 `--detail` 唯一的产物,拿它当凭据
    detail_evidence = None
    if card.get("detail_vision") == "reviewed":
        detail_evidence = check_detail_receipt(root, page, manifest, contract, tag)
    if card.get("detail_vision") == "blocked":
        fail(f"page card {tag} 的 detail_vision=blocked —— 这一页读不可靠,"
             f"不许带着它进写作阶段(BLOCKED: 读不可靠,别硬编内容继续)")

    # 触发器是并集：承重视觉 / 页面类型 / 解析异常 / 关键词命中任何一个都不能被另一个轴抵消。
    required = set(reasons)
    derived = set(page_row.get("detail_candidates") or [])
    if missing_derived := sorted(derived - required):
        fail(f"page card {tag} 删除了 prepare 阶段自动触发器 {missing_derived} —— worker 只能增加触发")
    required |= derived
    if card.get("slide_role") == "visual-evidence" or card.get("page_type") in DETAIL_PAGE_TYPES:
        if "visual-evidence" not in required:
            fail(f"page card {tag} 是承重视觉页({card.get('page_type')})，"
                 "detail_required_by 必须包含 visual-evidence")
        required.add("visual-evidence")
    if contract.get("semantic_policy") == "structured-all" and \
            card.get("semantic_status") == "degraded":
        if "parse-disagreement" not in required:
            fail(f"page card {tag} 的结构化解析 degraded，"
                 "detail_required_by 必须包含 parse-disagreement")
        required.add("parse-disagreement")
    if card.get("semantic_status") == "error":
        fail(f"page card {tag} 的 semantic_status=error —— 语义层缺页/失败不得进入写作")
    if required and card.get("detail_vision") != "reviewed":
        fail(f"page card {tag} 命中高清 Vision 触发器 {sorted(required)}，"
             f"但 detail_vision={card.get('detail_vision')!r}")

    check_semantic_review(card, page, page_row, root, contract, detail_evidence, tag, stage)
    cited = check_card_figures(card, tag, manifest["source_id"], page,
                               (contract or {}).get("visual_id_policy"), crops, stage)
    if crops is not None:
        # 逐块闭合(与公式核验同形制):这一页每张 qualifying 裁剪图都要有页卡说法。
        # 零闭合 = 图被裁出来了、没人看过 —— 图轴降价的前提正是"crop 真的被读了"
        want = {rel for rel, (p, _) in crops.items() if p == page}
        if orphan := sorted(want - cited):
            fail(f"page card {tag} 没有闭合本页的 qualifying 裁剪图 {orphan} —— "
                 "figures[] 里给出说法(embedded/redrawn/text-replaced/dropped)并绑 evidence")

    # inspection_note 是逐页观察记录；仍是 worker attestation，不是注意力的密码学证明。
    note = card.get("inspection_note")
    visual_policy = contract.get("visual_policy")
    if visual_policy in {"preview-all-trigger-detail"} | CROP_POLICIES:
        # figure-crop-trigger 保留逐页 preview 分诊:它是矢量图的唯一证人(pdfimages 看不见
        # 矢量,layout 漏块时 crop 也就不存在)——降价的是整页 detail,不是分诊本身
        if card.get("preview_status") != "reviewed":
            fail(f"page card {tag} 的视觉策略是 {visual_policy},但 preview_status="
                 f"{card.get('preview_status')!r} —— 每页低清视觉分诊不可 skipped/missing")
        if not visible(note):
            fail(f"page card {tag} 已标 preview reviewed 却没有 inspection_note —— "
                 f"逐页留下看到什么的一句记录")
    elif visual_policy == "detail-all":
        if card.get("detail_vision") != "reviewed":
            fail(f"page card {tag} 的读取策略是 detail-all,但 detail_vision="
                 f"{card.get('detail_vision')!r} —— 每页都必须高清回读")
        if not visible(note):
            fail(f"page card {tag} 已标 detail reviewed 却没有 inspection_note")
    elif card.get("preview_status") == "reviewed" and not visible(note):
        fail(f"page card {tag} 标了 preview reviewed 却没有 inspection_note")
    if card.get("detail_vision") == "reviewed" and not visible(note):
        fail(f"page card {tag} 标了 detail reviewed 却没有 inspection_note")

    keyword_policy = contract.get("keyword_policy")
    if keyword_policy in KEYWORD_SCANNING:
        scan = card.get("keyword_scan")
        if scan not in {"scanned-no-hit", "scanned-hit"}:
            fail(f"page card {tag} 的关键词策略是 {keyword_policy},但 keyword_scan="
             f"{scan!r} —— 每页都要记录全文关键词扫的 hit/no-hit")
        if not isinstance(keyword_page, dict) or keyword_page.get("status") != scan:
            fail(f"page card {tag} 的 keyword_scan={scan!r} 与 scan_keywords.py 收据不一致")
        # scan-index:命中只当检索锚落收据,不产生 detail 义务(关键词命中是检索入口,
        # 不是「这页需要高清核验」的证据)。scan-all 的旧语义原样保留。
        if scan == "scanned-hit" and keyword_policy == "scan-all":
            if "keyword-hit" not in required:
                fail(f"page card {tag} 关键词命中但 detail_required_by 缺 keyword-hit")
            if card.get("detail_vision") != "reviewed":
                fail(f"page card {tag} 关键词命中却没有 detail vision reviewed")
            if not visible(note):
                fail(f"page card {tag} 关键词命中并回读后没有 inspection_note")
    elif card.get("keyword_scan", "not-applicable") != "not-applicable":
        fail(f"page card {tag} 的 keyword_policy=none 却写了 keyword_scan="
             f"{card.get('keyword_scan')!r}")
    return None


def check_manifest(mpath, stage, expect=None, keyword_receipts=None, paired_notes=False):
    """一份源的完整摄取对账。返回该源的汇总行(用于 --emit 的模块级台账)。"""
    m = load(mpath, f"source manifest {mpath}")
    if not m:
        return None
    if bad_version(m.get("schema_version"), SOURCE_SCHEMA_VERSION):
        fail(f"{mpath} 的 schema_version={m.get('schema_version')!r} 无效"
             f"(当前 source schema {SOURCE_SCHEMA_VERSION})")
        return None
    for k in ("source_id", "sha256", "pages", "page_index", "chunks"):
        if k not in m:
            fail(f"{mpath} 缺字段 `{k}`")
            return None
    root = os.path.dirname(os.path.abspath(mpath))
    sid = m["source_id"]
    contract = manifest_contract(m, mpath)
    # 出处:台账必须是 prepare_slides 产的。手写一份「自洽但与真实课件无关」的台账
    # 是这条闸最根本的绕过方式 —— 这一层只提高伪造成本,真正的绑定靠 --expect
    if not str(m.get("generated_by", "")).startswith("prepare_slides.py"):
        fail(f"{sid}:manifest 的 generated_by={m.get('generated_by')!r} 不是 prepare_slides.py 产出 —— "
             f"台账不许手写(要绑定到你交出来的那份 PDF 再加 `--expect <pdf>`)")
    if not isinstance(m.get("config"), dict) or "chunk_pages" not in (m.get("config") or {}):
        fail(f"{sid}:manifest 缺 prepare_slides 的 config 快照 —— 同上,重跑 prepare_slides.py")
    try:
        declared = int(m["pages"])
    except (TypeError, ValueError):
        fail(f"{sid}:pages={m['pages']!r} 不是整数")
        return None
    if not 0 < declared <= MAX_PAGES:
        fail(f"{sid}:pages={declared} 不合理(上界 {MAX_PAGES})—— 畸形台账会把验证挂死")
        return None

    # 1) 源文件身份:hash 变了台账就整份失效
    src = source_path(m, mpath)
    if not os.path.exists(src):
        fail(f"{sid}:manifest 记的源文件不在了({src}) —— 无法核对 hash 与页数")
    else:
        got = sha256_file(src)
        if got != m["sha256"]:
            fail(f"{sid}:源文件 hash 变了(台账 {m['sha256'][:12]} ≠ 当前 {got[:12]}) —— "
                 f"整份摄取缓存失效,重跑 prepare_slides.py")
        real = pdf_pages(src)
        if real is not None and real != declared:
            fail(f"{sid}:台账页数 {declared} ≠ pdfinfo 真值 {real} —— "
                 f"页数不是模型自报的数,是 pdfinfo 数出来的")
    # `--expect`:把台账绑到**操作者交出来的那几份 PDF**。没有这一条,一份指向自造
    # decoy.pdf 的台账页数是真的、hash 是真的,只是不是你要的那份课件的
    if expect is not None and m["sha256"] not in expect:
        fail(f"{sid}:台账的 sha256={m['sha256'][:12]} 不在 --expect 给的源文件里 —— "
             f"这份台账描述的不是你交出来的那份 PDF")

    # 2) 页集合:恰好 1..P,不缺、不重、不越界
    pages = [r.get("page") for r in m["page_index"]]
    want = set(range(1, declared + 1))
    have = set(p for p in pages if isinstance(p, int))
    if (dup := sorted({p for p in pages if pages.count(p) > 1})):
        fail(f"{sid}:page_index 里页码重复 {dup} —— 一页只能有一条记录")
    if (miss := sorted(want - have)):
        fail(f"{sid}:page_index 缺页 {miss[:12]}{'…' if len(miss) > 12 else ''}"
             f"(共 {len(miss)} 页)—— 漏页不是删句,是整页没进视野")
    if (over := sorted(have - want)):
        fail(f"{sid}:page_index 有越界页 {over}(总页数 {declared})")

    # 3) chunk 覆盖:并集恰好 1..P,块间不重叠
    seen, cdup = {}, []
    for c in m["chunks"]:
        for p in c.get("pages", []):
            if p in seen:
                cdup.append((p, seen[p], c.get("id")))
            seen[p] = c.get("id")
    if cdup:
        fail(f"{sid}:这些页被多个 chunk 重复覆盖 {cdup[:6]} —— 同一页读两遍是浪费,"
             f"更糟的是两份裁决可能打架")
    if (cmiss := sorted(want - set(seen))):
        fail(f"{sid}:chunk 并集没盖住 {cmiss[:12]}{'…' if len(cmiss) > 12 else ''} "
             f"(共 {len(cmiss)} 页)—— 没被分配到 chunk 的页永远不会有人读")
    if (cover := sorted(set(seen) - want)):
        fail(f"{sid}:chunk 里有越界页 {cover}(总页数 {declared})")
    # 逐页记的 chunk 归属必须与 chunk 的页集合一致 —— 两边各查各的时候,把所有
    # page_index[].chunk 改成同一个值也能全绿,而证据索引正是从这个字段取块名的
    for r in m["page_index"]:
        if isinstance(r.get("page"), int) and r.get("chunk") != seen.get(r["page"]):
            fail(f"{sid}:p.{r['page']} 的 chunk 归属对不上(page_index 写 {r.get('chunk')!r},"
                 f"chunks 里在 {seen.get(r['page'])!r})—— 定点回溯会被引到错误的块")
            break
    # chunks.json 必须在:它是 chunk 计划的唯一交叉验证物,删掉就等于这条闸消失
    cj = os.path.join(root, "chunks.json")
    if not os.path.exists(cj):
        fail(f"{sid}:chunks.json 不存在 —— 它是 chunk 计划的对账物,重跑 prepare_slides.py")
    else:
        got = load(cj, "chunks.json")
        if got and got.get("chunks") != m["chunks"]:
            fail(f"{sid}:chunks.json 与 manifest 的 chunks 不一致 —— 两份计划必然漂移,"
                 f"重跑 prepare_slides.py 让它们同源")

    # 4) 原始层 + 语义层 artifact 必须真的在且 hash 未变；存在性不等于身份。
    missing_art = []
    for r in m["page_index"]:
        for key in ("text", "semantic_markdown", "layout_json", "layout_lite", "preview"):
            rel = r.get(key)
            if rel and not os.path.exists(os.path.join(root, rel)):
                missing_art.append(rel)
    if contract.get("worker_input") == "lite":
        no_lite = [r.get("page") for r in m["page_index"] if not r.get("layout_lite")]
        if no_lite:
            fail(f"{sid}:config.worker_input=lite 但 {len(no_lite)} 页缺 layout_lite 路径"
                 f"(如 p.{no_lite[:4]})—— worker 读取面无从落实,重跑 prepare_slides.py")
    for c in m["chunks"]:
        if c.get("contact_sheet") and not os.path.exists(os.path.join(root, c["contact_sheet"])):
            missing_art.append(c["contact_sheet"])
    if missing_art:
        fail(f"{sid}:manifest 记录的 {len(missing_art)} 个产物实际不存在:"
             f"{missing_art[:6]}{'…' if len(missing_art) > 6 else ''} —— 台账不能记不存在的东西")
    digest_checks = []
    for r in m["page_index"]:
        digest_checks += [(r.get("text"), r.get("text_sha256")),
                          (r.get("semantic_markdown"), r.get("semantic_markdown_sha256")),
                          (r.get("layout_json"), r.get("layout_json_sha256")),
                          (r.get("layout_lite"), r.get("layout_lite_sha256")),
                          (r.get("preview"), r.get("preview_sha256"))]
    for c in m["chunks"]:
        digest_checks.append((c.get("contact_sheet"), c.get("contact_sheet_sha256")))
    for item in m.get("figure_artifacts", []):
        if isinstance(item, dict):
            digest_checks.append((item.get("path"), item.get("sha256")))
    for rel, expected_digest in digest_checks:
        path = os.path.join(root, rel) if rel else ""
        if rel and (not isinstance(expected_digest, str) or not os.path.isfile(path) or
                    sha256_file(path) != expected_digest):
            fail(f"{sid}:派生产物 hash 不符或缺 digest:{rel} —— stale/手改产物不得通过")
    for rel, field in ((m.get("semantic_manifest") or "semantic_manifest.json",
                        "semantic_manifest_sha256"), ("chunks.json", "chunks_sha256")):
        path = os.path.join(root, rel)
        if not os.path.isfile(path) or m.get(field) != sha256_file(path):
            fail(f"{sid}:{rel} 的 hash 与 manifest.{field} 不一致")
    check_gate_receipt(m, root, sid, contract)
    crop_pages = check_crop_artifacts(m, root, sid, contract)
    check_mojibake(m, root, sid)

    semantic_path = os.path.join(root, m.get("semantic_manifest") or "semantic_manifest.json")
    semantic = load(semantic_path, f"{sid} semantic manifest") if os.path.exists(semantic_path) else None
    if semantic is None:
        fail(f"{sid}:semantic_manifest.json 不存在或不可读 —— 语义覆盖无法核对")
    else:
        if not str(semantic.get("generated_by", "")).startswith("parse_pdf.py"):
            fail(f"{sid}:semantic manifest 不是 parse_pdf.py 产出")
        if semantic.get("source_sha256") != m.get("sha256") or semantic.get("pages") != declared:
            fail(f"{sid}:semantic manifest 的源 hash/页数与 source manifest 不一致")
        structured = bool(semantic.get("structured"))
        if contract.get("semantic_policy") == "structured-all" and not structured:
            fail(f"{sid}:semantic_policy=structured-all，却由 raw 后端冒充成功")
        if contract.get("semantic_policy") == "raw-only" and structured:
            fail(f"{sid}:semantic_policy=raw-only，却写入结构化后端结果；"
                 "合同与产物漂移")
        if semantic.get("resolved_backend") != contract.get("semantic_backend"):
            fail(f"{sid}:semantic backend 与锁定合同不一致"
                 f"({semantic.get('resolved_backend')!r} != {contract.get('semantic_backend')!r})")
        srows = semantic.get("page_index") if isinstance(semantic.get("page_index"), list) else []
        smap = {r.get("page"): r for r in srows if isinstance(r, dict)}
        if set(smap) != want:
            fail(f"{sid}:semantic page_index 必须恰好覆盖 1..{declared}")
        for row in m["page_index"]:
            p = row.get("page")
            sr = smap.get(p, {})
            for left, right in (("semantic_markdown", "markdown"),
                                ("layout_json", "layout"),
                                ("layout_lite", "layout_lite"),
                                ("semantic_status", "status"),
                                ("semantic_flags", "flags"),
                                ("semantic_signals", "semantic_signals"),
                                ("formula_blocks", "formula_blocks")):
                if row.get(left) != sr.get(right):
                    fail(f"{sid}:p.{p} 的 {left} 与 semantic manifest 不一致")
            if row.get("semantic_status") not in SEMANTIC_STATUS:
                fail(f"{sid}:p.{p} 的 semantic_status={row.get('semantic_status')!r} 非法")
            if row.get("semantic_status") == "error":
                fail(f"{sid}:p.{p} 语义解析失败(error) —— 不许算作结构化覆盖")

    receipt_pages = {}
    receipt = (keyword_receipts or {}).get(sid)
    if contract.get("keyword_policy") in KEYWORD_SCANNING:
        if not isinstance(receipt, dict):
            fail(f"{sid}:keyword_policy={contract.get('keyword_policy')} 却没有 "
                 "scan_keywords.py 收据")
        else:
            if not str(receipt.get("generated_by", "")).startswith("scan_keywords.py") or \
                    receipt.get("source_kind") != "pdf-pages":
                fail(f"{sid}:关键词收据不是 scan_keywords.py 的 PDF 全页收据")
            if receipt.get("source_sha256") != m.get("sha256") or \
                    receipt.get("keyword_set_sha256") != contract.get("keyword_set_sha256"):
                fail(f"{sid}:关键词收据的源 hash / keyword set hash 与锁定合同不一致")
            scope = receipt.get("scan_scope") or {}
            if scope.get("pages") != declared or scope.get("scanned_pages") != declared:
                fail(f"{sid}:关键词收据没有扫描完整 {declared} 页")
            rows = receipt.get("per_page") if isinstance(receipt.get("per_page"), list) else []
            receipt_pages = {r.get("page"): r for r in rows if isinstance(r, dict)}
            if set(receipt_pages) != want:
                fail(f"{sid}:关键词收据 per_page 必须恰好覆盖 1..{declared}")
            for row in m["page_index"]:
                rp = receipt_pages.get(row["page"], {})
                if rp.get("text_sha256") != row.get("text_sha256"):
                    fail(f"{sid}:关键词收据 p.{row['page']} 对应的 raw 文本 hash 已变化")
    elif receipt is not None:
        fail(f"{sid}:keyword_policy=none 却提供了关键词扫描收据")

    # 5) 逐页 page card:存在 + schema + 裁决 + 理由 + detail vision / 公式核验闭合
    decisions, roles, relations, dv, previews, text_states, semantic_states, keyword_scans = (
        {}, {}, {}, {}, {}, {}, {}, {})
    semantic_reviews = {}
    reviewed_formula_blocks = 0
    detail_triggers = {}
    blocked, unresolved, no_card, bridge_actions = [], [], [], []
    for r in m["page_index"]:
        p = r.get("page")
        if not isinstance(p, int):
            continue
        rel = r.get("page_card") or "page-cards/p%04d.json" % p
        cpath = os.path.join(root, rel)
        # 卡片路径不许逃出摄取目录 —— `../../outside/p0001.json` 也能"存在",
        # 但那张卡描述的是别处的东西
        if os.path.isabs(rel) or not os.path.realpath(cpath).startswith(
                os.path.realpath(root) + os.sep):
            fail(f"{sid}:p.{p} 的 page_card 路径逃出了摄取目录:{rel!r}")
            continue
        if not os.path.exists(cpath):
            no_card.append(p)
            continue
        card = load(cpath, f"page card {rel}")
        if card is None:
            continue
        check_card(card, p, m, r, rel, root, contract, stage,
                   receipt_pages.get(p), paired_notes, crop_pages)
        decisions[p] = card.get("decision")
        roles[p] = card.get("slide_role")
        relations[p] = card.get("coverage_relation")
        dv[p] = card.get("detail_vision")
        previews[p] = card.get("preview_status")
        text_states[p] = card.get("text_status")
        semantic_states[p] = card.get("semantic_status")
        keyword_scans[p] = card.get("keyword_scan", "not-applicable")
        review = card.get("semantic_review") or {}
        semantic_reviews[p] = review.get("status")
        reviewed_formula_blocks += sum(1 for item in (review.get("items") or [])
                                       if isinstance(item, dict) and
                                       item.get("result") in {"confirmed", "corrected"})
        detail_triggers[p] = card.get("detail_required_by") or []
        if card.get("detail_vision") == "blocked" or \
                (isinstance(card.get("blocking"), list) and card["blocking"]):
            blocked.append(p)
        if isinstance(card.get("unresolved"), list):
            unresolved += [f"{sid} p.{p}: {u}" for u in card["unresolved"]]
        # 每张图的 action 是否有同页审计包里判官 visual 的背书(2026-09-15 U2-quiz-S5 沙箱实测:
        # 判官逐图真判 15/15 embedded,单值闸误报硬失败;0.37.1 前的旧包根本没有 visual 字段,
        # 所以「有背书」= 判出来的、「无背书」= 桥默认值,比统计分布可靠)
        packet_rel = (card.get("postwrite_audit") or {}).get("packet") or ""
        try:
            packet = json.loads(open(os.path.join(root, packet_rel), encoding="utf-8").read())
        except (OSError, ValueError):
            packet = {}
        visuals = {e.get("visual") for k in ("crops", "additions")
                   for e in ((packet or {}).get(k) or []) if isinstance(e, dict)}
        bridge_actions += [(f.get("action"), f.get("action") in visuals)
                           for f in (card.get("figures") or [])
                           if isinstance(f, dict) and f.get("generated_by")]
    if no_card:
        fail(f"{sid}:{len(no_card)} 页没有 page card:{no_card[:12]}"
             f"{'…' if len(no_card) > 12 else ''} —— 没有卡就等于这一页没被裁决过")

    if blocked and stage == "writing":
        fail(f"{sid}:{len(blocked)} 页处于 blocked 状态 {blocked[:8]} —— "
             f"**不许进写作阶段**;先解决读取问题,或显式记成源缺口")
    elif blocked:
        warn(f"{sid}:{len(blocked)} 页 blocked {blocked[:8]};"
             f"写作阶段前必须清掉(跑 --stage writing 会判硬失败)")

    content = sum(1 for d in decisions.values() if d and d != "dropped")
    dropped = sum(1 for d in decisions.values() if d == "dropped")
    if decisions and dropped == 0 and content == declared and \
            set(decisions.values()) == {"expanded"}:
        warn(f"{sid}:所有页都判 expanded —— 全部同等展开等于没有优先级,"
             f"那正是「逐页翻译课件」的签名(slides-mode §2)")

    check_bridge_action_diversity(bridge_actions, sid, stage)
    preview_reviewed = sum(1 for v in previews.values() if v == "reviewed")
    detail_reviewed = sum(1 for v in dv.values() if v == "reviewed")
    keyword_scanned = sum(1 for v in keyword_scans.values()
                          if v in {"scanned-no-hit", "scanned-hit"})
    keyword_hits = sum(1 for v in keyword_scans.values() if v == "scanned-hit")
    semantic_contract_pages = sum(1 for v in semantic_states.values()
                                  if v in {"ok", "empty", "degraded"})
    semantic_covered = (semantic_contract_pages
                        if contract.get("semantic_policy") == "structured-all" else 0)
    triggered = sum(1 for v in detail_triggers.values() if v)
    triggered_closed = sum(1 for p, v in detail_triggers.items()
                           if v and dv.get(p) == "reviewed")
    print(f"  {sid}:{declared} 页 · form={contract.get('source_form')}"
          f" · primary={contract.get('primary_reader')}"
          f" · semantic={contract.get('semantic_policy')}/{contract.get('semantic_backend')}"
          f" · visual={contract.get('visual_policy')} · keyword={contract.get('keyword_policy')}"
          f" · {len(m['chunks'])} 块"
          f" · page card {len(decisions)}/{declared}"
          f" · 内容页 {content} + 弃页 {dropped}"
          f" · raw {len(text_states)} · structured semantic {semantic_covered}"
          f" · preview {preview_reviewed} · detail {detail_reviewed}"
          f" · trigger {triggered_closed}/{triggered}"
          f" · keyword scan {keyword_scanned}(hit {keyword_hits})"
          f" · formula blocks reviewed {reviewed_formula_blocks}"
          + (f" · crop {len(crop_pages)}" if crop_pages else "")
          + (f" · blocked {len(blocked)}" if blocked else ""))
    return {"source_id": sid, "path": m.get("path"), "sha256": m.get("sha256"),
            "pages": declared, "chunks": len(m["chunks"]),
            **contract,
            "content_pages": content, "dropped_pages": dropped,
            "decisions": {d: sum(1 for v in decisions.values() if v == d) for d in sorted(DECISIONS)},
            "roles": {r: sum(1 for v in roles.values() if v == r) for r in sorted(SLIDE_ROLES)},
            "coverage_relations": {r: sum(1 for v in relations.values() if v == r)
                                   for r in sorted(COVERAGE_RELATIONS)},
            "text_status": {v: sum(1 for x in text_states.values() if x == v)
                            for v in sorted(TEXT_STATUS)},
            "semantic_status": {v: sum(1 for x in semantic_states.values() if x == v)
                                 for v in sorted(SEMANTIC_STATUS)},
            "preview_status": {v: sum(1 for x in previews.values() if x == v)
                               for v in sorted(PREVIEW_STATUS)},
            "detail_vision": {v: sum(1 for x in dv.values() if x == v)
                              for v in sorted(DETAIL_VISION)},
            "keyword_scan": {v: sum(1 for x in keyword_scans.values() if x == v)
                             for v in sorted(KEYWORD_SCAN)},
            "preview_reviewed": preview_reviewed,
            "raw_text_pages": len(text_states),
            "semantic_pages": semantic_covered,
            "semantic_contract_pages": semantic_contract_pages,
            "detail_vision_reviewed": detail_reviewed,
            "detail_triggered_pages": triggered,
            "detail_triggered_closed": triggered_closed,
            "keyword_scanned_pages": keyword_scanned,
            "keyword_hit_pages": keyword_hits,
            "semantic_review": {v: sum(1 for x in semantic_reviews.values() if x == v)
                                for v in sorted(SEMANTIC_REVIEW_STATUS)},
            "reviewed_formula_blocks": reviewed_formula_blocks,
            "blocked_pages": sorted(blocked), "unresolved": unresolved,
            "manifest": os.path.relpath(mpath)}


def emit_evidence(manifests, out):
    """证据索引:术语 / 论断 → 定点条目。**由 page card 生成,不许手写** ——
    手写的索引与卡片必然漂移,而回溯正是靠它避免重载整份 PDF。"""
    index = {}
    for mpath in manifests:
        m = load(mpath, mpath)
        if not m:
            continue
        root = os.path.dirname(os.path.abspath(mpath))
        for r in m.get("page_index", []):
            rel = r.get("page_card") or ""
            cpath = os.path.join(root, rel)
            if not os.path.exists(cpath):
                continue
            card = load(cpath, rel) or {}
            anchors = card.get("anchors") or [f"{m['source_id']}:p.{r['page']}"]
            entry = {"source": m["source_id"], "anchor": anchors[0].split(":", 1)[-1],
                     "page_card": os.path.join(os.path.basename(root), rel).replace(os.sep, "/"),
                     "chunk": r.get("chunk"),
                     "visuals": [f.get("id") for f in card.get("figures", []) if isinstance(f, dict)],
                     "coverage_relation": card.get("coverage_relation"),
                     "semantic_review": (card.get("semantic_review") or {}).get("status"),
                     "corrected_blocks": [item.get("block_id") for item in
                                          (card.get("semantic_review") or {}).get("items", [])
                                          if isinstance(item, dict) and item.get("result") == "corrected"],
                     "verified_formulas": [{"block_id": item.get("block_id"),
                                            "verified": item.get("verified"),
                                            "result": item.get("result")}
                                           for item in
                                           (card.get("semantic_review") or {}).get("items", [])
                                           if isinstance(item, dict) and item.get("result") in
                                           {"confirmed", "corrected"}],
                     "detail_evidence": ("detail/p%04d.png" % r["page"]
                                         if card.get("detail_vision") == "reviewed" else None),
                     "unresolved": bool(card.get("unresolved"))}
            for formula in entry["verified_formulas"]:
                index.setdefault("formula:" + str(formula["block_id"]), []).append(entry)
            for key in ("terms", "claims"):
                for item in card.get(key, []):
                    k = item if isinstance(item, str) else (item or {}).get("text", "")
                    if k:
                        index.setdefault(k, []).append(entry)
    open(out, "w", encoding="utf-8").write(
        json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    print(f"  证据索引 → {out}({len(index)} 个检索键)")


NOTE_TOKEN = re.compile(r"[A-Za-z0-9]+|[一-鿿]{2,}")   # note 词袋:字母数字 token 与 ≥2 字的中文连写
TICK = re.compile(r"[-−–+±]?\d+(?:[.,]\d+)?")      # 坐标刻度:整数、小数、带正负号
NEAR_NOTE = 0.6   # note 词袋重合 ≥ 60% 且 kind 相同算同图;阈值取自 2026-11-02 审计 §9.2(课程 B U1 跨源 6 对)


def note_bag(note):
    return Counter(t.lower() for t in NOTE_TOKEN.findall(str(note or "")))


def textual(bag):
    """框内文字层够不够拿来比:非数字 token ≥ section_packet.MIN_TOKENS。只有坐标刻度的曲线图词袋 100% 相同但
    内容不同(两张只有坐标刻度相同、曲线不同的图,2026-11-02 试跑唯一一条误并)。
    刻度含负号和小数点:isdigit() 不认 "-0.5"、"−10",所以那一对和另一门课的 4 张一直还在误并(2026-12-25)。
    "80%" 不算刻度:转移图上的概率是内容。"""
    from section_packet import MIN_TOKENS   # 同目录;按需导入
    return bag is not None and sum(c for t, c in bag.items() if not TICK.fullmatch(t)) >= MIN_TOKENS


def dedupe_visuals(visuals, where, rank_of):
    """同单元 embedded / redrawn 两两判重,就地改写台账条目;返回 [(主 id, 被合并 id, 被合并条目原 action, 判据)]。

    判据(2026-11-02 编排裁定的收窄版,函数与 section_packet 近似图提示同一份:crop_of / crop_words / near):
      - 两边都有裁剪图:字节相同即合并,同源异源都算;框内 PDF 文字词袋重合 ≥ NEAR_TEXT 只认跨源。
      - 有一边只有整页图:note 词袋 ≥ NEAR_NOTE 且 kind 相同,只认跨源,或同一页上一边裁剪图、一边整页图
        (judge 补登的 -audit-NN 与 -bNNN 同图)。同源两张整页图不比:整页哈希必然近似,note 也分不开同模板图。
      - 不用单纯的差分哈希。
      - 没有可核证据文件的条目不参与(既不做主也不被并):裁剪图声明了但不在、evidence 缺、整页 detail 不在。
        以前把「裁剪图不在」当成「只有整页图」去比 note,缺证据也会被自动 dropped(2026-11-02 Codex F4)。
    为什么收窄:近似图提示的原判据(同源也比,文字层 / 差分哈希 / note 词袋任一过线即并)在一门课的 4 个单元合并
    48 条,逐条核对只有 13 条是同一张图,35 张是同模板不同内容(同一模板下参数、策略名或边上的数不同)
    或逐步加注序列;收窄后合并 14 条,全是同图。别改回去 —— 提示可以宽,自动 dropped 必须窄。
    主条目按「redrawn > 有裁剪图 > 源集合序 > 台账序」排:judge 定的重绘不被带裁剪图的原图盖掉。
    后来者只与已有主条目比、并入最像的那条,不连成组(A≈B、B≈C 不等于 A≈C)。
    where[i] = (ingest 根, PDF 路径, source_id, 页码),与 visuals 逐条对齐。"""
    from section_packet import crop_of, crop_words, near, overlap   # 同目录;按需导入,不去重就不加载
    units = []
    for i, v in enumerate(visuals):
        if v.get("action") not in {"embedded", "redrawn"}:
            continue
        root, pdf, sid, page = where[i]
        ev = v.get("evidence") if isinstance(v.get("evidence"), dict) else {}
        crop = crop_of(ev)
        proof = crop or ev.get("path")                   # 有裁剪图核裁剪图,没有才核整页 detail
        if not isinstance(proof, str) or not (Path(root) / proof).is_file():
            continue
        img = Path(root) / crop if crop else None
        units.append({"v": v, "img": img, "sid": sid, "page": page,
                      "sha": hashlib.sha256(img.read_bytes()).hexdigest() if img else None,
                      "words": crop_words(Path(root), pdf, page, crop) if img else None,
                      "bag": note_bag(v.get("note")),
                      "rank": (v.get("action") != "redrawn", img is None, rank_of.get(sid, len(rank_of)), i)})

    def match(a, b):
        cross = a["sid"] != b["sid"]
        if a["img"] and b["img"]:
            if a["sha"] == b["sha"]:
                return 2.0, "裁剪图字节相同"
            if cross and textual(a["words"]) and textual(b["words"]):
                return near(a["words"], None, b["words"], None)   # 不给图路径 = 不比哈希
            return None
        mixed_same_page = not cross and a["page"] == b["page"] and (a["img"] or b["img"])
        if (cross or mixed_same_page) and a["v"].get("kind") == b["v"].get("kind") and a["bag"] and b["bag"] \
                and (s := overlap(a["bag"], b["bag"])) >= NEAR_NOTE:
            return s, f"note 词袋重合 {s:.0%}" + ("(跨源)" if cross else "(同页裁剪图与整页图)")
        return None

    mains, merged = [], []
    for u in sorted(units, key=lambda x: x["rank"]):
        hits = [(hit, m) for m in mains if (hit := match(m, u))]
        if not hits:
            mains.append(u)
            continue
        (_, why), m = max(hits, key=lambda x: x[0][0])
        main = m["v"]["id"]
        merged.append((main, u["v"]["id"], u["v"].get("action"), why))
        m["v"].setdefault("also", []).append(u["v"]["id"])
        u["v"].update(action="dropped", reason=f"重复于 {main}({why})")
    return merged


def emit_visual_manifest(manifests, out, unit, dedupe=True, order=None):
    """视觉台账只从已验证 page cards 生成，不能在 HTML 阶段另手写一份漏掉候选。
    dedupe 时合并同单元重复视觉(dedupe_visuals),返回合并清单供覆盖报告;不去重或没产出回 None。
    order:源集合里的 source_id 顺序(定主条目的先后);不给按 manifests 顺序。"""
    error_count = len(errors)
    visuals, ids, source_hashes, pages, where = [], set(), {}, 0, []
    for mpath in manifests:
        manifest = load(mpath, mpath) or {}
        sid = manifest.get("source_id")
        source_hashes[sid] = manifest.get("sha256")
        root = os.path.dirname(os.path.abspath(mpath))
        pdf = source_path(manifest, mpath)
        for row in manifest.get("page_index", []):
            pages += 1
            card = load(os.path.join(root, row.get("page_card") or ""), "page card") or {}
            for figure in card.get("figures") or []:
                if not isinstance(figure, dict) or not figure.get("id"):
                    continue
                if figure["id"] in ids:
                    fail(f"视觉候选 id 跨页重复:{figure['id']} —— 修法:改成 "
                         f"<source_id>-pNNNN-<slug>(源前缀+页命名空间,见 visual_id_policy)")
                    continue
                ids.add(figure["id"])
                # evidence 带上 crop provenance:台账行自己说得清「这张图是从哪块像素来的」,
                # HTML 阶段可以直接拿 crop 当插图资产,不用再截屏
                visuals.append({key: figure.get(key) for key in
                                ("id", "source", "kind", "action", "reason", "note",
                                 "evidence")})
                where.append((root, pdf, sid, row.get("page")))
    if len(errors) != error_count:
        print("  ⛔ 视觉候选汇总失败，不产出视觉台账")
        return None
    merged = None
    if dedupe:
        sids = list(order or []) + [s for s in source_hashes if s not in (order or [])]
        merged = dedupe_visuals(visuals, where, {s: n for n, s in enumerate(sids)})
    doc = {
        "schema_version": 2,
        "generated_by": "verify_source_manifest.py visual schema 2",
        "unit": unit,
        "searched_all_pages": True,
        "source_hashes": source_hashes,
        "pages_audited": pages,
        "visual_candidates": len(visuals),
        "visuals": visuals,
    }
    open(out, "w", encoding="utf-8").write(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    print(f"  视觉台账 → {out}({len(visuals)} 个逐页候选；空集也显式留痕)")
    if merged is not None:
        print(f"  视觉去重:合并 {len(merged)} 条(dropped,reason「重复于 <主id>」;主条目 also 列出)"
              + "".join(f"\n    {m} ← {d}(原 {a}):{why}" for m, d, a, why in merged))
    return merged


def policy_covered_pages(row):
    """多轴合同的交集闭合页数；分项数字仍分别报告，不能冒充彼此。"""
    pages = row.get("pages", 0)
    axes = [row.get("raw_text_pages", 0), row.get("semantic_contract_pages", 0)]
    visual = row.get("visual_policy")
    if visual == "preview-all-trigger-detail":
        axes.append(row.get("preview_reviewed", 0))
    elif visual == "detail-all":
        axes.append(row.get("detail_vision_reviewed", 0))
    else:
        axes.append(pages if row.get("detail_triggered_closed", 0) ==
                    row.get("detail_triggered_pages", 0) else 0)
    axes.append(row.get("keyword_scanned_pages", 0)
                if row.get("keyword_policy") in KEYWORD_SCANNING else pages)
    return min(axes, default=0)


def emit_coverage_report(rows, out, unit, merged=None):
    """由已验证 page cards 确定性生成覆盖报告;禁止 agent 在散文里另算页数。
    merged:同一次 --emit-visual 的去重合并清单;None = 没去重(--no-dedupe 或没给 --emit-visual),不出这一节。"""
    lines = [f"# {unit or '课程单元'} · 源摄取覆盖报告", "",
             "> 本报告由 `verify_source_manifest.py --emit-report` 从已验证台账生成。",
             "> 覆盖数字禁止手填；源状态变化后必须重新生成本报告。",
             "> `reviewed` 是 worker 留下的读取状态与产物闭包，不是模型注意力的密码学证明。",
             "", "| 源 | 形态 | 语义合同/后端 | 公式合同 | 视觉合同 | 关键词合同 | 总页数 | raw 抽取 | semantic 解析 | preview reviewed | detail reviewed | 公式块核验 | 触发闭合 | 关键词扫描/命中 | 合同闭合 |",
             "|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in rows:
        covered = policy_covered_pages(row)
        lines.append(
            f"| {row['source_id']} | `{row.get('source_form')}` | "
            f"`{row.get('semantic_policy')}/{row.get('semantic_backend')}` | "
            f"`{row.get('formula_review_policy')}` | `{row.get('visual_policy')}` | "
            f"`{row.get('keyword_policy')}` | {row['pages']} | "
            f"{row.get('raw_text_pages', 0)} | {row.get('semantic_pages', 0)} | "
            f"{row.get('preview_reviewed', 0)} | {row.get('detail_vision_reviewed', 0)} | "
            f"{row.get('reviewed_formula_blocks', 0)} | "
            f"{row.get('detail_triggered_closed', 0)}/{row.get('detail_triggered_pages', 0)} | "
            f"{row.get('keyword_scanned_pages', 0)}/{row.get('keyword_hit_pages', 0)} | "
            f"{covered}/{row['pages']} |")
    total_pages = sum(r["pages"] for r in rows)
    total_covered = sum(policy_covered_pages(r) for r in rows)
    lines += ["", f"**合计：合同闭合 {total_covered} / {total_pages} 页。**", "",
              "计数口径：raw、semantic、preview、detail、keyword 是五个不同计数，禁止把"
              "PDF 文本抽取页或 preview 页写成高清 Vision 页。`合同闭合` 取所有已锁定轴的交集。", ""]
    if merged is not None:
        lines += ["## 视觉台账去重", "",
                  f"`--emit-visual` 合并 {len(merged)} 条重复视觉:被合并条目改 `dropped`,reason「重复于 <主id>」,"
                  "原 note 保留;主条目 `also` 列出被合并的 id。", ""]
        lines += (["| 主 id ← 被合并 id | 被合并条目原 action | 判据 |", "|---|---|---|"]
                  + [f"| {m} ← {d} | {a} | {why} |" for m, d, a, why in merged] if merged else ["无重复。"])
        lines.append("")
    open(out, "w", encoding="utf-8").write("\n".join(lines))
    print(f"  覆盖报告 → {out}(合同闭合 {total_covered}/{total_pages} 页)")


def selftest():
    import contextlib
    import io
    import tempfile
    assert DECISIONS == {"expanded", "compressed", "appendix", "dropped"}
    assert "required" in DETAIL_VISION and "reviewed" in DETAIL_VISION
    assert SEMANTIC_POLICIES == {"structured-all", "raw-only"}
    assert PRIMARY_READERS == {"pymupdf4llm", "raw", "mineru", "mineru-local"}
    assert STRUCTURED_READERS < PRIMARY_READERS
    assert GATE_DETAIL_REASONS < DETAIL_REASONS
    assert GATE_DETAIL_REASONS == {"frame-gap", "charset-anomaly", "repetition-loop",
                                   "mass-deficit"}
    # 闸名枚举必须与闸组实现同源,否则收据全被判成"未知闸名"
    from semantic_gates import GATE_REASONS as _gates
    assert set(_gates) == GATE_DETAIL_REASONS
    assert VISUAL_POLICIES == {
        "none", "anomaly-trigger-detail", "preview-all-trigger-detail", "detail-all",
        "figure-crop-trigger"}
    assert CROP_POLICIES < VISUAL_POLICIES
    assert "figure-coverage-suspect" in DETAIL_REASONS
    # 图轴闭合:qualifying 判据与 crop id 都从 prepare 单源导入,两侧各写一份必然漂移
    from prepare_slides import crop_id as _cid, qualifying_figure_boxes as _qfb
    assert _cid(18, 3) == "p0018-b003"
    assert [i for i, _, _ in _qfb({"page_boxes": [
        {"index": 0, "class": "picture", "bbox": [0, 0, 50, 50]},
        {"index": 1, "class": "picture", "bbox": [0, 0, 2, 2]}]}, (100, 100), 0.01)] == [0]
    # 负向:引用不存在的 crop / qualifying crop 零闭合,两条都必须真的挡住
    _crops = {"crops/p0001-b000.png": (1, "a" * 64)}
    del errors[:]
    assert check_figure_evidence({"id": "S-p0001-x", "action": "embedded",
                                  "evidence": {"kind": "crop",
                                               "path": "crops/p0001-b009.png",
                                               "sha256": "a" * 64}},
                                 1, "S p.1", 1, _crops) == set()
    assert errors and "不存在的 crop" in errors[0], errors
    del errors[:]
    assert check_figure_evidence({"id": "S-p0001-x", "action": "embedded",
                                  "evidence": {"kind": "crop",
                                               "path": "crops/p0001-b000.png",
                                               "sha256": "a" * 64}},
                                 1, "S p.1", 1, _crops) == {"crops/p0001-b000.png"}
    assert not errors, errors
    assert check_card_figures({"figures": []}, "S p.1", "S", 1, None, _crops) == set()
    # 空 figures[] → cited 为空 → 该页 qualifying crop 无人闭合(check_card 里判硬失败)
    assert {rel for rel, (p, _) in _crops.items() if p == 1} - set()
    del errors[:]
    assert KEYWORD_POLICIES == {"none", "scan-all", "scan-index"}
    assert KEYWORD_SCANNING == {"scan-all", "scan-index"}
    assert "gate-and-dense" in FORMULA_REVIEW_POLICIES
    # Gate C 判据与 prepare 单源:两侧各写一份必然漂移
    from prepare_slides import formula_review_due as _due
    _gc = {"formula_review_policy": "gate-and-dense", "formula_density_threshold": 5}
    assert _due({"formula_blocks": 5}, _gc) and not _due({"formula_blocks": 4}, _gc)
    assert _due({"formula_blocks": 0}, _gc, ["mass-deficit"])
    assert KEYWORD_SCAN == {"not-applicable", "pending", "scanned-no-hit", "scanned-hit"}
    assert "all-formula-pages" in FORMULA_REVIEW_POLICIES
    assert COMMIT_GRANULARITIES == {"page", "batch2"}
    assert FORMULA_LOCATOR_POLICIES == {"bbox-first"}
    assert NEEDS_REASON_ROLE < SLIDE_ROLES and NEEDS_REASON_DECISION < DECISIONS
    # 闸组强制:mineru 缺收据硬失败;收据在场则闸命中必须落进 detail_candidates
    for backend in ("mineru", "mineru-local"):
        check_gate_receipt({"pages": 2}, "ingest", "M", {"semantic_backend": backend})
        assert errors and "闸组收据" in errors[0], (backend, errors)
        del errors[:]
    check_gate_receipt({"pages": 2}, "ingest", "P", {"semantic_backend": "pymupdf4llm"})
    assert not errors, errors            # 旧 backend 缺收据不违约(不因升级换合同)
    with tempfile.TemporaryDirectory() as d:
        # 自造页:p.1 的 raw 有 frame 记号、parsed 没保住 → 现算必出 frame-gap
        os.makedirs(os.path.join(d, "pages"))
        os.makedirs(os.path.join(d, "semantic"))
        for p, (raw, parsed) in enumerate(
                [("W θWP = 5a", "\\mathbf {\\theta} _ {\\mathcal {WP}}"),
                 ("plain prose", "plain prose")], 1):
            open(os.path.join(d, "pages", "p%04d.txt" % p), "w",
                 encoding="utf-8").write(raw)
            open(os.path.join(d, "semantic", "p%04d.md" % p), "w",
                 encoding="utf-8").write(parsed)
        honest = {"generated_by": "semantic_gates.py", "pages_scanned": 2,
                  "per_page": [{"page": 1, "reasons": ["frame-gap"]}]}

        def _write(receipt):
            blob = json.dumps(receipt)
            open(os.path.join(d, "semantic_gates.json"), "w").write(blob)
            return {"pages": 2, "semantic_gates": "semantic_gates.json",
                    "semantic_gates_sha256": hashlib.sha256(blob.encode()).hexdigest(),
                    "page_index": [{"page": p, "text": "pages/p%04d.txt" % p,
                                    "semantic_markdown": "semantic/p%04d.md" % p,
                                    "detail_candidates": ["frame-gap"] if p == 1 else []}
                                   for p in (1, 2)]}

        man = _write(honest)
        check_gate_receipt(man, d, "M", {"semantic_backend": "mineru"})
        assert not errors, errors
        man["page_index"][0]["detail_candidates"] = []      # 闸命中被抹掉
        check_gate_receipt(man, d, "M", {"semantic_backend": "mineru"})
        assert errors and "闸只能增加核验义务" in errors[0], errors
        del errors[:]
        # 伪造收据:抹掉全部命中 + 重算 SHA-256。hash 对得上,但现算对不上 → 硬失败,
        # 而且义务按并集取,抹掉的 frame-gap 仍然要求进 detail_candidates
        forged = _write(dict(honest, per_page=[]))
        forged["page_index"][0]["detail_candidates"] = []
        check_gate_receipt(forged, d, "M", {"semantic_backend": "mineru"})
        assert errors and any("现算" in e for e in errors), errors
        assert any("闸只能增加核验义务" in e for e in errors), errors
        del errors[:]
        man = _write(honest)
        man["semantic_gates_sha256"] = "0" * 64             # 手改收据
        check_gate_receipt(man, d, "M", {"semantic_backend": "mineru"})
        assert errors and "不许手改" in errors[0], errors
        del errors[:]
    # formula 台账:两路必须对上,且 layout 读不到时不许把空当成「没有公式」
    del errors[:]
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "layout"))
        mp = os.path.join(d, "source_manifest.json")

        def write(n_declared, blocks, with_layout=True):
            if with_layout:
                open(os.path.join(d, "layout", "p0001.json"), "w").write(json.dumps(
                    {"semantic_blocks": blocks}))
            open(mp, "w").write(json.dumps({"source_id": "t", "pages": 1, "page_index": [
                {"page": 1, "layout_json": "layout/p0001.json", "formula_blocks": n_declared}]}))

        write(2, [{"id": "p0001-f001", "kind": "formula"},
                  {"id": "p0001-f002", "kind": "formula"},
                  {"id": "p0001-t001", "kind": "table"}])
        formula_ledger([mp])
        assert not errors, errors                       # 两路一致 → 干净
        write(2, [{"id": "p0001-f001", "kind": "formula"}])
        formula_ledger([mp])
        assert errors and "两路不一致" in errors[0], errors   # manifest 说 2、layout 只有 1
        del errors[:]
        os.remove(os.path.join(d, "layout", "p0001.json"))
        write(0, [], with_layout=False)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            formula_ledger([mp])
        assert errors and "不存在" in errors[0], errors       # 读不到 ≠ 没有公式(S4 事故形态)
        assert "[t] 0 块" not in out.getvalue(), out.getvalue()  # 失败时不吐可被照抄的假空台账
        del errors[:]

        # 有公式的 layout 都在、零公式页 layout 缺失也必须失败；不能只对账公式总数
        open(os.path.join(d, "layout", "p0001.json"), "w").write(json.dumps(
            {"semantic_blocks": [{"id": "p0001-f001", "kind": "formula"}]}))
        open(mp, "w").write(json.dumps({"source_id": "t", "pages": 2, "page_index": [
            {"page": 1, "layout_json": "layout/p0001.json", "formula_blocks": 1},
            {"page": 2, "layout_json": "layout/p0002.json", "formula_blocks": 0}]}))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            formula_ledger([mp])
        assert errors and "p.2 不存在" in errors[0], errors
        assert "[t] 1 块" not in out.getvalue(), out.getvalue()
        del errors[:]

        # 键缺失与合法空数组不是一回事
        open(os.path.join(d, "layout", "p0002.json"), "w").write(json.dumps({"blocks": []}))
        with contextlib.redirect_stdout(io.StringIO()):
            formula_ledger([mp])
        assert errors and any("semantic_blocks 键" in e for e in errors), errors
    del errors[:]
    # 乱码分诊对账:统计手改、升档未落实、嫌疑页缺 detail 触发都必须被抓
    from prepare_slides import mojibake_triage
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "pages"))
        garb = "% ≤7 5 + 9 1 1 \" \" \" Π = / \"&%"
        texts = [garb, garb, garb, "the average value ∈ R with noise level"]
        for i, t in enumerate(texts, 1):
            open(os.path.join(d, "pages", "p%04d.txt" % i), "w").write(t)
        rates, moj, sus = mojibake_triage(texts, 0.15, 0.10, 3)
        assert moj["escalated"] and sus == [1, 2, 3]
        cfg = {"mojibake_threshold": 0.15, "mojibake_page_threshold": 0.10,
               "mojibake_min_pages": 3, "formula_review_policy": "all-formula-pages"}
        rows = [{"page": i, "text": "pages/p%04d.txt" % i, "mojibake_rate": rates[i - 1],
                 "detail_candidates": (["mojibake-suspect"] if i in sus else [])}
                for i in range(1, 5)]
        good = {"config": cfg, "mojibake": moj, "page_index": rows}
        check_mojibake(good, d, "t")
        assert not errors, errors                        # 一致 → 干净
        check_mojibake({**good, "mojibake": {**moj, "median": 0.01, "escalated": False}}, d, "t")
        assert errors and "不许手改" in errors[0], errors   # 统计被改小 → 抓
        del errors[:]
        check_mojibake({**good, "config": {**cfg, "formula_review_policy": "uncertain-only"}},
                       d, "t")
        assert errors and any("只升不降" in e for e in errors), errors  # 升档未落实 → 抓
        del errors[:]
        bad_rows = [dict(r, detail_candidates=[]) for r in rows]
        check_mojibake({**good, "page_index": bad_rows}, d, "t")
        assert errors and any("嫌疑页" in e for e in errors), errors    # 嫌疑页没进触发 → 抓
        del errors[:]
        check_mojibake({"config": {}, "mojibake": moj, "page_index": rows}, d, "t")
        assert errors and any("同源" in e for e in errors), errors      # 有统计没阈值 → 抓
        del errors[:]
        check_mojibake({"config": {}, "page_index": rows}, d, "t")
        assert not errors, errors                        # 旧 manifest:整族跳过
    del errors[:]
    print("selftest ✅")
    return 0


def main():
    ap = argparse.ArgumentParser(description="源摄取台账验证(页集合 / chunk 覆盖 / 逐页裁决)")
    ap.add_argument("manifests", nargs="*", help="一份或多份 source_manifest.json")
    ap.add_argument("--stage", choices=["ingest", "writing"], default="ingest",
                    help="当前阶段。`writing` 下 blocked 页判**硬失败**(不许带着读不到的页动笔)")
    ap.add_argument("--unit", default="", help="模块名,写进 --emit 的模块级台账")
    ap.add_argument("--expect", action="append", metavar="PDF",
                    help="**把台账绑到你交出来的那几份 PDF**(可重复)。不给的话,验证器只能"
                         "核对「台账自己指名的那个文件」—— 一份指向自造 decoy.pdf 的手写台账"
                         "页数是真的、hash 也是真的,只是不是你要的那份课件的。**新材料建议必给**")
    ap.add_argument("--source-set", metavar="PATH",
                    help="lock_source_set.py 生成的课程源集合；对 manifests 与 transcript receipts 做双向闭包")
    ap.add_argument("--keyword-receipt", action="append", metavar="PATH",
                    help="scan_keywords.py 生成的收据，可重复；scan-all 与必需 transcript 均必须给")
    ap.add_argument("--emit", metavar="PATH",
                    help="把各源汇总成模块级 `<unit>_源摄取台账.json`;"
                         "`verify_html.py --source-manifest` 读它对账 HTML 里自报的页数")
    ap.add_argument("--emit-evidence", metavar="PATH",
                    help="由 page card 生成 `<unit>_证据索引.json`(术语/论断 → 定点条目)")
    ap.add_argument("--emit-visual", metavar="PATH",
                    help="由已验证 page cards 生成 `<unit>_视觉台账.json`；不允许另手写漏掉候选")
    ap.add_argument("--no-dedupe", action="store_true",
                    help="--emit-visual 不做去重(默认把同单元重复视觉合并成主条目 + dropped「重复于 <主id>」)")
    ap.add_argument("--emit-report", metavar="PATH",
                    help="由验证通过的逐页状态确定性生成覆盖 Markdown。页数禁止手填;"
                         "有任何硬失败就不生成")
    ap.add_argument("--formula-ledger", action="store_true",
                    help="派发前用:只打印各源的 formula 块台账(正向白名单),不跑逐页裁决。"
                         "extraction 任务书里的公式块白名单必须照抄它,禁止自己扒 layout 现算")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    # 写作阶段的源闭包不是可选项:不带 --source-set 时 check_source_set_bijection 直接
    # return,漏掉整份源也 rc=0(审核 B-4)。阶段门槛的必需参数由阶段决定。
    if args.stage == "writing" and not args.source_set:
        ap.error("--stage writing 必须带 --source-set <unit>_source_set.json"
                 "(lock_source_set.py 生成):不带就不查源集合 ↔ manifests / 收据的双向闭包")

    if not args.manifests:
        ap.error("需要至少一份 source_manifest.json")
    if args.formula_ledger:
        formula_ledger(args.manifests)
    else:
        loaded_manifests = [(os.path.realpath(p), load(p, f"source manifest {p}"))
                            for p in args.manifests]
        valid_loaded = [(p, m) for p, m in loaded_manifests if isinstance(m, dict)]
        paths = [p for p, _ in valid_loaded]
        ids = [m.get("source_id") for _, m in valid_loaded]
        hashes = [m.get("sha256") for _, m in valid_loaded]
        for label, values in (("manifest 路径", paths), ("source_id", ids), ("source hash", hashes)):
            dup = sorted({value for value in values if value and values.count(value) > 1})
            if dup:
                fail(f"{label} 重复:{dup} —— 同一源不得重复累计页数")
        receipts = {}
        for path in args.keyword_receipt or []:
            receipt = load(path, f"keyword receipt {path}")
            if not isinstance(receipt, dict) or not receipt.get("source_id"):
                continue
            sid = receipt["source_id"]
            if sid in receipts:
                fail(f"同一 source_id 有重复关键词收据:{sid}")
            receipts[sid] = receipt
        source_set = load_source_set(args.source_set) if args.source_set else None
        check_source_set_bijection(source_set, valid_loaded, receipts)
        expect = None
        if args.expect:
            expect_list = []
            for p in args.expect:
                if os.path.exists(p):
                    expect_list.append(sha256_file(p))
                else:
                    fail(f"--expect 指定的源文件不存在:{p}")
            if len(expect_list) != len(set(expect_list)):
                fail("--expect 重复给了同一内容的 PDF")
            expect = set(expect_list)
            actual = {m.get("sha256") for _, m in valid_loaded}
            if expect != actual:
                fail("--expect 与 manifest 集合不是双向一一对应:缺 manifest=%s,额外 manifest=%s" %
                     (sorted(expect - actual), sorted(actual - expect)))
        print(f"源摄取台账({len(args.manifests)} 份源,stage={args.stage}"
              + (f",--expect {len(args.expect)} 份" if args.expect else "") + ")")
        # 两条来源取或:① 本批含 notes 形态 manifest(旧行为);② 任一 manifest 自带
        # config.paired_notes(新摄取由 --source-set 锁入)。只有 ① 时单独验一份 slides
        # 会假绿 —— 两个 worker 各自独立踩到过。
        paired_notes = any((m.get("config") or {}).get("source_form") == "notes"
                           or (m.get("config") or {}).get("paired_notes") is True
                           for _, m in valid_loaded)
        rows = [r for r in (check_manifest(p, args.stage, expect, receipts, paired_notes)
                            for p in args.manifests) if r]
        if args.emit and not args.source_set:
            fail("--emit 的模块台账不许 source_set=null:带 --source-set 重跑"
                 "(写作阶段必带源集合,台账要绑到它)")
        # **验不过就不出台账。** 否则一份「17 页有卡、42 页总数」的残缺摄取也能产出一份看起来
        # 正常的台账,再喂给 verify_html 当真值 —— 那正是这条闸要拦的自报台账的翻版。
        if errors and (args.emit or args.emit_evidence or args.emit_visual or args.emit_report):
            print(f"  ⛔ 源摄取有 {len(errors)} 条硬失败,不产出台账 / 证据索引 / 覆盖报告"
                  f" —— 先修再 --emit")
        elif args.emit:
            ledger = {
                "schema_version": SCHEMA_VERSION,
                "unit": args.unit,
                "generated_by": f"verify_source_manifest.py schema {SCHEMA_VERSION}",
                "source_set": {"path": os.path.abspath(args.source_set),
                               "sha256": sha256_file(args.source_set)},
                "sources": rows,
                "non_pdf_sources": ([row for row in (source_set or {}).get("sources", [])
                                     if row.get("kind") != "pdf" and row.get("required")]),
                "totals": {
                    "sources": len(rows),
                    "pages": sum(r["pages"] for r in rows),
                    "content_pages": sum(r["content_pages"] for r in rows),
                    "dropped_pages": sum(r["dropped_pages"] for r in rows),
                    "max_pages_in_one_source": max((r["pages"] for r in rows), default=0),
                    "blocked_pages": sum(len(r["blocked_pages"]) for r in rows),
                    "preview_reviewed": sum(r["preview_reviewed"] for r in rows),
                    "raw_text_pages": sum(r["raw_text_pages"] for r in rows),
                    "semantic_pages": sum(r["semantic_pages"] for r in rows),
                    "semantic_contract_pages": sum(r["semantic_contract_pages"] for r in rows),
                    "detail_vision_reviewed": sum(r["detail_vision_reviewed"] for r in rows),
                    "detail_triggered_pages": sum(r["detail_triggered_pages"] for r in rows),
                    "detail_triggered_closed": sum(r["detail_triggered_closed"] for r in rows),
                    "keyword_scanned_pages": sum(r["keyword_scanned_pages"] for r in rows),
                    "keyword_hit_pages": sum(r["keyword_hit_pages"] for r in rows),
                    "reviewed_formula_blocks": sum(r["reviewed_formula_blocks"] for r in rows),
                    "policy_covered_pages": sum(policy_covered_pages(r) for r in rows),
                },
                "unresolved": [u for r in rows for u in r["unresolved"]],
                "status": "blocked" if any(r["blocked_pages"] for r in rows) else "ok",
            }
            open(args.emit, "w", encoding="utf-8").write(
                json.dumps(ledger, ensure_ascii=False, indent=2) + "\n")
            t = ledger["totals"]
            print(f"  模块台账 → {args.emit}(内容页 {t['content_pages']} + "
                  f"弃页 {t['dropped_pages']} = 总页数 {t['pages']})")
        if args.emit_evidence and not errors:
            emit_evidence(args.manifests, args.emit_evidence)
        merged = None
        if args.emit_visual and not errors:
            merged = emit_visual_manifest(
                args.manifests, args.emit_visual, args.unit, dedupe=not args.no_dedupe,
                order=[r.get("source_id") for r in (source_set or {}).get("sources", []) if isinstance(r, dict)])
        if args.emit_report and not errors:
            emit_coverage_report(rows, args.emit_report, args.unit, merged)

    for w in warnings:
        print(f"  ⚠ {w}")
    for e in errors:
        print(f"  ✗ {e}")
    if errors:
        print("结论:硬失败,必须修")
        return 1
    print("结论:通过" + (f",{len(warnings)} 条警告" if warnings else " ✅"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
