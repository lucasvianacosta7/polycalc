"""Tempos de cálculo: base de amostras, ajuste por nível de teoria e estimativa (E09-S01)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ...services import timing
from ...services.errors import ServiceError
from ..deps import get_session

router = APIRouter(prefix="/timing", tags=["tempos"])


@router.get("/summary")
def summary(s: Session = Depends(get_session)):
    groups = timing.summary(s)
    return {"groups": groups, "n_samples": sum(g["n_samples"] for g in groups),
            "min_samples": timing.MIN_SAMPLES, "min_sizes": timing.MIN_SIZES}


@router.get("/estimate")
def estimate(program: str, method: str, task: str, n_atoms: int, basis: str | None = None, nprocs: int | None = None,
             s: Session = Depends(get_session)):
    if n_atoms <= 0:
        raise ServiceError("Informe um número de átomos maior que zero.")
    return timing.estimate(s, program=program, method=method, basis=basis, task=task, nprocs=nprocs, n_atoms=n_atoms)


class ScanIn(BaseModel):
    root: str


@router.post("/scan", status_code=202)
def scan(body: ScanIn, request: Request):
    """Varre uma pasta de saídas deste computador e guarda os tempos (tarefa em segundo plano)."""
    app = request.app

    def task(ctx, payload):
        with app.state.db.session() as s:
            try:
                report = timing.scan_folder(s, payload["root"], progress=lambda n: ctx.progress(n, f"{n} arquivos lidos"))
            except ValueError as exc:
                raise ServiceError(str(exc)) from exc
        ctx.log(f"{report['files_seen']} arquivos lidos · {report['added']} tempos novos · {report['already_known']} já "
                f"conhecidos · {report['skipped_failed']} sem terminação normal · {report['skipped_unknown']} não reconhecidos")
        return "completed"

    return {"job_uid": app.state.runner.submit("timing:scan", task, body.model_dump(), None)}
