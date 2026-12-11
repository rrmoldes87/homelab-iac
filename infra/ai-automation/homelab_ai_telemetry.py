#!/usr/bin/env python3
"""Lightweight AI execution telemetry collector for llama-swap hubs (CT 155 Urano & CT 157 Saturno).

Polls /api/metrics/activity, /api/metrics/stats and /running every 15s,
ships deduplicated structured execution events to VictoriaLogs, and exposes
Prometheus metrics on :9118/metrics for the Grafana Homelab IA dashboard.
"""
import http.server
import json
import os
import pathlib
import threading
import time
import urllib.error
import urllib.request

HUBS = [
    ("urano-ct155", os.environ.get("URANO_HUB_URL", "http://192.168.1.91:8080")),
    ("saturno-ct157", os.environ.get("SATURNO_HUB_URL", "http://192.168.1.89:8080")),
]
VLOGS_INGEST_URL = os.environ.get(
    "VLOGS_INGEST_URL",
    "http://127.0.0.1:9428/insert/jsonline?_stream_fields=app,node,model,client&_msg_field=_msg&_time_field=_time",
)
STATE_PATH = pathlib.Path(os.environ.get("STATE_PATH", "/var/lib/homelab-ai-telemetry/state.json"))
PORT = int(os.environ.get("EXPORTER_PORT", "9118"))
POLL_SEC = int(os.environ.get("POLL_SEC", "15"))

CLIENT_MAP = {
    "192.168.1.94": "immich-vlm",
    "192.168.1.97": "ct151-ops",
    "192.168.1.174": "open-webui",
    "192.168.1.155": "hermes",
    "192.168.1.96": "traefik-ha",
    "192.168.1.98": "traefik-ha",
    "192.168.1.92": "vm103-apps",
    "192.168.1.163": "home-assistant",
    "192.168.1.214": "n8n",
    "192.168.1.91": "local-urano",
    "192.168.1.89": "local-saturno",
    "172.18.0.1": "local-host",
    "127.0.0.1": "local-host",
}

LOCK = threading.Lock()
STATE = {
    "seen": {},  # node -> list of recent seen keys (capped to 2000)
    "exec_total": {},  # "node|model|client|status" -> int
    "in_tokens": {},  # "node|model|client" -> int
    "out_tokens": {},  # "node|model|client" -> int
    "last_gen_tps": {},  # "node|model" -> float
    "last_prompt_tps": {},  # "node|model" -> float
    "last_duration_ms": {},  # "node|model" -> float
}
RUNTIME = {
    "model_loaded": {},  # "node|model" -> 0/1
    "stats": {},  # node -> dict
    "hub_up": {},  # node -> 0/1
}


def load_state() -> None:
    if not STATE_PATH.exists():
        return
    try:
        saved = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        for k in STATE:
            if isinstance(saved.get(k), dict):
                STATE[k] = saved[k]
    except Exception:
        pass


def save_state() -> None:
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(STATE), encoding="utf-8")
        tmp.replace(STATE_PATH)
    except Exception:
        pass


def http_get_json(url: str, timeout: int = 5):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def map_client(src: str) -> str:
    ip = (src or "").replace("ip:", "").strip()
    if ip in CLIENT_MAP:
        return CLIENT_MAP[ip]
    return ip or "unknown"


