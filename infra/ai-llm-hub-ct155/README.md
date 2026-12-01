# CT 155 — AI LLM Hub (`ai-llm-hub`, Urano Intel Iris Xe Vulkan)

On-demand local LLM inference hub running `llama-swap` (`v278`) over `ghcr.io/ggml-org/llama.cpp:server-vulkan` with Intel Iris Xe 96 EU passthrough (`/dev/dri/renderD128`).

- **Endpoint (LAN only):** `http://192.168.1.91:8080/v1` (OpenAI-compatible)
- **Memory policy:** Models load on demand (mutually exclusive) and auto-unload to **0 MB** after `300s` idle (`ttl: 300`), avoiding memory pressure on Urano (`TrueNAS`, `VM 103`, `Immich`).
- **Models (`Q4_K_M`):**
  - `qwen3-4b` (`Qwen3-4B-Instruct-2507`) — default fast Spanish/JSON/automation (~15.6 tok/s)
  - `gemma-3-4b` (`gemma-3-4b-it`) — summarization/writing
  - `qwen2.5-coder-7b` (`Qwen2.5-Coder-7B-Instruct`) — code/Bash/YAML (~11.0 tok/s)
  - `qwen3-vl-4b` (`Qwen3-VL-4B-Instruct` + `mmproj-BF16`) — on-demand vision
- **Consumers:** Open WebUI (`CT 144`), Paperless-AI (`CT 151`), AIOps VictoriaLogs Digest (`CT 151`), n8n (`CT 124`).
