#!/usr/bin/env bash
set -euo pipefail
MODELS_DIR="/opt/ai-llm-hub/models"
mkdir -p "$MODELS_DIR"

dl() {
  local name="$1"
  local url="$2"
  local dst="$MODELS_DIR/$name"
  if [[ -s "$dst" ]]; then
    echo "[SKIP] $name already present ($(du -h "$dst" | cut -f1))"
    return 0
  fi
  echo "[DOWN] $name ..."
  curl -fL --retry 3 --retry-delay 3 -o "${dst}.part" "$url"
  mv "${dst}.part" "$dst"
  echo "[OK]   $name ($(du -h "$dst" | cut -f1))"
}

dl "Qwen3-4B-Instruct-2507-Q4_K_M.gguf" \
   "https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/main/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
dl "Qwen3-0.6B-Q4_K_M.gguf" \
   "https://huggingface.co/unsloth/Qwen3-0.6B-GGUF/resolve/main/Qwen3-0.6B-Q4_K_M.gguf"
dl "gemma-3-4b-it-Q4_K_M.gguf" \
   "https://huggingface.co/unsloth/gemma-3-4b-it-GGUF/resolve/main/gemma-3-4b-it-Q4_K_M.gguf"
dl "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf" \
   "https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF/resolve/main/Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf"
dl "Qwen2.5-Coder-0.5B-Instruct-Q8_0.gguf" \
   "https://huggingface.co/bartowski/Qwen2.5-Coder-0.5B-Instruct-GGUF/resolve/main/Qwen2.5-Coder-0.5B-Instruct-Q8_0.gguf"
dl "Qwen3-VL-4B-Instruct-Q4_K_M.gguf" \
   "https://huggingface.co/unsloth/Qwen3-VL-4B-Instruct-GGUF/resolve/main/Qwen3-VL-4B-Instruct-Q4_K_M.gguf"
dl "mmproj-Qwen3-VL-4B-BF16.gguf" \
   "https://huggingface.co/unsloth/Qwen3-VL-4B-Instruct-GGUF/resolve/main/mmproj-BF16.gguf"
dl "Qwen3-1.7B-Q4_K_M.gguf" \
   "https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf"
dl "Qwen3-30B-A3B-Instruct-2507-IQ4_XS.gguf" \
   "https://huggingface.co/unsloth/Qwen3-30B-A3B-Instruct-2507-GGUF/resolve/main/Qwen3-30B-A3B-Instruct-2507-IQ4_XS.gguf"
