#!/usr/bin/env python3
"""Declarative, idempotent Traefik dynamic.yaml middleware hardening (Phase 2).
- Ensures every router has security-headers (fixes traefik-dashboard gap)
- Prepends lan-only to all admin/management/internal consoles
- Places rate-limit right after lan-only (before authentik-sso) on login/auth-facing routers
- Writes atomically (temp file + fsync + os.replace) with width=1000
"""
import os
import pathlib
import sys
import tempfile
import yaml

LAN_ONLY_ROUTERS = {
    'pve-jupiter', 'pve-saturno', 'pve-urano', 'truenas', 'pbs',
    'technitium-dns', 'traefik-dashboard', 'term', 'code-server',
    'uptime-kuma', 'hermes', 'homelab-ops-arcane', 'homelab-ops-beszel',
    'homelab-ops-healthchecks', 'homelab-ops-logs', 'homelab-ops-netalertx',
    'homelab-ops-scrutiny', 'homelab-ops-paperless-ai',
    'homelab-monitoring-grafana', 'syncthing', 'defectdojo', 'defectdojo-api',
    'dtrack', 'dtrack-api', 'qbittorrent', 'sonarr', 'radarr', 'bazarr',
    'lidarr', 'prowlarr', 'homelab-apps-jackett', 'aria2-canonical',
    'aria2-lan', 'n8n',
}

RATE_LIMIT_ROUTERS = {
    'authentik-auth', 'vaultwarden', 'vaultwarden-vault', 'forgejo', 'immich',
    'homeassistant', 'haos', 'hermes', 'nextcloud', 'openwebui', 'openwebui-ai',
    'openwebui-chat', 'paperless', 'actual-budget', 'homebox', 'jellyfin',
    'jellyseerr', 'mealie', 'homelab-apps-kavita', 'homelab-ops-wallos',
    'homelab-ops-arcane', 'homelab-ops-beszel', 'homelab-ops-healthchecks',
    'obsidian',
}


def atomic_write(path: pathlib.Path, content: str) -> None:
    mode = path.stat().st_mode & 0o777
    fd, tmp_name = tempfile.mkstemp(prefix='.dynamic.', suffix='.tmp', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def harden(path: pathlib.Path, dry_run: bool = False) -> dict:
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    routers = data.get('http', {}).get('routers', {})
    mws_defined = set((data.get('http', {}).get('middlewares') or {}).keys())
    for req in ('lan-only', 'security-headers', 'rate-limit'):
        if req not in mws_defined:
            raise ValueError(f'Required middleware missing in dynamic.yaml: {req}')

    missing = (LAN_ONLY_ROUTERS | RATE_LIMIT_ROUTERS) - set(routers)
    if missing:
        raise ValueError(f'Unknown routers in dynamic.yaml: {sorted(missing)}')

    changes = {}
    for name, cfg in sorted(routers.items()):
        if not isinstance(cfg, dict):
            continue
        cur = list(cfg.get('middlewares') or [])
        new = list(cur)

        if name in LAN_ONLY_ROUTERS and 'lan-only' not in new and 'lan-only@file' not in new:
            new.insert(0, 'lan-only')

        if name in RATE_LIMIT_ROUTERS and 'rate-limit' not in new and 'rate-limit@file' not in new:
            idx = 1 if (new and new[0] in ('lan-only', 'lan-only@file')) else 0
            new.insert(idx, 'rate-limit')

        if 'security-headers' not in new and 'security-headers@file' not in new:
            new.append('security-headers')

        if new != cur:
            changes[name] = {'before': cur, 'after': new}
            cfg['middlewares'] = new

    if changes and not dry_run:
        atomic_write(path, yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000))
    return changes


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--dry-run']
    dry = '--dry-run' in sys.argv[1:]
    target = pathlib.Path(args[0] if args else '/opt/traefik/dynamic.yaml')
    updated = harden(target, dry_run=dry)
    print(f'HARDENED ({("DRY-RUN" if dry else "APPLIED")}): {len(updated)} routers')
    for k, v in updated.items():
        print(f'  {k}: {v["before"]} -> {v["after"]}')
