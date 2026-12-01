#!/usr/bin/env python3
"""Deterministic Docker Compose Stack Updater with Pre-Backup, Health Verification & Automatic Rollback."""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

SSH_KEY = "/home/<TU_USUARIO>/.ssh/proxmox_homelab_ed25519"
NTFY_URL = "http://192.168.1.92:18080/homelab-alerts"
SVC_RX = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")

STACKS = {
    "homelab-ops": {"host": "192.168.1.210", "kind": "ct", "vmid": 151, "dir": "/opt/homelab-ops", "file": "compose.yaml"},
    "homelab-apps": {"host": "192.168.1.200", "kind": "ct", "vmid": 154, "dir": "/opt/homelab-apps", "file": "compose.yaml"},
    "ai-llm-hub": {"host": "192.168.1.221", "kind": "ct", "vmid": 155, "dir": "/opt/ai-llm-hub", "file": "compose.yaml"},
    "ai-voice-rag": {"host": "192.168.1.200", "kind": "ct", "vmid": 156, "dir": "/opt/ai-voice-rag", "file": "compose.yaml"},
    "ai-batch-saturno": {"host": "192.168.1.210", "kind": "ct", "vmid": 157, "dir": "/opt/ai-batch-saturno", "file": "compose.yaml"},
    "traefik-crowdsec": {"host": "192.168.1.221", "kind": "ct", "vmid": 148, "dir": "/opt/crowdsec", "file": "compose.yaml"},
    "vm103-monitoring": {"host": "192.168.1.221", "kind": "vm", "vmid": 103, "dir": "/opt/homelab-monitoring", "file": "compose.json"},
    "vm103-core": {"host": "192.168.1.221", "kind": "vm", "vmid": 103, "dir": "/opt/migration/core", "file": "compose.yaml"},
}


