#!/usr/bin/env bash
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
# Link this checkout into Claude Code and, if present, Codex and Antigravity.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAME="exam-topic-mastery"

link_path() {
  local target="$1" dest="$2"
  # 仓库本身就放在安装位时，dest 与 target 是同一目录
  if [ "$dest" -ef "$target" ]; then
    echo "  -> $dest (already in place)"
    return
  fi
  mkdir -p "$(dirname "$dest")"
  if [ -L "$dest" ]; then
    if [ "$(readlink "$dest")" = "$target" ]; then
      echo "  -> $dest (already linked)"
      return
    fi
    echo "Refusing to replace symlink with a different target: $dest" >&2
    exit 1
  fi
  if [ -e "$dest" ]; then
    echo "Refusing to replace existing path: $dest" >&2
    echo "Move it aside once, then rerun this installer." >&2
    exit 1
  fi
  ln -s "$target" "$dest"
  echo "  -> $dest"
}

echo "Installing $NAME ..."

echo "Claude Code skill:"
link_path "$HERE" "$HOME/.claude/skills/$NAME"

if [ -d "$HOME/.codex" ]; then
  echo "Codex skill:"
  link_path "$HERE" "$HOME/.codex/skills/$NAME"
fi

# 位置照官方文档 https://antigravity.google/docs/skills:App、CLI、IDE 都读 ~/.gemini/config/skills/
if [ -d "$HOME/.gemini" ]; then
  echo "Antigravity skill:"
  link_path "$HERE" "$HOME/.gemini/config/skills/$NAME"
fi

echo
# 非交互环境(CI / agent / 管道)下 read 会一直等 stdin,直到调用方超时才被杀 ——
# 复制其实早就做完了。没有 TTY 就直接收工,venv 让调用方按需自己跑 bootstrap.py。
if [ ! -t 0 ]; then
  echo "Non-interactive shell — skipping the venv prompt."
  echo "Run scripts/bootstrap.py --pdf-semantic yourself for transcription + PDF semantic ingestion."
  exit 0
fi

echo "Set up the full local venv now? (faster-whisper + PyMuPDF4LLM into .venv)"
read -r -p "[y/N] " ans || ans="N"
if [[ "${ans:-N}" =~ ^[Yy]$ ]]; then
  python3 "$HERE/scripts/bootstrap.py" --pdf-semantic
fi

echo "Done. In Claude Code, Codex or Antigravity, just ask:"
echo "  \"把这些录音整理成学习笔记和 HTML 学习版\""
