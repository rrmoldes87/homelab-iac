#!/usr/bin/env python3
"""Deterministic Homelab IaC Drift & Parity Checker (Read-Only, ntfy alert ONLY on drift)."""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request

SSH_KEY = "/home/<TU_USUARIO>/.ssh/proxmox_homelab_ed25519"
HOSTS = {
    "jupiter": "192.168.1.200",
    "saturno": "192.168.1.210",
    "urano": "192.168.1.221",
}
NTFY_URL = "http://192.168.1.92:18080/homelab-alerts"
# Guests intentionally excluded from PBS main job backup-c3a4a7f3-a451:
# 108 (TrueNAS itself), 113 (PBS itself - backed up by backup-7cd6855a-f39e), 149 (isolated stopped recovery CT)
PBS_EXCLUDED_VMIDS = {108, 113, 149}
STARTUP_EXCLUDED_VMIDS = {149, 150}


def ssh_run(host: str, cmd: str, timeout: int = 25) -> str:
    r = subprocess.run(
        [
            "ssh", "-i", SSH_KEY, "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
            f"root@{HOSTS[host]}", cmd,
        ],
        capture_output=True, text=True, timeout=timeout,
    )
    if r.returncode != 0:
        raise RuntimeError(f"[{host}] rc={r.returncode}: {(r.stderr or r.stdout).strip()[:160]}")
    return r.stdout.strip()


