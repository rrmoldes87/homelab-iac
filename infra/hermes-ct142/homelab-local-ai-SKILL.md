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

## Workflows deterministas del Homelab (CLIs en CT 142 + webhooks validadores en n8n `CT 124`)
Todos los CLIs ejecutan `--dry-run` seguro por defecto y requieren `--apply` para cambios en vivo; n8n valida especificaciones sin almacenar claves SSH ni secretos:
- **Alta/Baja de servicio (Traefik HA + Gatus):**
  `python3 /home/<TU_USUARIO>/projects/homelab-services-vm103/tools/onboard-service.py onboard|offboard ... [--apply]`
  Webhook: `POST http://192.168.1.214:5678/webhook/homelab-onboard-service`
- **Mantenimiento seguro TrueNAS/NFS sin D-state (`status` / `prepare-shutdown` / `recover`):**
  `python3 /home/<TU_USUARIO>/projects/homelab-services-vm103/tools/nfs-safe-maint.py status|prepare-shutdown|recover [--apply]`
  Webhook: `POST http://192.168.1.214:5678/webhook/homelab-nfs-maint`
- **Actualización Docker Compose con backup y rollback automático:**
  `python3 /home/<TU_USUARIO>/projects/homelab-services-vm103/tools/safe-stack-update.py --stack <stack> [--service <svc>] [--health-url <url>] [--apply]`
  Webhook: `POST http://192.168.1.214:5678/webhook/homelab-stack-update`
- **Detector de deriva IaC (PBS, startup order, Traefik HA/CrowdSec, kernels, failed/D-state — semanal domingo 07:00):**
  `python3 /home/<TU_USUARIO>/projects/homelab-services-vm103/tools/homelab-drift-check.py [--notify]`
- **Auditoría e higiene de discos, thin-pools, snapshots >14d y Docker (semanal domingo 07:15):**
  `python3 /home/<TU_USUARIO>/projects/homelab-services-vm103/tools/disk-hygiene.py [--apply-docker-prune] [--apply-snapshot-prune] [--notify]`
  Webhook auditoría: `POST http://192.168.1.214:5678/webhook/homelab-ops-audit`
- **Alta/Baja OIDC en Authentik (`CT 147`):**
  `python3 /home/<TU_USUARIO>/projects/homelab-services-vm103/tools/authentik-oidc-onboard.py list|onboard|offboard ... [--apply]`
  Webhook: `POST http://192.168.1.214:5678/webhook/homelab-authentik-oidc`
