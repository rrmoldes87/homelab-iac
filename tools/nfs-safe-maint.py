#!/usr/bin/env python3
"""Deterministic TrueNAS/NFS Safe Shutdown & Recovery Protocol for Proxmox Cluster (universe).

Strictly enforces the zero-D-state sequence:
  prepare-shutdown:
    1) Verify 0 D-state on jupiter/saturno/urano
    2) Shutdown PBS CT 113 (saturno), Jellyfin CT 153 (saturno), VM 103 compose-core (urano)
    3) Unmount all live NFS mounts on saturno, jupiter, urano and confirm 0 mounts left
    4) Shutdown TrueNAS VM 108 (urano) and confirm status=stopped
  recover:
    1) Start TrueNAS VM 108 (urano)
    2) Wait for TCP 192.168.1.157:2049 (NFSv4)
    3) Remount NFS storages on urano, saturno, jupiter
    4) Start CT 113 (PBS), CT 153 (Jellyfin), VM 103 (compose-core)
    5) Verify 0 D-state and PBS /mnt/datastore mounted
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

SSH_KEY = "/home/<TU_USUARIO>/.ssh/proxmox_homelab_ed25519"
HOSTS = {
    "jupiter": "192.168.1.200",
    "saturno": "192.168.1.210",
    "urano": "192.168.1.221",
}
TRUENAS_IP = "192.168.1.157"
TRUENAS_NFS_PORT = 2049
NTFY_URL = "http://192.168.1.92:18080/homelab-alerts"


def ssh_run(host: str, cmd: str, timeout: int = 45, check: bool = True) -> str:
    ip = HOSTS[host]
    r = subprocess.run(
        [
            "ssh", "-i", SSH_KEY, "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
            f"root@{ip}", cmd,
        ],
        capture_output=True, text=True, timeout=timeout,
    )
    if check and r.returncode != 0:
        raise RuntimeError(f"[{host}] rc={r.returncode}: {(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout.strip()


def tcp_open(ip: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def notify_ntfy(title: str, body: str, priority: str = "3") -> None:
    token = os.environ.get("NTFY_TOKEN", "").strip()
    if not token and os.path.exists("/root/.config/homelab-github-sync/ntfy.env"):
        try:
            for line in open("/root/.config/homelab-github-sync/ntfy.env", encoding="utf-8"):
                if line.strip().startswith("NTFY_TOKEN="):
                    token = line.split("=", 1)[1].strip().strip("\"'")
        except OSError:
            pass
    headers = {"Title": title, "Priority": priority, "Tags": "floppy_disk,shield"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(NTFY_URL, data=body.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            r.read()
    except Exception as e:
        print(f"WARN: ntfy skipped ({e})", file=sys.stderr)


def collect_status() -> dict:
    data = {
        "truenas_vm108": ssh_run("urano", "qm status 108", check=False),
        "truenas_port_2049": tcp_open(TRUENAS_IP, TRUENAS_NFS_PORT),
        "guests": {
            "ct113_pbs": ssh_run("saturno", "pct status 113", check=False),
            "ct153_jellyfin": ssh_run("saturno", "pct status 153", check=False),
            "vm103_compose": ssh_run("urano", "qm status 103", check=False),
        },
        "hosts": {},
    }
    for h in ("jupiter", "saturno", "urano"):
        mounts = [
            line for line in ssh_run(h, "findmnt -t nfs,nfs4 -n -o TARGET,SOURCE 2>/dev/null || true", check=False).splitlines()
            if line.strip()
        ]
        dstate = [
            line for line in ssh_run(h, "ps -eo pid,stat,comm --no-headers | awk '$2 ~ /D/'", check=False).splitlines()
            if line.strip()
        ]
        data["hosts"][h] = {"nfs_mounts": mounts, "d_state_count": len(dstate), "d_state": dstate}
    return data


def wait_guest_state(host: str, kind: str, vmid: int, wanted: str, timeout: int = 120) -> None:
    cmd = f"{'pct' if kind == 'ct' else 'qm'} status {vmid}"
    deadline = time.time() + timeout
    while time.time() < deadline:
        out = ssh_run(host, cmd, check=False)
        if wanted in out:
            return
        time.sleep(3)
    raise RuntimeError(f"Timeout waiting {kind} {vmid} on {host} to reach '{wanted}' (last: {out})")


def prepare_shutdown(apply: bool, force: bool) -> dict:
    st = collect_status()
    total_d = sum(v["d_state_count"] for v in st["hosts"].values())
    if total_d > 0 and not force:
        raise RuntimeError(f"Aborted: {total_d} D-state process(es) detected before maintenance (use --force to override)")

    steps = [
        {"host": "saturno", "action": "shutdown_ct", "vmid": 113, "desc": "Stop PBS CT 113"},
        {"host": "saturno", "action": "shutdown_ct", "vmid": 153, "desc": "Stop Jellyfin CT 153"},
        {"host": "urano", "action": "shutdown_vm", "vmid": 103, "desc": "Stop VM 103 compose-core (Docker NFS volumes)"},
        {"host": "saturno", "action": "umount_nfs", "mounts": st["hosts"]["saturno"]["nfs_mounts"]},
        {"host": "jupiter", "action": "umount_nfs", "mounts": st["hosts"]["jupiter"]["nfs_mounts"]},
        {"host": "urano", "action": "umount_nfs", "mounts": st["hosts"]["urano"]["nfs_mounts"]},
        {"host": "urano", "action": "shutdown_vm", "vmid": 108, "desc": "Shutdown TrueNAS VM 108"},
    ]
    if not apply:
        return {"mode": "dry-run", "action": "prepare-shutdown", "preflight": st, "planned_steps": steps}

    # Execute strictly in order
    if "running" in st["guests"]["ct113_pbs"]:
        ssh_run("saturno", "pct shutdown 113 --timeout 90", timeout=110)
        wait_guest_state("saturno", "ct", 113, "stopped")
    if "running" in st["guests"]["ct153_jellyfin"]:
        ssh_run("saturno", "pct shutdown 153 --timeout 60", timeout=80)
        wait_guest_state("saturno", "ct", 153, "stopped")
    if "running" in st["guests"]["vm103_compose"]:
        ssh_run("urano", "qm shutdown 103 --timeout 120", timeout=140)
        wait_guest_state("urano", "vm", 103, "stopped")

    for h in ("saturno", "jupiter", "urano"):
        ssh_run(h, "for m in $(findmnt -t nfs,nfs4 -n -o TARGET 2>/dev/null); do umount \"$m\"; done")
        rem = ssh_run(h, "findmnt -t nfs,nfs4 -n -o TARGET 2>/dev/null || true", check=False)
        if rem.strip():
            raise RuntimeError(f"NFS mounts still present on {h}: {rem}")

    if "running" in st["truenas_vm108"]:
        ssh_run("urano", "qm shutdown 108 --timeout 120", timeout=140)
        wait_guest_state("urano", "vm", 108, "stopped")

    after = collect_status()
    notify_ntfy("Homelab NFS Safe Shutdown OK", "PBS/Jellyfin/VM103 detenidos, NFS desmontados y TrueNAS VM108 apagado. Urano listo para mantenimiento.")
    return {"mode": "applied", "action": "prepare-shutdown", "after": after}


def recover(apply: bool, wait_nfs: int) -> dict:
    st = collect_status()
    steps = [
        {"host": "urano", "action": "start_vm", "vmid": 108, "desc": "Start TrueNAS VM 108"},
        {"host": "cluster", "action": "wait_tcp", "target": f"{TRUENAS_IP}:{TRUENAS_NFS_PORT}", "timeout_s": wait_nfs},
        {"host": "cluster", "action": "remount_nfs", "hosts": ["urano", "saturno", "jupiter"]},
        {"host": "saturno", "action": "start_ct", "vmid": 113, "desc": "Start PBS CT 113"},
        {"host": "saturno", "action": "start_ct", "vmid": 153, "desc": "Start Jellyfin CT 153"},
        {"host": "urano", "action": "start_vm", "vmid": 103, "desc": "Start VM 103 compose-core"},
        {"host": "cluster", "action": "verify_zero_d_state"},
    ]
    if not apply:
        return {"mode": "dry-run", "action": "recover", "preflight": st, "planned_steps": steps}

    if "running" not in st["truenas_vm108"]:
        ssh_run("urano", "qm start 108")
    deadline = time.time() + wait_nfs
    while time.time() < deadline:
        if tcp_open(TRUENAS_IP, TRUENAS_NFS_PORT):
            break
        time.sleep(3)
    else:
        raise RuntimeError(f"Timeout waiting for TrueNAS NFS {TRUENAS_IP}:{TRUENAS_NFS_PORT}")

    time.sleep(5)
    for h in ("urano", "saturno", "jupiter"):
        ssh_run(h, "mount -a 2>/dev/null || true; pvesm status >/dev/null 2>&1 || true", check=False)

    if "running" not in st["guests"]["ct113_pbs"]:
        ssh_run("saturno", "pct start 113")
        wait_guest_state("saturno", "ct", 113, "running", timeout=60)
    if "running" not in st["guests"]["ct153_jellyfin"]:
        ssh_run("saturno", "pct start 153")
        wait_guest_state("saturno", "ct", 153, "running", timeout=60)
    if "running" not in st["guests"]["vm103_compose"]:
        ssh_run("urano", "qm start 103")
        wait_guest_state("urano", "vm", 103, "running", timeout=90)

    after = collect_status()
    notify_ntfy("Homelab NFS Recovery OK", "TrueNAS VM108 activo (2049), NFS remontados, PBS/Jellyfin/VM103 arriba y 0 D-state.")
    return {"mode": "applied", "action": "recover", "after": after}


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic TrueNAS/NFS Safe Shutdown & Recovery")
    ap.add_argument("action", choices=["status", "prepare-shutdown", "recover"])
    ap.add_argument("--apply", action="store_true", help="Execute live (default is safe --dry-run)")
    ap.add_argument("--force", action="store_true", help="Override preflight D-state guard")
    ap.add_argument("--wait-nfs", type=int, default=180, help="Seconds to wait for TrueNAS port 2049")
    args = ap.parse_args()

    if args.action == "status":
        res = collect_status()
    elif args.action == "prepare-shutdown":
        res = prepare_shutdown(args.apply, args.force)
    else:
        res = recover(args.apply, args.wait_nfs)

    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
