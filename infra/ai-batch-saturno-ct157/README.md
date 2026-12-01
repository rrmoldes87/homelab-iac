# CT 157 — AI Batch & Subtitles (`ai-batch-saturno`, Saturno)

Dedicated batch, subtitle, and fallback AI node on Saturno (`Intel i5-10500T`, 24 GiB RAM headroom):

- **Whisper Subtitles (`:9000`):** `onerahmet/openai-whisper-asr-webservice` (`faster_whisper` `small-int8`, `MODEL_IDLE_TIMEOUT=300` -> 0 MB idle) ready for Bazarr (`http://192.168.1.89:9000`) and long audio transcription.
- **Batch/Fallback LLM (`:8080`):** `llama-swap v278` (`qwen3-1.7b` ~21.6 tok/s + `qwen3-4b`, `ttl: 300s` -> 0 MB idle) with Prometheus `/metrics`.
- **Dozzle Agent (`:7007`):** Connected to `CT 151` Dozzle.
