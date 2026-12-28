#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""Create this skill's local virtualenv and install optional dependency groups.

Idempotent: re-running skips an existing venv and just ensures deps are current.
"""
from __future__ import annotations

import subprocess
import sys
import venv
import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf-semantic", action="store_true",
                        help="also install the PDF→Markdown/JSON semantic backend")
    args = parser.parse_args()
    skill_dir = Path(__file__).resolve().parent.parent
    venv_dir = skill_dir / ".venv"
    req = skill_dir / "requirements.txt"

    if not venv_dir.exists():
        print(f"Creating venv at {venv_dir}")
        venv.EnvBuilder(with_pip=True).create(venv_dir)

    py = venv_dir / "bin" / "python"
    if not py.exists():  # Windows layout
        py = venv_dir / "Scripts" / "python.exe"

    subprocess.run([str(py), "-m", "pip", "install", "--upgrade", "pip"], check=True)
    subprocess.run([str(py), "-m", "pip", "install", "-r", str(req)], check=True)
    if args.pdf_semantic:
        semantic_req = skill_dir / "requirements-pdf-semantic.txt"
        subprocess.run([str(py), "-m", "pip", "install", "-r", str(semantic_req)], check=True)

    print(
        "\nReady. Example:\n"
        f"  {py} scripts/transcribe.py <audio> "
        "--model small --language auto --out-prefix out/<name>\n"
        + (f"  {py} scripts/prepare_slides.py <pdf> --out-dir <dir> --source-id <id>\n"
           if args.pdf_semantic else
           "  Add `--pdf-semantic` to install the PDF→Markdown/JSON backend.\n")
        # MinerU 是可选的云端后端，没有 pip 依赖可装 —— 只需要一枚 token。
        # 提在这里是因为「装完了却发现 --semantic-parser mineru 报缺 token」很难自己猜到。
        + "\nOptional cloud backend (formula-dense PDFs, costs money, sends content off-box):\n"
          "  set MINERU_API_TOKEN or a macOS keychain item; safe commands are in references/setup.md (MinerU section).\n"
          "  …then `--semantic-parser mineru` (auto-locks gate-and-dense + mandatory gates).\n"
          "  See references/pdf-parser-evaluation.md for why it is conditional.\n"
    )


if __name__ == "__main__":
    main()
