#!/usr/bin/env python3
"""Weekly automated benchmark & health probe across the 3-node Homelab AI cluster (CT155/CT156/CT157 + Traefik HA)."""
import argparse
import json
import os
import ssl
import sys
import time
import urllib.request

NTFY_URL = os.environ.get("NTFY_URL", "http://192.168.1.92:18080/homelab-alerts")
OUT_JSON = os.environ.get("BENCH_OUT_JSON", "/opt/homelab-ops/aiops/last-benchmark.json")


def http_json(url: str, payload=None, headers=None, timeout=120, insecure=False):
    hdrs = dict(headers or {})
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data else "GET")
    ctx = ssl._create_unverified_context() if insecure else None
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        body = json.loads(r.read().decode("utf-8"))
    return body, round(time.time() - t0, 2)


def run_benchmark() -> dict:
    report = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "checks": {}, "failures": []}

    # 1. Traefik HA Failover endpoint
    try:
        res, dt = http_json("https://ai-hub.lan.<TU_DOMINIO>/v1/models", timeout=10, insecure=True)
        report["checks"]["traefik_ha_failover"] = {"ok": True, "models": len(res.get("data", [])), "latency_s": dt}
    except Exception as e:
        report["checks"]["traefik_ha_failover"] = {"ok": False, "error": str(e)}
        report["failures"].append(f"Traefik HA: {e}")

    # 2. CT 155 Urano (qwen3-1.7b fast speed)
    try:
        res, dt = http_json(
            "http://192.168.1.91:8080/v1/chat/completions",
            payload={"model": "qwen3-1.7b", "max_tokens": 40, "temperature": 0.1,
                     "messages": [{"role": "user", "content": "Di solo: Urano OK."}]},
            timeout=120,
        )
        t = res.get("timings", {})
        tok_s = round(t.get("predicted_per_second", 0), 2)
        report["checks"]["ct155_urano_qwen3_1_7b"] = {"ok": tok_s > 5, "tok_s": tok_s, "latency_s": dt}
    except Exception as e:
        report["checks"]["ct155_urano_qwen3_1_7b"] = {"ok": False, "error": str(e)}
        report["failures"].append(f"CT155 Urano: {e}")

    # 3. CT 156 Jupiter (bge-m3 embeddings + reranker + audio bridge health)
    try:
        res, dt = http_json(
            "http://192.168.1.90:8081/v1/embeddings",
            payload={"model": "bge-m3", "input": ["Prueba semantica homelab Proxmox"]},
            timeout=30,
        )
        dim = len(res["data"][0]["embedding"])
        rr, dt_rr = http_json(
            "http://192.168.1.90:8082/v1/rerank",
            payload={"model": "bge-reranker-v2-m3", "query": "Proxmox backup", "documents": ["Receta", "Backup PBS Proxmox"]},
            timeout=30,
        )
        br, _ = http_json("http://192.168.1.90:8083/health", timeout=10)
        ok = dim == 1024 and br.get("status") == "ok" and len(rr.get("results", [])) == 2
        report["checks"]["ct156_jupiter_rag_voice"] = {"ok": ok, "embed_dim": dim, "embed_s": dt, "rerank_s": dt_rr}
    except Exception as e:
        report["checks"]["ct156_jupiter_rag_voice"] = {"ok": False, "error": str(e)}
        report["failures"].append(f"CT156 Jupiter: {e}")

    # 4. CT 157 Saturno (batch LLM + Whisper Bazarr + PDF2MD)
    try:
        res, dt = http_json(
            "http://192.168.1.89:8080/v1/chat/completions",
            payload={"model": "qwen3-1.7b", "max_tokens": 30, "temperature": 0.1,
                     "messages": [{"role": "user", "content": "Di solo: Saturno OK."}]},
            timeout=120,
        )
        tok_s = round(res.get("timings", {}).get("predicted_per_second", 0), 2)
        p2m, _ = http_json("http://192.168.1.89:8085/health", timeout=10)
        with urllib.request.urlopen("http://192.168.1.89:9000/openapi.json", timeout=10) as r:
            w_ok = r.status == 200
        ok = tok_s > 3 and p2m.get("status") == "ok" and w_ok
        report["checks"]["ct157_saturno_batch"] = {"ok": ok, "tok_s": tok_s, "whisper_ok": w_ok, "pdf2md_ok": p2m.get("status") == "ok"}
    except Exception as e:
        report["checks"]["ct157_saturno_batch"] = {"ok": False, "error": str(e)}
        report["failures"].append(f"CT157 Saturno: {e}")

    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    rep = run_benchmark()
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, ensure_ascii=False)

    c = rep["checks"]
    lines = [
        f"- Traefik HA Failover: {'OK' if c['traefik_ha_failover'].get('ok') else 'FAIL'} ({c['traefik_ha_failover'].get('models', 0)} modelos)",
        f"- CT155 Urano (qwen3-1.7b): {c['ct155_urano_qwen3_1_7b'].get('tok_s', 0)} tok/s",
        f"- CT156 Jupiter (bge-m3 + rerank + voice): {'OK' if c['ct156_jupiter_rag_voice'].get('ok') else 'FAIL'} ({c['ct156_jupiter_rag_voice'].get('embed_s', '?')}s)",
        f"- CT157 Saturno (batch + Whisper + PDF2MD): {c['ct157_saturno_batch'].get('tok_s', 0)} tok/s | Whisper={c['ct157_saturno_batch'].get('whisper_ok')} | PDF2MD={c['ct157_saturno_batch'].get('pdf2md_ok')}",
    ]
    summary = "\n".join(lines)
    if args.dry_run:
        print(summary)
        return 0 if not rep["failures"] else 1

    prio = "4" if rep["failures"] else "2"
    title = "Benchmark Semanal IA: DEGRADADO" if rep["failures"] else "Benchmark Semanal IA: Todo OK"
    headers = {"Title": title, "Priority": prio, "Tags": "bar_chart,robot"}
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
    print("AI_BENCHMARK_SENT failures=", len(rep["failures"]))
    return 0 if not rep["failures"] else 1


if __name__ == "__main__":
    sys.exit(main())
