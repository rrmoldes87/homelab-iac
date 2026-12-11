#!/usr/bin/env python3
"""Auto-tag & summarize untagged Linkding bookmarks using local Urano Vulkan LLM (CT 155, qwen3-4b)."""
import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request

LINKDING_URL = os.environ.get("LINKDING_URL", "http://192.168.1.92:18140").rstrip("/")
LINKDING_TOKEN = os.environ.get("LINKDING_TOKEN", "")
LLM_URL = os.environ.get("LLM_URL", "http://192.168.1.91:8080/v1/chat/completions")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3-4b")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "local-homelab")
MAX_BOOKMARKS = int(os.environ.get("MAX_BOOKMARKS", "15"))


def ld_req(path: str, method: str = "GET", body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Token {LINKDING_TOKEN}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{LINKDING_URL}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def classify_bookmark(bm: dict) -> tuple[list[str], str]:
    info = (
        f"URL: {bm.get('url','')}\n"
        f"Title: {bm.get('title') or bm.get('website_title') or ''}\n"
        f"Description: {(bm.get('description') or bm.get('website_description') or '')[:400]}"
    )
    prompt = (
        "Clasifica este marcador web. Devuelve SOLO JSON válido con dos campos:\n"
        '{"tags": ["tag1", "tag2", "tag3"], "summary": "Resumen en 1 frase corta en español"}\n'
        "Reglas: entre 3 y 5 tags cortos en minúsculas sin espacios (usa guiones), en español o términos técnicos estándar "
        "(homelab, linux, ia, docker, proxmox, devops, seguridad, youtube, productividad).\n\n" + info
    )
    payload = {
        "model": LLM_MODEL,
        "temperature": 0.1,
        "max_tokens": 180,
        "messages": [
            {"role": "system", "content": "Responde únicamente con JSON válido sin markdown."},
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        LLM_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_API_KEY}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        res = json.loads(r.read().decode("utf-8"))
    raw = res["choices"][0]["message"]["content"].strip()
    m = re.search(r"\{.*\}", raw, re.S)
    parsed = json.loads(m.group(0) if m else raw)
    tags = [re.sub(r"[^a-z0-9\-]", "", t.lower().replace(" ", "-")) for t in parsed.get("tags", [])]
    tags = [t for t in tags if t][:5]
    if "ai-tagged" not in tags:
        tags.append("ai-tagged")
    summary = (parsed.get("summary") or "").strip()
    return tags, summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not LINKDING_TOKEN:
        print("ERROR: LINKDING_TOKEN not set", file=sys.stderr)
        return 1

    res = ld_req(f"/api/bookmarks/?q={urllib.parse.quote('!untagged')}&limit={MAX_BOOKMARKS}")
    items = [b for b in res.get("results", []) if not b.get("tag_names")]
    if not items:
        print("LINKDING_AI_OK: 0 untagged bookmarks (GPU not woken).")
        return 0

    done = 0
    for bm in items:
        tags, summary = classify_bookmark(bm)
        notes = bm.get("notes") or ""
        new_notes = notes if notes.strip() else summary
        if args.dry_run:
            print(f"[DRY-RUN] #{bm['id']} {bm.get('url')} -> tags={tags} | {new_notes}")
        else:
            ld_req(f"/api/bookmarks/{bm['id']}/", method="PATCH", body={"tag_names": tags, "notes": new_notes})
            print(f"[TAGGED] #{bm['id']} -> {tags}")
        done += 1
    print(f"LINKDING_AI_DONE: processed={done}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
