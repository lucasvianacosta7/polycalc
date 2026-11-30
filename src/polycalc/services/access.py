"""Quem vê cada projeto (E11-S02, ADR-006, D18). Regra única de acesso do PolyCalc.

Um projeto ``lab`` é visível para todos; um ``private`` só para o dono. Para não revelar que um projeto privado
existe, quem não pode vê-lo recebe exatamente o mesmo 404 de um identificador inexistente.

O middleware chama ``guard_path`` em toda requisição ``/api/{tipo}/{uid}``: o recurso é levado até o projeto dono
(``project_id_of``) e, se o projeto for privado de outra pessoa, a rota nem chega a rodar. Listas e ações que
recebem o projeto no corpo usam ``visible_projects`` e ``get_project_for``.
"""

from __future__ import annotations

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from ..db import (CalculationRun, Dataset, Job, MonomerUnit, Oligomer, PipelineRun, Project, RepeatUnitTemplate,
                  User)
from .errors import NotFound, ServiceError

VISIBILITIES = ("lab", "private")

# Mesma mensagem que a rota daria para um uid inexistente (o 404 de "privado" não pode se distinguir).
NOT_FOUND = {
    "projects": "Projeto {uid} não encontrado.",
    "monomers": "Unidade monomérica {uid} não encontrada.",
    "templates": "Unidade repetitiva {uid} não encontrada.",
    "oligomers": "Oligômero {uid} não encontrado.",
    "runs": "Execução {uid} não encontrada.",
    "datasets": "Arquivo do dataset não encontrado.",
    "pipeline": "Pipeline {uid} não encontrado.",
    "jobs": "Tarefa {uid} não encontrada.",
}


def project_id_of(s: Session, kind: str, uid: str) -> int | None:
    """Projeto dono de um recurso, ou ``None`` se o recurso não existe ou não pertence a um projeto."""
    q: Select[int | None]
    if kind == "projects":
        q = select(Project.id).where(Project.uid == uid)
    elif kind == "monomers":
        q = select(MonomerUnit.project_id).where(MonomerUnit.uid == uid)
    elif kind == "templates":
        q = (select(MonomerUnit.project_id).join(RepeatUnitTemplate, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
             .where(RepeatUnitTemplate.uid == uid))
    elif kind == "oligomers":
        q = (select(MonomerUnit.project_id).join(RepeatUnitTemplate, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
             .join(Oligomer, Oligomer.template_id == RepeatUnitTemplate.id).where(Oligomer.uid == uid))
    elif kind == "runs":
        q = (select(MonomerUnit.project_id).join(RepeatUnitTemplate, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
             .join(Oligomer, Oligomer.template_id == RepeatUnitTemplate.id)
             .join(CalculationRun, CalculationRun.oligomer_id == Oligomer.id).where(CalculationRun.uid == uid))
    elif kind == "datasets":
        q = select(Dataset.project_id).where(Dataset.uid == uid)
    elif kind == "pipeline":
        q = select(PipelineRun.project_id).where(PipelineRun.uid == uid)
    elif kind == "jobs":
        q = select(Job.project_id).where(Job.uid == uid)
    else:
        return None
    return s.scalar(q)


def can_see(project: Project, user_uid: str | None) -> bool:
    return project.visibility != "private" or (project.owner is not None and project.owner.uid == user_uid)


def visible_projects(user_uid: str | None) -> Select:
    """``select(Project)`` só com os projetos que o pesquisador pode ver."""
    return (select(Project).outerjoin(User, Project.owner_id == User.id)
            .where(or_(Project.visibility != "private", User.uid == user_uid)))


def get_project_for(s: Session, user_uid: str | None, uid: str) -> Project:
    project = s.scalar(select(Project).where(Project.uid == uid))
    if project is None or not can_see(project, user_uid):
        raise NotFound(NOT_FOUND["projects"].format(uid=uid))
    return project


def guard_path(s: Session, path: str, user_uid: str | None) -> str | None:
    """Mensagem de 404 quando ``/api/{tipo}/{uid}…`` aponta para um projeto privado de outro pesquisador."""
    parts = path.split("/")
    if len(parts) < 4 or parts[2] not in NOT_FOUND:
        return None
    kind, uid = parts[2], parts[3]
    project_id = project_id_of(s, kind, uid)
    if project_id is None:
        return None  # não existe (a rota responde o 404 dela) ou não é de projeto (ex.: job sem projeto)
    project = s.get(Project, project_id)
    if project is None or can_see(project, user_uid):
        return None
    return NOT_FOUND[kind].format(uid=uid)


def set_visibility(s: Session, user_uid: str | None, project: Project, visibility: str) -> Project:
    if visibility not in VISIBILITIES:
        raise ServiceError("Visibilidade deve ser 'lab' ou 'private'.", code="INVALID_VISIBILITY")
    if project.owner is None:  # projeto da v0.2: quem mudar primeiro vira dono (a tela avisa antes)
        project.owner = s.scalar(select(User).where(User.uid == user_uid))
    elif project.owner.uid != user_uid:
        raise ServiceError("Só quem criou o projeto pode mudar quem vê.", code="NOT_OWNER", status_code=403)
    project.visibility = visibility
    return project


def check_can_delete(user_uid: str | None, project: Project) -> None:
    """Só o dono exclui (decisão do mantenedor, 2026-11-10). Projeto da v0.2, sem dono, precisa ser assumido antes."""
    if project.owner is None:
        raise ServiceError("Este projeto é de antes do login e não tem dono. Para excluí-lo, assuma o projeto primeiro "
                           "em 'Alterar visibilidade'.", code="NO_OWNER", status_code=403)
    if project.owner.uid != user_uid:
        raise ServiceError("Só quem criou o projeto pode excluí-lo.", code="NOT_OWNER", status_code=403)


def default_pipeline_project(s: Session) -> Project | None:
    """O projeto 'Pipeline' do laboratório (nunca um 'Pipeline' privado de alguém)."""
    return s.scalar(select(Project).where(Project.name == "Pipeline", Project.visibility == "lab")
                    .order_by(Project.id))
