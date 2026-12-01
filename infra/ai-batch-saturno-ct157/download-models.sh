#!/usr/bin/env bash
set -euo pipefail
MODELS_DIR="/opt/ai-batch-saturno/models"
mkdir -p "$MODELS_DIR"

dl() {
  local name="$1" url="$2" dst="$MODELS_DIR/$1"
  if [[ -s "$dst" ]]; then
    echo "[SKIP] $name ($(du -h "$dst" | cut -f1))"
    return 0
  fi
  echo "[DOWN] $name ..."
  curl -fL --retry 3 --retry-delay 3 -o "${dst}.part" "$url"
  mv "${dst}.part" "$dst"
  echo "[OK]   $name ($(du -h "$dst" | cut -f1))"
}

dl "Qwen3-1.7B-Q4_K_M.gguf" \
   "https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf"
dl "Qwen3-4B-Instruct-2507-Q4_K_M.gguf" \
   "https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/main/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
