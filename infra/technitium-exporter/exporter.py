#!/usr/bin/env python3
"""Lightweight read-only Prometheus exporter for Technitium DNS HA cluster (CT130/131/132)."""
import http.server, json, os, time, urllib.request

TOKEN_FILE = os.path.expanduser("~/.config/homelab-credentials/technitium-tokens.json")
NODES = [
    ("ct130-technitium-1", "192.168.1.171"),
    ("ct131-technitium-2", "192.168.1.172"),
    ("ct132-technitium-3", "192.168.1.166"),
]
FIELDS = [
    ("totalQueries", "technitium_dns_queries_last_hour", "Total DNS queries in last hour"),
    ("totalNoError", "technitium_dns_noerror_last_hour", "NOERROR responses in last hour"),
    ("totalServerFailure", "technitium_dns_servfail_last_hour", "SERVFAIL responses in last hour"),
    ("totalNxDomain", "technitium_dns_nxdomain_last_hour", "NXDOMAIN responses in last hour"),
    ("totalRefused", "technitium_dns_refused_last_hour", "REFUSED responses in last hour"),
    ("totalCached", "technitium_dns_cached_last_hour", "Cached DNS responses in last hour"),
    ("totalBlocked", "technitium_dns_blocked_last_hour", "Blocked DNS queries in last hour"),
    ("totalRecursive", "technitium_dns_recursive_last_hour", "Recursive DNS queries in last hour"),
    ("totalAuthoritative", "technitium_dns_authoritative_last_hour", "Authoritative DNS queries in last hour"),
    ("totalClients", "technitium_dns_clients_last_hour", "Unique DNS clients in last hour"),
    ("cachedEntries", "technitium_dns_cached_entries", "Current entries in DNS cache"),
    ("blockListZones", "technitium_dns_blocklist_zones", "Active blocklist zones count"),
]
_cache = {"ts": 0.0, "body": b""}

def collect() -> bytes:
    now = time.time()
    if now - _cache["ts"] < 20 and _cache["body"]:
        return _cache["body"]
    tokens = json.load(open(TOKEN_FILE))
    primary_tok = next(iter(tokens.values()))
    lines = [
        "# HELP technitium_dns_node_up Technitium DNS API reachability (1=up, 0=down)",
        "# TYPE technitium_dns_node_up gauge",
    ]
    per_metric = {m: [f"# HELP {m} {h}", f"# TYPE {m} gauge"] for _, m, h in FIELDS}
    per_metric["technitium_dns_cache_hit_ratio"] = [
        "# HELP technitium_dns_cache_hit_ratio Cache hit ratio (0-1) over last hour",
        "# TYPE technitium_dns_cache_hit_ratio gauge",
    ]
    per_metric["technitium_dns_block_ratio"] = [
        "# HELP technitium_dns_block_ratio Blocked queries ratio (0-1) over last hour",
        "# TYPE technitium_dns_block_ratio gauge",
    ]
    for name, ip in NODES:
        tok = tokens.get(ip, primary_tok)
        try:
            url = f"http://{ip}:5380/api/dashboard/stats/get?token={tok}&type=LastHour"
            data = json.loads(urllib.request.urlopen(url, timeout=4).read().decode())
            if data.get("status") != "ok":
                raise RuntimeError(data.get("status"))
            st = (data.get("response") or {}).get("stats") or {}
            lines.append(f"technitium_dns_node_up{{node=\"{name}\",ip=\"{ip}\"}} 1")
            for k, m, _ in FIELDS:
                v = float(st.get(k, 0) or 0)
                per_metric[m].append(f"{m}{{node=\"{name}\",ip=\"{ip}\"}} {v}")
            tot = float(st.get("totalQueries", 0) or 0)
            cached = float(st.get("totalCached", 0) or 0)
            blocked = float(st.get("totalBlocked", 0) or 0)
            per_metric["technitium_dns_cache_hit_ratio"].append(
                f"technitium_dns_cache_hit_ratio{{node=\"{name}\",ip=\"{ip}\"}} {(cached/tot if tot > 0 else 0.0):.4f}"
            )
            per_metric["technitium_dns_block_ratio"].append(
                f"technitium_dns_block_ratio{{node=\"{name}\",ip=\"{ip}\"}} {(blocked/tot if tot > 0 else 0.0):.4f}"
            )
        except Exception:
            lines.append(f"technitium_dns_node_up{{node=\"{name}\",ip=\"{ip}\"}} 0")
    for ml in per_metric.values():
        lines.extend(ml)
    body = ("\n".join(lines) + "\n").encode()
    _cache["ts"] = now
    _cache["body"] = body
    return body

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics":
            self.send_response(404); self.end_headers(); return
        body = collect()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass

if __name__ == "__main__":
    http.server.ThreadingHTTPServer(("192.168.1.155", 9811), Handler).serve_forever()
