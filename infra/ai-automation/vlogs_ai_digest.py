#!/usr/bin/env python3
"""Daily SRE AIOps digest: aggregates 24h VictoriaLogs errors, summarizes via local LLM (CT 155), posts to ntfy."""
import argparse
import collections
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

VLOGS_URL = os.environ.get("VLOGS_URL", "http://127.0.0.1:9428/select/logsql/query")
LLM_URL = os.environ.get("LLM_URL", "http://192.168.1.91:8080/v1/chat/completions")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3-4b")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "local-homelab")
NTFY_URL = os.environ.get("NTFY_URL", "http://192.168.1.92:18080/homelab-alerts")
WINDOW = os.environ.get("VLOGS_WINDOW", "24h")
MAX_ROWS = int(os.environ.get("VLOGS_MAX_ROWS", "600"))
TOP_GROUPS = int(os.environ.get("TOP_GROUPS", "30"))

NUM_RX = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}[^\s]*|\b\d{3,}\b|[0-9a-f]{12,}", re.I)


def query_vlogs(window: str, limit: int) -> list[dict]:
    logsql = (
        f"_time:{window} "
        '(priority:in("0","1","2","3") OR '
        '(_msg:error OR _msg:fatal OR _msg:panic OR _msg:"out of memory" OR _msg:oom OR _msg:traceback)) '
        'NOT (_msg:"gunicorn.error" _msg:"info")'
    )
    data = urllib.parse.urlencode({"query": logsql, "limit": str(limit)}).encode("utf-8")
    req = urllib.request.Request(VLOGS_URL, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        body = r.read().decode("utf-8", errors="replace")
    rows = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def aggregate(rows: list[dict]) -> list[tuple[int, str, str]]:
    counts = collections.Counter()
    samples = {}
    for row in rows:
        host = row.get("host", "unknown")
        src = row.get("container_name") or row.get("unit") or row.get("app") or "system"
        msg = (row.get("_msg") or "").strip().replace("\n", " ")
        if not msg or '"severity": "error"' in msg:
            continue
        norm = NUM_RX.sub("<N>", msg[:160])
        key = (f"{host}/{src}", norm)
        counts[key] += 1
        samples.setdefault(key, msg[:180])
    ranked = [(cnt, src, samples[(src, norm)]) for (src, norm), cnt in counts.most_common(TOP_GROUPS)]
    return ranked


def summarize_with_llm(ranked: list[tuple[int, str, str]]) -> str:
    lines = [f"- [{cnt}x] {src}: {msg}" for cnt, src, msg in ranked]
    prompt = (
        "Eres un ingeniero SRE del homelab Proxmox (nodos jupiter, saturno, urano y VM103). "
        "Analiza este resumen deduplicado de errores de VictoriaLogs de las últimas 24 horas y responde en español "
        "en máximo 6 viñetas claras: agrupa por gravedad (CRÍTICO / AVISO / RUIDO), indica servicio afectado, "
        "causa probable y acción concreta. Sé conciso, sin saludos ni relleno.\n\n"
        + "\n".join(lines)
    )
    payload = {
        "model": LLM_MODEL,
        "temperature": 0.2,
        "max_tokens": 500,
        "messages": [
            {"role": "system", "content": "Eres un asistente SRE conciso y técnico en español."},
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        LLM_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_API_KEY}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        res = json.loads(r.read().decode("utf-8"))
    return res["choices"][0]["message"]["content"].strip()


def send_ntfy(summary: str, total_events: int, unique_groups: int) -> None:
    title = f"AIOps Digest 24h ({total_events} eventos / {unique_groups} patrones)"
    headers = {
        "Title": title,
        "Priority": "3",
        "Tags": "robot,mag",
        "Markdown": "yes",
    }
    ntfy_token = os.environ.get("NTFY_TOKEN", "").strip()
    if ntfy_token:
        headers["Authorization"] = f"Bearer {ntfy_token}"
    req = urllib.request.Request(
        NTFY_URL,
        data=summary.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="Print digest without sending to ntfy")
    ap.add_argument("--window", default=WINDOW)
    args = ap.parse_args()

    rows = query_vlogs(args.window, MAX_ROWS)
    ranked = aggregate(rows)
    if not ranked:
        msg = f"Sin errores relevantes en VictoriaLogs en las últimas {args.window}."
        print(msg)
        return 0

    summary = summarize_with_llm(ranked)
    if args.dry_run:
        print(f"=== AIOps Digest ({len(rows)} events / {len(ranked)} groups) ===\n{summary}")
        return 0

    send_ntfy(summary, len(rows), len(ranked))
    print(f"AIOPS_DIGEST_SENT events={len(rows)} groups={len(ranked)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
