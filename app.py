#!/usr/bin/env python3
"""Local offline web service (FastAPI) at http://localhost:8000.

IMPORTANT: responses contain search results ONLY — never a corrected query,
"did you mean" line, or spelling suggestion (spec section 3 / FR-8).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from gujarati_search.config import ROOT, Config
from gujarati_search.index import index_stats
from gujarati_search.search import SearchEngine

cfg = Config.load()
STATIC_DIR = ROOT / "static"
engine: SearchEngine | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global engine
    engine = SearchEngine(cfg)
    try:
        yield
    finally:
        engine.close()
        engine = None


app = FastAPI(title="Gujarati Fuzzy Search", lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ClickRequest(BaseModel):
    query: str
    doc_id: str
    position: int = 0


@app.get("/")
def home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/search")
def api_search(
    q: str = Query("", max_length=500),
    top: int | None = Query(None, ge=1, le=100),
) -> dict[str, Any]:
    if engine is None:
        raise HTTPException(status_code=503, detail="Search index is not ready")
    resp = engine.search(q, top_n=top, log=True)
    # Deliberately expose ONLY results: no variants, no corrected spelling.
    return {
        "query": resp.query,
        "count": len(resp.results),
        "elapsed_ms": resp.elapsed_ms,
        "neutral_note": resp.neutral_note,
        "results": [
            {
                "id": r.id,
                "title": r.title,
                "snippet": r.snippet,
                "score": r.score,
                "relevance": r.relevance,
            }
            for r in resp.results
        ],
    }


@app.post("/api/click")
def api_click(body: ClickRequest) -> dict[str, bool]:
    if engine is None:
        raise HTTPException(status_code=503, detail="Search index is not ready")
    engine.log_store.log_click(body.query, body.doc_id, body.position)
    return {"ok": True}


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    if engine is None:
        raise HTTPException(status_code=503, detail="Search index is not ready")
    return {"status": "ok", "offline": True, "index": index_stats(engine.con)}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=str(cfg.get("server", "host", "0.0.0.0")),
        port=int(cfg.get("server", "port", 8000)),
        log_level="info",
    )
