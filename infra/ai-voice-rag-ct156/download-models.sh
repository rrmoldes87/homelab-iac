#!/usr/bin/env bash
set -euo pipefail
MODELS_DIR="/opt/ai-voice-rag/models"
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

dl "bge-m3-q8_0.gguf" \
   "https://huggingface.co/ggml-org/bge-m3-Q8_0-GGUF/resolve/main/bge-m3-q8_0.gguf"
dl "bge-reranker-v2-m3-Q8_0.gguf" \
   "https://huggingface.co/gpustack/bge-reranker-v2-m3-GGUF/resolve/main/bge-reranker-v2-m3-Q8_0.gguf"
