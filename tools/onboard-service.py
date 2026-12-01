#!/usr/bin/env python3
"""Deterministic Homelab Service Onboarding & Offboarding CLI (Traefik HA CT148/152 + Gatus VM103 + Verification + ntfy)."""
import argparse
import base64
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request

SLUG_RX = re.compile(r"^[a-z0-9][a-z0-9-]{1,31}$")
HOST_RX = re.compile(r"^[a-z0-9][a-z0-9-]*(\.lan)?\.<TU_USUARIO_GIT>\.com$")
TARGET_RX = re.compile(r"^https?://192\.168\.1\.\d{1,3}:\d{2,5}$")
SSH_KEY = "/home/<TU_USUARIO>/.ssh/proxmox_homelab_ed25519"
NTFY_URL = "http://192.168.1.92:18080/homelab-alerts"


def ssh_run(host: str, cmd: str) -> str:
    return subprocess.check_output(
        ["ssh", "-i", SSH_KEY, "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", f"root@{host}", cmd],
        text=True,
    )


def http_check(url: str) -> int:
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def notify_ntfy(title: str, body: str) -> None:
    import os
    headers = {"Title": title, "Priority": "2", "Tags": "white_check_mark,gear"}
    token = os.environ.get("NTFY_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(NTFY_URL, data=body.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read()
    except Exception as e:
        print(f"WARN: ntfy notification skipped ({e})", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic Homelab Service Onboard/Offboard")
    ap.add_argument("action", choices=["onboard", "offboard"])
    ap.add_argument("--slug", required=True, help="Short identifier, e.g. my-app")
    ap.add_argument("--host", required=True, help="FQDN, e.g. myapp.lan.<TU_DOMINIO>")
    ap.add_argument("--target", default="", help="Backend URL http://192.168.1.X:PORT (required for onboard)")
    ap.add_argument("--exposure", choices=["lan", "sso", "public"], default="lan")
    ap.add_argument("--gatus-name", default="")
    ap.add_argument("--gatus-group", default="Productividad & IA")
    ap.add_argument("--apply", action="store_true", help="Apply live (default is safe --dry-run)")
    args = ap.parse_args()

    if not SLUG_RX.match(args.slug):
        sys.exit("ERROR: invalid --slug (expected ^[a-z0-9][a-z0-9-]{1,31}$)")
    if not HOST_RX.match(args.host):
        sys.exit("ERROR: invalid --host (expected *.<TU_DOMINIO> or *.lan.<TU_DOMINIO>)")
    if args.action == "onboard" and not TARGET_RX.match(args.target):
        sys.exit("ERROR: invalid --target (expected http(s)://192.168.1.X:PORT)")

    router_name = f"homelab-{args.slug}"
    gatus_name = args.gatus_name or args.slug.replace("-", " ").title()
    mw_map = {
        "lan": ["homelab-linkding-internal", "security-headers"],
        "sso": ["authentik-forwardauth", "security-headers"],
        "public": ["security-headers"],
    }

    plan = {
        "action": args.action,
        "dry_run": not args.apply,
        "router_name": router_name,
        "host": args.host,
        "target": args.target,
        "middlewares": mw_map[args.exposure],
        "gatus_name": gatus_name,
        "gatus_group": args.gatus_group,
    }

    if args.action == "onboard":
        code = http_check(args.target)
        plan["preflight_target_http"] = code
        if code >= 500:
            print(json.dumps(plan, indent=2, ensure_ascii=False))
            sys.exit(f"ABORT: target {args.target} returned HTTP {code}")

    if not args.apply:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return 0

    # 1. Apply Traefik CT 148 dynamic.yaml
    tf_script = f"""
import shutil, yaml
p = "/opt/traefik/dynamic.yaml"
shutil.copy2(p, p + ".bak-onboard")
d = yaml.safe_load(open(p, encoding="utf-8"))
routers = d.setdefault("http", {{}}).setdefault("routers", {{}})
services = d.setdefault("http", {{}}).setdefault("services", {{}})
if {args.action!r} == "onboard":
    routers[{router_name!r}] = {{
        "entryPoints": ["websecure"],
        "rule": "Host(`{args.host}`)",
        "service": {router_name!r},
        "middlewares": {mw_map[args.exposure]!r},
        "tls": {{}},
    }}
    services[{router_name!r}] = {{
        "loadBalancer": {{"servers": [{{"url": {args.target!r}}}]}}
    }}
else:
    routers.pop({router_name!r}, None)
    services.pop({router_name!r}, None)
yaml.safe_dump(d, open(p, "w", encoding="utf-8"), sort_keys=False, allow_unicode=True)
print("TRAEFIK_OK")
"""
    b64_tf = base64.b64encode(tf_script.encode()).decode()
    ssh_run("192.168.1.221", f"pct exec 148 -- bash -c 'echo {b64_tf} | base64 -d | python3'")

    # 2. Sync Traefik backup CT 152 on Jupiter
    ssh_run("192.168.1.200", "systemctl start sync-traefik-backup.service")

    # 3. Apply Gatus on VM 103
    gt_script = f"""
import shutil, yaml
p = "/etc/homelab-gatus/config.private.yaml"
shutil.copy2(p, p + ".bak-onboard")
d = yaml.safe_load(open(p, encoding="utf-8"))
eps = [e for e in d.get("endpoints", []) if e.get("name") != {gatus_name!r}]
if {args.action!r} == "onboard":
    eps.append({{
        "name": {gatus_name!r},
        "group": {args.gatus_group!r},
        "url": "https://{args.host}/",
        "interval": "60s",
        "conditions": ["[STATUS] < 500"],
    }})
d["endpoints"] = eps
yaml.safe_dump(d, open(p, "w", encoding="utf-8"), sort_keys=False, allow_unicode=True)
print("GATUS_OK")
"""
    b64_gt = base64.b64encode(gt_script.encode()).decode()
    ssh_run("192.168.1.221", f"qm guest exec 103 -- bash -c 'echo {b64_gt} | base64 -d | python3 && docker restart homelab-gatus-web-1 >/dev/null'")

    if args.action == "onboard":
        plan["live_https_status"] = http_check(f"https://{args.host}/")
    notify_ntfy(f"Homelab {args.action.title()}: {args.slug}", json.dumps(plan, indent=2, ensure_ascii=False))
    print(json.dumps(plan, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
