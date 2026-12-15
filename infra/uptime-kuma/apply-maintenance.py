#!/usr/bin/env python3
"""Declarative, idempotent manager for Uptime Kuma maintenance windows (CT 122)."""
import argparse
import datetime
import json
import pathlib
import sqlite3
import subprocess
import sys
import time
import urllib.request


def run_cmd(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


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
    raise RuntimeError(f"Uptime Kuma HTTP check failed for {url}: {last_err}")


def backup_sqlite(db_path: pathlib.Path) -> pathlib.Path:
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    bak_path = db_path.with_name(f"{db_path.name}.bak-maint-{ts}")
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(bak_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return bak_path


def inspect_drift(conn: sqlite3.Connection, policy: dict) -> tuple[list[str], dict]:
    cur = conn.cursor()
    cur.execute("SELECT id, name FROM monitor WHERE active = 1")
    active_by_name = {name: mid for mid, name in cur.fetchall()}
    cur.execute("SELECT id FROM user ORDER BY id ASC LIMIT 1")
    row = cur.fetchone()
    user_id = row[0] if row else 1

    drift = []
    plan = {"user_id": user_id, "items": []}

    for item in policy.get("maintenances", []):
        title = item["title"]
        missing_monitors = [m for m in item["monitors"] if m not in active_by_name]
        if missing_monitors:
            raise RuntimeError(f"Active monitors not found in kuma.db: {missing_monitors}")
        desired_mids = sorted(active_by_name[m] for m in item["monitors"])

        cur.execute(
            """SELECT id, description, active, strategy, cron, duration, timezone
               FROM maintenance WHERE title = ?""",
            (title,),
        )
        existing = cur.fetchone()
        if not existing:
            drift.append(f"{title}: missing in maintenance table")
            plan["items"].append({"spec": item, "existing_id": None, "monitor_ids": desired_mids})
            continue

        maint_id, desc, active, strategy, cron, duration, tz = existing
        diffs = []
        if desc != item["description"]:
            diffs.append("description")
        if int(active) != int(item["active"]):
            diffs.append(f"active({active}!={item['active']})")
        if strategy != item["strategy"]:
            diffs.append(f"strategy({strategy}!={item['strategy']})")
        if cron != item["cron"]:
            diffs.append(f"cron({cron}!={item['cron']})")
        if int(duration or 0) != int(item["duration_seconds"]):
            diffs.append(f"duration({duration}!={item['duration_seconds']})")
        if tz != item["timezone"]:
            diffs.append(f"timezone({tz}!={item['timezone']})")

        cur.execute(
            "SELECT monitor_id FROM monitor_maintenance WHERE maintenance_id = ? ORDER BY monitor_id",
            (maint_id,),
        )
        cur_mids = [r[0] for r in cur.fetchall()]
        if cur_mids != desired_mids:
            diffs.append(f"monitors({len(cur_mids)}!={len(desired_mids)})")

        if diffs:
            joined = ", ".join(diffs)
            drift.append(f"{title}: drift on {joined}")
        plan["items"].append({"spec": item, "existing_id": maint_id, "monitor_ids": desired_mids})

    return drift, plan


def apply_plan(db_path: pathlib.Path, plan: dict, service: str, health_url: str) -> pathlib.Path:
    run_cmd(["systemctl", "stop", service])
    bak = backup_sqlite(db_path)
    try:
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            cur = conn.cursor()
            for entry in plan["items"]:
                spec = entry["spec"]
                maint_id = entry["existing_id"]
                if maint_id is None:
                    cur.execute(
                        """INSERT INTO maintenance
                           (title, description, user_id, active, strategy,
                            start_date, end_date, start_time, end_time,
                            weekdays, days_of_month, interval_day,
                            cron, timezone, duration, last_start_date)
                           VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, '[]', '[]', 1, ?, ?, ?, NULL)""",
                        (
                            spec["title"],
                            spec["description"],
                            plan["user_id"],
                            int(spec["active"]),
                            spec["strategy"],
                            spec["cron"],
                            spec["timezone"],
                            int(spec["duration_seconds"]),
                        ),
                    )
                    maint_id = cur.lastrowid
                else:
                    cur.execute(
                        """UPDATE maintenance
                           SET description = ?, active = ?, strategy = ?,
                               start_date = NULL, end_date = NULL,
                               start_time = NULL, end_time = NULL,
                               weekdays = '[]', days_of_month = '[]', interval_day = 1,
                               cron = ?, timezone = ?, duration = ?
                           WHERE id = ?""",
                        (
                            spec["description"],
                            int(spec["active"]),
                            spec["strategy"],
                            spec["cron"],
                            spec["timezone"],
                            int(spec["duration_seconds"]),
                            maint_id,
                        ),
                    )
                cur.execute("DELETE FROM monitor_maintenance WHERE maintenance_id = ?", (maint_id,))
                cur.executemany(
                    "INSERT INTO monitor_maintenance (monitor_id, maintenance_id) VALUES (?, ?)",
                    [(mid, maint_id) for mid in entry["monitor_ids"]],
                )
            conn.commit()
        finally:
            conn.close()
    finally:
        run_cmd(["systemctl", "start", service])

    status = wait_http_ok(health_url, timeout_s=30)
    print(f"[HEALTH] {health_url} -> HTTP {status}")
    return bak


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply/verify Uptime Kuma maintenance policy")
    parser.add_argument("--policy", default=str(pathlib.Path(__file__).with_name("maintenance-policy.json")))
    parser.add_argument("--db", default="/opt/uptime-kuma/data/kuma.db")
    parser.add_argument("--service", default="uptime-kuma.service")
    parser.add_argument("--health-url", default="http://127.0.0.1:3001/")
    parser.add_argument("--apply", action="store_true", help="Apply changes (default is read-only check)")
    args = parser.parse_args()

    policy = json.loads(pathlib.Path(args.policy).read_text(encoding="utf-8"))
    db_path = pathlib.Path(args.db)

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        drift, plan = inspect_drift(conn, policy)
    finally:
        conn.close()

    if not drift:
        print("SUMMARY: PASS (no drift)")
        return 0

    for d in drift:
        print(f"[DRIFT] {d}")

    if not args.apply:
        print(f"SUMMARY: DRIFT ({len(drift)} items)")
        return 2

    bak = apply_plan(db_path, plan, args.service, args.health_url)
    print(f"[BACKUP] {bak}")

    conn2 = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        post_drift, _ = inspect_drift(conn2, policy)
    finally:
        conn2.close()

    if post_drift:
        print(f"SUMMARY: FAIL ({post_drift})", file=sys.stderr)
        return 1

    print("SUMMARY: APPLIED AND VERIFIED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
