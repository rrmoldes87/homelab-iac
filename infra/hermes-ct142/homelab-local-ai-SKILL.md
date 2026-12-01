---
name: homelab-local-ai
description: Usa el clúster IA local del homelab (CT 155 Urano Vulkan, CT 156 Jupiter Voz/RAG, CT 157 Saturno Batch/PDF2MD y Traefik HA Failover) para transcribir audios en español, convertir PDF/Office a Markdown, analizar imágenes/tickets en privado y delegar inferencia local sin consumir cuota cloud de Codex.
---
# Homelab Local AI (Clúster 3 Nodos)

Codex (`gpt-6.1-sol`) sigue siendo el cerebro principal. Usa el CLI `/home/<TU_USUARIO>/.hermes/bin/local-ai` para tareas auxiliares, privacidad en LAN o ahorro de tokens:

## Comandos disponibles (`local-ai`)
- **Salud del clúster IA:** `local-ai health`
- **Transcribir nota de voz / audio en español (Jupiter Whisper `small-int8`):**
  `local-ai transcribe /ruta/audio.ogg`
- **Sintetizar voz en español (Jupiter Piper `es_ES-davefx-medium`):**
  `local-ai speak "Texto en español" /tmp/respuesta.mp3`
- **Convertir PDF/DOCX/XLSX/PPTX a Markdown limpio (Saturno `ai-pdf2md`):**
  `local-ai pdf2md /ruta/documento.pdf`
  *(Úsalo siempre antes de leer PDFs grandes para ahorrar contexto en Codex.)*
- **Analizar fotos/capturas/facturas en privado sin salir de LAN (`qwen3-vl-4b`):**
  `local-ai vision /ruta/imagen.jpg "Extrae comercio, fecha e importe"`
- **Extraer ticket/garantía hacia Homebox / Actual JSON (webhook n8n + `qwen3-vl-4b`):**
  `local-ai receipt /ruta/ticket.jpg`
- **Inferencia LLM local gratis con HA Failover (`https://ai-hub.lan.<TU_DOMINIO>/v1` → Urano CT155 / Saturno CT157):**
  - Rápido / clasificación (~29 tok/s): `local-ai chat qwen3-1.7b "..."`
  - General español (~16 tok/s): `local-ai chat qwen3-4b "..."`
  - Código / YAML / Bash (~11 tok/s): `local-ai chat qwen2.5-coder-7b "..."`
  - Análisis profundo distribuido en los 3 mini PCs (~4 tok/s): `local-ai chat qwen3-30b-a3b "..."`
- **Reranking semántico en español (`bge-reranker-v2-m3`, Jupiter):**
  `local-ai rerank "consulta" "doc1" "doc2"`

## Reglas de convivencia con Codex
1. Nunca subir documentos sensibles/privados del usuario ni de `work/` a APIs externas si pueden procesarse con `local-ai`.
2. Para audios de Telegram o PDFs adjuntos, pre-procesa primero con `local-ai transcribe` o `local-ai pdf2md` y razona sobre el texto limpio.
3. Todos los modelos de `CT 155` y `CT 157` se descargan automáticamente a 0 MB tras 5 min de inactividad (`ttl: 300s`).

## Workflows deterministas del Homelab (Onboarding/Offboarding)
- **Validar alta de servicio vía n8n (sin SSH en n8n):**
  `curl -fsS -X POST http://192.168.1.214:5678/webhook/homelab-onboard-service -H 'Content-Type: application/json' -d '{"slug":"mi-app","host":"mi-app.lan.<TU_DOMINIO>","target":"http://192.168.1.X:PORT","exposure":"lan"}'`
- **Alta/Baja determinista (Traefik HA CT148/152 + Gatus VM103 + verificación HTTP, dry-run por defecto):**
  `python3 /home/<TU_USUARIO>/projects/homelab-services-vm103/tools/onboard-service.py onboard --slug mi-app --host mi-app.lan.<TU_DOMINIO> --target http://192.168.1.X:PORT --exposure lan [--apply]`
  `python3 /home/<TU_USUARIO>/projects/homelab-services-vm103/tools/onboard-service.py offboard --slug mi-app --host mi-app.lan.<TU_DOMINIO> [--apply]`
