#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""文档级解析器路由:摄取前给每份 PDF 源定 `pymupdf4llm` / `mineru`(用户点名时 `mineru-local`),写成可锁定的路由收据。

为什么要有它:「公式密集 / 表格多首选 MinerU」(slides-mode.md、closed-questions #4/#11/#13)原本要编排者
逐源人工判断;一门课几十份 PDF,人判不过来。本脚本只读 PDF 自带的文字层与字体表(本地、零费用、
不是主读取),按文档给出决定;`prepare_slides.py --route <收据>` 照收据执行。路由仍是**文档级二选一**,
不做逐页混合(closed-questions #13)。

信号(2026-10-19 在 课程 E 24 源 / 课程 F 64 源 / 一门法律课 12 源上标定,见 CHANGELOG 0.38.3):
- `f_mathfont`:用到数学字体(CMMI/CMEX/MSBM/Cambria Math…)的页占比。CMSY 单独出现不算——LaTeX
  列表圆点就是 CMSY(那份法律讲义因此 0.29)。数学源实测 ≥0.4,法律课 ≤0.29。
- `f_s5`:文字层里非 ASCII 数学符号 + 希腊字母 ≥5 个的页占比,补字体信号漏掉的 Word/PPT 公式。
- `f_imgtext`:字少(<40 词)且图片占页面 >15% 的页占比——公式以图片形式存在、文字层看不见。
  这一条只在**课程整体是数学课**时才升 MinerU,否则图多的文字 slides(法律课 0.67)会被误判。
- `words_per_page`:同样只在数学课里,整份文档平均 <40 词/页也升 MinerU(白板记录的公式是矢量笔迹)。
- `f_scan`:几乎无字(<5 词)的页占比,或乱码分诊升档(复用 prepare_slides.mojibake_triage)——文字层坏了。
表格:PyMuPDF `find_tables` 在数学 slides 上普遍报 80–100% 页有表、法律课也报 33%,**不可作判据**,
只记录进证据,不参与决定。表格多而无公式的源要手动给 `--semantic-parser mineru`。

云端:MinerU 会把 PDF 上传 mineru.net。默认允许上传(用户 2026-11-02 定,收据记 `allow_cloud: true`);
材料不允许外传时加 `--no-cloud`,本该走 MinerU 的源退回 pymupdf4llm,收据标 `cloud_blocked`。
文字层坏的源退不回本地(没有字可读):必读的停机、不写收据,并提示三条出路;`required: false` 的不进收据,
写作时直接看页图。源角色表里写了 `"parser": "mineru-local"` 的源定成 `mineru-local`:只读 `mineru_client.py
--import-local` 导入的本机解析结果,永远不上传,可以和 `--no-cloud` 同用;脚本自己不会判出这个值。
这个决定只从源集合读,不从旧收据读;`prepare_slides.py --route` 上传前会回源集合和 course.json 再核一次(`lookup`)。
两种情况会停机、不写收据:项目的 course.json 写了 `allow_cloud_mineru`、值又不是 true,或上一份收据是 --no-cloud 生成的,而这次没加 --no-cloud。
`--allow-cloud` 保留作旧命令兼容,不起作用;与 `--no-cloud` 同给即报错。
用法:
  route_parser.py U1_source_set.json U2_source_set.json … [--no-cloud] -o parser_route.json
  route_parser.py --selftest
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SCHEMA_VERSION = 1
THRESHOLDS = dict(mathfont=0.4, s5=0.15, imgtext=0.3, scan=0.5, course_math=0.5,
                  lowtext_words=40, scan_words=5, img_area=0.15, s5_symbols=5)
# CMSY/Symbol 单独不算数学:LaTeX 列表圆点、Word 项目符号都用它们
MATH_FONT_RE = re.compile(
    r"CMMI|CMEX|CMBSY|MSAM|MSBM|EUFM|EUSM|EUEX|RSFS|STIX\w*Math|STIXGeneral-Italic|CambriaMath|"
    r"Cambria-Math|Cambria Math|MathJax|LMMath|LatinModernMath|TeXGyre\w*Math|XITSMath|"
    r"rtxmi|rtxsy|txmi|txsy|txex|pxmi|pxsy|pxex|esint|stmary|wasy|MTMI|MTSY|MTEX|"
    r"NewCMMath|FiraMath|LibertinusMath|AsanaMath|Euler", re.I)
LOCAL = "mineru-local"
DECISIONS = ("pymupdf4llm", "mineru", LOCAL)

BROKEN_NO_CLOUD = """⛔ 文字层坏(一半以上的页几乎没字,或乱码)、又不许上传(--no-cloud),本地读不出正文:{ids}。没有写收据。三条出路:
  ① 去掉 --no-cloud 重跑,由 MinerU 解析(PDF 会上传 mineru.net);
  ② 在源角色表里给它写 "required": false,重锁源集合再重跑本脚本;写作时直接看页图,出图用
     prepare_slides.py <pdf> --out-dir <work>/ingest/<源 id> --source-id <源 id> --detail 1-<页数>;
  ③ {local}"""
NO_TOKEN = """⚠ MINERU-TOKEN:{n} 份源(共 {pages} 页)判给了云端 MinerU,本机没有可用的 token:{ids}。
  已经解析过的源有缓存,不受影响。没解析过的,先告诉用户,等他从三条出路里选:
  ① 配 token。{help}
  ② 加 --no-cloud 重跑本脚本:这些源改由本地 pymupdf4llm 读,公式多半抽不出来,要靠看图补;以后想换回 MinerU,要重新摄取这些源
  ③ {local}"""


def local_way(ids):
    """「改用本机版 MinerU」这条出路:缺 token、文字层坏、--no-cloud 退回本地三处提示共用。只推荐,不自动换。"""
    from mineru_client import LOCAL_COST
    return (f"用本机版 MinerU 解析,不上传:在源角色表里给 {'、'.join(ids)} 各写上 \"parser\": \"mineru-local\","
            f"用 lock_source_set.py 重锁,再重跑本脚本。安装和解析见 references/setup.md「本机版 MinerU」。\n     代价:{LOCAL_COST}")


def strong_math(text):
    return sum(1 for c in text
               if (ord(c) > 127 and unicodedata.category(c) == "Sm")
               or "Ͱ" <= c <= "Ͽ" or "\U0001d400" <= c <= "\U0001d7ff")


def page_rows(pdf):
    import fitz  # PyMuPDF:pymupdf4llm 的依赖,bootstrap --pdf-semantic 已装
    rows = []
    with fitz.open(pdf) as doc:
        for pg in doc:
            text = pg.get_text()
            area = abs(pg.rect) or 1.0
            img = sum(abs(fitz.Rect(b["bbox"]) & pg.rect)
                      for b in pg.get_text("dict")["blocks"] if b.get("type") == 1) / area
            try:
                tables = len(pg.find_tables().tables)
            except Exception:  # find_tables 在个别损坏页上抛错;只是证据,不影响决定
                tables = None
            rows.append(dict(words=len(text.split()), strong=strong_math(text), img=min(img, 1.0),
                             mathfont=any(MATH_FONT_RE.search(f[3] or "") for f in pg.get_fonts()),
                             tables=tables, text=text))
    return rows


def features(rows, t=THRESHOLDS):
    # 不舍入:判阈值用原值(0.3999 不能被舍成 0.4 升档、39.99 不能被舍成 40 漏升档);展示时再格式化
    n = len(rows) or 1
    frac = lambda pred: sum(1 for r in rows if pred(r)) / n
    return dict(
        pages=len(rows),
        f_mathfont=frac(lambda r: r["mathfont"]),
        f_s5=frac(lambda r: r["strong"] >= t["s5_symbols"]),
        f_imgtext=frac(lambda r: r["words"] < t["lowtext_words"] and r["img"] > t["img_area"]),
        f_scan=frac(lambda r: r["words"] < t["scan_words"]),
        f_tables=frac(lambda r: bool(r["tables"])),
        words_per_page=sum(r["words"] for r in rows) / n)


def _g(x):
    return f"{x:.4g}"


def mojibake_escalated(pdf, pages):
    import prepare_slides as ps
    texts = ps.page_texts(pdf, pages)
    d = ps.MOJIBAKE_DEFAULTS
    _, stats, _ = ps.mojibake_triage(texts, d["mojibake_threshold"],
                                     d["mojibake_page_threshold"], d["mojibake_min_pages"])
    return bool(stats["escalated"])


def is_math_doc(f, t=THRESHOLDS):
    return f["f_mathfont"] >= t["mathfont"] or f["f_s5"] >= t["s5"]


def decide(f, broken_text, course_math, allow_cloud, t=THRESHOLDS):
    """返回 (decision, reasons, cloud_blocked)。只看确定性特征,同输入同输出。"""
    reasons = []
    want_cloud = False
    if broken_text:
        reasons.append("text-layer-broken")
        want_cloud = True
    if f["f_mathfont"] >= t["mathfont"]:
        reasons.append(f"math-font-pages {_g(f['f_mathfont'])}≥{t['mathfont']}")
    if f["f_s5"] >= t["s5"]:
        reasons.append(f"math-symbol-pages {_g(f['f_s5'])}≥{t['s5']}")
    if is_math_doc(f, t):
        want_cloud = True
    elif course_math and f["f_imgtext"] >= t["imgtext"]:
        reasons.append(f"image-pages-in-math-course {_g(f['f_imgtext'])}≥{t['imgtext']}")
        want_cloud = True
    elif course_math and f["words_per_page"] < t["lowtext_words"]:
        # 数学课里几乎不靠文字层表达的文档(白板记录:公式是矢量笔迹,不是图片也不是文字)
        reasons.append(f"low-text-doc-in-math-course {_g(f['words_per_page'])}<{t['lowtext_words']}词/页")
        want_cloud = True
    if not want_cloud:
        return "pymupdf4llm", reasons or ["no-formula-signal"], False
    if allow_cloud:
        return "mineru", reasons, False
    return "pymupdf4llm", reasons + ["cloud-not-allowed"], True   # 文字层坏的源在 route() 里已拦下


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


HEX64 = re.compile(r"[0-9a-f]{64}")


def _nonempty_str(x):
    return isinstance(x, str) and x.strip() != ""


def read_set(path):
    """读一份源集合。角色表在锁定以后改过就停:用户可能刚写上「只用本机解析」,照旧集合跑会上传。"""
    try:
        with open(path, encoding="utf-8") as fh:
            lock = json.load(fh)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"⛔ 读不了源集合 {path}:{exc}") from exc
    if not isinstance(lock, dict) or type(lock.get("schema_version")) is not int \
            or lock["schema_version"] != 1 \
            or not str(lock.get("generated_by", "")).startswith("lock_source_set.py") \
            or not isinstance(lock.get("sources"), list):
        raise SystemExit(f"⛔ {path} 不是 lock_source_set.py(schema 1)的源集合")
    if lock.get("roles_file"):                   # 旧版锁的集合没有这一栏
        roles = os.path.join(os.path.dirname(os.path.realpath(path)), lock["roles_file"])
        if not os.path.isfile(roles) or sha256_of(roles) != lock.get("roles_sha256"):
            raise SystemExit(f"⛔ 源角色表在锁定以后改过或移走了:{roles}。先用 lock_source_set.py 重锁 {path}")
    return lock


def load_sources(source_sets):
    """读并严格校验 lock_source_set.py 的产物;任何结构问题都在算特征、写收据之前 SystemExit。"""
    srcs, seen_id, seen_sha, seen_path = [], {}, {}, {}
    for path in source_sets:
        lock = read_set(path)
        for i, s in enumerate(lock["sources"]):
            where = f"{path} sources[{i}]"
            if not isinstance(s, dict) or not _nonempty_str(s.get("source_id")) \
                    or not isinstance(s.get("kind"), str):
                raise SystemExit(f"⛔ {where}:缺 source_id 或 kind")
            if "parser" in s and s["parser"] != LOCAL:       # 手改过源集合
                raise SystemExit(f"⛔ {where}:parser={s['parser']!r} 不合法,改源角色表再重锁")
            if s["kind"].lower() == "pdf" and s["kind"] != "pdf":
                raise SystemExit(f"⛔ {where}:kind={s['kind']!r} 写法不规范,应为 'pdf'")
            if s["kind"] != "pdf":
                continue
            sid, pdf, sha = s["source_id"], s.get("abs_path"), s.get("sha256")
            if not _nonempty_str(pdf) or not isinstance(sha, str) or not HEX64.fullmatch(sha):
                raise SystemExit(f"⛔ {where}({sid}):缺 abs_path 或 sha256 不是 64 位十六进制")
            if not os.path.isfile(pdf):
                raise SystemExit(f"⛔ {sid}:PDF 不存在:{pdf}")
            if sha256_of(pdf) != sha:
                raise SystemExit(f"⛔ {sid}:PDF 与 {path} 锁定的 sha256 不符,先重锁源集合")
            real = os.path.realpath(pdf)
            # 同一份闭包源登记进几个单元(练习跨两章)是正常的:身份三项全同就并成一条;只有部分相同才是登记错
            same = next((x for x in srcs if (x["source_id"], x["sha256"], os.path.realpath(x["pdf"])) == (sid, sha, real)), None)
            if same:
                same["required"] = same["required"] or s.get("required", True)
                same["local"] = same["local"] or s.get("parser") == LOCAL
                continue
            for key, table, label in ((sid, seen_id, "source_id"), (sha, seen_sha, "PDF 内容"),
                                      (real, seen_path, "PDF 路径")):
                if key in table:
                    raise SystemExit(f"⛔ 重复的{label}:{sid} 与 {table[key]}"
                                     "——同一 PDF 登记两次会扭曲课程先验。跨单元共用一份源时,"
                                     "几个单元写同一个 source_id 和同一个路径,就会自动并成一条")
                table[key] = f"{sid}({path})"
            srcs.append(dict(source_id=sid, unit=lock.get("unit"), pdf=pdf, sha256=sha,
                             required=s.get("required", True), local=s.get("parser") == LOCAL))
    if not srcs:
        raise SystemExit("⛔ 源集合里没有 PDF 源")
    return srcs


def route(source_sets, allow_cloud, t=THRESHOLDS, rows_of=page_rows, broken_of=None):
    srcs = load_sources(source_sets)
    for s in srcs:
        try:
            rows = rows_of(s["pdf"])
        except Exception as exc:  # PyMuPDF 对加密/损坏 PDF 抛的异常类型不一,统一成可读诊断
            raise SystemExit(f"⛔ {s['source_id']}:读不了 PDF({type(exc).__name__}: {exc})") from exc
        if not rows:
            raise SystemExit(f"⛔ {s['source_id']}:PDF 0 页")
        s["features"] = features(rows, t)
        s["broken"] = bool(s["features"]["f_scan"] >= t["scan"] or
                           (broken_of or mojibake_escalated)(s["pdf"], len(rows)))
    math_frac = sum(is_math_doc(s["features"], t) for s in srcs) / len(srcs)
    course_math = math_frac >= t["course_math"]
    if not allow_cloud:
        broken = [s for s in srcs if s["broken"] and not s["local"]]
        if stuck := [s["source_id"] for s in broken if s["required"]]:
            raise SystemExit(BROKEN_NO_CLOUD.format(ids="、".join(stuck), local=local_way(stuck)))
        for s in broken:
            print(f"⚠ {s['source_id']}:非必读,文字层坏、又不上传 —— 不进收据,写作时直接看页图")
        srcs = [s for s in srcs if s not in broken]
    out = []
    for s in srcs:
        decision, reasons, blocked = decide(s["features"], s["broken"], course_math, allow_cloud, t)
        if s["local"]:
            decision, reasons, blocked = LOCAL, ["named-by-user"], False
        out.append(dict(source_id=s["source_id"], unit=s["unit"], sha256=s["sha256"],
                        decision=decision, reasons=reasons, cloud_blocked=blocked,
                        text_layer_broken=s["broken"], features=s["features"]))
    return dict(schema_version=SCHEMA_VERSION, generated_by="route_parser.py",
                generated_at=datetime.datetime.now().isoformat(timespec="seconds"),
                allow_cloud=bool(allow_cloud), thresholds=t,
                course_math=course_math, course_math_fraction=math_frac,
                source_sets=[os.path.abspath(p) for p in source_sets], sources=out)


def validate_receipt(receipt, where="路由收据"):
    """整份收据严格校验(不只看目标行);任何不合规 ValueError。"""
    if not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int \
            or receipt["schema_version"] != SCHEMA_VERSION or receipt.get("generated_by") != "route_parser.py":
        raise ValueError(f"{where} 不是 route_parser.py(schema {SCHEMA_VERSION})的收据")
    if type(receipt.get("allow_cloud")) is not bool or not isinstance(receipt.get("sources"), list):
        raise ValueError(f"{where}:allow_cloud 必须是布尔值、sources 必须是列表")
    seen = set()
    for i, r in enumerate(receipt["sources"]):
        tag = f"{where} sources[{i}]"
        if not isinstance(r, dict) or not _nonempty_str(r.get("source_id")):
            raise ValueError(f"{tag}:缺 source_id")
        if r["source_id"] in seen:
            raise ValueError(f"{tag}:source_id={r['source_id']} 重复")
        seen.add(r["source_id"])
        if not isinstance(r.get("sha256"), str) or not HEX64.fullmatch(r["sha256"]):
            raise ValueError(f"{tag}({r['source_id']}):sha256 不是 64 位十六进制")
        if r.get("decision") not in DECISIONS:
            raise ValueError(f"{tag}({r['source_id']}):decision={r.get('decision')!r} 不合法,重跑 route_parser.py")
        if not isinstance(r.get("reasons"), list) or not all(isinstance(x, str) for x in r["reasons"]):
            raise ValueError(f"{tag}({r['source_id']}):reasons 必须是字符串列表")
        if type(r.get("cloud_blocked")) is not bool:
            raise ValueError(f"{tag}({r['source_id']}):cloud_blocked 必须是布尔值")
        # 上云授权是收据层面的事实:没授权或被拦下的行写成 mineru = 被改过,拒绝
        if r["decision"] == "mineru" and (not receipt["allow_cloud"] or r["cloud_blocked"]):
            raise ValueError(f"{tag}({r['source_id']}):decision=mineru 但收据未授权上云"
                             "(allow_cloud=false 或 cloud_blocked=true)——收据被改过,重跑 route_parser.py")
    return receipt


def missing_token_notice(rc):
    """有源要上云、本机又没有 token 时的提示,没有就返回空串。只提示不停机:解析过的源有缓存。"""
    import mineru_client
    rows = [s for s in rc["sources"] if s["decision"] == "mineru"]
    if not rows:
        return ""
    try:
        mineru_client._token()
        return ""
    except mineru_client.MineruNotConfigured:
        pass
    return NO_TOKEN.format(
        n=len(rows), pages=sum(s["features"]["pages"] for s in rows), help=mineru_client.TOKEN_HELP,
        ids="、".join(f"{s['source_id']}({s['features']['pages']} 页)" for s in rows),
        local=local_way([s["source_id"] for s in rows]))


def previous_receipt(output):
    """上一份收据;没有就 None。读不了就停:里面可能记着「--no-cloud」。"""
    if not os.path.exists(output):
        return None
    try:
        with open(output, encoding="utf-8") as fh:
            return validate_receipt(json.load(fh), output)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"⛔ 上一份路由收据读不了:{output}({exc})。它可能是用 --no-cloud 生成的;确认不是,删掉它再重跑") from None


