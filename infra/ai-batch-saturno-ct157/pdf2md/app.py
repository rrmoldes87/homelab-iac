"""Lightweight PDF/Office/HTML to Markdown microservice for RAG, Obsidian, Open WebUI and n8n."""
import os
import tempfile
from fastapi import FastAPI, File, HTTPException, UploadFile
from markitdown import MarkItDown

app = FastAPI(title="Homelab PDF-to-Markdown Converter (CT 157)")
md = MarkItDown()


@app.get("/health")
def health():
    return {"status": "ok", "engine": "markitdown"}


@app.post("/convert")
async def convert(file: UploadFile = File(...)):
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    suffix = os.path.splitext(file.filename or "doc.pdf")[1] or ".pdf"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    try:
        res = md.convert(tmp_path)
        text = (res.text_content or "").strip()
        return {
            "filename": file.filename,
            "chars": len(text),
            "markdown": text,
        }
    except Exception as e:
        raise HTTPException(status_code=422, detail=str(e))
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
