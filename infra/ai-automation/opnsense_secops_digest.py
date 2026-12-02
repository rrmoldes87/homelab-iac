#!/usr/bin/env python3
"""Daily 100% local read-only OPNsense SecOps Digest (Suricata + CrowdSec + Firewall + Firmware -> local qwen3-4b -> ntfy)."""
import argparse
import base64
import collections
import http.client
import json
import os
import pathlib
import ssl
import sys
import urllib.request

OPN_HOST = os.environ.get("OPNSENSE_HOST", "192.168.1.1")
CRED_PATH = pathlib.Path(os.environ.get("OPNSENSE_CRED_FILE", "/home/<TU_USUARIO>/.config/homelab-credentials/opnsense-api.env"))
LLM_URL = os.environ.get("LLM_URL", "https://ai-hub.lan.<TU_DOMINIO>/v1/chat/completions")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3-4b")
NTFY_URL = os.environ.get("NTFY_URL", "http://192.168.1.92:18080/homelab-alerts")


def load_creds(path: pathlib.Path) -> tuple[str, str]:
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip("\"'")
    return env["key"], env["secret"]


def opn_api(auth_b64: str, method: str, path: str, body=None):
    ctx = ssl._create_unverified_context()
    conn = http.client.HTTPSConnection(OPN_HOST, timeout=15, context=ctx)
    hdrs = {"Authorization": f"Basic {auth_b64}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        if resp.status != 200:
            return {"_http_error": resp.status}
        return json.loads(raw)
    finally:
        conn.close()


def collect_telemetry(auth_b64: str) -> dict:
    ids_status = opn_api(auth_b64, "GET", "/api/ids/service/status")
    ids_alerts = opn_api(auth_b64, "POST", "/api/ids/service/queryAlerts", {"current": 1, "rowCount": 40, "fileid": ""})
    cs_status = opn_api(auth_b64, "GET", "/api/crowdsec/service/status")
    cs_alerts = opn_api(auth_b64, "GET", "/api/crowdsec/alerts/search")
    cs_decisions = opn_api(auth_b64, "GET", "/api/crowdsec/decisions/search")
    fw_log = opn_api(auth_b64, "GET", "/api/diagnostics/firewall/log?limit=250")
    pf_states = opn_api(auth_b64, "GET", "/api/diagnostics/firewall/pf_states?limit=1")
    fw_status = opn_api(auth_b64, "GET", "/api/core/firmware/status")

    # Summarize firewall blocks without dumping raw logs
    blocks_by_port = collections.Counter()
    blocks_by_src = collections.Counter()
    lan_blocks = collections.Counter()
    total_blocks = 0
    if isinstance(fw_log, list):
        for row in fw_log:
            if row.get("action") != "block":
                continue
            total_blocks += 1
            src = row.get("src", "?")
            dst = row.get("dst", "?")
            dport = row.get("dstport") or row.get("protoname") or "?"
            iface = row.get("interface", "?")
            blocks_by_port[f"{iface}:{row.get('protoname','?')}/{dport}"] += 1
            blocks_by_src[src] += 1
            if src.startswith("192.168.") or src.startswith("10."):
                lan_blocks[f"{src}->{dst}:{dport} ({row.get('label','')[:40]})"] += 1

    cs_reasons = collections.Counter()
    cs_sources = collections.Counter()
    for row in (cs_alerts.get("rows") or []) if isinstance(cs_alerts, dict) else []:
        cs_reasons[row.get("reason") or row.get("scenario") or "unknown"] += 1
        cs_sources[row.get("value") or row.get("source_ip") or "?"] += 1

    suricata_sigs = collections.Counter()
    for row in (ids_alerts.get("rows") or []) if isinstance(ids_alerts, dict) else []:
        suricata_sigs[f"{row.get('alert','?')} ({row.get('src_ip','?')}->{row.get('dest_ip','?')})"] += 1

    upgrade_pkgs = len(fw_status.get("upgrade_packages") or []) if isinstance(fw_status, dict) else 0
    return {
        "suricata_status": ids_status.get("status") if isinstance(ids_status, dict) else "unknown",
        "suricata_alerts_total": ids_alerts.get("total", 0) if isinstance(ids_alerts, dict) else 0,
        "suricata_top": suricata_sigs.most_common(8),
        "crowdsec_status": cs_status.get("status") if isinstance(cs_status, dict) else "unknown",
        "crowdsec_alerts_total": cs_alerts.get("total", 0) if isinstance(cs_alerts, dict) else 0,
        "crowdsec_decisions_active": cs_decisions.get("total", 0) if isinstance(cs_decisions, dict) else 0,
        "crowdsec_top_reasons": cs_reasons.most_common(8),
        "crowdsec_top_sources": cs_sources.most_common(6),
        "firewall_recent_blocks": total_blocks,
        "firewall_top_ports": blocks_by_port.most_common(8),
        "firewall_top_sources": blocks_by_src.most_common(6),
        "firewall_lan_origin_blocks": lan_blocks.most_common(8),
        "pf_states": f"{pf_states.get('current','?')}/{pf_states.get('limit','?')}" if isinstance(pf_states, dict) else "?",
        "firmware_pending_packages": upgrade_pkgs,
        "firmware_status": fw_status.get("status", "unknown") if isinstance(fw_status, dict) else "unknown",
    }


def analyze_locally(summary: dict) -> str:
    prompt = (
        "Eres un analista SOC/SRE revisando telemetría de solo lectura de OPNsense (Suricata IPS + CrowdSec + Firewall). "
        "Analiza este resumen JSON y responde en español en máximo 6 viñetas concisas:\n"
        "- Estado de defensas (Suricata/CrowdSec/PF/actualizaciones).\n"
        "- Separar claramente RUIDO normal de Internet vs ANOMALÍAS reales (especialmente bloqueos con origen LAN/IoT o alertas Suricata/CrowdSec).\n"
        "- Acción recomendada concreta (solo lectura/revisión humana, nunca sugerir cambios automáticos).\n"
        "Sin saludos ni relleno.\n\n"
        + json.dumps(summary, ensure_ascii=False, indent=2)
    )
    payload = {
        "model": LLM_MODEL,
        "temperature": 0.15,
        "max_tokens": 450,
        "messages": [
            {"role": "system", "content": "Eres un analista SecOps conciso y técnico en español."},
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        LLM_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer local-homelab"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        res = json.loads(r.read().decode("utf-8"))
    return res["choices"][0]["message"]["content"].strip()


def send_ntfy(text: str, summary: dict) -> None:
    title = (
        f"OPNsense SecOps Local: Suricata={summary['suricata_alerts_total']} "
        f"| CrowdSec={summary['crowdsec_alerts_total']} | LAN-blk={len(summary['firewall_lan_origin_blocks'])}"
    )
    prio = "4" if summary["suricata_alerts_total"] > 0 or summary["suricata_status"] != "running" or summary["crowdsec_status"] != "running" else "2"
    headers = {"Title": title, "Priority": prio, "Tags": "shield,robot", "Markdown": "yes"}
    ntfy_token = os.environ.get("NTFY_TOKEN", "").strip()
    if not ntfy_token:
        for env_path in ("/etc/homelab-ai/ntfy.env", "/root/.config/homelab-github-sync/ntfy.env"):
            if os.path.exists(env_path):
                try:
                    for line in open(env_path, encoding="utf-8"):
                        if line.strip().startswith("NTFY_TOKEN="):
                            ntfy_token = line.split("=", 1)[1].strip().strip("\"\x27")
                            break
                except OSError:
                    pass
            if ntfy_token:
                break
    if ntfy_token:
        headers["Authorization"] = f"Bearer {ntfy_token}"
    req = urllib.request.Request(
        NTFY_URL,
        data=text.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    key, secret = load_creds(CRED_PATH)
    auth_b64 = base64.b64encode(f"{key}:{secret}".encode("utf-8")).decode("ascii")
    summary = collect_telemetry(auth_b64)
    analysis = analyze_locally(summary)
    if args.dry_run:
        print("=== OPNsense SecOps Local Digest (--dry-run) ===")
        print(analysis)
        return 0
    send_ntfy(analysis, summary)
    print(f"OPNSENSE_SECOPS_SENT suricata={summary['suricata_alerts_total']} crowdsec={summary['crowdsec_alerts_total']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
