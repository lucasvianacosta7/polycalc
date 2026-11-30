"""Biblioteca de manuais dos programas do pipeline: estado, download, importação, busca e arquivo local."""

from __future__ import annotations

import threading

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ... import manuals as M
from ...manuals import library as L
from ...services.errors import NotFound, ServiceError

router = APIRouter(tags=["manuais"])


class DownloadIn(BaseModel):
    ids: list[str] | None = None


@router.get("/manuals")
def list_manuals(request: Request):
    home = request.app.state.settings.home
    return {"manuals": M.status(home), "stage_programs": M.STAGE_PROGRAMS}


@router.post("/manuals/download", status_code=202)
def download_manuals(body: DownloadIn, request: Request):
    """Baixa em segundo plano (o manual do ORCA tem ~80 MB); a tela acompanha por GET /manuals."""
    home = request.app.state.settings.home
    known = {e["id"] for e in M.catalog()}
    ids = body.ids or sorted(known)
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise ServiceError(f"Manuais desconhecidos: {', '.join(unknown)}", code="UNKNOWN_MANUAL")
    threading.Thread(target=M.download, args=(home, ids), daemon=True, name="manuais").start()
    return {"started": ids}


@router.get("/manuals/search")
def search_manuals(request: Request, q: str, program: str | None = None, stage: str | None = None, limit: int = 8):
    home = request.app.state.settings.home
    programs = [program] if program else list(M.STAGE_PROGRAMS.get(stage, ())) if stage else None
    return {"query": q, "terms": L.query_terms(q), "results": M.search(home, q, programs, max(1, min(limit, 30)))}


@router.delete("/manuals/{entry_id}", status_code=204)
def remove_manual(entry_id: str, request: Request):
    L.remove(request.app.state.settings.home, entry_id)


@router.get("/manuals/file/{entry_id}/{rel:path}")
def manual_file(entry_id: str, rel: str, request: Request):
    try:
        path = L.local_file(request.app.state.settings.home, entry_id, rel)
    except (FileNotFoundError, ValueError) as exc:
        raise NotFound("Arquivo do manual não encontrado nesta biblioteca.") from exc
    media = "application/pdf" if path.suffix.lower() == ".pdf" else "text/plain; charset=utf-8"
    return FileResponse(path, media_type=media, filename=path.name, content_disposition_type="inline")
