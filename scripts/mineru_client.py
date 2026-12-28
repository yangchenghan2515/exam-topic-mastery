#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""MinerU 官方精准 API 客户端：一份 PDF → 解析结果目录（content_list / layout.json / images）。

**缓存即断点**：目标目录已有 `*_content_list.json` 就直接返回，零云端调用。gold 回归与
离线重跑因此完全不碰网络；prepare 的 resume 也靠它。

token 先读环境变量 `MINERU_API_TOKEN`，没有再查 keychain
（`security find-generic-password -s mineru-api -w`），只在内存中，不落盘、不打印、不进 argv。
缺 token 直接 fail-loud 带配置指引 —— 云端解析是要花钱的动作，不许静默降级成别的后端。

云端走不通时只**推荐**本机版 MinerU，不自动装、不自动换。用户自己在本机解析完，用 `--import-local`
换成和云端一样的缓存（references/setup.md「本机版 MinerU」）。路由收据判成 `mineru-local` 的源
只走 `read_local`，永远不上传；`fetch` 上传前也会再查一遍这份收据。

参数按晋升门评估口径锁定：`model_version=vlm`、`enable_formula=True`、`enable_table=True`
（`references/pdf-parser-evaluation.md` 2026-08-26 那条评估用的就是这一组）。改这三个参数
等于换了被评估对象，评估结论不再适用。
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile

API = "https://mineru.net/api/v4"
KEYCHAIN_SERVICE = "mineru-api"
# 晋升门评估口径；与 references/pdf-parser-evaluation.md 登记的配置必须一致
PARSE_PARAMS = {"model_version": "vlm", "enable_formula": True, "enable_table": True}
POLL_SECONDS = 5
JOB_TIMEOUT = 3600
RETRIES = 3          # 云端实测有瞬时失败(评估期 1 次)；批跑必须带重试
UPLOAD_LIMIT_BYTES = 150_000_000
UPLOAD_PDF = "upload.pdf"
UPLOAD_RECEIPT = "upload_receipt.json"
# 本机版的代价只写这一处：云端失败、缺 token、文字层坏三处提示都用它
# 9% 是 3.4.5 的数据；现在装到的 4.x 只试跑过流程，不能写成测过
LOCAL_COST = ("慢（作者的 Intel Mac 上约 40–100 秒/页）；公式可能意思错了又没有任何迹象，要多抽查。"
              "旧版 3.4.5 评估过：20 页样本上约 9% 的公式意思错了，结论是「实验级」；"
              "现在装到的 4.x 没有评估过，错误率未知")


TOKEN_HELP = """token 在 https://mineru.net 控制台申请。在自己的终端里设，不要贴进对话，二选一：
  环境变量：read -rs MINERU_API_TOKEN && export MINERU_API_TOKEN   （粘贴后回车；再从这个终端启动 agent）
  macOS 钥匙串：security add-generic-password -U -s mineru-api -a "$USER" -w   （-w 放最后、不带值，它会自己提示输入两次）"""


class MineruError(RuntimeError):
    pass


class MineruNotConfigured(MineruError):
    """本机没有可用的 token：重试没有意义。"""


class MineruTimeout(MineruError):
    """云端一小时没出结果：再传两遍要多等两小时，直接停下让用户选。"""


def cached(out_dir):
    """已下载的 content_list.json 绝对路径；没有就 None。缓存命中 = 不调云端。"""
    if not os.path.isdir(out_dir):
        return None
    for name in sorted(os.listdir(out_dir)):
        if name.endswith("_content_list.json"):
            return os.path.join(out_dir, name)
    return None


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _pdf_pages(path):
    pdfinfo = shutil.which("pdfinfo")
    if not pdfinfo:
        raise MineruError(
            "校验压缩 PDF 需要 pdfinfo。macOS 请执行 `brew install poppler`，"
            "Debian/Ubuntu 请执行 `apt install poppler-utils`。")
    cp = subprocess.run([pdfinfo, path], capture_output=True, text=True)
    if cp.returncode:
        raise MineruError("PDF 页数校验失败：%s" % (cp.stderr or cp.stdout)[:200])
    match = re.search(r"^Pages:\s+(\d+)\s*$", cp.stdout, re.MULTILINE)
    if not match:
        raise MineruError("pdfinfo 没有返回页数：%s" % path)
    return int(match.group(1))


