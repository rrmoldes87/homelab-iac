#!/usr/bin/env python3
"""Hermes CLI bridge to the 3-node Homelab Local AI cluster (CT155 Urano / CT156 Jupiter / CT157 Saturno)."""
import argparse
import base64
import json
import mimetypes
import os
import ssl
import sys
import urllib.request
import uuid

AI_HUB_URL = os.environ.get("HOMELAB_AI_HUB_URL", "https://ai-hub.lan.<TU_DOMINIO>/v1").rstrip("/")
AUDIO_URL = os.environ.get("HOMELAB_AUDIO_URL", "http://192.168.1.90:8083/v1").rstrip("/")
EMBED_URL = os.environ.get("HOMELAB_EMBED_URL", "http://192.168.1.90:8081/v1").rstrip("/")
RERANK_URL = os.environ.get("HOMELAB_RERANK_URL", "http://192.168.1.90:8082/v1").rstrip("/")
PDF2MD_URL = os.environ.get("HOMELAB_PDF2MD_URL", "http://192.168.1.89:8085").rstrip("/")
RECEIPT_WEBHOOK = os.environ.get("HOMELAB_RECEIPT_WEBHOOK", "http://192.168.1.214:5678/webhook/homelab-receipt-vision")
API_KEY = os.environ.get("HOMELAB_AI_KEY", "local-homelab")


def _req(url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 180) -> bytes:
    hdrs = dict(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _multipart(field_name: str, file_path: str, extra_fields: dict[str, str] | None = None) -> tuple[bytes, str]:
    boundary = f"----HomelabBoundary{uuid.uuid4().hex}"
    parts = []
    for k, v in (extra_fields or {}).items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    fname = os.path.basename(file_path)
    mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
    with open(file_path, "rb") as f:
        fbytes = f.read()
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field_name}\"; filename=\"{fname}\"\r\n"
        f"Content-Type: {mime}\r\n\r\n".encode() + fbytes + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def cmd_health(_args) -> int:
    checks = {}
    for name, url in [
        ("ha_failover", f"{AI_HUB_URL}/models"),
        ("ct156_embed", "http://192.168.1.90:8081/health"),
        ("ct156_rerank", "http://192.168.1.90:8082/health"),
        ("ct156_audio", "http://192.168.1.90:8083/health"),
        ("ct157_pdf2md", f"{PDF2MD_URL}/health"),
        ("ct157_whisper", "http://192.168.1.89:9000/openapi.json"),
    ]:
        try:
            raw = _req(url, timeout=8)
            checks[name] = "ok" if raw else "empty"
        except Exception as e:
            checks[name] = f"error: {e}"
    print(json.dumps(checks, indent=2, ensure_ascii=False))
    return 0 if all(v == "ok" for v in checks.values()) else 1


def cmd_chat(args) -> int:
    prompt = args.prompt if args.prompt != "-" else sys.stdin.read()
    payload = {
        "model": args.model,
        "temperature": args.temperature,
        "max_tokens": args.max_tokens,
        "messages": [
            {"role": "system", "content": args.system},
            {"role": "user", "content": prompt},
        ],
    }
    raw = _req(
        f"{AI_HUB_URL}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"},
        timeout=360,
    )
    res = json.loads(raw.decode("utf-8"))
    print(res["choices"][0]["message"]["content"].strip())
    return 0


def cmd_vision(args) -> int:
    mime = mimetypes.guess_type(args.image)[0] or "image/jpeg"
    with open(args.image, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    payload = {
        "model": "qwen3-vl-4b",
        "temperature": 0.2,
        "max_tokens": args.max_tokens,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                {"type": "text", "text": args.prompt},
            ],
        }],
    }
    raw = _req(
        f"{AI_HUB_URL}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"},
        timeout=240,
    )
    res = json.loads(raw.decode("utf-8"))
    print(res["choices"][0]["message"]["content"].strip())
    return 0


