"""OpenAI-compatible STT/TTS HTTP bridge over Wyoming (Whisper + Piper) with zero duplicate model RAM."""
import asyncio
import io
import os
import subprocess
import wave
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.tts import Synthesize

WHISPER_HOST = os.environ.get("WHISPER_HOST", "wyoming-whisper")
WHISPER_PORT = int(os.environ.get("WHISPER_PORT", "10300"))
PIPER_HOST = os.environ.get("PIPER_HOST", "wyoming-piper")
PIPER_PORT = int(os.environ.get("PIPER_PORT", "10200"))
DEFAULT_LANG = os.environ.get("DEFAULT_LANGUAGE", "es")

app = FastAPI(title="Homelab Wyoming OpenAI Audio Bridge")


@app.get("/health")
async def health():
    return {"status": "ok", "whisper": f"{WHISPER_HOST}:{WHISPER_PORT}", "piper": f"{PIPER_HOST}:{PIPER_PORT}"}


@app.get("/v1/models")
async def models():
    return {
        "object": "list",
        "data": [
            {"id": "whisper-1", "object": "model"},
            {"id": "tts-1", "object": "model"},
        ],
    }


def _to_pcm16k(raw_bytes: bytes) -> bytes:
    import tempfile
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        tf.write(raw_bytes)
        tpath = tf.name
    try:
        proc = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error",
                "-i", tpath,
                "-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1",
            ],
            capture_output=True,
            check=False,
        )
    finally:
        if os.path.exists(tpath):
            os.unlink(tpath)
    if proc.returncode != 0 or not proc.stdout:
        raise HTTPException(status_code=400, detail=f"ffmpeg decode failed: {proc.stderr.decode(errors='ignore')[:200]}")
    return proc.stdout


@app.post("/v1/audio/transcriptions")
async def transcribe(
    file: UploadFile = File(...),
    model: str = Form("whisper-1"),
    language: str = Form(DEFAULT_LANG),
    response_format: str = Form("json"),
):
    raw = await file.read()
    pcm = await asyncio.to_thread(_to_pcm16k, raw)
    text = ""
    async with AsyncTcpClient(WHISPER_HOST, WHISPER_PORT) as client:
        await client.write_event(Transcribe(language=language or DEFAULT_LANG).event())
        await client.write_event(AudioStart(rate=16000, width=2, channels=1).event())
        chunk_size = 16000 * 2  # 1s chunks
        for i in range(0, len(pcm), chunk_size):
            await client.write_event(AudioChunk(rate=16000, width=2, channels=1, audio=pcm[i:i + chunk_size]).event())
        await client.write_event(AudioStop().event())
        while True:
            event = await client.read_event()
            if event is None:
                break
            if Transcript.is_type(event.type):
                text = Transcript.from_event(event).text.strip()
                break
    if response_format == "text":
        return Response(content=text, media_type="text/plain")
    return {"text": text}


class SpeechRequest(BaseModel):
    model: str = "tts-1"
    input: str
    voice: str = "es_ES-davefx-medium"
    response_format: str = "mp3"


def _encode_audio(wav_bytes: bytes, fmt: str) -> tuple[bytes, str]:
    if fmt == "wav":
        return wav_bytes, "audio/wav"
    codec = "libmp3lame" if fmt == "mp3" else "libopus"
    out_fmt = "mp3" if fmt == "mp3" else "ogg"
    mime = "audio/mpeg" if fmt == "mp3" else "audio/ogg"
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-c:a", codec, "-f", out_fmt, "pipe:1"],
        input=wav_bytes,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return wav_bytes, "audio/wav"
    return proc.stdout, mime


@app.post("/v1/audio/speech")
async def speech(req: SpeechRequest):
    if not req.input.strip():
        raise HTTPException(status_code=400, detail="empty input")
    pcm_chunks = []
    rate, width, channels = 22050, 2, 1
    async with AsyncTcpClient(PIPER_HOST, PIPER_PORT) as client:
        await client.write_event(Synthesize(text=req.input).event())
        while True:
            event = await client.read_event()
            if event is None:
                break
            if AudioStart.is_type(event.type):
                info = AudioStart.from_event(event)
                rate, width, channels = info.rate, info.width, info.channels
            elif AudioChunk.is_type(event.type):
                pcm_chunks.append(AudioChunk.from_event(event).audio)
            elif AudioStop.is_type(event.type):
                break
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(width)
        wf.setframerate(rate)
        wf.writeframes(b"".join(pcm_chunks))
    out, mime = await asyncio.to_thread(_encode_audio, buf.getvalue(), req.response_format)
    return Response(content=out, media_type=mime)
