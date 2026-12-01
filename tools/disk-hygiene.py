#!/usr/bin/env python3
"""Deterministic Disk, Thin-Pool, Proxmox Snapshot & Docker Hygiene Auditor / Pruner."""
import argparse
import json
import os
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
DOCKER_TARGETS = [
    ("urano", "ct", 146, "immich"),
    ("urano", "ct", 147, "authentik"),
    ("urano", "ct", 148, "traefik-master"),
    ("saturno", "ct", 151, "homelab-ops"),
    ("jupiter", "ct", 152, "traefik-backup"),
    ("jupiter", "ct", 154, "homelab-apps"),
    ("urano", "ct", 155, "ai-llm-hub"),
    ("jupiter", "ct", 156, "ai-voice-rag"),
    ("saturno", "ct", 157, "ai-batch-saturno"),
]
PROTECTED_SNAP_PREFIXES = ("baseline", "keep", "gold")
NTFY_URL = "http://192.168.1.92:18080/homelab-alerts"


def ssh_run(host: str, cmd: str, timeout: int = 30, check: bool = True) -> str:
    r = subprocess.run(
        [
            "ssh", "-i", SSH_KEY, "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
            f"root@{HOSTS[host]}", cmd,
        ],
        capture_output=True, text=True, timeout=timeout,
    )
    if check and r.returncode != 0:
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
    headers = {"Title": title, "Priority": priority, "Tags": "broom,floppy_disk"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(NTFY_URL, data=body.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            r.read()
    except Exception as e:
        print(f"WARN: ntfy skipped ({e})", file=sys.stderr)


def parse_size_gb(s: str) -> float:
    s = s.split("(")[0].strip()
    for unit, mult in (("GB", 1.0), ("GiB", 1.0), ("MB", 1 / 1024), ("MiB", 1 / 1024), ("kB", 1 / (1024 * 1024)), ("B", 1 / (1024 ** 3))):
        if s.endswith(unit):
            try:
                return round(float(s[:-len(unit)].strip()) * mult, 3)
            except ValueError:
                return 0.0
    return 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description="Homelab Disk, Thin-Pool, Snapshot & Docker Hygiene")
    ap.add_argument("--warn-pct", type=float, default=75.0, help="Storage warning threshold percent")
    ap.add_argument("--max-snapshot-age-days", type=int, default=14, help="Flag non-protected Proxmox snapshots older than N days")
    ap.add_argument("--apply-docker-prune", action="store_true", help="Prune dangling Docker images & >7d build cache (never volumes)")
    ap.add_argument("--apply-snapshot-prune", action="store_true", help="Delete non-protected snapshots older than --max-snapshot-age-days")
    ap.add_argument("--notify", action="store_true", help="Send ntfy alert ONLY if warnings exist")
    args = ap.parse_args()

    warnings = []
    report = {"storage": {}, "old_snapshots": [], "docker": {}, "actions": []}

    # 1. Storage thin-pools + ZFS + rootfs
    for h in ("jupiter", "saturno", "urano"):
        lvs = ssh_run(h, "lvs --noheadings -S 'lv_attr=~^t' -o lv_name,data_percent --separator=, 2>/dev/null || true", check=False)
        pools = {}
        for line in lvs.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) == 2 and parts[1]:
                pct = float(parts[1])
                pools[f"lvm:{parts[0]}"] = pct
                if pct >= args.warn_pct:
                    warnings.append(f"{h} lvm:{parts[0]} al {pct:.1f}% (>= {args.warn_pct}%)")
        zpool = ssh_run(h, "zpool list -H -o name,capacity 2>/dev/null || true", check=False)
        for line in zpool.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].endswith("%"):
                pct = float(parts[1].rstrip("%"))
                pools[f"zfs:{parts[0]}"] = pct
                if pct >= args.warn_pct:
                    warnings.append(f"{h} zfs:{parts[0]} al {pct:.1f}% (>= {args.warn_pct}%)")
        root_pct = float(ssh_run(h, "df --output=pcent / | tail -n1 | tr -dc '0-9'", check=False) or "0")
        pools["rootfs:/"] = root_pct
        if root_pct >= args.warn_pct:
            warnings.append(f"{h} rootfs / al {root_pct:.0f}%")
        report["storage"][h] = pools

    # 2. Old Proxmox snapshots across cluster (single fast cluster-wide pmxcfs scan!)
    cutoff = time.time() - (args.max_snapshot_age_days * 86400)
    snap_scan_py = (
        "import glob, json, re; out=[]\n"
        "for path in glob.glob('/etc/pve/nodes/*/*/*.conf'):\n"
        "    m = re.match(r'/etc/pve/nodes/([^/]+)/(lxc|qemu-server)/(\d+)\.conf$', path)\n"
        "    if not m: continue\n"
        "    node, kind, vmid = m.group(1), ('lxc' if m.group(2)=='lxc' else 'qemu'), int(m.group(3))\n"
        "    cur = None\n"
        "    for line in open(path, encoding='utf-8', errors='ignore'):\n"
        "        sm = re.match(r'^\[([^\]]+)\]\s*$', line)\n"
        "        if sm: cur = sm.group(1); continue\n"
        "        if cur and line.startswith('snaptime:'):\n"
        "            out.append({'node': node, 'kind': kind, 'vmid': vmid, 'snapshot': cur, 'snaptime': int(line.split(':',1)[1].strip())})\n"
        "print(json.dumps(out))\n"
    )
    snaps_all = json.loads(ssh_run("urano", f"python3 -c {json.dumps(snap_scan_py)}", check=False) or "[]")
    for s in snaps_all:
        sname = s["snapshot"]
        stime = s["snaptime"]
        age_days = round((time.time() - stime) / 86400, 1)
        protected = sname.lower().startswith(PROTECTED_SNAP_PREFIXES)
        if stime < cutoff and not protected:
            item = {"node": s["node"], "kind": s["kind"], "vmid": s["vmid"], "snapshot": sname, "age_days": age_days}
            report["old_snapshots"].append(item)
            if args.apply_snapshot_prune:
                cmd = f"{'pct' if s['kind'] == 'lxc' else 'qm'} delsnapshot {s['vmid']} {sname}"
                ssh_run(s["node"], cmd, timeout=120)
                report["actions"].append(f"deleted_snapshot:{s['node']}:{s['vmid']}:{sname}")
    if report["old_snapshots"] and not args.apply_snapshot_prune:
        warnings.append(f"{len(report['old_snapshots'])} snapshot(s) >{args.max_snapshot_age_days}d sin limpiar")

    # 3. Docker reclaimable space on key CTs
    total_reclaim_gb = 0.0
    for node, kind, vmid, label in DOCKER_TARGETS:
        out = ssh_run(node, f"pct exec {vmid} -- docker system df --format '{{{{.Type}}}}|{{{{.Size}}}}|{{{{.Reclaimable}}}}' 2>/dev/null || true", check=False)
        rows = {}
        reclaim_gb = 0.0
        for line in out.splitlines():
            parts = line.split("|")
            if len(parts) == 3:
                rows[parts[0]] = {"size": parts[1], "reclaimable": parts[2]}
                if parts[0] in ("Images", "Build Cache"):
                    reclaim_gb += parse_size_gb(parts[2])
        reclaim_gb = round(reclaim_gb, 3)
        total_reclaim_gb = round(total_reclaim_gb + reclaim_gb, 3)
        report["docker"][f"ct{vmid}_{label}"] = {"reclaimable_gb": reclaim_gb, "df": rows}
        if args.apply_docker_prune and reclaim_gb > 0.2:
            ssh_run(node, f"pct exec {vmid} -- bash -c 'docker image prune -f >/dev/null && docker builder prune -f --filter until=168h >/dev/null'", timeout=120)
            report["actions"].append(f"docker_pruned:ct{vmid}_{label}")

    if total_reclaim_gb >= 5.0 and not args.apply_docker_prune:
        warnings.append(f"Docker reclaimable acumulado: {total_reclaim_gb:.2f} GB (>= 5 GB)")

    report["total_docker_reclaimable_gb"] = total_reclaim_gb
    report["ok"] = (len(warnings) == 0)
    report["warnings"] = warnings

    if warnings and args.notify:
        notify_ntfy("Homelab Disk Hygiene Aviso", "\n".join(f"- {w}" for w in warnings), priority="3")

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
