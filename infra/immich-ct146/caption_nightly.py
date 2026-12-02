#!/usr/bin/env python3
"""Nightly VLM photo captioner for Immich using centralized Urano Vulkan LLM Hub (CT 155, qwen3-vl-4b)."""
import argparse
import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request

from PIL import Image

VLM_API_URL = os.environ.get("VLM_API_URL", "http://192.168.1.91:8080/v1/chat/completions")
VLM_MODEL = os.environ.get("VLM_MODEL", "qwen3-vl-4b")
VLM_API_KEY = os.environ.get("VLM_API_KEY", "local-homelab")
DEFAULT_LIMIT = int(os.environ.get("MAX_ASSETS", "100"))
ENV_FILE = os.environ.get("IMMICH_ENV_FILE", "/etc/immich-vlm/api.env")
MAX_IMAGE_SIDE = int(os.environ.get("MAX_IMAGE_SIDE", "1024"))

PROMPT_ES = (
    "Describe brevemente esta fotografía en español en una o dos frases claras y naturales "
    "(sujetos u objetos principales, lugar o entorno y texto relevante si es legible). "
    "Responde solo con la descripción, sin introducciones ni etiquetas."
)


NTFY_URL = os.environ.get("NTFY_URL", "http://192.168.1.92:18080/homelab-alerts")


def send_ntfy(ok: int, err: int, total: int, elapsed_s: float, err_samples: list[str]) -> None:
    token = os.environ.get("NTFY_TOKEN", "").strip()
    if not token and os.path.exists("/etc/immich-vlm/ntfy.env"):
        env = load_env("/etc/immich-vlm/ntfy.env")
        token = env.get("NTFY_TOKEN", "").strip()
    if ok == 0 and err > 0:
        title = f"Immich VLM Nocturno: FALLO (0/{total})"
        prio, tags = "4", "warning,camera"
    elif err > 0:
        title = f"Immich VLM Nocturno: {ok}/{total} OK ({err} err)"
        prio, tags = "2", "camera,sparkles"
    else:
        title = f"Immich VLM Nocturno: {ok}/{total} OK"
        prio, tags = "2", "camera,sparkles"
    lines = [
        f"Modelo: `{VLM_MODEL}` (CT 155 Vulkan)",
        f"Procesadas: **{ok}/{total}** | Errores: **{err}** | Duración: **{elapsed_s:.0f}s**",
    ]
    if err_samples:
        lines.append("Errores: " + "; ".join(err_samples[:3]))
    headers = {"Title": title, "Priority": prio, "Tags": tags, "Markdown": "yes"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(NTFY_URL, data="\n".join(lines).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            r.read()
    except Exception as e:
        print(f"[immich-vlm] WARN: ntfy notification skipped ({e})", flush=True)


def load_env(path: str) -> dict:
    env = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip("\"\x27")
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


def normalize_to_jpeg(img_bytes: bytes) -> bytes:
    """Convert WebP/PNG/etc. thumbnails from Immich to RGB JPEG compatible with llama-server."""
    if img_bytes[:3] == b"\xff\xd8\xff":
        return img_bytes
    with Image.open(io.BytesIO(img_bytes)) as im:
        if im.mode != "RGB":
            im = im.convert("RGB")
        if max(im.size) > MAX_IMAGE_SIDE:
            im.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
        out = io.BytesIO()
        im.save(out, format="JPEG", quality=85, optimize=True)
        return out.getvalue()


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
    jpeg_bytes = normalize_to_jpeg(img_bytes)
    b64 = base64.b64encode(jpeg_bytes).decode("ascii")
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
        VLM_API_URL,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {VLM_API_KEY}",
        },
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        res = json.loads(r.read().decode("utf-8"))
    text = (res["choices"][0]["message"]["content"] or "").strip()
    if "</think>" in text:
        text = text.split("</think>", 1)[1].strip()
    return " ".join(text.split())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    env = load_env(ENV_FILE)
    base_url = env.get("IMMICH_URL", "http://127.0.0.1:2283").rstrip("/")
    api_key = env["IMMICH_API_KEY"]

    assets = find_uncaptioned_assets(base_url, api_key, args.limit)
    print(f"[immich-vlm] Found {len(assets)} uncaptioned photos (limit={args.limit}, dry_run={args.dry_run}, hub={VLM_API_URL}, model={VLM_MODEL})", flush=True)
    if not assets:
        return 0

    t_start = time.time()
    ok, err = 0, 0
    err_samples: list[str] = []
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
            if len(err_samples) < 3:
                err_samples.append(f"{fname}: {e}")
            print(f"  [{idx}/{len(assets)}] {fname}: ERROR {e}", flush=True)

    elapsed_s = time.time() - t_start
    print(f"[immich-vlm] Done: ok={ok}, errors={err} in {elapsed_s:.0f}s. Hub CT155 auto-unloads model after 300s idle.", flush=True)
    if not args.dry_run and (ok > 0 or err > 0):
        send_ntfy(ok, err, len(assets), elapsed_s, err_samples)
    return 0 if ok > 0 or err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