def ship_vlogs(records: list) -> None:
    if not records:
        return
    body = ("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n").encode("utf-8")
    req = urllib.request.Request(
        VLOGS_INGEST_URL,
        data=body,
        headers={"Content-Type": "application/stream+json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            r.read()
    except Exception:
        pass


def poll_once() -> None:
    new_logs = []
    dirty = False

    for node, base in HUBS:
        try:
            # 1. Running models + known models
            running = http_get_json(f"{base}/running", timeout=4).get("running") or []
            running_ids = {m.get("model") for m in running if isinstance(m, dict) and m.get("model")}
            models_resp = http_get_json(f"{base}/v1/models", timeout=4).get("data") or []
            known_ids = {m.get("id") for m in models_resp if isinstance(m, dict) and m.get("id")}
            all_ids = known_ids | running_ids

            # 2. Aggregate stats
            stats = http_get_json(f"{base}/api/metrics/stats", timeout=4)

            # 3. Activity list
            act = http_get_json(f"{base}/api/metrics/activity", timeout=6).get("data") or []

            with LOCK:
                RUNTIME["hub_up"][node] = 1
                RUNTIME["stats"][node] = stats
                for mid in all_ids:
                    RUNTIME["model_loaded"][f"{node}|{mid}"] = 1 if mid in running_ids else 0

                seen_list = STATE["seen"].setdefault(node, [])
                seen_set = set(seen_list)

                # Process oldest first so last_* reflects newest execution
                for item in reversed(act):
                    key = item.get("capture_id") or (str(item.get("timestamp")) + "_" + str(item.get("id")))
                    if key in seen_set:
                        continue
                    seen_set.add(key)
                    seen_list.append(key)
                    dirty = True

                    model = str(item.get("model") or "unknown")
                    client = map_client(item.get("src", ""))
                    status = str(item.get("resp_status_code") or 0)
                    tok = item.get("tokens") or {}
                    in_tok = max(0, int(tok.get("input_tokens") or 0))
                    out_tok = max(0, int(tok.get("output_tokens") or 0))
                    p_tps = float(tok.get("prompt_per_second") or 0.0)
                    g_tps = float(tok.get("tokens_per_second") or 0.0)
                    dur_ms = float(item.get("duration_ms") or 0.0)
                    ts = item.get("timestamp") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

                    ek = f"{node}|{model}|{client}|{status}"
                    tk = f"{node}|{model}|{client}"
                    mk = f"{node}|{model}"
                    STATE["exec_total"][ek] = STATE["exec_total"].get(ek, 0) + 1
                    STATE["in_tokens"][tk] = STATE["in_tokens"].get(tk, 0) + in_tok
                    STATE["out_tokens"][tk] = STATE["out_tokens"].get(tk, 0) + out_tok
                    if g_tps > 0:
                        STATE["last_gen_tps"][mk] = g_tps
                    if p_tps > 0:
                        STATE["last_prompt_tps"][mk] = p_tps
                    if dur_ms > 0:
                        STATE["last_duration_ms"][mk] = dur_ms

                    msg = (
                        f"[{node}] {model} | client={client} | HTTP {status} | "
                        f"in={in_tok} out={out_tok} tok | gen={g_tps:.1f} tok/s | "
                        f"prefill={p_tps:.1f} tok/s | {dur_ms:.0f} ms"
                    )
                    new_logs.append({
                        "_time": ts,
                        "_msg": msg,
                        "app": "ai-execution",
                        "node": node,
                        "model": model,
                        "client": client,
                        "status_code": status,
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                        "gen_tps": round(g_tps, 2),
                        "prompt_tps": round(p_tps, 2),
                        "duration_ms": round(dur_ms, 1),
                    })

                if len(seen_list) > 2000:
                    STATE["seen"][node] = seen_list[-2000:]
        except Exception:
            with LOCK:
                RUNTIME["hub_up"][node] = 0

    if new_logs:
        ship_vlogs(new_logs)
    if dirty:
        with LOCK:
            save_state()


def esc(v: str) -> str:
    return str(v).replace("\\", "\\\\").replace("\"", "\\\"")


def render_metrics() -> str:
    lines = []
    with LOCK:
        lines.append("# HELP homelab_ai_hub_up Whether llama-swap hub is reachable (1=up)")
        lines.append("# TYPE homelab_ai_hub_up gauge")
        for node, val in sorted(RUNTIME["hub_up"].items()):
            lines.append(f"homelab_ai_hub_up{{node=\"{esc(node)}\"}} {val}")

        lines.append("# HELP homelab_ai_model_loaded Whether model is currently loaded in GPU/RAM (1=loaded, 0=idle)")
        lines.append("# TYPE homelab_ai_model_loaded gauge")
        for k, val in sorted(RUNTIME["model_loaded"].items()):
            node, model = k.split("|", 1)
            lines.append(f"homelab_ai_model_loaded{{node=\"{esc(node)}\",model=\"{esc(model)}\"}} {val}")

        lines.append("# HELP homelab_ai_executions_total Total LLM executions by node, model, client and HTTP status")
        lines.append("# TYPE homelab_ai_executions_total counter")
        for k, val in sorted(STATE["exec_total"].items()):
            node, model, client, status = k.split("|", 3)
            lines.append(f"homelab_ai_executions_total{{node=\"{esc(node)}\",model=\"{esc(model)}\",client=\"{esc(client)}\",status=\"{esc(status)}\"}} {val}")

        lines.append("# HELP homelab_ai_input_tokens_total Total prompt tokens processed")
        lines.append("# TYPE homelab_ai_input_tokens_total counter")
        for k, val in sorted(STATE["in_tokens"].items()):
            node, model, client = k.split("|", 2)
            lines.append(f"homelab_ai_input_tokens_total{{node=\"{esc(node)}\",model=\"{esc(model)}\",client=\"{esc(client)}\"}} {val}")

        lines.append("# HELP homelab_ai_output_tokens_total Total completion tokens generated")
        lines.append("# TYPE homelab_ai_output_tokens_total counter")
        for k, val in sorted(STATE["out_tokens"].items()):
            node, model, client = k.split("|", 2)
            lines.append(f"homelab_ai_output_tokens_total{{node=\"{esc(node)}\",model=\"{esc(model)}\",client=\"{esc(client)}\"}} {val}")

        lines.append("# HELP homelab_ai_last_gen_tps Last observed generation speed in tokens/sec")
        lines.append("# TYPE homelab_ai_last_gen_tps gauge")
        for k, val in sorted(STATE["last_gen_tps"].items()):
            node, model = k.split("|", 1)
            lines.append(f"homelab_ai_last_gen_tps{{node=\"{esc(node)}\",model=\"{esc(model)}\"}} {val:.3f}")

        lines.append("# HELP homelab_ai_last_prompt_tps Last observed prompt prefill speed in tokens/sec")
        lines.append("# TYPE homelab_ai_last_prompt_tps gauge")
        for k, val in sorted(STATE["last_prompt_tps"].items()):
            node, model = k.split("|", 1)
            lines.append(f"homelab_ai_last_prompt_tps{{node=\"{esc(node)}\",model=\"{esc(model)}\"}} {val:.3f}")

        lines.append("# HELP homelab_ai_last_duration_ms Last observed request duration in milliseconds")
        lines.append("# TYPE homelab_ai_last_duration_ms gauge")
        for k, val in sorted(STATE["last_duration_ms"].items()):
            node, model = k.split("|", 1)
            lines.append(f"homelab_ai_last_duration_ms{{node=\"{esc(node)}\",model=\"{esc(model)}\"}} {val:.1f}")

        lines.append("# HELP homelab_ai_gen_tps_p50 Hub p50 generation speed in tokens/sec")
        lines.append("# TYPE homelab_ai_gen_tps_p50 gauge")
        for node, st in sorted(RUNTIME["stats"].items()):
            p50 = float(((st.get("gen_histogram") or {}).get("p50")) or 0.0)
            lines.append(f"homelab_ai_gen_tps_p50{{node=\"{esc(node)}\"}} {p50:.3f}")

    return "\n".join(lines) + "\n"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/metrics":
            payload = render_metrics().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        elif self.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok\n")
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):
        return


def poll_loop() -> None:
    while True:
        poll_once()
        time.sleep(POLL_SEC)


def main() -> None:
    load_state()
    poll_once()
    t = threading.Thread(target=poll_loop, daemon=True)
    t.start()
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.serve_forever()


if __name__ == "__main__":
    main()
