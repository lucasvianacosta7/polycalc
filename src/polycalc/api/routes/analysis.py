"""Análises e gráficos de um projeto (E14) e dados experimentais. O acesso ao projeto é conferido no middleware."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ...services import analysis, experimental
from ...services import structures as svc
from ...services.errors import ServiceError
from ..deps import get_session

router = APIRouter(tags=["análises"])


def _context(s: Session, uid: str, polymers: str | None = None):
    """``polymers``: nomes separados por vírgula (E22): o gráfico e a estatística usam só esses polímeros."""
    project = svc.get_project(s, uid)
    records = analysis.collect(s, project)
    if polymers:
        chosen = {p.strip() for p in polymers.split(",") if p.strip()}
        records = [r for r in records if r["polymer"] in chosen]
    return project, records, experimental.summary(s, project)


def _quantity(name: str) -> str:
    if name not in analysis.QUANTITIES:
        raise ServiceError(f"Grandeza desconhecida: {name}. Use uma de {', '.join(analysis.QUANTITIES)}.")
    return name


class ExperimentalIn(BaseModel):
    content: str
    filename: str = "experimental.csv"
    name_map: dict[str, str] | None = None


@router.post("/projects/{uid}/experimental/import-csv", status_code=201)
def import_experimental(uid: str, body: ExperimentalIn, request: Request, s: Session = Depends(get_session)):
    user = getattr(request.state, "user", None)
    return experimental.import_csv(s, svc.get_project(s, uid), body.content, body.filename, name_map=body.name_map,
                                   user_uid=user.user_uid if user else None)


@router.get("/projects/{uid}/experimental")
def get_experimental(uid: str, s: Session = Depends(get_session)):
    summary = experimental.summary(s, svc.get_project(s, uid))
    return {"polymers": summary, "keys": experimental.keys_of(summary), "labels": experimental.LABELS}


@router.get("/projects/{uid}/analysis/overview")
def overview(uid: str, s: Session = Depends(get_session)):
    _, records, exp = _context(s, uid)
    return analysis.overview(records, exp)


@router.get("/projects/{uid}/analysis/levels")
def levels(uid: str, n_units: int, variant: str | None = None, polymers: str | None = None, s: Session = Depends(get_session)):
    _, records, exp = _context(s, uid, polymers)
    return analysis.levels(records, exp, n_units=n_units, variant=variant)


@router.get("/projects/{uid}/analysis/parity")
def parity(uid: str, quantity: str, x: str, y: str, n_units: int, variant: str | None = None,
           polymers: str | None = None, s: Session = Depends(get_session)):
    _, records, _exp = _context(s, uid, polymers)
    return analysis.parity(records, _quantity(quantity), x, y, n_units=n_units, variant=variant)


@router.get("/projects/{uid}/analysis/experimental")
def versus_experimental(uid: str, quantity: str, exp_key: str, n_units: int, variant: str | None = None,
                        polymers: str | None = None, s: Session = Depends(get_session)):
    _, records, exp = _context(s, uid, polymers)
    return analysis.versus_experimental(records, exp, _quantity(quantity), exp_key, n_units=n_units, variant=variant)


@router.get("/projects/{uid}/analysis/convergence")
def convergence(uid: str, quantity: str, label: str, variant: str | None = None, polymers: str | None = None, s: Session = Depends(get_session)):
    _, records, _exp = _context(s, uid, polymers)
    return analysis.convergence(records, _quantity(quantity), label, variant=variant)


@router.get("/projects/{uid}/analysis/cost")
def cost(uid: str, quantity: str, exp_key: str, n_units: int, variant: str | None = None, polymers: str | None = None, s: Session = Depends(get_session)):
    _, records, exp = _context(s, uid, polymers)
    rows = analysis.cost_accuracy(records, exp, _quantity(quantity), exp_key, analysis.run_walltimes(s),
                                  n_units=n_units, variant=variant)
    return {"quantity": quantity, "exp_key": exp_key, "n_units": n_units, "rows": rows}


@router.get("/projects/{uid}/analysis/spectra")
def spectra(uid: str, polymer: str, n_units: int, variant: str | None = None, fwhm_nm: float = 25.0,
            s: Session = Depends(get_session)):
    if not 1 <= fwhm_nm <= 200:
        raise ServiceError("A largura (FWHM) deve ficar entre 1 e 200 nm.")
    return analysis.spectra(s, svc.get_project(s, uid), polymer, n_units, variant=variant, fwhm_nm=fwhm_nm)