def course_json(source_set):
    """源集合所属项目的 course.json:从它所在的目录往上找;没有就 None。"""
    return next((d / "course.json" for d in Path(source_set).resolve().parents if (d / "course.json").is_file()), None)


def forbids_upload(source_sets):
    """项目的 course.json 写着材料不许外发 → 它的路径。"""
    for f in filter(None, map(course_json, source_sets)):
        try:
            course = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"⛔ {f} 读不了,不知道材料许不许外发:{exc}") from None
        if not isinstance(course, dict):
            raise SystemExit(f"⛔ {f} 不是 JSON 对象,不知道材料许不许外发")
        if course.get("allow_cloud_mineru", True) is not True:   # 0、"false"、null 也算不许;没写才是默认允许
            return f
    return None


def recheck_upload(receipt, source_id, pdf_sha256, source_set=None):
    """收据判成上传的源,上传前回源头再核一次:收据是派生的,出收据以后用户可能改过主意。
    source_set 是 prepare 手上那份:项目是复制出来的,收据里的路径还指着原项目。"""
    sets = receipt.get("source_sets")
    if not isinstance(sets, list) or not sets:
        raise SystemExit("⛔ 路由收据没记源集合,核不了这份源许不许上传")
    sets = [*sets, *([source_set] if source_set else [])]
    rows = [s for p in sets for s in read_set(p)["sources"] if isinstance(s, dict) and s.get("source_id") == source_id]
    if any("parser" in s for s in rows):
        raise SystemExit(f"⛔ {source_id}:源集合写着只用本机解析、不上传,收据却判成上传")
    if not any(s.get("sha256") == pdf_sha256 for s in rows):
        raise SystemExit(f"⛔ {source_id}:源集合里已经没有这份 PDF,收据过期了")
    if course := forbids_upload(sets):
        raise SystemExit(f"⛔ {source_id}:{course} 的 allow_cloud_mineru 不是 true(材料不许外发),收据却判成上传,重跑时加上 --no-cloud")


