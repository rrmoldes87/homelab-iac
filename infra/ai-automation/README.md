# Homelab Local AI Integrations & Automation

Declarative configuration and automation connecting the cluster AI nodes (`CT 155` Urano Iris Xe Vulkan + `CT 156` Jupiter UHD 630):

1. **AIOps VictoriaLogs Digest (`CT 151`, Saturno):** `vlogs_ai_digest.py` + `homelab-aiops-digest.timer` (`07:30 Europe/Madrid`) deduplicates 24h cluster errors from VictoriaLogs, summarizes with `qwen3-4b` (`CT 155`) and posts to `ntfy`.
2. **Paperless-AI (`CT 151` -> `CT 145`):** `paperless-ai-config.json.tmpl` configured against `http://192.168.1.91:8080/v1` (`qwen3-4b`, `*/30 * * * *`) with `PAPERLESS_ALLOWED_HOSTS` allowing LAN access to `192.168.1.175` on `CT 145`.
3. **Open WebUI (`CT 144`):** `open-webui.service.tmpl` + DB config pointed to `http://192.168.1.91:8080/v1` (LLM) and `http://192.168.1.90:8083/v1` (Whisper ES STT + Piper ES TTS).
4. **n8n (`CT 124`):** workflows in `infra/n8n-workflows/` (`ai-daily-tech-digest.json` active at `08:15` and `ai-voice-note-transcriber.json`).
