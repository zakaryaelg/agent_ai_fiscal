"""FastAPI web server for the Fiscal Law PDF Extractor & Gemini AI Agent."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent import (
    DEFAULT_MODEL,
    SUPPORTED_MODELS,
    ask_fiscal_agent,
    read_pdf_pages,
    search_fiscal_documents,
)
from extractor import (
    BASE_DIR,
    DB_PATH,
    SUMMARY_JSON_PATH,
    UPLOADS_DIR,
    extract_and_index,
)

load_dotenv(BASE_DIR / ".env")

STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Fiscal Law AI Agent (Gemini Free Tier)", version="1.0.0")
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    api_key: Optional[str] = None
    model: str = DEFAULT_MODEL
    selected_doc: Optional[str] = None
    previous_interaction_id: Optional[str] = None


class ReindexRequest(BaseModel):
    force: bool = False


def _load_summary() -> dict:
    if SUMMARY_JSON_PATH.exists():
        return json.loads(SUMMARY_JSON_PATH.read_text(encoding="utf-8"))
    return {
        "total_documents": 0,
        "total_pages": 0,
        "total_pages_with_text": 0,
        "total_chunks": 0,
        "categories": {},
        "fiscal_topics_coverage": {},
        "documents": [],
    }


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
def status():
    summary = _load_summary()
    has_env_key = bool(os.environ.get("GEMINI_API_KEY", "").strip())
    return {
        "db_ready": DB_PATH.exists(),
        "has_env_api_key": has_env_key,
        "default_model": DEFAULT_MODEL,
        "models": SUPPORTED_MODELS,
        "stats": {
            "total_documents": summary.get("total_documents", 0),
            "total_pages": summary.get("total_pages", 0),
            "total_pages_with_text": summary.get("total_pages_with_text", 0),
            "total_chunks": summary.get("total_chunks", 0),
            "categories": summary.get("categories", {}),
            "fiscal_topics_coverage": summary.get("fiscal_topics_coverage", {}),
            "generated_at": summary.get("generated_at"),
        },
    }


@app.get("/api/documents")
def documents(category: Optional[str] = None, q: Optional[str] = None):
    summary = _load_summary()
    docs = summary.get("documents", [])
    if category:
        docs = [d for d in docs if d["category"].lower() == category.lower()]
    if q:
        ql = q.lower()
        docs = [
            d for d in docs
            if ql in d["doc_name"].lower()
            or ql in d["category"].lower()
            or any(ql in t.lower() for t in d.get("topics", []))
        ]
    return {"documents": docs, "total": len(docs)}


@app.get("/api/search")
def search(
    q: str = Query(..., min_length=1),
    doc: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = 12,
):
    if not DB_PATH.exists():
        raise HTTPException(status_code=400, detail="Index non initialisé.")
    hits = search_fiscal_documents(query=q, doc_name=doc, category=category, limit=limit)
    return {"hits": hits, "count": len(hits)}


@app.get("/api/pdf-page")
def pdf_page(doc: str = Query(...), page: int = Query(1, ge=1)):
    if not DB_PATH.exists():
        raise HTTPException(status_code=400, detail="Index non initialisé.")
    return read_pdf_pages(doc_name=doc, start_page=page, end_page=page)


@app.post("/api/ask")
async def ask(req: AskRequest):
    if not DB_PATH.exists():
        raise HTTPException(status_code=400, detail="La base PDF n'est pas encore indexée.")
    try:
        result = await asyncio.to_thread(
            ask_fiscal_agent,
            question=req.question.strip(),
            api_key=req.api_key,
            model=req.model,
            selected_doc=req.selected_doc or None,
            previous_interaction_id=req.previous_interaction_id or None,
        )
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        msg = str(exc)
        if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower():
            raise HTTPException(
                status_code=429,
                detail="Limite gratuite Gemini atteinte (RPM/RPD). Patientez quelques secondes ou essayez gemini-3.5-flash-lite.",
            ) from exc
        if "API_KEY" in msg.upper() or "401" in msg or "403" in msg:
            raise HTTPException(
                status_code=401,
                detail=f"Clé API Gemini invalide ou refusée : {msg}",
            ) from exc
        raise HTTPException(status_code=500, detail=f"Erreur agent Gemini : {msg}") from exc


@app.post("/api/upload")
async def upload_pdf(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Veuillez importer un fichier .pdf valide.")
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = Path(file.filename).name
    dest = UPLOADS_DIR / safe_name
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Fichier PDF vide.")
    dest.write_bytes(content)
    summary = await asyncio.to_thread(extract_and_index, False)
    return {
        "uploaded": safe_name,
        "total_documents": summary["total_documents"],
        "total_pages": summary["total_pages"],
        "total_chunks": summary["total_chunks"],
    }


@app.post("/api/reindex")
async def reindex(req: ReindexRequest):
    summary = await asyncio.to_thread(extract_and_index, req.force)
    return {
        "total_documents": summary["total_documents"],
        "total_pages": summary["total_pages"],
        "total_chunks": summary["total_chunks"],
        "newly_indexed": summary["newly_indexed"],
        "unchanged_skipped": summary["unchanged_skipped"],
    }


if __name__ == "__main__":
    import socket
    import uvicorn

    host = os.environ.get("HOST", "127.0.0.1")
    preferred_port = int(os.environ.get("PORT", "8000"))

    def _is_port_free(h: str, p: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((h, p))
                return True
            except OSError:
                return False

    port = preferred_port
    if not _is_port_free(host, port):
        for candidate in range(preferred_port + 1, preferred_port + 20):
            if _is_port_free(host, candidate):
                print(f"Port {port} déjà utilisé — bascule automatique sur http://{host}:{candidate}")
                port = candidate
                break

    print(f"FiscalAI prêt sur http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, reload=False)
