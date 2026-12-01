# CT 156 — AI Voice & RAG (`ai-voice-rag`, Jupiter Intel UHD 630)

24/7 specialized AI stack on Jupiter (`Intel i5-10500T`, **Intel UHD Graphics 630** Vulkan + 32 GB RAM, ~2.7 GiB active footprint):

- **Embeddings (`:8081`):** `bge-m3-q8_0.gguf` (1024d, OpenAI `/v1/embeddings`, Vulkan UHD 630)
- **Reranker (`:8082`):** `bge-reranker-v2-m3-Q8_0.gguf` (`/v1/rerank`, Vulkan UHD 630)
- **Home Assistant Voice (Wyoming):** Whisper `small-int8` ES (`:10300`), Piper `es_ES-davefx-medium` (`:10200`), OpenWakeWord (`:10400`)
- **OpenAI Audio Bridge (`:8083`):** Zero-duplicate-RAM FastAPI proxy exposing `/v1/audio/transcriptions` and `/v1/audio/speech` backed by the same Wyoming containers for Open WebUI (`CT 144`) and n8n (`CT 124`).
