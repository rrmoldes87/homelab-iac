#!/usr/bin/env python3
"""Nightly VLM photo captioner for Immich using ephemeral llama.cpp Vulkan on Intel iGPU."""
import argparse
import base64
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

VLM_CONTAINER = "immich-vlm-server"
VLM_IMAGE = os.environ.get("VLM_IMAGE", "ghcr.io/ggml-org/llama.cpp:server-vulkan")
VLM_MODEL = os.environ.get("VLM_MODEL", "Qwen3VL-2B-Instruct-Q4_K_M.gguf")
VLM_MMPROJ = os.environ.get("VLM_MMPROJ", "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf")
VLM_MODELS_DIR = os.environ.get("VLM_MODELS_DIR", "/opt/immich-vlm/models")
VLM_PORT = int(os.environ.get("VLM_PORT", "18090"))
DEFAULT_LIMIT = int(os.environ.get("MAX_ASSETS", "100"))
ENV_FILE = os.environ.get("IMMICH_ENV_FILE", "/etc/immich-vlm/api.env")

PROMPT_ES = (
    "Describe brevemente esta fotografía en español en una o dos frases claras y naturales "
    "(sujetos u objetos principales, lugar o entorno y texto relevante si es legible). "
    "Responde solo con la descripción, sin introducciones ni etiquetas."
)


def load_env(path: str) -> dict:
    env = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip("\"'")
    return env


def immich_req(url: str, api_key: str, method: str = "GET", body=None, raw: bool = False):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"x-api-key": api_key}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        payload = r.read()
        return payload if raw else json.loads(payload.decode("utf-8"))


def find_uncaptioned_assets(base_url: str, api_key: str, limit: int) -> list:
    candidates = []
    page = 1
    while len(candidates) < limit:
        res = immich_req(
            f"{base_url}/api/search/metadata",
            api_key,
            method="POST",
            body={"type": "IMAGE", "page": page, "size": 100, "withExif": True, "order": "desc"},
        )
        items = res.get("assets", {}).get("items", [])
        if not items:
            break
        for a in items:
            exif = a.get("exifInfo") or {}
            desc = (exif.get("description") or "").strip()
            if not desc:
                candidates.append(a)
                if len(candidates) >= limit:
                    break
        next_page = res.get("assets", {}).get("nextPage")
        if not next_page:
            break
        page = int(next_page)
    return candidates


def stop_vlm():
    subprocess.run(["docker", "rm", "-f", VLM_CONTAINER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start_vlm():
    stop_vlm()
    cmd = [
        "docker", "run", "-d",
        "--name", VLM_CONTAINER,
        "--network", "host",
        "--memory", "3584m",
        "--device", "/dev/dri:/dev/dri",
        "--group-add", "44",
        "--group-add", "992",
        "-v", f"{VLM_MODELS_DIR}:/models:ro",
        VLM_IMAGE,
        "-m", f"/models/{VLM_MODEL}",
        "--mmproj", f"/models/{VLM_MMPROJ}",
        "-ngl", "99",
        "-c", "2048",
        "--parallel", "1",
        "--host", "127.0.0.1",
        "--port", str(VLM_PORT),
        "-t", "4",
        "--cache-type-k", "q8_0",
        "--cache-type-v", "q8_0",
        "--no-ui",
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    deadline = time.time() + 120
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{VLM_PORT}/health", timeout=3) as r:
                if r.status == 200:
                    return
        except Exception:
            pass
        # Check container still alive
        chk = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", VLM_CONTAINER], capture_output=True, text=True)
        if chk.stdout.strip() != "true":
            logs = subprocess.run(["docker", "logs", "--tail", "30", VLM_CONTAINER], capture_output=True, text=True)
            raise RuntimeError(f"VLM container exited early:\n{logs.stdout}\n{logs.stderr}")
        time.sleep(2)
    raise TimeoutError("VLM server did not become healthy within 120s")


def caption_image(img_bytes: bytes) -> str:
    b64 = base64.b64encode(img_bytes).decode("ascii")
    payload = {
        "model": VLM_MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    {"type": "text", "text": PROMPT_ES},
                ],
            }
        ],
        "max_tokens": 120,
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        f"http://127.0.0.1:{VLM_PORT}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=90) as r:
        res = json.loads(r.read().decode("utf-8"))
    text = (res["choices"][0]["message"]["content"] or "").strip()
    # Strip any thinking tags if emitted
    if "</think>" in text:
        text = text.split("</think>", 1)[1].strip()
    return " ".join(text.split())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    env = load_env(ENV_FILE)
    base_url = env.get("IMMICH_URL", "http://127.0.0.1:2283").rstrip("/")
    api_key = env["IMMICH_API_KEY"]

    assets = find_uncaptioned_assets(base_url, api_key, args.limit)
    print(f"[immich-vlm] Found {len(assets)} uncaptioned photos (limit={args.limit}, dry_run={args.dry_run})", flush=True)
    if not assets:
        return

    signal.signal(signal.SIGTERM, lambda *_: (stop_vlm(), sys.exit(0)))

    t_boot = time.time()
    start_vlm()
    print(f"[immich-vlm] VLM server ready on Intel iGPU in {time.time() - t_boot:.1f}s", flush=True)

    ok, err = 0, 0
    try:
        for idx, asset in enumerate(assets, 1):
            aid = asset["id"]
            fname = asset.get("originalFileName", aid)
            t0 = time.time()
            try:
                thumb = immich_req(f"{base_url}/api/assets/{aid}/thumbnail?size=thumbnail", api_key, raw=True)
                desc = caption_image(thumb)
                dt = time.time() - t0
                if not desc:
                    err += 1
                    print(f"  [{idx}/{len(assets)}] {fname}: empty caption ({dt:.1f}s)", flush=True)
                    continue
                if not args.dry_run:
                    immich_req(f"{base_url}/api/assets/{aid}", api_key, method="PUT", body={"description": desc})
                ok += 1
                print(f"  [{idx}/{len(assets)}] {fname} ({dt:.1f}s): {desc}", flush=True)
            except Exception as e:
                err += 1
                print(f"  [{idx}/{len(assets)}] {fname}: ERROR {e}", flush=True)
    finally:
        stop_vlm()
        print(f"[immich-vlm] Done: ok={ok}, errors={err}. VLM container stopped (0 MB resident).", flush=True)


if __name__ == "__main__":
    main()
