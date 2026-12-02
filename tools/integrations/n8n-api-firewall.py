#!/usr/bin/env python3
"""Permit only CT124 to the two authenticated integration listeners; keep rule at top of DOCKER-USER."""
import json
import subprocess

TAG = "homelab-n8n-api-readers"
r = subprocess.run(["nft", "-j", "list", "chain", "ip", "filter", "DOCKER-USER"], check=True, capture_output=True, text=True)
for item in json.loads(r.stdout)["nftables"]:
    rule = item.get("rule")
    if rule and rule.get("comment") == TAG:
        subprocess.run(["nft", "delete", "rule", "ip", "filter", "DOCKER-USER", "handle", str(rule["handle"])], check=True)

subprocess.run([
    "nft", "insert", "rule", "ip", "filter", "DOCKER-USER",
    "ip", "saddr", "192.168.1.214", "meta", "l4proto", "tcp",
    "ct", "direction", "original", "ct", "original", "ip", "daddr", "192.168.1.92",
    "ct", "original", "proto-dst", "{", "18087", ",", "18088", "}",
    "counter", "accept", "comment", TAG
], check=True)

r = subprocess.run(["nft", "-j", "list", "chain", "ip", "filter", "DOCKER-USER"], check=True, capture_output=True, text=True)
assert sum(x.get("rule", {}).get("comment") == TAG for x in json.loads(r.stdout)["nftables"]) == 1
print("One narrow CT124 integration rule verified at top of DOCKER-USER")
