#!/usr/bin/env python3
"""Declarative, idempotent ntfy accessToken auth configurator for Uptime Kuma (CT 122)."""
import argparse
import datetime
import json
import pathlib
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request


def load_env(path: pathlib.Path) -> dict:
    data = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip()] = v.strip().strip("\"'")
    return data


def wait_http_ok(url: str, timeout_s: int = 30) -> int:
    deadline = time.monotonic() + timeout_s
    last_err = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                return resp.status
        except Exception as exc:
            last_err = exc
            time.sleep(1)
    raise RuntimeError(f"HTTP healthcheck failed for {url}: {last_err}")


def backup_sqlite(db_path: pathlib.Path) -> pathlib.Path:
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    bak_path = db_path.with_name(f"{db_path.name}.bak-ntfy-{ts}")
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(bak_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return bak_path


def send_test(cfg: dict) -> int:
    url = cfg["ntfyserverurl"]
    payload = json.dumps({
        "topic": cfg["ntfytopic"],
        "title": "Uptime Kuma -> ntfy OK",
        "message": "Autenticacion Bearer configurada para Ntfy Homelab Alerts (CT 122).",
        "priority": cfg.get("ntfyPriority", 3),
        "tags": ["white_check_mark"],
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg['ntfyaccesstoken']}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status


def main() -> int:
    parser = argparse.ArgumentParser(description="Configure ntfy Bearer auth in Uptime Kuma")
    parser.add_argument("--name", default="Ntfy Homelab Alerts")
    parser.add_argument("--env-file", default="/etc/uptime-kuma/ntfy.env")
    parser.add_argument("--db", default="/opt/uptime-kuma/data/kuma.db")
    parser.add_argument("--service", default="uptime-kuma.service")
    parser.add_argument("--health-url", default="http://127.0.0.1:3001/")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()

    env = load_env(pathlib.Path(args.env_file))
    token = env.get("NTFY_ACCESS_TOKEN", "")
    if not token or token.startswith("<"):
        print("ERROR: NTFY_ACCESS_TOKEN missing or placeholder", file=sys.stderr)
        return 1

    db_path = pathlib.Path(args.db)
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT id, config FROM notification WHERE name = ?", (args.name,)
        ).fetchone()
    finally:
        conn.close()

    if not row:
        print(f"ERROR: Notification {args.name!r} not found", file=sys.stderr)
        return 1

    notif_id, raw_cfg = row
    cfg = json.loads(raw_cfg)
    needs_update = (
        cfg.get("ntfyAuthenticationMethod") != "accessToken"
        or cfg.get("ntfyaccesstoken") != token
        or cfg.get("ntfyPriority") != 4
    )

    if not needs_update:
        print("SUMMARY: PASS (no drift)")
        if args.test:
            code = send_test(cfg)
            print(f"[TEST] ntfy POST -> HTTP {code}")
        return 0

    print(f"[DRIFT] notification id={notif_id} ({args.name}) missing/outdated accessToken auth")
    if not args.apply:
        return 2

    cfg["ntfyAuthenticationMethod"] = "accessToken"
    cfg["ntfyaccesstoken"] = token
    cfg["ntfyPriority"] = 4
    new_json = json.dumps(cfg, ensure_ascii=False)

    subprocess.run(["systemctl", "stop", args.service], check=True)
    bak = backup_sqlite(db_path)
    try:
        wconn = sqlite3.connect(str(db_path))
        try:
            wconn.execute(
                "UPDATE notification SET config = ? WHERE id = ?", (new_json, notif_id)
            )
            wconn.commit()
        finally:
            wconn.close()
    finally:
        subprocess.run(["systemctl", "start", args.service], check=True)

    status = wait_http_ok(args.health_url, timeout_s=30)
    print(f"[BACKUP] {bak}")
    print(f"[HEALTH] {args.health_url} -> HTTP {status}")

    if args.test:
        code = send_test(cfg)
        print(f"[TEST] ntfy POST -> HTTP {code}")

    print("SUMMARY: APPLIED AND VERIFIED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
