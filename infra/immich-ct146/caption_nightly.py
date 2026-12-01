#!/usr/bin/env python3
"""Nightly VLM photo captioner for Immich using centralized ai-llama-swap (CT 155, qwen3-vl-4b on Intel Iris Xe)."""
import argparse
import base64
import json
import os
import time
import urllib.request

VLM_ENDPOINT = os.environ.get("VLM_ENDPOINT", "http://192.168.1.91:8080/v1/chat/completions")
VLM_MODEL = os.environ.get("VLM_MODEL", "qwen3-vl-4b")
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
        VLM_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    # First call may trigger on-demand load in ai-llama-swap (timeout 180s)
    with urllib.request.urlopen(req, timeout=180) as r:
        res = json.loads(r.read().decode("utf-8"))
    text = (res["choices"][0]["message"]["content"] or "").strip()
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
    print(f"[immich-vlm] Found {len(assets)} uncaptioned photos -> {VLM_ENDPOINT} ({VLM_MODEL})", flush=True)
    if not assets:
        return

    ok, err = 0, 0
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
    print(f"[immich-vlm] Done: ok={ok}, errors={err}. (ai-llama-swap auto-unloads after TTL 300s)", flush=True)


if __name__ == "__main__":
    main()