def ssh_run(host_ip: str, cmd: str, timeout: int = 180) -> str:
    r = subprocess.run(
        [
            "ssh", "-i", SSH_KEY, "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
            f"root@{host_ip}", cmd,
        ],
        capture_output=True, text=True, timeout=timeout,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ssh {host_ip} rc={r.returncode}: {(r.stderr or r.stdout).strip()[:250]}")
    return r.stdout


def guest_exec(stack: dict, script: str, timeout: int = 180) -> str:
    b64 = base64.b64encode(script.encode("utf-8")).decode("ascii")
    if stack["kind"] == "ct":
        return ssh_run(stack["host"], f"pct exec {stack['vmid']} -- bash -c 'echo {b64} | base64 -d | bash'", timeout=timeout)
    raw = ssh_run(stack["host"], f"qm guest exec {stack['vmid']} -- bash -c 'echo {b64} | base64 -d | bash'", timeout=timeout)
    data = json.loads(raw)
    if data.get("exitcode", 1) != 0:
        raise RuntimeError(f"vm{stack['vmid']} rc={data.get('exitcode')}: {(data.get('err-data') or data.get('out-data',''))[:250]}")
    return data.get("out-data", "")


def http_check(url: str) -> int:
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0


def notify_ntfy(title: str, body: str, priority: str = "3") -> None:
    token = os.environ.get("NTFY_TOKEN", "").strip()
    if not token and os.path.exists("/root/.config/homelab-github-sync/ntfy.env"):
        try:
            for line in open("/root/.config/homelab-github-sync/ntfy.env", encoding="utf-8"):
                if line.strip().startswith("NTFY_TOKEN="):
                    token = line.split("=", 1)[1].strip().strip("\"'")
        except OSError:
            pass
    headers = {"Title": title, "Priority": priority, "Tags": "package,arrows_counterclockwise"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(NTFY_URL, data=body.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            r.read()
    except Exception as e:
        print(f"WARN: ntfy skipped ({e})", file=sys.stderr)


def inspect_stack(stack: dict, service: str) -> list:
    svc_arg = f" {service}" if service else ""
    script = f"""set -euo pipefail
cd {stack['dir']}
IDS=$(docker compose -f {stack['file']} ps -q{svc_arg})
if [ -z "$IDS" ]; then echo "[]"; exit 0; fi
docker inspect --format '{{{{json .}}}}' $IDS | python3 -c '
import json, sys
out = []
for line in sys.stdin:
    if not line.strip(): continue
    c = json.loads(line)
    st = c.get("State", {{}})
    out.append({{
        "name": c.get("Name", "").lstrip("/"),
        "image_name": c.get("Config", {{}}).get("Image", ""),
        "image_id": c.get("Image", ""),
        "status": st.get("Status", ""),
        "health": (st.get("Health") or {{}}).get("Status", "none"),
    }})
print(json.dumps(out))
'"""
    return json.loads(guest_exec(stack, script).strip() or "[]")


def main() -> int:
    ap = argparse.ArgumentParser(description="Safe Docker Compose Update with Health Check & Auto-Rollback")
    ap.add_argument("--list", action="store_true", help="List known homelab stacks")
    ap.add_argument("--stack", choices=sorted(STACKS.keys()), help="Target stack name")
    ap.add_argument("--service", default="", help="Optional single compose service name")
    ap.add_argument("--health-url", default="", help="Optional HTTP/HTTPS URL to validate (must return 200-399)")
    ap.add_argument("--wait", type=int, default=45, help="Seconds to wait for healthy state before rollback")
    ap.add_argument("--apply", action="store_true", help="Execute live update (default is safe --dry-run)")
    args = ap.parse_args()

    if args.list:
        print(json.dumps(STACKS, indent=2, ensure_ascii=False))
        return 0
    if not args.stack:
        ap.error("--stack is required unless --list is used")
    if args.service and not SVC_RX.match(args.service):
        ap.error(f"Invalid --service: {args.service}")

    stack = STACKS[args.stack]
    before = inspect_stack(stack, args.service)
    pre_http = http_check(args.health_url) if args.health_url else None

    plan = {
        "mode": "applied" if args.apply else "dry-run",
        "stack": args.stack,
        "service": args.service or "ALL",
        "target": f"{stack['kind']}{stack['vmid']}@{stack['host']}:{stack['dir']}/{stack['file']}",
        "before_containers": before,
        "pre_health_http": pre_http,
    }
    if not args.apply:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return 0

    svc_arg = f" {args.service}" if args.service else ""
    ts = time.strftime("%Y%m%d-%H%M%S")
    bak_path = f"/var/backups/homelab-stack-updates/{args.stack}-{ts}.bak"
    update_script = f"""set -euo pipefail
mkdir -p /var/backups/homelab-stack-updates
cp -a {stack['dir']}/{stack['file']} {bak_path}
cd {stack['dir']}
docker compose -f {stack['file']} pull{svc_arg}
docker compose -f {stack['file']} up -d{svc_arg}
"""
    guest_exec(stack, update_script, timeout=300)

    # Poll until healthy or timeout
    deadline = time.time() + args.wait
    healthy = False
    after = []
    post_http = None
    while time.time() < deadline:
        after = inspect_stack(stack, args.service)
        containers_ok = bool(after) and all(
            c["status"] == "running" and c["health"] in ("healthy", "none")
            for c in after
        )
        post_http = http_check(args.health_url) if args.health_url else 200
        http_ok = (200 <= post_http < 400)
        if containers_ok and http_ok:
            healthy = True
            break
        time.sleep(4)

    if healthy:
        plan["result"] = "UPDATED_OK"
        plan["backup_file"] = bak_path
        plan["after_containers"] = after
        plan["post_health_http"] = post_http if args.health_url else None
        notify_ntfy(f"Stack Updated OK: {args.stack}", f"Servicio: {args.service or 'ALL'}\nContenedores: {len(after)} running/healthy", priority="2")
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return 0

    # Automatic Rollback!
    retag_lines = []
    for c in before:
        if c.get("image_id") and c.get("image_name"):
            retag_lines.append(f"docker tag {c['image_id']} {c['image_name']}")
    rollback_script = f"""set -euo pipefail
cp -a {bak_path} {stack['dir']}/{stack['file']}
{chr(10).join(retag_lines)}
cd {stack['dir']}
docker compose -f {stack['file']} up -d --no-build --force-recreate{svc_arg}
"""
    guest_exec(stack, rollback_script, timeout=180)
    time.sleep(8)
    recovered = inspect_stack(stack, args.service)
    plan["result"] = "ROLLED_BACK"
    plan["failed_after"] = after
    plan["failed_http"] = post_http
    plan["recovered_containers"] = recovered
    notify_ntfy(f"ROLLBACK ejecutado: {args.stack}", f"Fallo de salud tras update ({args.service or 'ALL'}). Imagen previa restaurada.", priority="4")
    print(json.dumps(plan, indent=2, ensure_ascii=False))
    return 2


if __name__ == "__main__":
    sys.exit(main())
