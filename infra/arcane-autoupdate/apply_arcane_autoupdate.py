#!/usr/bin/env python3
"""Apply and verify declarative Arcane Auto-Update, Scheduled Prune & ntfy policy across all environments."""
import argparse
import json
import pathlib
import sys
import urllib.error
import urllib.request


PRUNE_KEYS = (
    "scheduledPruneEnabled",
    "scheduledPruneInterval",
    "pruneContainerMode",
    "pruneContainerUntil",
    "pruneImageMode",
    "pruneImageUntil",
    "pruneVolumeMode",
    "pruneNetworkMode",
    "pruneNetworkUntil",
    "pruneBuildCacheMode",
    "pruneBuildCacheUntil",
)


def load_env_file(path: str) -> dict:
    data = {}
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip().strip("\"\x27")
    return data


class ArcaneClient:
    def __init__(self, base_url: str, api_key: str):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def request(self, method: str, path: str, payload=None):
        url = f"{self.base_url}{path}"
        headers = {"X-API-Key": self.api_key, "Accept": "application/json"}
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {e.code} {method} {path}: {err_body[:400]}") from e


def desired_env_settings(defaults: dict, cfg: dict) -> dict:
    excluded = cfg.get("autoUpdateExcludedContainers", [])
    excluded_str = ",".join(excluded) if isinstance(excluded, list) else str(excluded)
    result = {
        "autoUpdate": str(cfg.get("autoUpdate", "false")).lower(),
        "autoUpdateMode": str(cfg.get("autoUpdateMode", defaults.get("autoUpdateMode", "exclude"))),
        "autoUpdateInterval": str(cfg.get("autoUpdateInterval", "30 4 * * *")),
        "autoUpdateDelay": str(cfg.get("autoUpdateDelay", defaults.get("autoUpdateDelay", "24"))),
        "autoUpdateExcludedContainers": excluded_str,
    }
    for key in PRUNE_KEYS:
        val = cfg.get(key, defaults.get(key, ""))
        if key == "scheduledPruneEnabled":
            result[key] = str(val).lower()
        else:
            result[key] = str(val)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply/verify Arcane Auto-Update & Prune policy")
    parser.add_argument("--policy", default=str(pathlib.Path(__file__).with_name("policy.json")))
    parser.add_argument("--arcane-url", default="http://127.0.0.1:3552/api")
    parser.add_argument("--arcane-env", default="/etc/homelab-ops/arcane.env")
    parser.add_argument("--check", action="store_true", help="Read-only drift check")
    parser.add_argument("--test-ntfy", action="store_true", help="Trigger Arcane ntfy test notification")
    args = parser.parse_args()

    policy = json.loads(pathlib.Path(args.policy).read_text(encoding="utf-8"))
    arcane_env = load_env_file(args.arcane_env)
    api_key = arcane_env.get("ARCANE_ADMIN_STATIC_API_KEY")
    if not api_key:
        print("ERROR: ARCANE_ADMIN_STATIC_API_KEY missing in arcane.env", file=sys.stderr)
        return 1

    client = ArcaneClient(args.arcane_url, api_key)
    _, agents_resp = client.request("GET", "/agents")
    agents = agents_resp.get("data", [])
    by_name = {a["name"]: a for a in agents}

    defaults = policy.get("defaults", {})
    env_policies = policy.get("environments", {})
    drift = []

    missing_in_arcane = sorted(set(env_policies) - set(by_name))
    extra_in_arcane = sorted(set(by_name) - set(env_policies))
    if missing_in_arcane:
        print(f"WARN: environments in policy not found in Arcane: {missing_in_arcane}")
    if extra_in_arcane:
        print(f"WARN: environments in Arcane not covered by policy: {extra_in_arcane}")

    for name, cfg in env_policies.items():
        if name not in by_name:
            drift.append(f"{name}: missing in Arcane")
            continue
        eid = by_name[name]["id"]
        desired = desired_env_settings(defaults, cfg)
        au = desired["autoUpdate"]
        iv = desired["autoUpdateInterval"]
        pr = desired["scheduledPruneEnabled"]
        piv = desired["scheduledPruneInterval"]
        pimg = desired["pruneImageMode"]
        pvol = desired["pruneVolumeMode"]
        nex = len(cfg.get("autoUpdateExcludedContainers", []))

        _, current_resp = client.request("GET", f"/agents/{eid}/settings")
        current_map = {item["key"]: str(item.get("value", "")) for item in current_resp.get("settings", [])}
        diff = {k: (current_map.get(k), v) for k, v in desired.items() if current_map.get(k) != v}

        if diff and not args.check:
            client.request("PATCH", f"/agents/{eid}/settings", desired)
            _, verify_resp = client.request("GET", f"/agents/{eid}/settings")
            verify_map = {item["key"]: str(item.get("value", "")) for item in verify_resp.get("settings", [])}
            post_diff = {k: (verify_map.get(k), v) for k, v in desired.items() if verify_map.get(k) != v}
            if post_diff:
                drift.append(f"{name}: verify mismatch after PATCH: {post_diff}")
                print(f"[FAIL] {name}: mismatch after PATCH: {post_diff}")
            else:
                print(f"[APPLIED] {name}: updated {len(diff)} keys -> autoUpdate={au} ({iv}) excl={nex} | prune={pr} ({piv}, img={pimg}, vol={pvol})")
        elif diff and args.check:
            drift.append(f"{name}: drift {diff}")
            print(f"[DRIFT] {name}: {diff}")
        else:
            print(f"[OK] {name}: autoUpdate={au} ({iv}) excl={nex} | prune={pr} ({piv}, img={pimg}, vol={pvol})")

    notif = policy.get("notifications")
    if notif:
        provider = notif["provider"]
        ncfg = dict(notif["config"])
        env_file = ncfg.pop("passwordEnvFile", None)
        env_var = ncfg.pop("passwordEnvVar", None)
        if env_file and env_var:
            sec_env = load_env_file(env_file)
            token = sec_env.get(env_var, "")
            if not token:
                print(f"ERROR: {env_var} missing in {env_file}", file=sys.stderr)
                return 1
            ncfg["password"] = token
        _, cur_notifs = client.request("GET", "/notifications/settings")
        existing = next((n for n in (cur_notifs if isinstance(cur_notifs, list) else []) if n.get("provider") == provider), None)
        if not args.check:
            payload = {"provider": provider, "enabled": bool(notif.get("enabled", True)), "config": ncfg}
            client.request("POST", "/notifications/settings", payload)
            _, after_notifs = client.request("GET", "/notifications/settings")
            after = next((n for n in (after_notifs if isinstance(after_notifs, list) else []) if n.get("provider") == provider), None)
            if not after or not after.get("enabled"):
                drift.append(f"notification/{provider}: not enabled after POST")
                print(f"[FAIL] notification/{provider}: not enabled after POST")
            else:
                acfg = after.get("config", {})
                en = after.get("enabled")
                host = acfg.get("host")
                port = acfg.get("port")
                topic = acfg.get("topic")
                events = acfg.get("events")
                print(f"[APPLIED] notification/{provider}: enabled={en} host={host}:{port} topic={topic} events={events}")
            if args.test_ntfy:
                _, tresp = client.request("POST", f"/notifications/settings/{provider}?action=test&type=simple", {})
                print(f"[TEST] notification/{provider}: {tresp}")
        else:
            if not existing or not existing.get("enabled"):
                drift.append(f"notification/{provider}: missing or disabled")
                print(f"[DRIFT] notification/{provider}: missing or disabled")
            else:
                ecfg = existing.get("config", {})
                en = existing.get("enabled")
                host = ecfg.get("host")
                port = ecfg.get("port")
                topic = ecfg.get("topic")
                events = ecfg.get("events")
                print(f"[OK] notification/{provider}: enabled={en} host={host}:{port} topic={topic} events={events}")

    if drift:
        print(f"SUMMARY: FAILED ({len(drift)} issues)")
        return 1
    print(f"SUMMARY: PASS ({len(env_policies)} environments + notifications verified)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
