"""Internal bge-m3 (CT156) + Qdrant (VM103) retrieval with explicit reviewed allowlist; no external LLM."""
import argparse, datetime, hashlib, json, os, pathlib, re, subprocess, urllib.request, uuid

COLLECTION = os.environ.get("SEMANTIC_COLLECTION", "homelab_notes_reviewed_bge_m3")
CORPUS = pathlib.Path("/home/<TU_USUARIO>/ObsidianVault/homelab")
ALLOW = [
    "services/Renovate.md",
    "infra/Reparto críticos y Jellyfin 2026-11-23.md",
    "services/Búsqueda local de notas.md",
]
EMBED_URL = os.environ.get("EMBED_URL", "http://192.168.1.90:8081/v1/embeddings")
RERANK_URL = os.environ.get("RERANK_URL", "http://192.168.1.90:8082/v1/rerank")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "bge-m3")
SECRET = re.compile(
    r"(?i)(?:password|passwd|token|api[_-]?key|secret)\s*[:=]\s*[\"\x27]?[^\s\"\x27]{5,}|-----BEGIN .*PRIVATE KEY|\bghp_[A-Za-z0-9]+"
)


def chunks(root, files):
    root = pathlib.Path(root).resolve()
    if root.name != "homelab":
        raise ValueError("Only homelab corpus permitted")
    result = []
    for name in files:
        file = root / name
        if file.is_symlink() or not file.resolve().is_relative_to(root) or file.suffix != ".md":
            raise ValueError("Unsafe corpus path")
        raw = file.read_text()
        if SECRET.search(raw):
            raise ValueError("Potential secret: refusing entire file")
        digest = hashlib.sha256(raw.encode()).hexdigest()
        for i, line in enumerate(raw.splitlines(), 1):
            if len(line.strip()) < 15:
                continue
            for start in range(0, len(line), 240):
                text = line[start : start + 240]
                result.append({
                    "source": name,
                    "line": i,
                    "quote": text,
                    "source_sha256": digest,
                    "indexed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "historical_hint": bool(re.search("históric|retirad|preexist|blocked|no completado", text, re.I)),
                })
    return result


def request(port, path, data=None, method=None):
    verb = method or ("POST" if data is not None else "GET")
    suffix = " --data-binary @-" if data is not None else ""
    command = [
        "ssh", "-i", "/home/<TU_USUARIO>/.ssh/proxmox_homelab_ed25519", "-o", "IdentitiesOnly=yes",
        "ubuntu@192.168.1.92",
        f"curl --max-time 90 -fsS -X {verb} -H 'Content-Type: application/json' http://192.168.1.92:{port}/{path}{suffix}",
    ]
    return json.loads(subprocess.check_output(command, input=json.dumps(data).encode() if data is not None else None, timeout=100))


def embed(texts):
    req = urllib.request.Request(
        EMBED_URL,
        data=json.dumps({"model": EMBED_MODEL, "input": texts}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as r:
        res = json.loads(r.read().decode("utf-8"))
    items = sorted(res["data"], key=lambda x: x["index"])
    return [it["embedding"] for it in items]


def rerank(query_text, docs):
    req = urllib.request.Request(
        RERANK_URL,
        data=json.dumps({"model": "bge-reranker-v2-m3", "query": query_text, "documents": docs}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        res = json.loads(r.read().decode("utf-8"))
    return {it["index"]: it["relevance_score"] for it in res.get("results", [])}


def build():
    docs = chunks(CORPUS, ALLOW)
    vectors = []
    for start in range(0, len(docs), 16):
        vectors.extend(embed([x["quote"] for x in docs[start : start + 16]]))
    existing = request(18100, "collections")["result"]["collections"]
    if any(c["name"] == COLLECTION for c in existing):
        raise RuntimeError("Collection exists: refuse replacement; query or choose reviewed version explicitly")
    request(18100, "collections/" + COLLECTION, {"vectors": {"size": len(vectors[0]), "distance": "Cosine"}}, "PUT")
    for start in range(0, len(docs), 16):
        points = [
            {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, d["source"] + ":" + str(i))), "vector": v, "payload": d}
            for i, (d, v) in enumerate(zip(docs[start : start + 16], vectors[start : start + 16]), start)
        ]
        request(18100, "collections/" + COLLECTION + "/points?wait=true", {"points": points}, "PUT")
    count = request(18100, "collections/" + COLLECTION + "/points/count", {"exact": True})["result"]["count"]
    assert count == len(docs)
    return {
        "collection": COLLECTION,
        "points": count,
        "sources": ALLOW,
        "embedding_model": f"{EMBED_MODEL} (CT156 1024d)",
        "external_provider": False,
    }


def query(term):
    data = request(18100, "collections/" + COLLECTION + "/points/search", {"vector": embed([term])[0], "limit": 8, "with_payload": True})
    hits = data["result"]
    scores = rerank(term, [h["payload"]["quote"] for h in hits]) if hits else {}
    out = []
    for idx, hit in enumerate(hits):
        p = hit["payload"]
        file = CORPUS / p["source"]
        unchanged = file.exists() and hashlib.sha256(file.read_bytes()).hexdigest() == p["source_sha256"]
        out.append({
            "score": hit["score"],
            "rerank_score": scores.get(idx),
            **p,
            "source_unchanged": unchanged,
            "validity": "source unchanged, operational validity requires reading current context" if unchanged else "STALE source changed or missing",
        })
    out.sort(key=lambda x: x["rerank_score"] if x["rerank_score"] is not None else x["score"], reverse=True)
    return out[:5]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["build", "query"])
    p.add_argument("--term")
    a = p.parse_args()
    print(json.dumps(build() if a.action == "build" else query(a.term), ensure_ascii=False, indent=2))
