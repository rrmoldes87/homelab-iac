# CT 143 (`dev-workspace`, saturno, 192.168.1.156)

Declarative reference for the Antigravity CLI remote workspace and Telegram bot bridge on `CT 143` (Debian 13, 4 vCPU, 4096 MiB RAM, 30 GB disk).

## Components
- **Antigravity CLI (`agy`):** `/usr/local/bin/agy` (`1.5.30`), authenticated under `/home/<TU_USUARIO>/.gemini`.
- **Headless Permissions (`agy-settings.json`):** deployed to `/home/<TU_USUARIO>/.gemini/antigravity-cli/settings.json` (`0600 <TU_USUARIO>:<TU_USUARIO>`) with `permissions.allow` for `ssh`, `scp`, `rsync`, `sftp`, `git`, `curl`, and `rtk` (keeping `command(rtk proxy)` in `permissions.ask`) so `agy --mode=auto` in headless print mode does not soft-deny unsandboxed SSH/SCP/homelab commands.
- **Telegram Bridge (`agy-telegram-bot.service`):** `/opt/agy-telegram-bot/bot.py` + `/etc/systemd/system/agy-telegram-bot.service` + `/etc/agy-telegram-bot.env` (`0600 root:root`, template `agy-telegram-bot.env.tmpl`). Supports `/mode [plan|accept-edits|auto|bypass]` (`bypass` is ephemeral in memory with 15 min TTL, disallowed in `AGY_DEFAULT_MODE`, and passes `--dangerously-skip-permissions`) and surfaces redacted `stderr`/`error` diagnostics (and combines partial responses with errors) instead of `(respuesta vacía)` on headless soft-denies. Defaults to `AGY_PRINT_TIMEOUT=0s` (no artificial turn timeout; `/cancel` remains available), retries transient Telegram `sendMessage` errors/429s with backoff, and queues incoming messages (up to 5) while a turn is running.
- **Context & Skills:** `/home/<TU_USUARIO>/ObsidianVault` synced live via `syncthing@<TU_USUARIO>.service`; `/home/<TU_USUARIO>/GEMINI.md` and `/home/<TU_USUARIO>/.gemini/config/{AGENTS.md,GEMINI.md,SOUL.md,rules,hooks.json}` linked to the vault; 102 skills in `/home/<TU_USUARIO>/.agents/skills/`.
- **CLI Tools:** `rtk`, `rg` (`ripgrep`), `jq`, `gh`, `dig`, `nc`, `python3-yaml`.
- **Post-Quantum SSH:** dedicated `<TU_USUARIO>@dev-workspace-ct143` keys (`~/.ssh/id_mldsa44_ed25519` + `~/.ssh/id_ecdsa` P-384) distributed via `infra/proxmox-ssh-keys/sync-ct-ssh-keys.sh` with full homelab `~/.ssh/config`.
