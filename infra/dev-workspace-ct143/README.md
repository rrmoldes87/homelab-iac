# CT 143 (`dev-workspace`, saturno, 192.168.1.156)

Declarative reference for the Antigravity CLI remote workspace and Telegram bot bridge on `CT 143` (Debian 13, 4 vCPU, 4096 MiB RAM, 30 GB disk).

## Components
- **Antigravity CLI (`agy`):** `/usr/local/bin/agy` (`1.5.30`), authenticated under `/home/<TU_USUARIO>/.gemini`.
- **Telegram Bridge (`agy-telegram-bot.service`):** `/opt/agy-telegram-bot/bot.py` + `/etc/systemd/system/agy-telegram-bot.service` + `/etc/agy-telegram-bot.env` (`0600 root:root`, template `agy-telegram-bot.env.tmpl`).
- **Context & Skills:** `/home/<TU_USUARIO>/ObsidianVault` synced live via `syncthing@<TU_USUARIO>.service`; `/home/<TU_USUARIO>/GEMINI.md` and `/home/<TU_USUARIO>/.gemini/config/{AGENTS.md,GEMINI.md,SOUL.md,rules,hooks.json}` linked to the vault; 102 skills in `/home/<TU_USUARIO>/.agents/skills/`.
- **CLI Tools:** `rtk`, `rg` (`ripgrep`), `jq`, `gh`, `dig`, `nc`, `python3-yaml`.
- **Post-Quantum SSH:** dedicated `<TU_USUARIO>@dev-workspace-ct143` keys (`~/.ssh/id_mldsa44_ed25519` + `~/.ssh/id_ecdsa` P-384) distributed via `infra/proxmox-ssh-keys/sync-ct-ssh-keys.sh` with full homelab `~/.ssh/config`.