def lookup(receipt_path, source_id, pdf_sha256, source_set=None):
    """prepare_slides --route 用:返回该源的行;收据缺源、身份不符、结构坏一律 ValueError。"""
    try:
        receipt = json.load(open(receipt_path, encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"读不了路由收据 {receipt_path}:{exc}") from exc
    validate_receipt(receipt, receipt_path)
    rows = [r for r in receipt["sources"] if r["source_id"] == source_id]
    if len(rows) != 1:
        raise ValueError(f"路由收据里没有 source_id={source_id}")
    row = rows[0]
    if row["sha256"] != pdf_sha256:
        raise ValueError(f"{source_id}:PDF 与路由收据记录的 sha256 不符,先重跑 route_parser.py")
    if row["decision"] == "mineru":
        try:
            recheck_upload(receipt, source_id, pdf_sha256, source_set)
        except SystemExit as exc:
            raise ValueError(f"上传前复核没过:{exc}。改好以后(项目挪过地方也一样)先重跑 route_parser.py") from None
    return row


def selftest():
    f = lambda **kw: dict(dict(pages=10, f_mathfont=0.0, f_s5=0.0, f_imgtext=0.0, f_scan=0.0,
                               f_tables=0.0, words_per_page=200), **kw)
    assert decide(f(), False, False, True)[0] == "pymupdf4llm"
    assert decide(f(f_mathfont=0.8), False, False, True)[0] == "mineru"
    assert decide(f(f_s5=0.2), False, True, True)[0] == "mineru"
    # CMSY 圆点式的弱字体信号(法律课 0.29)不升档
    assert decide(f(f_mathfont=0.29, f_s5=0.14), False, False, True)[0] == "pymupdf4llm"
    # 图多字少:只在数学课里升档
    assert decide(f(f_imgtext=0.6), False, True, True)[0] == "mineru"
    assert decide(f(f_imgtext=0.6), False, False, True)[0] == "pymupdf4llm"
    # 字少的文档:同样只在数学课里升档(文字 slides 的法律课不受影响)
    assert decide(f(words_per_page=25), False, True, True)[0] == "mineru"
    assert decide(f(words_per_page=25), False, False, True)[0] == "pymupdf4llm"
    # 不许上云:不静默上传,留本地(文字层坏的由 route() 拦下)
    d, r, blocked = decide(f(f_mathfont=0.9), False, True, False)
    assert (d, blocked) == ("pymupdf4llm", True) and "cloud-not-allowed" in r
    assert decide(f(), True, False, True)[0] == "mineru"
    # 表格比例只是证据,不参与决定
    assert decide(f(f_tables=1.0), False, False, True)[0] == "pymupdf4llm"
    assert MATH_FONT_RE.search("ABCDEF+CMMI10") and not MATH_FONT_RE.search("ABCDEF+CMSY10")
    assert not MATH_FONT_RE.search("ArialMT") and MATH_FONT_RE.search("CambriaMath")
    # route():课程先验、身份核对、收据查询
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        sets = []
        for name, unit in (("a", "U1"), ("b", "U1"), ("c", "U2")):
            p = os.path.join(d, f"{name}.pdf")
            open(p, "wb").write(f"%PDF-{name}".encode())
            sets.append((p, unit, name))
        lock = lambda unit, items: dict(schema_version=1, generated_by="lock_source_set.py schema 1",
                                        unit=unit, sources=[dict(source_id=sid, abs_path=p, kind="pdf",
                                                                 sha256=sha256_of(p)) for p, _, sid in items])
        json.dump(lock("U1", sets[:2]), open(os.path.join(d, "U1.json"), "w"))
        json.dump(lock("U2", sets[2:]), open(os.path.join(d, "U2.json"), "w"))
        fake = {"a": dict(mathfont=True, strong=9, img=0, words=300),
                "b": dict(mathfont=True, strong=9, img=0, words=300),
                "c": dict(mathfont=False, strong=0, img=0.5, words=10)}
        rows_of = lambda pdf: [dict(fake[os.path.basename(pdf)[0]], tables=None)] * 4
        rc = route([os.path.join(d, "U1.json"), os.path.join(d, "U2.json")], True,
                   rows_of=rows_of, broken_of=lambda pdf, n: False)
        dec = {s["source_id"]: s["decision"] for s in rc["sources"]}
        assert rc["course_math"] and dec == {"a": "mineru", "b": "mineru", "c": "mineru"}, rc
        rp = os.path.join(d, "route.json")
        json.dump(rc, open(rp, "w"))
        assert lookup(rp, "a", sha256_of(sets[0][0]))["decision"] == "mineru"
        for bad in (("zz", sha256_of(sets[0][0])), ("a", "0" * 64)):
            try:
                lookup(rp, *bad)
            except ValueError:
                pass
            else:
                raise AssertionError(f"lookup 应拒绝 {bad}")
        open(sets[0][0], "ab").write(b"x")  # PDF 在锁定后被改
        try:
            route([os.path.join(d, "U1.json")], True, rows_of=rows_of, broken_of=lambda p, n: False)
        except SystemExit:
            pass
        else:
            raise AssertionError("sha256 不符必须拒绝")
        # 收据整份校验:未授权上云却写 mineru、类型不严、他行坏,都拒
        good = json.load(open(rp))
        for mutate in (lambda r: r.update(allow_cloud=False),
                       lambda r: r["sources"][1].update(cloud_blocked=True),
                       lambda r: r.update(schema_version=True),
                       lambda r: r["sources"][2].update(decision="INVALID"),
                       lambda r: r["sources"][2].update(source_id="a"),
                       lambda r: r["sources"][2].update(cloud_blocked="false")):
            bad = json.loads(json.dumps(good))
            mutate(bad)
            try:
                validate_receipt(bad)
            except ValueError:
                pass
            else:
                raise AssertionError("validate_receipt 应拒绝被改过的收据")
        # 同一 PDF 换个 source_id 再登记一次也拒(会扭曲课程先验)
        # (用 U2 的 c:U1 的 a 上面已被改坏,会先因 sha256 不符被拒,测不到重复)
        json.dump(lock("U3", [(sets[2][0], "U3", "c-copy")]), open(os.path.join(d, "U3.json"), "w"))
        try:
            load_sources([os.path.join(d, "U2.json"), os.path.join(d, "U3.json")])
        except SystemExit as exc:
            assert "重复" in str(exc), exc
        else:
            raise AssertionError("同一 PDF 两个 source_id 必须拒绝")
        # 身份全同的源出现在两个单元:并成一条,任一处必读就算必读
        for u, req in (("U4", False), ("U5", True)):
            one = lock(u, [(sets[2][0], u, "c")])
            one["sources"][0]["required"] = req
            json.dump(one, open(os.path.join(d, u + ".json"), "w"))
        got = load_sources([os.path.join(d, "U4.json"), os.path.join(d, "U5.json")])
        assert len(got) == 1 and got[0]["required"] is True, got
        # 只有 source_id 相同、内容不同:是登记错,仍要拒
        json.dump(lock("U6", [(sets[1][0], "U6", "c")]), open(os.path.join(d, "U6.json"), "w"))
        try:
            load_sources([os.path.join(d, "U5.json"), os.path.join(d, "U6.json")])
        except SystemExit as exc:
            assert "source_id" in str(exc), exc
        else:
            raise AssertionError("同名不同内容的源必须拒绝")
    # 阈值判定用原值:3999/10000 页 < 0.4,不升档
    rows = [dict(mathfont=i < 3999, strong=0, img=0, words=300, tables=None) for i in range(10000)]
    assert decide(features(rows), False, False, True)[0] == "pymupdf4llm"
    print("selftest ✅")
    return 0


def main():
    ap = argparse.ArgumentParser(description="文档级解析器路由(摄取前、本地、零费用)")
    ap.add_argument("source_sets", nargs="*", help="lock_source_set.py 产出的 <unit>_source_set.json(可多个)")
    ap.add_argument("-o", "--output")
    # 两个开关互斥:同给时报错,不按「后者覆盖前者」悄悄上传
    cloud = ap.add_mutually_exclusive_group()
    cloud.add_argument("--no-cloud", dest="allow_cloud", action="store_false",
                       help="不上传 mineru.net(材料不允许外传时用):本该走 MinerU 的源退回 pymupdf4llm 并标 cloud_blocked;"
                            "必读源的文字层坏了就停机")
    cloud.add_argument("--allow-cloud", dest="allow_cloud", action="store_true",
                       help="旧开关,保留作兼容;默认已允许上传,不起作用")
    ap.set_defaults(allow_cloud=True)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.source_sets or not a.output:
        ap.error("需要源集合与 -o")
    old = previous_receipt(a.output)
    if a.allow_cloud and (course := forbids_upload(a.source_sets)):
        raise SystemExit(f"⛔ {course} 的 allow_cloud_mineru 不是 true(材料不许外发),这次却没加 --no-cloud。没有写收据。"
                         "加上 --no-cloud 重跑;用户同意外发,就先在 course.json 里写成布尔值 true")
    if a.allow_cloud and old and not old["allow_cloud"]:
        raise SystemExit(f"⛔ 上一份收据是用 --no-cloud 生成的,这次没加,会变成允许上传。没有写收据。"
                         f"加上 --no-cloud 重跑;用户同意改成上传,就先删掉 {a.output}")
    if not a.allow_cloud and old and old["allow_cloud"]:   # 后面可能停机,别留下「允许上传」的旧收据
        os.remove(a.output)
    rc = route(a.source_sets, a.allow_cloud)
    validate_receipt(rc, "本次生成的收据")       # 发布前自检:收据必须能被 prepare_slides --route 接受
    count = {d: sum(s["decision"] == d for s in rc["sources"]) for d in DECISIONS}
    blocked = [s["source_id"] for s in rc["sources"] if s["cloud_blocked"]]
    lines = [f"route ✅ {len(rc['sources'])} 份 PDF · course_math={rc['course_math']}"
             f"({_g(rc['course_math_fraction'])}) · " + " · ".join(f"{k} {v}" for k, v in count.items())
             + (f" · ⚠ {len(blocked)} 份因 --no-cloud 留在本地" if blocked else "") + f" → {a.output}"]
    lines += [f"  {s['source_id']:24} {s['decision']:12} {'; '.join(s['reasons'])}" for s in rc["sources"]]
    tmp = a.output + ".tmp"                       # 所有可能失败的步骤都在发布之前
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, a.output)
    print("\n".join(lines))
    if blocked:
        print(f"⚠ 留在本地的这几份,公式多半抽不出来:{'、'.join(blocked)}。告诉用户还有一条路,由他选:{local_way(blocked)}")
    if count["mineru"] and not all(map(course_json, a.source_sets)):
        print("⚠ 有源集合往上找不到 course.json,没核材料许不许外发;不许就加 --no-cloud 重跑")
    if count["mineru"] and not all(read_set(p).get("roles_file") for p in a.source_sets):
        print("⚠ 有源集合是旧版锁的,查不出角色表改过没有:刚在角色表里写了 parser 的,先用 lock_source_set.py 重锁再重跑")
    if notice := missing_token_notice(rc):
        print(notice)
    return 0


if __name__ == "__main__":
    sys.exit(main())