def _valid_upload_cache(receipt_path, upload_path, source_sha, source_bytes):
    try:
        with open(receipt_path, encoding="utf-8") as f:
            receipt = json.load(f)
        source = receipt["source"]
        transport = receipt["transport"]
        return (
            receipt.get("threshold_bytes") == UPLOAD_LIMIT_BYTES
            and source.get("sha256") == source_sha
            and source.get("bytes") == source_bytes
            and os.path.isfile(upload_path)
            and transport.get("bytes") == os.path.getsize(upload_path)
            and transport.get("bytes", UPLOAD_LIMIT_BYTES + 1) <= UPLOAD_LIMIT_BYTES
            and transport.get("sha256") == _sha256(upload_path)
            and source.get("pages") == transport.get("pages")
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _compress_for_upload(source_pdf, out_dir, log):
    """大于 150 MB 时生成 MinerU 上传副本；原 PDF 始终不动。"""
    source_pdf = os.path.abspath(source_pdf)
    source_bytes = os.path.getsize(source_pdf)
    if source_bytes <= UPLOAD_LIMIT_BYTES:
        return source_pdf

    gs = shutil.which("gs")
    if not gs:
        raise MineruError(
            "PDF 为 %.1f MB，超过 150 MB 上传闸；本地压缩需要 Ghostscript。"
            "macOS 请执行 `brew install ghostscript`，Debian/Ubuntu 请执行 "
            "`apt install ghostscript`。" % (source_bytes / 1_000_000))

    upload_path = os.path.join(out_dir, UPLOAD_PDF)
    receipt_path = os.path.join(out_dir, UPLOAD_RECEIPT)
    source_sha = _sha256(source_pdf)
    if _valid_upload_cache(receipt_path, upload_path, source_sha, source_bytes):
        log("复用压缩上传副本：%.1f MB" % (os.path.getsize(upload_path) / 1_000_000))
        return upload_path

    source_pages = _pdf_pages(source_pdf)
    tmp_path = upload_path + ".tmp.pdf"
    try:
        os.unlink(tmp_path)
    except FileNotFoundError:
        pass
    log("原 PDF %.1f MB > 150 MB；生成本地上传副本（150 dpi / JPEG Q90）"
        % (source_bytes / 1_000_000))
    args = [
        gs, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dQUIET",
        "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.5",
        "-dDetectDuplicateImages=true", "-dCompressFonts=true",
        "-dSubsetFonts=true", "-dColorImageDownsampleType=/Bicubic",
        "-dColorImageResolution=150", "-dGrayImageDownsampleType=/Bicubic",
        "-dGrayImageResolution=150", "-dMonoImageDownsampleType=/Subsample",
        "-dMonoImageResolution=300", "-dAutoFilterColorImages=false",
        "-dColorImageFilter=/DCTEncode", "-dAutoFilterGrayImages=false",
        "-dGrayImageFilter=/DCTEncode", "-dJPEGQ=90",
        "-sOutputFile=" + tmp_path, source_pdf,
    ]
    try:
        subprocess.run(args, check=True)
        transport_bytes = os.path.getsize(tmp_path)
        transport_pages = _pdf_pages(tmp_path)
        if transport_pages != source_pages:
            raise MineruError(
                "压缩前后页数不一致（%d → %d），拒绝上传" %
                (source_pages, transport_pages))
        if transport_bytes > UPLOAD_LIMIT_BYTES:
            raise MineruError(
                "压缩后仍为 %.1f MB（上限 150 MB），拒绝上传；请人工进一步压缩。"
                % (transport_bytes / 1_000_000))
        if transport_bytes == 0:
            raise MineruError("压缩结果为空，拒绝上传")
        transport_sha = _sha256(tmp_path)
        os.replace(tmp_path, upload_path)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise MineruError("Ghostscript 压缩失败：%s" % str(exc)[:200]) from exc

    version = subprocess.run([gs, "--version"], capture_output=True, text=True)
    receipt = {
        "schema_version": 1,
        "purpose": "mineru-upload-transport",
        "threshold_bytes": UPLOAD_LIMIT_BYTES,
        "source": {"path": source_pdf, "sha256": source_sha,
                   "bytes": source_bytes, "pages": source_pages},
        "transport": {"path": UPLOAD_PDF, "sha256": transport_sha,
                      "bytes": transport_bytes, "pages": transport_pages},
        "compressor": {"name": "Ghostscript", "version": version.stdout.strip(),
                       "profile": "150dpi-jpegq90"},
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    receipt_tmp = receipt_path + ".tmp"
    with open(receipt_tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    os.replace(receipt_tmp, receipt_path)
    log("上传副本完成：%.1f → %.1f MB（%d 页，回执 %s）" %
        (source_bytes / 1_000_000, transport_bytes / 1_000_000,
         transport_pages, UPLOAD_RECEIPT))
    return upload_path


def _token():
    token, where = os.environ.get("MINERU_API_TOKEN", "").strip(), "环境变量 MINERU_API_TOKEN"
    if not token:
        where = "钥匙串 " + KEYCHAIN_SERVICE
        try:
            r = subprocess.run(
                ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
                capture_output=True, text=True)
            token = r.stdout.strip() if r.returncode == 0 else ""
        except OSError:                          # 非 macOS：没有 security(1)
            pass
    if not token:
        raise MineruNotConfigured(
            "没有 MinerU token（环境变量 MINERU_API_TOKEN 和 macOS 钥匙串里都没有）。\n" + TOKEN_HELP +
            "\n不想申请 token，可以用本机版 MinerU：references/setup.md「本机版 MinerU」")
    if not re.fullmatch(r"[!-~]+", token):       # 带换行的 token 进了请求头，http.client 会把它整个写进报错
        raise MineruNotConfigured("%s 里的 MinerU token 夹着空格、换行或非 ASCII 字符，重新设一次。\n%s"
                                  % (where, TOKEN_HELP))
    return token


def _api(method, url, token, body=None):
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, context=ssl.create_default_context(),
                                timeout=300) as resp:
        return json.loads(resp.read())


def _upload(put_url, pdf):
    """签名 URL 上传。

    urllib 会给带 body 的请求自动塞 Content-Type，而 OSS 把 Content-Type 算进签名 → 403。
    改用 curl -T（不设 Content-Type）；签名 URL 走 stdin 配置，不进 argv、不进日志。
    """
    cfg = 'url = "%s"\nrequest = "PUT"\nupload-file = "%s"\n' % (put_url, pdf)
    cp = subprocess.run(["curl", "-sS", "-K", "-", "-w", "%{http_code}"],
                        input=cfg, capture_output=True, text=True)
    code = cp.stdout[-3:] if len(cp.stdout) >= 3 else ""
    if code != "200":
        raise MineruError("上传失败 HTTP %s：%s" % (code, (cp.stderr or "")[:200]))


def _poll(batch_id, token, log):
    deadline = time.time() + JOB_TIMEOUT
    last = None
    while time.time() < deadline:
        time.sleep(POLL_SECONDS)
        r = _api("GET", "%s/extract-results/batch/%s" % (API, batch_id), token)
        results = (r.get("data") or {}).get("extract_result") or []
        if not results:
            continue
        row = results[0]
        state = row.get("state")
        if state != last:
            log("state=%s %s" % (state, " ".join(
                "%s=%s" % (k, row[k]) for k in ("extracted_pages", "total_pages")
                if row.get(k) is not None)))
            last = state
        if state == "done":
            return row["full_zip_url"]
        if state == "failed":
            raise MineruError("解析失败：%s" % row.get("err_msg"))
    raise MineruTimeout("解析超时（%ds）" % JOB_TIMEOUT)


def _once(pdf, out_dir, data_id, language, log, source_pdf=None):
    token = _token()
    payload = dict(PARSE_PARAMS, language=language, files=[
        {"name": os.path.basename(pdf), "data_id": data_id, "is_ocr": False}])
    r = _api("POST", API + "/file-urls/batch", token, payload)
    if r.get("code") not in (0, 200) or not r.get("data"):
        raise MineruError("申请上传 URL 被拒：code=%s msg=%s"
                          % (r.get("code"), r.get("msg")))
    batch_id = r["data"]["batch_id"]
    log("batch_id=%s trace=%s" % (batch_id, r.get("trace_id") or ""))
    _upload(r["data"]["file_urls"][0], pdf)
    zip_url = _poll(batch_id, token, log)
    zip_path = os.path.join(out_dir, "result.zip")
    with urllib.request.urlopen(urllib.request.Request(zip_url),
                                context=ssl.create_default_context(),
                                timeout=600) as resp, open(zip_path, "wb") as f:
        f.write(resp.read())
    fresh = os.path.join(out_dir, "unzip.tmp")       # 先解到一边:解到一半中断,不能让残缺的结果被当成缓存
    shutil.rmtree(fresh, ignore_errors=True)
    subprocess.run(["unzip", "-o", "-q", zip_path, "-d", fresh], check=True)
    source_pdf = source_pdf or pdf
    meta = {"batch_id": batch_id, "data_id": data_id,
            "pdf": os.path.abspath(source_pdf), "pdf_sha256": _sha256(source_pdf),
            "upload_pdf": os.path.abspath(pdf),
            "params": dict(PARSE_PARAMS, language=language),
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if os.path.abspath(source_pdf) != os.path.abspath(pdf):
        meta["upload_receipt"] = UPLOAD_RECEIPT
    with open(os.path.join(out_dir, "run_meta.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    # content_list 最后放:它在 = 这份结果完整(cached() 只认它)
    for name in sorted(os.listdir(fresh), key=lambda n: n.endswith("_content_list.json")):
        target = os.path.join(out_dir, name)
        if os.path.isdir(target):
            shutil.rmtree(target)
        os.replace(os.path.join(fresh, name), target)
    os.rmdir(fresh)


def _require_pdf(path):
    # 本脚本被逐条免确认放行：不校验的话任意本机文件都能被上传到云端
    if not os.path.isfile(path):
        raise MineruError("不是普通文件，拒绝：%s" % os.path.abspath(path))
    with open(path, "rb") as f:
        if f.read(5) != b"%PDF-":
            raise MineruError("不是 PDF（文件头缺 %%PDF-），拒绝：%s" % os.path.abspath(path))


def _run_meta(out_dir):
    try:
        with open(os.path.join(out_dir, "run_meta.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def backend_version(out_dir):
    """写进 manifest 的版本号，按缓存的来源写。云端的写法不能改：它是旧项目 manifest 的缓存键。"""
    meta = _run_meta(out_dir)
    if meta.get("source") == "local":
        return "local/%s/%s" % (meta["mineru_version"], meta["tier"])
    return "api-v4/" + PARSE_PARAMS["model_version"]


def read_local(pdf, out_dir):
    """只读 `--import-local` 写的缓存；没有就停。这个函数不联网，也不调用任何会联网的函数。"""
    meta, hit = _run_meta(out_dir), cached(out_dir)
    if not hit or meta.get("source") != "local":
        raise MineruError("%s 里没有本机导入的结果。这份源定为只用本机解析（mineru-local），不会上传。\n%s"
                          % (out_dir, local_steps(pdf, out_dir)))
    if meta.get("pdf_sha256") != _sha256(pdf):
        raise MineruError("%s 是另一份 PDF 的本机结果（hash 对不上 %s）。删掉这个目录，重新解析再导入"
                          % (out_dir, os.path.basename(pdf)))
    return hit


def _refuse_if_local_only(out_dir):
    """上传前再查一遍 prepare 留在摄取目录里的路由收据：绕开 --route 直接跑，也不能把只许本机的源传出去。"""
    for d in dict.fromkeys(p for o in (os.path.abspath(out_dir), os.path.realpath(out_dir)) for p in (o, os.path.dirname(o))):
        path = os.path.join(d, "parser_route.json")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                row = json.load(f)
            decision, blocked = row["decision"], row.get("cloud_blocked")
        except (ValueError, KeyError, TypeError) as exc:
            raise MineruError("读不了 %s，不知道这份源许不许上传，先停下：%r" % (path, exc)) from exc
        if decision == "mineru-local":
            raise MineruError("%s 把这份源定为只用本机解析（mineru-local），拒绝上传。要改成上传，"
                              "先删掉源角色表里的 parser 那一行、重锁、重跑 route_parser.py，再删掉这个文件、用 --route 重跑 prepare" % path)
        if blocked:
            raise MineruError("%s 记着这份源因为 --no-cloud 不许上传，拒绝。要改成上传，先重跑 route_parser.py，"
                              "再用 --route 重跑 prepare" % path)


def fetch(pdf, out_dir, data_id=None, language="en", quiet=False):
    """返回 content_list.json 路径；已缓存则零云端调用。"""
    if os.path.exists(pdf):
        _require_pdf(pdf)
    hit = cached(out_dir)
    if hit:
        meta = _run_meta(out_dir)
        if meta.get("source") == "local":
            return read_local(pdf, out_dir)
        # 以前的缓存只有流水线写的 data_id 带 hash（m2sn_<源 PDF sha256 前 24 位>）；单跑起的名字没有，放行
        was = meta.get("pdf_sha256") or (re.findall(r"^m2sn_(\w+)", str(meta.get("data_id"))) or [""])[0]
        if was and os.path.exists(pdf) and not _sha256(pdf).startswith(was):
            raise MineruError("%s 是另一份 PDF 的解析结果（hash 对不上 %s）。源换过新版，就删掉这个目录重新解析"
                              % (out_dir, os.path.basename(pdf)))
        return hit
    if _run_meta(out_dir).get("source") == "local":
        raise MineruError("%s 里有导入了一半的本机结果，不上传。重跑 --import-local，或删掉这个目录" % out_dir)
    _refuse_if_local_only(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    data_id = data_id or os.path.splitext(os.path.basename(pdf))[0][:120]

    def log(msg):
        if not quiet:
            print("[mineru %s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)

    source_pdf = os.path.abspath(pdf)
    _require_pdf(source_pdf)
    upload_pdf = _compress_for_upload(source_pdf, out_dir, log)

    last_exc = None
    for attempt in range(1, RETRIES + 1):
        try:
            _once(upload_pdf, out_dir, data_id, language, log, source_pdf=source_pdf)
            break
        except MineruNotConfigured:
            raise
        except (MineruError, urllib.error.URLError, OSError,
                ValueError, KeyError, subprocess.CalledProcessError) as exc:
            last_exc = exc
            log("第 %d/%d 次失败：%s" % (attempt, RETRIES, str(exc)[:160]))
            if isinstance(exc, MineruTimeout):
                break
            if attempt < RETRIES:
                time.sleep(5 * attempt)
    hit = cached(out_dir)
    if not hit:
        raise MineruError(
            "MinerU 解析未产出 content_list.json（最后一次错误：%s）\n"
            "云端走不通时，可以改用本机版 MinerU。这只是推荐，没有自动安装，也没有换后端：先告诉用户，等他选。\n"
            "代价：%s。\n%s" % (str(last_exc)[:200], LOCAL_COST, local_steps(source_pdf, out_dir)))
    return hit


def local_steps(pdf, out_dir):
    """本机解析 → 导入的两条命令。zip 用源 PDF 的 sha256 命名：MinerU 的输出里没有源文件 hash，只能靠名字对。"""
    archive = os.path.join(os.path.dirname(os.path.abspath(out_dir)), "mineru-local", _sha256(pdf) + ".zip")
    return ("做法（安装见 references/setup.md「本机版 MinerU」；不要加 --remote，那会上传）：\n"
            "  mineru-kit parse %s -f zip --tier standard -o %s\n"
            "  python3 %s --import-local %s %s %s\n"
            "然后重跑刚才的命令，会直接用导入的结果。" % tuple(shlex.quote(x) for x in (
                os.path.abspath(pdf), archive, os.path.abspath(__file__), archive,
                os.path.abspath(pdf), os.path.abspath(out_dir))))


def _cloud_item(block, page_idx):
    """MinerU 4.x structured_content 的一个块 → 云端 content_list 的一项（parse_pdf 只认后者）。

    两处口径不同：本机 bbox 是 0–1，云端是 ×1000；本机公式不带定界符，云端带 `$$`。
    """
    kind, text = block["type"], str(block.get("content") or "")
    item = {"type": kind, "page_idx": page_idx}
    if "bbox" in block:
        if len(block["bbox"]) != 4 or not all(0 <= v <= 1 for v in block["bbox"]):
            raise ValueError("p.%d 的 bbox 不是 0–1 的四个数：%r" % (page_idx + 1, block["bbox"]))
        item["bbox"] = [round(v * 1000) for v in block["bbox"]]
    if "image_source" in block:
        item["img_path"] = block["image_source"]
    captions = [c["content"] for c in block.get("captions") or []]
    if kind == "equation":
        item.update(text="$$\n%s\n$$" % text.strip() if text.strip() else "", text_format="latex")
    elif kind == "table":
        item.update(table_body=text, table_caption=captions)
    elif kind in ("image", "chart"):
        item.update({"content": text, kind + "_caption": captions})
    elif kind in ("header", "footer", "page_number", "page_footnote", "ref_text", "aside_text"):
        item["text"] = text
    else:                    # 标题、正文；云端没有的 list / index / code 本身就是排好的 Markdown，当正文收，不丢字
        item.update(type="text", text=text)
        if "level" in block:
            item["text_level"] = block["level"]
    return item


def import_local(archive, pdf, out_dir):
    """`mineru-kit parse -f zip`（MinerU 4.x）的输出 → 和云端一样的缓存。不联网。

    先全部核完再写；content_list 最后写，它在 = 导入完整（cached() 只认它）。
    """
    import prepare_slides as ps
    _require_pdf(pdf)
    if cached(out_dir):
        raise MineruError("%s 里已经有解析结果，不覆盖。确定要换成本机的，先删掉这个目录" % out_dir)
    sha = _sha256(pdf)
    if os.path.basename(archive) != sha + ".zip":
        raise MineruError("本机结果的文件名要用源 PDF 的 sha256（%s.zip），不然认不出它是哪份 PDF 解析出来的。"
                          "确认是这一份，就改名再导入" % sha)
    sizes = ps.page_sizes(pdf, ps.pdf_pages(pdf))
    try:
        with zipfile.ZipFile(archive) as z:
            doc = json.loads(z.read("structured_content.json"))
            images = {n: z.read(n) for n in z.namelist() if re.fullmatch(r"images/[\w-][\w.-]*", n)}
        pages = [p["page_idx"] for p in doc["pages"]]
        layout = {p["page_idx"]: [p["width_pt"], p["height_pt"]]
                  for p in doc["extensions"]["docvortex_layout"]["pages"]}
        items = [_cloud_item(b, p["page_idx"]) for p in doc["pages"] for b in p["blocks"]]
        meta = {"source": "local", "mineru_version": str(doc["metadata"]["producer"]["version"]),
                "tier": str(doc["extensions"]["mineru"]["tier"])}
    except (OSError, zipfile.BadZipFile, KeyError, TypeError, ValueError) as exc:
        raise MineruError("读不了本机结果 %s：要 MinerU 4.x `mineru-kit parse -f zip` 的输出，里面有 "
                          "structured_content.json 和每页尺寸（%r）" % (archive, exc)) from exc
    if pages != list(range(len(sizes))) or sorted(layout) != pages:
        raise MineruError("本机结果的页和源 PDF 对不上：PDF 有 %d 页，结果里是第 %s 页、有尺寸的是 %d 页。整份重新解析"
                          % (len(sizes), [p + 1 for p in pages][:20], len(layout)))
    off = [i + 1 for i in pages if any(abs(a - b) > 1 for a, b in zip(layout[i], sizes[i]))]
    if off:
        raise MineruError("第 %s 页的尺寸和源 PDF 对不上，坐标会错位，不导入。不是同一份 PDF，或这些页存的时候带旋转"
                          % off[:20])
    os.makedirs(os.path.join(out_dir, "images"), exist_ok=True)
    for name, data in images.items():
        with open(os.path.join(out_dir, name), "wb") as f:
            f.write(data)
    meta.update(pdf=os.path.abspath(pdf), pdf_sha256=sha, pages=len(pages),
                imported_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    target = os.path.join(out_dir, "local_content_list.json")
    for path, data in ((os.path.join(out_dir, "layout.json"),
                        {"pdf_info": [{"page_idx": i, "page_size": layout[i]} for i in pages]}),
                       (os.path.join(out_dir, "run_meta.json"), meta), (target + ".tmp", items)):
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    os.replace(target + ".tmp", target)
    return target


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        assert cached(d) is None
        assert cached(os.path.join(d, "nope")) is None
        p = os.path.join(d, "abc_content_list.json")
        open(p, "w").write("[]")
        assert cached(d) == p
        # 缓存命中必须零云端调用：token 都不该去读(此进程若真去 keychain 会打断言)
        assert fetch("/nonexistent.pdf", d, quiet=True) == p
        small = os.path.join(d, "small.pdf")
        with open(small, "wb") as f:
            f.write(b"small")
        assert _compress_for_upload(small, d, lambda _msg: None) == small
    assert UPLOAD_LIMIT_BYTES == 150_000_000
    assert PARSE_PARAMS == {"model_version": "vlm", "enable_formula": True,
                            "enable_table": True}, "评估口径参数被改动"
    print("selftest ✅")
    return 0


def main(argv):
    if "--selftest" in argv:
        return selftest()
    local = "--import-local" in argv             # 开关放错位置也不能当成普通上传
    if not (len(argv) == 4 and argv[0] == "--import-local" if local else
            len(argv) >= 2 and not argv[0].startswith("-")):
        print("用法: mineru_client.py <pdf> <out-dir> [data-id]          会把 PDF 上传 mineru.net\n"
              "      mineru_client.py --import-local <源PDF的sha256>.zip <源PDF> <摄取目录>/mineru   不联网",
              file=sys.stderr)
        return 2
    try:
        print(import_local(*argv[1:]) if local else fetch(argv[0], argv[1], argv[2] if len(argv) > 2 else None))
        return 0
    except (RuntimeError, OSError) as exc:
        print("⛔ %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
