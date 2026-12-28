#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""把整本成书讲义裁到单模块范围——锁源之前跑,切片落 sources/。

    .venv/bin/python scripts/slice_by_toc.py book.pdf --list
    .venv/bin/python scripts/slice_by_toc.py book.pdf --title Sorting -o sources/U3_notes_sorting.pdf
    .venv/bin/python scripts/slice_by_toc.py book.pdf --pages 11-28        -o sources/U3_notes_sorting.pdf

每讲一份独立 PDF 时不需要本脚本:源的覆盖范围已等于模块范围,直接锁源。
"""
import argparse
import os
import sys


def resolve(toc, n_pages, title):
    """书签标题 → (start, end),1-indexed 含两端;end = 下一个同级或更高级书签的前一页。"""
    key = title.strip().lower()
    # 章标题常被下级书签当子串包含(Sorting ⊂ "Merge Sorting"),精确匹配优先
    hits = [i for i, (lvl, t, p) in enumerate(toc) if t.strip().lower() == key] \
        or [i for i, (lvl, t, p) in enumerate(toc) if key in t.lower()]
    if len(hits) != 1:
        sys.exit(f"书签 {title!r} 命中 {len(hits)} 条,必须唯一;先跑 --list 看全表")
    i = hits[0]
    lvl, _, start = toc[i]
    end = next((p - 1 for l, _, p in toc[i + 1:] if l <= lvl), n_pages)
    return start, end


def to_zero_indexed(start, end, n_pages):
    """书签页码是 1-indexed 且含两端,fitz select 要 0-indexed 列表——这里是唯一的换算点。"""
    if not 1 <= start <= end <= n_pages:
        sys.exit(f"页码范围 {start}-{end} 超出 1-{n_pages}")
    return list(range(start - 1, end))


def selftest():
    toc = [[1, "Sorting", 11], [2, "Merge Sorting", 11], [1, "Graphs", 29]]
    assert resolve(toc, 60, "Sorting") == (11, 28)  # 精确匹配优先于子串,否则这里歧义
    assert resolve(toc, 60, "Graphs") == (29, 60)  # 末章吃到全书末页
    assert to_zero_indexed(11, 28, 60) == list(range(10, 28))
    assert len(to_zero_indexed(11, 28, 60)) == 18
    print("selftest OK")


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", nargs="?")
    ap.add_argument("--list", action="store_true", help="打印书签表(层级/标题/起始页)")
    ap.add_argument("--title", help="按书签标题裁,范围到下一个同级书签的前一页")
    ap.add_argument("--pages", help="按页码裁,如 11-28(1-indexed,含两端)")
    ap.add_argument("-o", "--out")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()

    if a.selftest:
        return selftest()
    if not a.pdf:
        ap.error("要么 --selftest,要么给一份 PDF")

    import fitz
    doc = fitz.open(a.pdf)
    toc = doc.get_toc()
    if a.list:
        if not toc:
            sys.exit("这份 PDF 没有书签,只能 --pages 手工给范围")
        for lvl, t, p in toc:
            print(f"{'  ' * (lvl - 1)}{t}\t{p}")
        return

    if not a.out:
        ap.error("裁片要 -o")
    if a.title:
        start, end = resolve(toc, doc.page_count, a.title)
    elif a.pages:
        s, _, e = a.pages.partition("-")
        start, end = int(s), int(e or s)
    else:
        ap.error("要 --list / --title / --pages 之一")

    doc.select(to_zero_indexed(start, end, doc.page_count))
    doc.save(a.out, garbage=4, deflate=True)  # 不带 garbage 会留下全书资源,切片大小≈原书
    n = end - start + 1
    print(f"{a.out}  原书 p.{start}-{end} → 切片 p.1-{n}  ({os.path.getsize(a.out) / 1e6:.1f} MB)")
    print(f'source_roles 的 anchor 写: "原书 p.{start}-{end}(切片 p.1-{n})"')


if __name__ == "__main__":
    main()
