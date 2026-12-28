#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""把判断性的源角色表锁成带 hash 的课程源集合，供 verifier 做双向闭包。"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

from section_packet import SRC_ID

SCHEMA_VERSION = 1
FORMS = {"notes", "slides", "scan", "transcript", "derived", "external"}
ROLES = {"source-core", "closure", "retrieval", "exam"}
KEYS = {"source_id", "source", "path", "form", "role", "official", "required", "unique_content", "anchor", "authority_notes", "parser"}
LOCAL = "mineru-local"      # 用户点名:只读本机 MinerU 的结果,永远不上传。这个决定只存在源角色表里


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def pdf_pages(path):
    run = subprocess.run(["pdfinfo", path], text=True, capture_output=True)
    if run.returncode:
        raise ValueError("pdfinfo 读取失败:%s" % run.stderr.strip()[:200])
    match = re.search(r"^Pages:\s*(\d+)", run.stdout, re.M)
    if not match:
        raise ValueError("pdfinfo 没有返回页数:%s" % path)
    return int(match.group(1))


def lock(role_path, out_path):
    with open(role_path, "rb") as stream:
        role_bytes = stream.read()
    raw = json.loads(role_bytes)
    if not isinstance(raw, dict) or not isinstance(raw.get("sources"), list):
        raise ValueError("源角色文件必须是 {unit,sources:[...]} 对象")
    if "parser" in raw:
        raise ValueError("parser 要写在每份源里,写在最外层不起作用")
    # macOS 的 /var → /private/var 别名若两侧没统一 realpath，relpath 会生成
    # ../../../../private/var/...，验证时再拼成 /private/private/var/...。
    base = os.path.realpath(os.path.dirname(os.path.abspath(role_path)))
    out_base = os.path.realpath(os.path.dirname(os.path.abspath(out_path)))
    keyword_rel = raw.get("keyword_file")
    keyword_path = None
    if keyword_rel:
        keyword_path = (keyword_rel if os.path.isabs(str(keyword_rel)) else
                        os.path.join(base, str(keyword_rel)))
        keyword_path = os.path.realpath(keyword_path)
        if not os.path.isfile(keyword_path):
            raise ValueError("keyword_file 不存在:%s" % keyword_path)
    rows, ids, paths, hashes = [], set(), set(), set()
    for n, item in enumerate(raw["sources"], 1):
        if not isinstance(item, dict):
            raise ValueError("第 %d 条源不是对象" % n)
        sid, rel = item.get("source_id"), item.get("path")
        form, role = item.get("form"), item.get("role")
        if extra := sorted(set(item) - KEYS):     # parser 拼错一个字母,就会照常上传
            raise ValueError("%s 有不认识的键:%s。拼错了就改对;旧表里多写的,锁的时候本来就不读,删掉或并进 authority_notes。只认 %s"
                             % (sid, "、".join(extra), "、".join(sorted(KEYS))))
        if "parser" in item and item["parser"] != LOCAL:
            raise ValueError("%s 的 parser 只能写 %r(只用本机解析、不上传),写的是 %r。要照常判就删掉这一行" % (sid, LOCAL, item["parser"]))
        if not isinstance(sid, str) or not sid.strip():
            raise ValueError("第 %d 条源缺 source_id" % n)
        # source_id 是 visual id 与页身份的前缀,锁定后不可变;字符集须满足
        # md_to_fragments 的 visual id 约束,否则 source-prefixed id 无法合法生成
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", sid):
            raise ValueError("source_id %r 非法:限 [A-Za-z0-9._-]、字母数字开头、"
                             "≤64 字符(它是 visual id 前缀,不许空格/中文/冒号)" % sid)
        # 标题源锚、取证、录像窗都靠连字符认源 id(section_packet.SRC_ID);不带的话 `errata26 p.8` 取不到页,
        # 写作者只好删页码,核对者又看不到原文,全程不报错(课程 B v3)
        if not re.fullmatch(SRC_ID, sid):
            raise ValueError("source_id %r 至少要有一个连字符,例如 errata26 → errata-26" % sid)
        if form not in FORMS or role not in ROLES or type(item.get("official")) is not bool:
            raise ValueError("%s 的 form/role/official 无效" % sid)
        path = rel if os.path.isabs(str(rel or "")) else os.path.join(base, str(rel or ""))
        path = os.path.realpath(path)
        if not os.path.isfile(path):
            raise ValueError("%s 的源文件不存在:%s" % (sid, path))
        digest = sha256_file(path)
        if sid in ids:
            raise ValueError("source_id 重复:%s" % sid)
        if path in paths:
            raise ValueError("同一路径被登记两次:%s" % path)
        if digest in hashes:
            raise ValueError("同一内容 hash 被登记两次:%s" % digest[:12])
        ids.add(sid); paths.add(path); hashes.add(digest)
        kind = "pdf" if path.lower().endswith(".pdf") else (
            "transcript" if form == "transcript" else "file")
        row = {
            "source_id": sid,
            "path": os.path.relpath(path, out_base),
            "abs_path": path,
            "sha256": digest,
            "bytes": os.path.getsize(path),
            "kind": kind,
            "form": form,
            "role": role,
            "official": item["official"],
            "required": item.get("required", role == "source-core"),
            "unique_content": item.get("unique_content", ""),
            "anchor": item.get("anchor", ""),
            "authority_notes": item.get("authority_notes", ""),
        }
        if "parser" in item:
            if kind != "pdf":
                raise ValueError("%s 不是 PDF,不能写 parser" % sid)
            row["parser"] = LOCAL
        if type(row["required"]) is not bool:
            raise ValueError("%s.required 必须是布尔值" % sid)
        if row["required"] and kind == "file":
            raise ValueError("%s 是 required 但不是 PDF/transcript；长材料闭包尚无该文件类型的收据合同" % sid)
        if kind == "pdf":
            row["pages"] = pdf_pages(path)
        else:
            row["characters"] = len(open(path, encoding="utf-8", errors="replace").read())
        rows.append(row)
    if not any(row["required"] for row in rows):
        raise ValueError("源集合没有 required 源；空覆盖集不能进入生成")
    # paired notes + slides 是**源集合级**事实(本单元有没有官方讲义),而摄取是逐源跑的 ——
    # 逐源 manifest 看不见别的源。以前它只活在 CLI flag 与 references 的 prose 里,
    # 换个编排者(换个会话)就断:课程 F U3 因此 48 页缺 notes_delta,到 writing 阶段才炸。
    # 在这里算一次、锁进集合,由 prepare_slides 抄进每份 manifest,与 commit_granularity 同款。
    # 只数 required:练习、习题解答这类闭包源不是配套讲义,没有覆盖摘要可对照,算进来会让每页都索要 notes_delta。
    paired_notes = any(row["form"] == "notes" and row["required"] for row in rows)
    locked = {
        "schema_version": SCHEMA_VERSION,
        "generated_by": "lock_source_set.py schema %d" % SCHEMA_VERSION,
        "unit": raw.get("unit", ""),
        # route_parser 核它:角色表改了没重锁(比如刚写上 parser),就停。文件名不解析软链接:链接被换成普通文件也查得出
        "roles_file": os.path.relpath(os.path.join(base, os.path.basename(role_path)), os.path.dirname(os.path.realpath(out_path))),
        "roles_sha256": hashlib.sha256(role_bytes).hexdigest(),
        "paired_notes": paired_notes,
        "keyword_file": (os.path.relpath(keyword_path, out_base) if keyword_path else None),
        "keyword_set_sha256": (sha256_file(keyword_path) if keyword_path else None),
        "sources": rows,
    }
    with open(out_path, "w", encoding="utf-8") as stream:
        stream.write(json.dumps(locked, ensure_ascii=False, indent=2) + "\n")
    return locked


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        transcript = os.path.join(temp, "x.txt")
        roles = os.path.join(temp, "roles.json")
        out = os.path.join(temp, "set.json")
        open(transcript, "w", encoding="utf-8").write("Kalman gain")
        terms = os.path.join(temp, "keywords.txt")
        open(terms, "w", encoding="utf-8").write("Kalman\n")
        open(roles, "w", encoding="utf-8").write(json.dumps({"unit": "U1",
            "keyword_file": "keywords.txt", "sources": [{
            "source_id": "U1-transcript", "path": "x.txt", "form": "transcript",
            "role": "source-core", "official": True}]}))
        got = lock(roles, out)
        assert got["sources"][0]["characters"] == 11 and got["keyword_set_sha256"] and os.path.exists(out)
        # 闭包源(练习)写 form=notes 不算配套讲义;必读讲义才算
        from unittest import mock
        open(os.path.join(temp, "n.pdf"), "wb").write(b"%PDF-n")
        base = json.load(open(roles, encoding="utf-8"))
        with mock.patch.dict(globals(), pdf_pages=lambda path: 1):
            for role, want in (("closure", False), ("source-core", True)):
                base["sources"][1:] = [{"source_id": "U1-n", "path": "n.pdf", "form": "notes", "role": role, "official": True}]
                json.dump(base, open(roles, "w", encoding="utf-8"))
                assert lock(roles, out)["paired_notes"] is want, role
    print("selftest ✅")
    return 0


def main():
    parser = argparse.ArgumentParser(description="源角色表 → hash 锁定的 source_set.json")
    parser.add_argument("roles", nargs="?")
    parser.add_argument("-o", "--output")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if not args.roles or not args.output:
        parser.error("需要源角色 JSON 与 -o")
    try:
        got = lock(args.roles, args.output)
        # 登记 ≠ 进闭包:只有 required 源受双向闭包约束。不说出口的话,"✅ N 份源"
        # 会被读成"N 份都受保护",而非 required 源缺收据不会 fail(课程 F 实测踩过)。
        skipped = [row["source_id"] for row in got["sources"] if not row["required"]]
        print("source set ✅ %d 份源(required %d) → %s" %
              (len(got["sources"]), len(got["sources"]) - len(skipped), args.output))
        if local := [row["source_id"] for row in got["sources"] if row.get("parser")]:
            print("   只用本机 MinerU 解析、不上传:%s" % ", ".join(local))
        if skipped:
            print("   ⚠ %d 份登记但非 required,不进任何机器闸(缺收据不会 fail):%s"
                  % (len(skipped), ", ".join(skipped)))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print("⛔ %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
