"""FastAPI server for the lead agent (src_leadagent), on port 8001.

    GET  /     -> the lead agent page (static/leadagent.html)
    WS   /ws   -> one Pipecat pipeline per browser connection

Run:  python server_leadagent.py     then open http://localhost:8001
"""

import os
from contextlib import asynccontextmanager
from pathlib import Path

import certifi

# python.org builds of Python on macOS ship without CA certificates, so TLS to
# AssemblyAI fails with CERTIFICATE_VERIFY_FAILED. Point OpenSSL at certifi's
# bundle before any connection is made (an existing SSL_CERT_FILE wins).
os.environ.setdefault("SSL_CERT_FILE", certifi.where())

import uvicorn
from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse
from loguru import logger

from src_leadagent.bot import run_bot
from src_leadagent.config import settings
from src_leadagent.storage.customers import ensure_customers_collection
from src_leadagent.storage.mongo import ensure_collection

@asynccontextmanager
async def lifespan(app: FastAPI):
    await ensure_collection()  # voicebot.voicebot-history (call transcripts + metrics)
    await ensure_customers_collection()  # voicebot.customer_details (validated leads)
    yield


app = FastAPI(title="Pipecat Lead Agent", lifespan=lifespan)
STATIC = Path(__file__).parent / "static"


@app.get("/")
async def index():
    return FileResponse(STATIC / "leadagent.html")


@app.get("/health")
async def health():
    return {"ok": True, "llm": settings.ollama_model, "stt": settings.stt_model, "tts": settings.tts_model}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    logger.info("WebSocket accepted")
    try:
        await run_bot(websocket)
    except Exception as e:  # keep the server alive if one session fails
        logger.exception(f"Session error: {e}")


if __name__ == "__main__":
    if not settings.assemblyai_api_key:
        raise SystemExit("ASSEMBLYAI_API_KEY is missing. Copy .env.example to .env and fill it in.")
    # Bind on all interfaces, but open the page via localhost: browsers only
    # allow the microphone on secure origins, and http://0.0.0.0 is not one.
    logger.info("Open http://localhost:8001 in your browser (not 0.0.0.0)")
    uvicorn.run(app, host="0.0.0.0", port=8001)