def cmd_transcribe(args) -> int:
    body, ctype = _multipart("file", args.audio, {"model": "whisper-1", "language": args.language})
    raw = _req(f"{AUDIO_URL}/audio/transcriptions", data=body, headers={"Content-Type": ctype}, timeout=180)
    print(json.loads(raw.decode("utf-8")).get("text", "").strip())
    return 0


def cmd_speak(args) -> int:
    payload = {"model": "tts-1", "input": args.text, "voice": args.voice, "response_format": args.format}
    audio = _req(
        f"{AUDIO_URL}/audio/speech",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        timeout=120,
    )
    with open(args.output, "wb") as f:
        f.write(audio)
    print(f"OK: {args.output} ({len(audio)} bytes)")
    return 0


def cmd_pdf2md(args) -> int:
    body, ctype = _multipart("file", args.file)
    raw = _req(f"{PDF2MD_URL}/convert", data=body, headers={"Content-Type": ctype}, timeout=120)
    res = json.loads(raw.decode("utf-8"))
    print(res.get("markdown", ""))
    return 0


def cmd_receipt(args) -> int:
    body, ctype = _multipart("data", args.image)
    hdrs = {"Content-Type": ctype}
    if args.homebox_token:
        hdrs["x-homebox-token"] = args.homebox_token
    if args.location_id:
        hdrs["x-homebox-location-id"] = args.location_id
    raw = _req(RECEIPT_WEBHOOK, data=body, headers=hdrs, timeout=240)
    print(raw.decode("utf-8", errors="replace"))
    return 0


def cmd_rerank(args) -> int:
    payload = {"model": "bge-reranker-v2-m3", "query": args.query, "documents": args.documents}
    raw = _req(f"{RERANK_URL}/rerank", data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, timeout=60)
    print(json.dumps(json.loads(raw.decode("utf-8")), indent=2, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="local-ai", description="Hermes bridge to Homelab Local AI cluster")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("health")

    p_chat = sub.add_parser("chat")
    p_chat.add_argument("model", help="qwen3-1.7b | qwen3-4b | gemma-3-4b | qwen2.5-coder-7b | qwen3-30b-a3b")
    p_chat.add_argument("prompt", help="Prompt text or '-' to read stdin")
    p_chat.add_argument("--system", default="Responde en español de forma concisa y técnica.")
    p_chat.add_argument("--temperature", type=float, default=0.2)
    p_chat.add_argument("--max-tokens", type=int, default=600)

    p_vis = sub.add_parser("vision")
    p_vis.add_argument("image")
    p_vis.add_argument("prompt", nargs="?", default="Describe esta imagen en español de forma clara y concisa.")
    p_vis.add_argument("--max-tokens", type=int, default=300)

    p_tr = sub.add_parser("transcribe")
    p_tr.add_argument("audio")
    p_tr.add_argument("--language", default="es")

    p_sp = sub.add_parser("speak")
    p_sp.add_argument("text")
    p_sp.add_argument("output")
    p_sp.add_argument("--voice", default="es_ES-davefx-medium")
    p_sp.add_argument("--format", default="mp3")

    p_pdf = sub.add_parser("pdf2md")
    p_pdf.add_argument("file")

    p_rec = sub.add_parser("receipt")
    p_rec.add_argument("image")
    p_rec.add_argument("--homebox-token", default="")
    p_rec.add_argument("--location-id", default="")

    p_rr = sub.add_parser("rerank")
    p_rr.add_argument("query")
    p_rr.add_argument("documents", nargs="+")

    args = ap.parse_args()
    return {
        "health": cmd_health,
        "chat": cmd_chat,
        "vision": cmd_vision,
        "transcribe": cmd_transcribe,
        "speak": cmd_speak,
        "pdf2md": cmd_pdf2md,
        "receipt": cmd_receipt,
        "rerank": cmd_rerank,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
