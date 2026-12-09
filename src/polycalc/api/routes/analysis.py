"""Análises e gráficos de um projeto (E14) e dados experimentais. O acesso ao projeto é conferido no middleware."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ... import presets
from ...services import analysis, experimental, external
from ...services import structures as svc
from ...services.errors import ServiceError
from ..deps import get_session

router = APIRouter(tags=["análises"])


def _context(s: Session, uid: str, polymers: str | None = None):
    """``polymers``: nomes separados por vírgula (E22): o gráfico e a estatística usam só esses polímeros.

    As séries ocultas do estudo (``series_ocultas.json``) saem só aqui, na exibição: o ``collect`` continua completo
    para quem usa o banco (exportação, estágio 7).
    """
    project = svc.get_project(s, uid)
    hidden = analysis.hidden_labels(project)
    every = analysis.collect(s, project)
    aliases, _refused = analysis.display_names(project, {r["label"] for r in every})
    records = [{**r, "label": aliases.get(r["label"], r["label"])} for r in every if r["label"] not in hidden]
    if polymers:
        chosen = {p.strip() for p in polymers.split(",") if p.strip()}
        records = [r for r in records if r["polymer"] in chosen]
    # Escala-alvo dos HOMO/LUMO experimentais: só a do pacote de padrões local; sem ela, nada é convertido (pedido 1205).
    return project, records, experimental.summary(s, project, target=presets.target_scale())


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
    target = presets.target_scale()
    summary = experimental.summary(s, svc.get_project(s, uid), target=target)
    return {"polymers": summary, "keys": experimental.keys_of(summary), "labels": experimental.LABELS,
            "target_scale": target}


@router.get("/projects/{uid}/analysis/external")
def external_quantities(uid: str, request: Request, s: Session = Depends(get_session)):
    """Grandezas calculadas fora do PolyCalc, lidas do CSV local da home (services/external.py)."""
    return external.for_project(request.app.state.settings.home, svc.get_project(s, uid))


@router.get("/projects/{uid}/analysis/experimental-curves")
def experimental_curves(uid: str, request: Request, s: Session = Depends(get_session)):
    """Curvas experimentais (λ × intensidade) do CSV local da home, para sobrepor aos espectros calculados."""
    return external.curves_for_project(request.app.state.settings.home, svc.get_project(s, uid))


@router.get("/projects/{uid}/analysis/overview")
def overview(uid: str, s: Session = Depends(get_session)):
    project, records, exp = _context(s, uid)
    out = analysis.overview(records, exp, analysis.project_status(s, project))
    # A tela avisa quais séries estão ocultas: só os rótulos que existem neste estudo (o código não é único).
    labels = analysis.project_labels(s, project)
    out["hidden"] = sorted(analysis.hidden_labels(project) & labels)
    out["renames_refused"] = analysis.display_names(project, labels)[1]
    return out


@router.get("/projects/{uid}/analysis/levels")
def levels(uid: str, n_units: int, variant: str | None = None, polymers: str | None = None, s: Session = Depends(get_session)):
    project, records, exp = _context(s, uid, polymers)
    status = analysis.project_status(s, project)
    chosen = {p.strip() for p in polymers.split(",") if p.strip()} if polymers else None
    expected = [p for p in status if chosen is None or p in chosen]
    return analysis.levels(records, exp, n_units=n_units, variant=variant, expected=expected, status=status)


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
    versus = analysis.versus_experimental(records, exp, _quantity(quantity), exp_key, n_units=n_units, variant=variant)
    return {"quantity": quantity, "exp_key": exp_key, "n_units": n_units, "rows": rows,
            "wavefunction_note": versus["wavefunction_note"], "scale_note": versus["scale_note"]}


@router.get("/projects/{uid}/analysis/spectra")
def spectra(uid: str, polymer: str, n_units: int, variant: str | None = None, fwhm_nm: float = 25.0,
            window_min_nm: float | None = None, window_max_nm: float | None = None, s: Session = Depends(get_session)):
    """``window_min_nm``/``window_max_nm``: eixo comum ao sobrepor polímeros (só exibição; sem eles, ajustado aos estados)."""
    fwhm_nm = analysis.check_fwhm(fwhm_nm)
    window = None
    if window_min_nm is not None or window_max_nm is not None:
        lo, hi = analysis.DISPLAY_LIMITS_NM
        if window_min_nm is None or window_max_nm is None or not lo <= window_min_nm < window_max_nm <= hi:
            raise ServiceError(f"A janela do gráfico deve ter início e fim entre {lo:.0f} e {hi:.0f} nm.")
        window = (float(window_min_nm), float(window_max_nm))
    project = svc.get_project(s, uid)
    aliases, _refused = analysis.display_names(project, analysis.project_labels(s, project))
    return analysis.spectra(s, project, polymer, n_units, variant=variant, fwhm_nm=fwhm_nm, window_nm=window,
                            hidden=analysis.hidden_labels(project), aliases=aliases)