def notify_ntfy(title: str, body: str, priority: str = "3") -> None:
    token = os.environ.get("NTFY_TOKEN", "").strip()
    if not token and os.path.exists("/root/.config/homelab-github-sync/ntfy.env"):
        try:
            for line in open("/root/.config/homelab-github-sync/ntfy.env", encoding="utf-8"):
                if line.strip().startswith("NTFY_TOKEN="):
                    token = line.split("=", 1)[1].strip().strip("\"'")
        except OSError:
            pass
    headers = {"Title": title, "Priority": priority, "Tags": "warning,mag"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(NTFY_URL, data=body.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            r.read()
    except Exception as e:
        print(f"WARN: ntfy skipped ({e})", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(description="Homelab IaC Drift & Parity Checker")
    ap.add_argument("--notify", action="store_true", help="Send ntfy alert if drift detected")
    ap.add_argument("--always-notify", action="store_true", help="Send ntfy even when clean")
    args = ap.parse_args()

    drifts = []
    report = {}

    # 1. Cluster inventory: running guests vs startup order & PBS coverage
    resources = json.loads(ssh_run("urano", "pvesh get /cluster/resources --type vm --output-format json"))
    running_guests = sorted(
        [(int(x["vmid"]), x["node"], x["type"], x.get("name", "")) for x in resources if x.get("status") == "running"]
    )
    jobs_cfg = ssh_run("urano", "cat /etc/pve/jobs.cfg")
    m = re.search(r"vzdump:\s*backup-c3a4a7f3-a451.*?\n\tvmid\s+([0-9,]+)", jobs_cfg, re.S)
    pbs_vmids = {int(v) for v in m.group(1).split(",")} if m else set()

    missing_pbs = []
    missing_startup = []
    startup_raw = ssh_run("urano", "grep -l '^startup:' /etc/pve/nodes/*/lxc/*.conf /etc/pve/nodes/*/qemu-server/*.conf 2>/dev/null || true")
    has_startup = {int(re.search(r"/(\d+)\.conf$", line).group(1)) for line in startup_raw.splitlines() if re.search(r"/(\d+)\.conf$", line)}
    for vmid, node, kind, name in running_guests:
        if vmid not in PBS_EXCLUDED_VMIDS and vmid not in pbs_vmids:
            missing_pbs.append(f"{vmid}({name}@{node})")
        if vmid not in STARTUP_EXCLUDED_VMIDS and vmid not in has_startup:
            missing_startup.append(f"{vmid}({name}@{node})")

    if missing_pbs:
        drifts.append(f"Guests activos sin PBS backup-c3a4a7f3-a451: {', '.join(missing_pbs)}")
    if missing_startup:
        drifts.append(f"Guests activos sin startup order: {', '.join(missing_startup)}")
    report["inventory"] = {
        "running_count": len(running_guests),
        "pbs_covered_count": len(pbs_vmids),
        "missing_pbs": missing_pbs,
        "missing_startup": missing_startup,
    }

    # 2. Traefik HA + CrowdSec parity (CT 148 vs CT 152)
    ov148 = json.loads(ssh_run("urano", "pct exec 148 -- curl -sf http://127.0.0.1:8080/api/overview"))
    ov152 = json.loads(ssh_run("jupiter", "pct exec 152 -- curl -sf http://127.0.0.1:8080/api/overview"))
    mw148 = json.loads(ssh_run("urano", "pct exec 148 -- curl -sf http://127.0.0.1:8080/api/http/middlewares/crowdsec-bouncer@file"))
    mw152 = json.loads(ssh_run("jupiter", "pct exec 152 -- curl -sf http://127.0.0.1:8080/api/http/middlewares/crowdsec-bouncer@file"))
    ka148 = ssh_run("urano", "pct exec 148 -- systemctl is-active keepalived")
    ka152 = ssh_run("jupiter", "pct exec 152 -- systemctl is-active keepalived")
    cs_ok = "running" in ssh_run("urano", "pct exec 148 -- docker inspect -f '{{.State.Status}}' traefik-crowdsec")

    r148 = ov148["http"]["routers"]["total"]
    r152 = ov152["http"]["routers"]["total"]
    e148 = ov148["http"]["routers"]["errors"] + ov148["http"]["services"]["errors"]
    e152 = ov152["http"]["routers"]["errors"] + ov152["http"]["services"]["errors"]
    report["traefik_ha"] = {
        "ct148_routers": r148, "ct152_routers": r152,
        "ct148_errors": e148, "ct152_errors": e152,
        "crowdsec_mw": [mw148.get("status"), mw152.get("status")],
        "crowdsec_container_running": cs_ok,
        "keepalived": [ka148, ka152],
    }
    if r148 != r152 or e148 > 0 or e152 > 0 or mw148.get("status") != "enabled" or mw152.get("status") != "enabled" or not cs_ok or ka148 != "active" or ka152 != "active":
        drifts.append(f"Traefik HA/CrowdSec drift: routers={r148}/{r152}, err={e148}/{e152}, cs={cs_ok}, ka={ka148}/{ka152}")

    # 3. Hosts kernel parity, systemd failed units, and D-state processes
    kernels = {}
    failed_hosts = {}
    dstate_hosts = {}
    for h in ("jupiter", "saturno", "urano"):
        kernels[h] = ssh_run(h, "uname -r")
        f_out = ssh_run(h, "systemctl --failed --no-legend --plain | awk '{print $1}'")
        failed = [x for x in f_out.splitlines() if x.strip()]
        if failed:
            failed_hosts[h] = failed
            drifts.append(f"Unidades failed en {h}: {', '.join(failed)}")
        d_out = ssh_run(h, "ps -eo pid,stat,comm --no-headers | awk '$2 ~ /D/'")
        dstate = [x for x in d_out.splitlines() if x.strip()]
        dstate_hosts[h] = len(dstate)
        if dstate:
            drifts.append(f"Procesos D-state en {h}: {len(dstate)}")

    if len(set(kernels.values())) > 1:
        drifts.append(f"Desalineación de kernel en clúster: {kernels}")

    report["hosts"] = {"kernels": kernels, "failed_units": failed_hosts, "d_state": dstate_hosts}
    report["ok"] = (len(drifts) == 0)
    report["drifts"] = drifts

    if drifts and (args.notify or args.always_notify):
        notify_ntfy("Homelab Drift Detectado", "\n".join(f"- {d}" for d in drifts), priority="3")
    elif not drifts and args.always_notify:
        notify_ntfy("Homelab Drift Check OK", f"0 desvíos ({len(running_guests)} guests, Traefik HA {r148}/{r152}, 0 failed, 0 D-state).", priority="2")

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if not drifts else 1


if __name__ == "__main__":
    sys.exit(main())
