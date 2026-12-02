---
name: homelab-pikvm
description: Ver la pantalla física y controlar teclado, ratón y el switch HDMI de 4 puertos del homelab out-of-band mediante el PiKVM (192.168.1.143) con TLS estricto y análisis visual local privado. Usar cuando una máquina no tenga SSH, esté en BIOS/GRUB/consola física o el usuario pida ver u operar una pantalla vía PiKVM.
---
# Homelab PiKVM (Acceso Out-of-Band y Control Visual)

Usa el CLI `/home/<TU_USUARIO>/.hermes/bin/pikvm-ctl` (autenticado con usuario dedicado `hermes` y TLS pineado directo a `https://192.168.1.143`, independiente de Traefik).

## Comandos de solo lectura (siempre seguros)
- **Estado y resolución actual:** `pikvm-ctl info`
- **Captura de pantalla:** `pikvm-ctl snapshot /tmp/pikvm.jpg`
- **Captura + OCR integrado (Tesseract en PiKVM):** `pikvm-ctl snapshot /tmp/pikvm.jpg --ocr`
- **Captura + visión privada en LAN (`qwen3-vl-4b` vía `local-ai`):**
  `pikvm-ctl snapshot /tmp/pikvm.jpg --vision "Describe exactamente lo que aparece en pantalla y la posición aproximada (0-1000) de los elementos clicables"`
- **Listar puertos del switch HDMI:** `pikvm-ctl gpio-list`

## Comandos de control (requieren `--apply`; sin él ejecutan `--dry-run`)
- **Cambiar de máquina en el switch HDMI (1–4):** `pikvm-ctl switch 1 --apply`
- **Escribir texto (opcional `--enter`, `--slow`):** `pikvm-ctl type "ls -la" --enter --apply`
- **Enviar tecla / atajo:**
  - `pikvm-ctl key Enter --apply`
  - `pikvm-ctl key F2 --apply`
  - `pikvm-ctl key Delete --mods ctrl,alt --apply`
- **Mover ratón / clic (coordenadas normalizadas `0..1000` en X e Y):**
  - `pikvm-ctl mouse-move 500 500 --apply`
  - `pikvm-ctl mouse-click 500 500 --button left --apply`
  - `pikvm-ctl scroll -3 --apply`

## Reglas obligatorias de operación segura
1. **Observar → Actuar → Verificar:** haz siempre `pikvm-ctl snapshot` (con `--ocr` o `--vision`) **antes** de pulsar nada y **después** de cada paso para confirmar que estás en la máquina y ventana correctas.
2. **Confirmación obligatoria de <TU_USUARIO>** antes de ejecutar acciones con impacto: `Ctrl+Alt+Del`, reinicios/apagados, cambios en BIOS/UEFI, particionado/formateo, comandos destructivos (`rm`, `mkfs`, `dd`) o escribir contraseñas.
3. **Privacidad:** analiza siempre las capturas con `--ocr` o `--vision` (`local-ai`, 100% LAN) o tu propio lector local; nunca subas capturas con datos sensibles a servicios externos.
