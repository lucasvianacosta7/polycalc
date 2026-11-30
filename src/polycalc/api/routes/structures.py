from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...db import MonomerUnit, Oligomer, Project
from ...db.models import RepeatUnitTemplate
from ...services import access
from ...services import structures as svc
from ...services.errors import ServiceError
from ..deps import get_session

router = APIRouter(tags=["estruturas"])


class ProjectIn(BaseModel):
    name: str
    visibility: Literal["lab", "private"] = "lab"
    code: str | None = None
    description: str | None = None
    purpose: str | None = None
    reference: str | None = None
    notes: str | None = None


class PreviewIn(BaseModel):
    smiles: str
    tail_idx: int | None = None
    head_idx: int | None = None


class MonomerIn(BaseModel):
    name: str
    smiles: str
    tail_idx: int | None = None
    head_idx: int | None = None
    variant: str = "full"
    description: str | None = None
    reference: str | None = None
    notes: str | None = None
    n_units: list[int] = Field(default_factory=list)


class OligomersIn(BaseModel):
    n_units: list[int]


class CsvIn(BaseModel):
    content: str
    n_units: list[int] = Field(default_factory=list)


# ------------------------------- projetos ------------------------------- #

def _user_uid(request: Request) -> str | None:
    user = getattr(request.state, "user", None)
    return user.user_uid if user else None


@router.get("/projects")
def list_projects(request: Request, s: Session = Depends(get_session)):
    query = access.visible_projects(_user_uid(request)).order_by(Project.created_at.desc())
    return [svc.project_dict(p) for p in s.scalars(query)]


class VisibilityIn(BaseModel):
    visibility: str


@router.post("/projects/{uid}/visibility")
def change_visibility(uid: str, body: VisibilityIn, request: Request, s: Session = Depends(get_session)):
    project = access.get_project_for(s, _user_uid(request), uid)
    return svc.project_dict(access.set_visibility(s, _user_uid(request), project, body.visibility))


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, request: Request, s: Session = Depends(get_session)):
    user = getattr(request.state, "user", None)
    return svc.project_dict(svc.create_project(s, body.model_dump(), owner_uid=user.user_uid if user else None))


@router.get("/projects/{uid}")
def get_project(uid: str, s: Session = Depends(get_session)):
    return svc.project_dict(svc.get_project(s, uid))


@router.patch("/projects/{uid}")
def update_project(uid: str, body: ProjectIn, s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    for key, value in body.model_dump(exclude={"visibility"}).items():  # visibilidade só pela rota própria (dono)
        setattr(project, key, value)
    return svc.project_dict(project)


@router.delete("/projects/{uid}", status_code=204)
def delete_project(uid: str, request: Request, s: Session = Depends(get_session)):
    project = access.get_project_for(s, _user_uid(request), uid)
    access.check_can_delete(_user_uid(request), project)
    s.delete(project)
    return Response(status_code=204)


# ------------------------------- estruturas ------------------------------- #

@router.post("/structures/preview")
def preview(body: PreviewIn):
    return svc.preview_structure(body.smiles, body.tail_idx, body.head_idx)


class UnitIn(BaseModel):
    template_smiles: str
    n_units: int = 1


@router.post("/structures/side-chains")
def side_chains(body: UnitIn):
    """A unidade com e sem cadeias laterais (E19)."""
    return svc.side_chains(body.template_smiles)


@router.post("/structures/geometry")
def geometry(body: UnitIn):
    """Geometria 3D do oligômero para o visualizador da tela (E19)."""
    return svc.geometry_preview(body.template_smiles, body.n_units)


@router.get("/projects/{uid}/monomers")
def list_monomers(uid: str, s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    monomers = sorted(project.monomers, key=lambda m: (m.name.lower(), m.variant))
    return [svc.monomer_dict(m) for m in monomers]


@router.post("/projects/{uid}/monomers", status_code=201)
def create_monomer(uid: str, body: MonomerIn, s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    monomer = svc.create_monomer(
        s, project, name=body.name, smiles=body.smiles, tail_idx=body.tail_idx, head_idx=body.head_idx,
        variant=body.variant, description=body.description, reference=body.reference, notes=body.notes,
    )
    if body.n_units:
        svc.generate_oligomers(s, monomer.templates[0], body.n_units)
    s.flush()
    s.refresh(monomer)
    return svc.monomer_dict(monomer)


@router.post("/projects/{uid}/monomers/import-csv")
def import_csv(uid: str, body: CsvIn, s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    return svc.import_units_csv(s, project, body.content, body.n_units)


@router.post("/projects/{uid}/monomers/import-csv-file")
async def import_csv_file(uid: str, file: UploadFile = File(...), n_units: str = Form(""),
                          s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    raw = await file.read()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("latin-1")
    ns = [int(x) for x in n_units.replace(";", ",").split(",") if x.strip()]
    return svc.import_units_csv(s, project, content, ns)


@router.get("/monomers/{uid}")
def get_monomer(uid: str, s: Session = Depends(get_session)):
    return svc.monomer_dict(svc.get_monomer(s, uid))


@router.delete("/monomers/{uid}", status_code=204)
def delete_monomer(uid: str, s: Session = Depends(get_session)):
    s.delete(svc.get_monomer(s, uid))
    return Response(status_code=204)


@router.post("/templates/{uid}/oligomers")
def create_oligomers(uid: str, body: OligomersIn, s: Session = Depends(get_session)):
    template = svc.get_template(s, uid)
    if not body.n_units:
        raise ServiceError("Informe ao menos um valor de N.")
    oligomers = svc.generate_oligomers(s, template, body.n_units)
    return [svc.oligomer_dict(o) for o in oligomers]


@router.get("/projects/{uid}/oligomers")
def list_oligomers(uid: str, s: Session = Depends(get_session)):
    project = svc.get_project(s, uid)
    stmt = (
        select(Oligomer)
        .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
        .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
        .where(MonomerUnit.project_id == project.id)
        .order_by(MonomerUnit.name, MonomerUnit.variant, Oligomer.n_units)
    )
    return [svc.oligomer_dict(o) for o in s.scalars(stmt)]


@router.get("/oligomers/{uid}")
def get_oligomer(uid: str, s: Session = Depends(get_session)):
    return svc.oligomer_dict(svc.get_oligomer(s, uid))


@router.get("/oligomers/{uid}/depiction")
def oligomer_depiction(uid: str, s: Session = Depends(get_session)):
    from ...chem.depict import depict_smiles

    o = svc.get_oligomer(s, uid)
    if not o.smiles:
        raise ServiceError("Este oligômero não tem estrutura válida.")
    width = min(1400, 380 + 260 * o.n_units)
    return depict_smiles(o.smiles, width=width, height=380, show_indices=False)
