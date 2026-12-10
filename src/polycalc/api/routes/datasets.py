from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...db import Dataset
from ...services import datasets as dsvc
from ...services import structures as svc
from ...services.errors import NotFound
from ..deps import get_session

router = APIRouter(tags=["datasets"])


class ModuleSel(BaseModel):
    module: str
    n_units: int | None = None
    protocol: str | None = None
    keys: list[str] | None = None


class DatasetIn(BaseModel):
    name: str = "dataset"
    mode: str = "oligomer"
    monomer_uids: list[str] | None = None
    variants: list[str] | None = None
    n_units: list[int] | None = None
    identifier_n: int = 1
    modules: list[ModuleSel] = Field(default_factory=list)
    clean: str | None = None  # None | "notebook"
    include_structure_columns: bool = True
    include_protocol_columns: bool = False
    columns: list[str] | None = None  # E21: só estas (a identificação polímero/variante/N sempre vai)
    sort: str = "polymer"  # E21: "polymer" (agrupa por sistema) ou "n_units" (agrupa por tamanho de cadeia)


def _config(body: DatasetIn) -> dict:
    data = body.model_dump()
    data.pop("name", None)
    data["modules"] = [m.model_dump() for m in body.modules]
    return data


@router.get("/projects/{uid}/protocols")
def protocols(uid: str, s: Session = Depends(get_session)):
    return dsvc.available_protocols(s, uid)


@router.post("/projects/{uid}/datasets/preview")
def preview(uid: str, body: DatasetIn, s: Session = Depends(get_session)):
    return dsvc.preview_dataset(s, uid, _config(body))


@router.post("/projects/{uid}/datasets", status_code=201)
def export(uid: str, body: DatasetIn, request: Request, s: Session = Depends(get_session)):
    dataset = dsvc.export_dataset(s, request.app.state.settings, uid, body.name, _config(body))
    return dsvc.dataset_dict(dataset)


@router.get("/projects/{uid}/datasets")
def list_datasets(uid: str, s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    return [dsvc.dataset_dict(d) for d in sorted(project.datasets, key=lambda d: d.created_at, reverse=True)]


@router.get("/datasets/{uid}/download/{fmt}")
def download(uid: str, fmt: str, s: Session = Depends(get_session)):
    dataset = s.scalar(select(Dataset).where(Dataset.uid == uid))
    if dataset is None or fmt not in (dataset.files or {}):
        raise NotFound("Arquivo do dataset não encontrado.")
    path = Path(dataset.files[fmt])
    if not path.is_file():
        raise NotFound("O arquivo exportado não existe mais no disco.")
    media = {"csv": "text/csv", "sobre": "application/json", "proveniencia": "text/csv"}.get(
        fmt, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return FileResponse(path, media_type=media, filename=path.name)
