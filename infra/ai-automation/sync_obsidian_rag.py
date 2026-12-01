#!/usr/bin/env python3
"""Incremental SHA256 sync of Obsidian Vault (excluding work/) into Open WebUI ChromaDB using Jupiter bge-m3 (CT 156)."""
import glob
import hashlib
import json
import os
import re
import urllib.request
from datetime import datetime
import chromadb

VAULT_DIR = os.environ.get("VAULT_DIR", "/opt/open-webui/data/obsidian-vault")
CHROMA_PATH = os.environ.get("CHROMA_PATH", "/opt/open-webui/data/vector_db")
STATE_PATH = os.environ.get("STATE_PATH", "/opt/open-webui/data/obsidian_rag_state_bge_m3.json")
COLLECTION_NAME = os.environ.get("COLLECTION_NAME", "boveda-obsidian")
EMBED_URL = os.environ.get("EMBED_URL", "http://192.168.1.90:8081/v1/embeddings")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "bge-m3")
EXCLUDED_TOP_DIRS = {"work", ".obsidian", ".trash", ".git", "excalidraw"}


def embed_batch(texts: list[str]) -> list[list[float]]:
    out = []
    for i in range(0, len(texts), 16):
        batch = [t[:2800] for t in texts[i:i + 16]]
        payload = json.dumps({"model": EMBED_MODEL, "input": batch}).encode("utf-8")
        req = urllib.request.Request(
            EMBED_URL,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=180) as r:
            res = json.loads(r.read().decode("utf-8"))
        items = sorted(res["data"], key=lambda x: x["index"])
        out.extend([it["embedding"] for it in items])
    return out


def chunk_markdown(content: str, max_chars: int = 1200) -> list[str]:
    sections = re.split(r"(?=\n#{1,4}\s)", content)
    chunks = []
    for sec in sections:
        sec = sec.strip()
        if not sec:
            continue
        if len(sec) <= max_chars:
            chunks.append(sec)
        else:
            paragraphs = sec.split("\n\n")
            cur = ""
            for p in paragraphs:
                if len(cur) + len(p) < max_chars:
                    cur += ("\n\n" if cur else "") + p
                else:
                    if cur:
                        chunks.append(cur)
                    cur = p
            if cur:
                chunks.append(cur)
    return chunks


def main() -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] Incremental RAG bge-m3 sync starting...", flush=True)

    state = {}
    if os.path.exists(STATE_PATH):
        try:
            state = json.load(open(STATE_PATH, encoding="utf-8"))
        except Exception:
            state = {}

    client = chromadb.PersistentClient(path=CHROMA_PATH)
    collection = client.get_or_create_collection(name=COLLECTION_NAME, metadata={"hnsw:space": "cosine"})

    # Reset collection if existing vectors do not match bge-m3 1024d
    if collection.count() > 0:
        sample = collection.peek(limit=1)
        embs = sample.get("embeddings")
        if embs is not None and len(embs) > 0 and len(embs[0]) != 1024:
            print(f"Resetting legacy {len(embs[0])}d collection to 1024d bge-m3...", flush=True)
            client.delete_collection(name=COLLECTION_NAME)
            collection = client.create_collection(name=COLLECTION_NAME, metadata={"hnsw:space": "cosine"})
            state = {}

    md_files = sorted(glob.glob(f"{VAULT_DIR}/**/*.md", recursive=True))
    seen = set()
    updated_files, skipped_files, added_chunks = 0, 0, 0

    for filepath in md_files:
        rel_path = os.path.relpath(filepath, VAULT_DIR)
        parts = rel_path.split(os.sep)
        if any(p.startswith(".") for p in parts) or (parts and parts[0].lower() in EXCLUDED_TOP_DIRS):
            continue
        try:
            content = open(filepath, "r", encoding="utf-8", errors="ignore").read()
        except Exception:
            continue
        if not content.strip():
            continue
        seen.add(rel_path)
        sha = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
        if state.get(rel_path) == sha:
            skipped_files += 1
            continue

        # Remove old chunks for this file before upserting
        try:
            collection.delete(where={"source": rel_path})
        except Exception:
            pass

        title = os.path.splitext(os.path.basename(filepath))[0]
        chunks = chunk_markdown(content)
        if not chunks:
            continue
        embs = embed_batch(chunks)
        collection.upsert(
            documents=chunks,
            embeddings=embs,
            metadatas=[{"source": rel_path, "title": title, "chunk_index": i} for i in range(len(chunks))],
            ids=[f"{rel_path}::chunk_{i}" for i in range(len(chunks))],
        )
        state[rel_path] = sha
        updated_files += 1
        added_chunks += len(chunks)
        if updated_files % 10 == 0:
            json.dump(state, open(STATE_PATH, "w", encoding="utf-8"), indent=2)
            print(f"  progress: updated={updated_files} skipped={skipped_files} chunks={added_chunks}", flush=True)

    # Prune deleted files
    for stale in set(state.keys()) - seen:
        try:
            collection.delete(where={"source": stale})
        except Exception:
            pass
        state.pop(stale, None)

    json.dump(state, open(STATE_PATH, "w", encoding="utf-8"), indent=2)
    print(f"DONE: updated={updated_files} skipped={skipped_files} added_chunks={added_chunks} total_vectors={collection.count()}", flush=True)


if __name__ == "__main__":
    main()
