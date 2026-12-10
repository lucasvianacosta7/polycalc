from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...db import CalculationRun, Job, MonomerUnit, Oligomer
from ...db.models import RepeatUnitTemplate, new_uid
from ...modules import MODULES
from ...services import calculations as calc
from ...services import structures as svc
from ...services.errors import NotFound, ServiceError
from ..deps import get_session
from .meta import job_dict

router = APIRouter(tags=["cálculos"])


class DescriptorsIn(BaseModel):
    oligomer_uids: list[str]
    modules: list[str] = Field(default_factory=lambda: ["rdkit"])


class FolderImportIn(BaseModel):
    module: str
    root: str
    folder_pattern: str | None = None
    aliases: dict[str, str] = Field(default_factory=dict)
    monomer_uids: list[str] | None = None
    n_units: list[int] | None = None
    copy_files: bool = True
    geometry: str | None = None
    orbital_table: str = "last"


@router.post("/projects/{uid}/descriptors", status_code=202)
def run_descriptors(uid: str, body: DescriptorsIn, request: Request, s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    modules = [m for m in body.modules if m in ("rdkit", "mordred")]
    if not modules:
        raise ServiceError("Selecione RDKit e/ou Mordred.")
    if not body.oligomer_uids:
        raise ServiceError("Selecione ao menos um oligômero.")
    from ...chem import require_rdkit

    require_rdkit()
    if "mordred" in modules:
        from ...descriptors.mordred_descriptors import require_mordred

        require_mordred()
    app = request.app
    payload = {"oligomer_uids": body.oligomer_uids, "modules": modules, "project_uid": uid}
    job_uid = app.state.runner.submit("descriptors", calc.task_descriptors(app.state.db, app.state.settings),
                                      payload, project.id)
    return {"job_uid": job_uid}


@router.post("/projects/{uid}/imports/preview")
def import_preview(uid: str, body: FolderImportIn, request: Request):
    if body.module not in calc.DEFAULT_PATTERNS:
        raise ServiceError("Importação disponível para xTB, sTDA, DFT e TD-DFT.")
    payload = body.model_dump()
    payload["project_uid"] = uid
    return calc.preview_folder_import(request.app.state.db, payload)


@router.post("/projects/{uid}/imports", status_code=202)
def import_folder(uid: str, body: FolderImportIn, request: Request, s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    if body.module not in calc.DEFAULT_PATTERNS:
        raise ServiceError("Importação disponível para xTB, sTDA, DFT e TD-DFT.")
    payload = body.model_dump()
    payload["project_uid"] = uid
    app = request.app
    job_uid = app.state.runner.submit(f"import:{body.module}", calc.task_import_folder(app.state.db, app.state.settings),
                                      payload, project.id)
    return {"job_uid": job_uid}


UPLOAD_ROLES = {
    "xtb": ("main_out", "props_out", "opt_xyz"),
    "stda": ("spectrum_dat", "stda_out"),
    "tddft": ("tddft_out",),
    "dft": ("orca_out",),
}


@router.post("/oligomers/{uid}/runs/upload", status_code=201)
async def upload_run(
    uid: str,
    request: Request,
    module: str = Form(...),
    main_out: UploadFile | None = File(None),
    props_out: UploadFile | None = File(None),
    opt_xyz: UploadFile | None = File(None),
    spectrum_dat: UploadFile | None = File(None),
    stda_out: UploadFile | None = File(None),
    tddft_out: UploadFile | None = File(None),
    orca_out: UploadFile | None = File(None),
    geometry: str | None = Form(None),
):
    if module not in UPLOAD_ROLES:
        raise ServiceError("Envio de arquivos disponível para xTB, sTDA, DFT e TD-DFT.")
    settings = request.app.state.settings
    target = settings.files_dir / "uploads" / new_uid("UPL")
    target.mkdir(parents=True, exist_ok=True)
    uploads = {"main_out": main_out, "props_out": props_out, "opt_xyz": opt_xyz, "spectrum_dat": spectrum_dat,
               "stda_out": stda_out, "tddft_out": tddft_out, "orca_out": orca_out}
    files: dict[str, Path] = {}
    for role in UPLOAD_ROLES[module]:
        upload = uploads[role]
        if upload is None or not upload.filename:
            continue
        dest = target / Path(upload.filename).name
        with dest.open("wb") as handle:
            shutil.copyfileobj(upload.file, handle)
        files[role] = dest
    if not files:
        raise ServiceError("Nenhum arquivo enviado.")
    params = {"origin": "upload"}
    if geometry:
        params["geometry"] = geometry
    run_uid = calc.import_uploaded_files(request.app.state.db, settings, uid, module, files, params)
    with request.app.state.db.session() as s:
        run = s.scalar(select(CalculationRun).where(CalculationRun.uid == run_uid))
        return calc.run_dict(run, deep=False)


@router.get("/projects/{uid}/runs")
def list_runs(uid: str, module: str | None = None, include_superseded: bool = False,
              s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    stmt = (
        select(CalculationRun)
        .join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
        .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
        .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
        .where(MonomerUnit.project_id == project.id)
        .order_by(CalculationRun.created_at.desc())
    )
    if module:
        stmt = stmt.where(CalculationRun.module == module)
    if not include_superseded:
        stmt = stmt.where(CalculationRun.superseded.is_(False))
    runs = list(s.scalars(stmt))
    level = calc.same_level(runs)   # pedido 0320, 4b e 5b: a outra estrutura do mesmo oligômero no mesmo nível
    return [{**calc.run_dict(r), "same_level": level.get(r.uid)} for r in runs]


@router.get("/runs/{uid}")
def get_run(uid: str, s: Session = Depends(get_session)):
    run = s.scalar(select(CalculationRun).where(CalculationRun.uid == uid))
    if run is None:
        raise NotFound(f"Execução {uid} não encontrada.")
    return {**calc.run_dict(run, deep=True), "same_level": calc.same_level_of(s, run)}


@router.get("/runs/{uid}/transitions")
def run_transitions(uid: str, s: Session = Depends(get_session)):
    """Contribuições orbitais dos estados excitados (E23)."""
    from ...services import analysis

    return analysis.run_transitions(s, uid)


@router.get("/runs/{uid}/spectrum")
def run_spectrum(uid: str, fwhm_nm: float = 25.0, s: Session = Depends(get_session)):
    from ...services.analysis import check_fwhm, display_spectrum

    fwhm_nm = check_fwhm(fwhm_nm)  # AEGIS (1B): a mesma checagem 1–200 nm da rota spectra (antes, 0 dava 500)
    run = s.scalar(select(CalculationRun).where(CalculationRun.uid == uid))
    if run is None:
        raise NotFound(f"Execução {uid} não encontrada.")
    states = [{"state": st.state, "energy_eV": st.energy_eV, "wavelength_nm": st.wavelength_nm,
               "oscillator_strength": st.oscillator_strength} for st in run.states]
    if not states:
        raise ServiceError("Esta execução não tem estados excitados.")
    # UX v2 (1B): eixo ajustado aos estados (só exibição); a janela científica de 250–1200 nm não muda.
    spectrum = display_spectrum(states, fwhm_nm)
    spectrum["note"] = "Alargamento gaussiano apenas para visualização — não é previsão experimental calibrada."
    return spectrum


@router.get("/projects/{uid}/jobs")
def list_jobs(uid: str, s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    jobs = s.scalars(select(Job).where(Job.project_id == project.id).order_by(Job.created_at.desc()).limit(50))
    return [job_dict(j) for j in jobs]


@router.get("/import-patterns")
def import_patterns():
    return {m: {"pattern": p, "expected_files": list(MODULES[m].expected_files)} for m, p in calc.DEFAULT_PATTERNS.items()}
