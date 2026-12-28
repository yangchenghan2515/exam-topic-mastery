#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""Download media files listed in a text file (one direct URL per line) into --out-dir.

Scope: this only GETs plain direct media URLs that you supply. It does not scrape,
log in, enumerate, or bypass any access control. Provide only links you are
entitled to use.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlparse, unquote
from urllib.request import Request, urlopen


MEDIA_EXTS = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".flv", ".ts",
              ".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".oga", ".opus", ".wma",
              ".srt", ".vtt", ".pdf"}


def media_name(url: str) -> str:
    """目标文件名取自 URL 路径；本脚本被逐条免确认放行，所以名字必须落不到配置或脚本上：
    去掉开头的点（防 .zshrc 这类点文件），后缀不在媒体白名单就追加 .media（防 .plist / .py / authorized_keys）。"""
    name = Path(unquote(urlparse(url).path)).name.lstrip(".") or "media"  # 先解码再取 name：%2F 解出的 / 不能带出目录
    if Path(name).suffix.lower() not in MEDIA_EXTS:
        name += ".media"
    return name


def fetch(url: str, out_dir: Path, ua: str | None, referer: str | None) -> Path:
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"refusing non-http(s) URL: {url!r}")
    dest = out_dir / media_name(url)
    headers: dict[str, str] = {}
    if ua:
        headers["User-Agent"] = ua
    if referer:
        headers["Referer"] = referer
    req = Request(url, headers=headers)
    # 先写 .part 再原子改名 —— 中断留下的半个文件不会顶着正式文件名冒充"已完成",
    # 续传跳过逻辑只会看到完整产物
    part = dest.with_name(dest.name + ".part")
    part.unlink(missing_ok=True)  # 预置的 .part 符号链接/硬链接只删链接本身，不写穿到目录外
    with urlopen(req, timeout=60) as r, open(part, "xb") as f:
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
    part.replace(dest)
    return dest


def main() -> None:
    p = argparse.ArgumentParser(description="Download media from a URL list")
    p.add_argument("url_list", help="text file, one direct media URL per line (# comments ok)")
    p.add_argument("--out-dir", default="media")
    p.add_argument("--user-agent", default=None)
    p.add_argument("--referer", default=None)
    args = p.parse_args()

    out = Path(args.out_dir).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    urls = [
        ln.strip()
        for ln in Path(args.url_list).read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    failed = 0
    claimed: dict[str, str] = {}          # 本次运行里 目标文件名 -> 来源 URL
    for i, u in enumerate(urls, 1):
        try:
            if urlparse(u).scheme.lower() not in ("http", "https"):
                raise ValueError(f"refusing non-http(s) URL: {u!r}")  # 先于续传跳过，坏协议不能冒充已完成
            name = media_name(u)
            dest = out / name
            done = dest.exists() and dest.stat().st_size > 0
        except (ValueError, OSError) as e:  # 坏 URL / 超长文件名：记失败，后面的照常下
            failed += 1
            print(f"[{i}/{len(urls)}] FAILED {u}: {e}", file=sys.stderr)
            continue
        if claimed.get(name, u) != u:
            failed += 1
            print(f"[{i}/{len(urls)}] FAILED {u}: 与 {claimed[name]} 同名({name}),会互相覆盖 —— "
                  f"改名或分目录后重跑", file=sys.stderr)
            continue
        claimed[name] = u
        if done:
            print(f"[{i}/{len(urls)}] 已存在,续传跳过 -> {dest}")
            continue
        try:
            d = fetch(u, out, args.user_agent, args.referer)
            print(f"[{i}/{len(urls)}] -> {d}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"[{i}/{len(urls)}] FAILED {u}: {e}", file=sys.stderr)
    if failed:
        # 全部/部分失败仍退 0 的话,批量流水线会把「零媒体」当成获取完成,续传状态失真
        raise SystemExit(f"[fetch_media] {failed}/{len(urls)} 个下载失败")


if __name__ == "__main__":
    main()
