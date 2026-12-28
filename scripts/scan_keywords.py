#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""确定性扫描 PDF 摄取页或转录稿，输出可复核的关键词命中收据。"""
import argparse
import hashlib
import json
import os
import sys

SCHEMA_VERSION = 1


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_terms(path):
    terms = [line.strip() for line in open(path, encoding="utf-8")
             if line.strip() and not line.lstrip().startswith("#")]
    unique = []
    for term in terms:
        if term.casefold() not in {x.casefold() for x in unique}:
            unique.append(term)
    if not unique:
        raise ValueError("关键词文件为空")
    return unique


def find_hits(text, terms, context):
    folded = text.casefold()
    hits = []
    for term in terms:
        needle, pos = term.casefold(), 0
        while True:
            at = folded.find(needle, pos)
            if at < 0:
                break
            end = at + len(needle)
            hits.append({"keyword": term, "start": at, "end": end,
                         "context": text[max(0, at - context):min(len(text), end + context)]})
            pos = max(end, at + 1)
    return sorted(hits, key=lambda row: (row["start"], row["keyword"].casefold()))


def scan(source, source_id, keyword_file, context=160):
    terms = load_terms(keyword_file)
    if os.path.isdir(source):
        manifest_path = os.path.join(source, "source_manifest.json")
        manifest = json.loads(open(manifest_path, encoding="utf-8").read())
        if source_id != manifest.get("source_id"):
            raise ValueError("source-id 与 source manifest 不一致")
        units, all_hits = [], []
        for row in manifest.get("page_index", []):
            path = os.path.join(source, row["text"])
            text = open(path, encoding="utf-8", errors="replace").read()
            hits = find_hits(text, terms, context)
            for hit in hits:
                hit["page"] = row["page"]
            all_hits += hits
            units.append({"page": row["page"], "text_sha256": sha256_file(path),
                          "status": "scanned-hit" if hits else "scanned-no-hit",
                          "hits": hits})
        return {
            "schema_version": SCHEMA_VERSION,
            "generated_by": "scan_keywords.py schema %d" % SCHEMA_VERSION,
            "source_id": source_id,
            "source_kind": "pdf-pages",
            "source_sha256": manifest["sha256"],
            "keyword_file": os.path.abspath(keyword_file),
            "keyword_set_sha256": sha256_file(keyword_file),
            "keywords": terms,
            "scan_scope": {"pages": manifest["pages"], "scanned_pages": len(units)},
            "per_page": units,
            "hits": all_hits,
        }
    if not os.path.isfile(source):
        raise ValueError("输入不存在:%s" % source)
    text = open(source, encoding="utf-8", errors="replace").read()
    hits = find_hits(text, terms, context)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_by": "scan_keywords.py schema %d" % SCHEMA_VERSION,
        "source_id": source_id,
        "source_kind": "transcript",
        "source_path": os.path.abspath(source),
        "source_sha256": sha256_file(source),
        "keyword_file": os.path.abspath(keyword_file),
        "keyword_set_sha256": sha256_file(keyword_file),
        "keywords": terms,
        "scan_scope": {"characters": len(text), "scanned_characters": len(text)},
        "hit_action": "read-context-window",
        "hits": hits,
    }


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        source = os.path.join(temp, "t.txt")
        terms = os.path.join(temp, "k.txt")
        open(source, "w", encoding="utf-8").write("Alpha beta alpha")
        open(terms, "w", encoding="utf-8").write("alpha\n")
        got = scan(source, "T", terms, 3)
        assert len(got["hits"]) == 2 and got["scan_scope"]["scanned_characters"] == 16
    print("selftest ✅")
    return 0


def main():
    parser = argparse.ArgumentParser(description="全文关键词扫描并生成可验证收据")
    parser.add_argument("source", nargs="?", help="转录稿文件或 ingest/<source-id> 目录")
    parser.add_argument("--source-id")
    parser.add_argument("--keyword-file")
    parser.add_argument("-o", "--output")
    parser.add_argument("--context", type=int, default=160)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if not all((args.source, args.source_id, args.keyword_file, args.output)):
        parser.error("需要 source、--source-id、--keyword-file 与 -o")
    try:
        receipt = scan(args.source, args.source_id, args.keyword_file, max(0, args.context))
        open(args.output, "w", encoding="utf-8").write(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
        print("keyword scan ✅ %s · %d hits → %s" %
              (args.source_id, len(receipt["hits"]), args.output))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print("⛔ %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
