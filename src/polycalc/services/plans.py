"""Plano de trabalho e acompanhamento (E18-S01).

O plano guarda só a intenção do pesquisador: itens ``calc`` (polímero × variante × N × etapas) e ``task`` (texto
marcado à mão). O status de cada célula (polímero, etapa, N) é calculado na hora a partir do banco:

1. pipeline ativo mais novo que a última execução → ``running`` (etapa rodando ou concluída e ainda não importada)
   ou ``queued`` (esperando);
2. senão, a última execução não substituída → ``done``, ``warning`` (concluída com ressalva) ou ``failed``;
3. senão, pipeline terminado com a etapa falha, pulada ou interrompida → ``failed`` com o erro do job;
4. senão, ``not_started``.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import CalculationRun, MonomerUnit, Oligomer, PipelineRun, Project, RepeatUnitTemplate, WorkPlan
from ..modules.registry import MODULES
from .errors import NotFound, ServiceError

STAGES = ("rdkit", "mordred", "ff", "xtb", "stda", "dftb", "dft", "tddft", "md")
PIPELINE_STAGES = ("ff", "xtb", "stda", "dftb", "dft", "tddft", "md")  # descritores não têm status por etapa
VARIANTS = ("full", "truncated", "truncated_h")
ACTIVE = ("preparing", "ready", "running", "submitted", "collecting")
SUMMARY_KEYS = ("done", "warning", "running", "queued", "failed", "not_started")
MAX_ITEMS, MAX_N = 200, 50
# Quanto a etapa andou, para juntar as pastas de um mesmo oligômero num pacote com os dois padrões conformacionais.
STAGE_RANK = {"failed": 0, "aborted": 0, "skipped": 1, "pending": 2, "running": 3, "completed": 4}


# --------------------------------------------------------------------------- #
# Validação
# --------------------------------------------------------------------------- #

def _bad(i: int, text: str) -> ServiceError:
    return ServiceError(f"Item {i + 1}: {text}", code="INVALID_PLAN")


def clean_items(items) -> list[dict]:
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ServiceError(f"O plano precisa de uma lista de até {MAX_ITEMS} itens.", code="INVALID_PLAN")
    out = []
    for i, item in enumerate(items):
        kind = (item or {}).get("kind")
        if kind == "task":
            text = str(item.get("text") or "").strip()
            if not text or len(text) > 300:
                raise _bad(i, "escreva o texto da tarefa (até 300 caracteres).")
            out.append({"kind": "task", "text": text, "done": bool(item.get("done"))})
        elif kind == "calc":
            polymer = str(item.get("polymer") or "").strip()
            if not polymer or len(polymer) > 200:
                raise _bad(i, "escolha o polímero (ou * para todos do projeto).")
            if item.get("variant") not in VARIANTS:
                raise _bad(i, "a variante deve ser 'full' (cadeia completa), 'truncated' (capeada com CH3) ou 'truncated_h' (capeada com H).")
            try:
                ns = sorted({int(n) for n in item.get("n_units") or []})
            except (TypeError, ValueError):
                ns = []
            if not ns or ns[0] < 1 or ns[-1] > MAX_N:
                raise _bad(i, f"informe os valores de N (entre 1 e {MAX_N}).")
            stages = [s for s in STAGES if s in set(item.get("stages") or [])]
            if not stages or len(stages) != len(set(item.get("stages") or [])):
                raise _bad(i, f"escolha ao menos uma etapa válida ({', '.join(STAGES)}).")
            out.append({"kind": "calc", "polymer": polymer, "variant": item["variant"], "n_units": ns, "stages": stages})
        else:
            raise _bad(i, "tipo de item desconhecido (use 'calc' ou 'task').")
    return out


# --------------------------------------------------------------------------- #
# CRUD
# --------------------------------------------------------------------------- #

def _project(s: Session, uid: str) -> Project:
    project = s.scalar(select(Project).where(Project.uid == uid))
    if project is None:
        raise NotFound(f"Projeto {uid} não encontrado.")
    return project


def get_plan(s: Session, project_uid: str, plan_uid: str) -> WorkPlan:
    project = _project(s, project_uid)
    plan = s.scalar(select(WorkPlan).where(WorkPlan.uid == plan_uid, WorkPlan.project_id == project.id))
    if plan is None:
        raise NotFound(f"Plano {plan_uid} não encontrado neste projeto.")
    return plan


def plan_dict(plan: WorkPlan) -> dict:
    return {"uid": plan.uid, "name": plan.name, "items": plan.items or [], "created_by": plan.created_by,
            "created_at": plan.created_at.isoformat() if plan.created_at else None,
            "updated_at": plan.updated_at.isoformat() if plan.updated_at else None}


def _name(name) -> str:
    name = str(name or "").strip()
    if not name or len(name) > 200:
        raise ServiceError("Dê um nome ao plano (até 200 caracteres).", code="INVALID_PLAN")
    return name


def create_plan(s: Session, project_uid: str, data: dict, user_uid: str | None) -> dict:
    project = _project(s, project_uid)
    plan = WorkPlan(project_id=project.id, name=_name(data.get("name")), items=clean_items(data.get("items") or []),
                    created_by=user_uid)
    s.add(plan)
    s.flush()
    return plan_dict(plan)


def update_plan(s: Session, project_uid: str, plan_uid: str, data: dict) -> dict:
    plan = get_plan(s, project_uid, plan_uid)
    if "name" in data:
        plan.name = _name(data["name"])
    if "items" in data:
        plan.items = clean_items(data["items"])
    s.flush()
    return plan_dict(plan)


def set_task_done(s: Session, project_uid: str, plan_uid: str, index: int, done: bool) -> dict:
    plan = get_plan(s, project_uid, plan_uid)
    items = [dict(i) for i in plan.items or []]
    if not 0 <= index < len(items) or items[index]["kind"] != "task":
        raise ServiceError("Só tarefas manuais são marcadas à mão; os cálculos se atualizam sozinhos.", code="NOT_A_TASK")
    items[index]["done"] = bool(done)
    plan.items = items
    s.flush()
    return plan_dict(plan)


def delete_plan(s: Session, project_uid: str, plan_uid: str) -> None:
    s.delete(get_plan(s, project_uid, plan_uid))


# --------------------------------------------------------------------------- #
# Status
# --------------------------------------------------------------------------- #

def cell_from(run: dict | None, pipe: dict | None) -> dict:
    """Status de uma célula a partir da última execução e do último pipeline que a inclui (ver docstring do módulo)."""
    if pipe and pipe["status"] in ACTIVE and (run is None or pipe["at"] >= run["at"]):
        st = pipe["stage"]
        if st == "failed":
            return {"status": "failed", "errors": ["A etapa falhou no pipeline; veja o diagnóstico."], "pipeline_uid": pipe["uid"]}
        return {"status": "running" if st in ("running", "completed") else "queued", "pipeline_uid": pipe["uid"],
                "stage_status": st}
    if run:
        status = {"completed": "done", "completed_with_warnings": "warning", "failed": "failed"}.get(run["status"], "running")
        return {"status": status, "run_uid": run["uid"], "errors": run["errors"][:5], "warnings": run["warnings"][:5],
                "at": run["at"].isoformat() if run["at"] else None}
    if pipe and pipe["status"] == "failed" and pipe["stage"] not in ("completed",):
        return {"status": "failed", "errors": pipe["errors"][:5] or ["O pipeline terminou com falha."],
                "pipeline_uid": pipe["uid"], "stage_status": pipe["stage"]}
    return {"status": "not_started"}


def _aware(dt):
    from datetime import timezone

    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def plan_status(s: Session, project_uid: str, plan_uid: str) -> dict:
    plan = get_plan(s, project_uid, plan_uid)
    project_id = plan.project_id
    monomers = {(m.name, m.variant): m for m in s.scalars(select(MonomerUnit).where(MonomerUnit.project_id == project_id))}
    oligs: dict[tuple, Oligomer] = {}
    o: Oligomer | None
    for o, m in s.execute(select(Oligomer, MonomerUnit)
                          .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
                          .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
                          .where(MonomerUnit.project_id == project_id)):
        oligs.setdefault((m.name, m.variant, o.n_units), o)
    olig_ids = {o.id for o in oligs.values()}
    runs: dict[tuple, dict] = {}
    for r in s.scalars(select(CalculationRun).where(CalculationRun.oligomer_id.in_(olig_ids),
                                                    CalculationRun.superseded.is_(False))):
        at = _aware(r.created_at)
        key = (r.oligomer_id, r.module)
        if key not in runs or at >= runs[key]["at"]:
            runs[key] = {"uid": r.uid, "status": r.status, "errors": list(r.errors or []),
                         "warnings": list(r.warnings or []), "at": at}
    pipes: dict[tuple, dict] = {}
    for p in s.scalars(select(PipelineRun).where(PipelineRun.project_id == project_id)):
        at = _aware(p.created_at)
        for mol_dir, ouid in (p.molecule_dirs or {}).items():
            for sid in PIPELINE_STAGES:
                if not ((p.config or {}).get("stages", {}).get(sid) or {}).get("enabled"):
                    continue
                key = (ouid, sid)
                stage = ((p.stage_status or {}).get(mol_dir) or {}).get(sid, "pending")
                same = key in pipes and pipes[key]["uid"] == p.uid
                if same and STAGE_RANK.get(stage, 0) >= STAGE_RANK.get(pipes[key]["stage"], 0):
                    continue   # pacote com anti e syn: a célula fica com o padrão menos adiantado
                if key not in pipes or at >= pipes[key]["at"]:   # a mesma pipeline tem o mesmo ``at``
                    pipes[key] = {"uid": p.uid, "status": p.status, "errors": list(p.errors or []), "at": at,
                                  "stage": stage}

    counts = dict.fromkeys(SUMMARY_KEYS, 0)
    items = []
    for item in plan.items or []:
        if item["kind"] == "task":
            counts["done" if item["done"] else "not_started"] += 1
            items.append({**item})
            continue
        polymers = (sorted(n for (n, v) in monomers if v == item["variant"]) if item["polymer"] == "*"
                    else [item["polymer"]])
        message = None
        if item["polymer"] != "*" and (item["polymer"], item["variant"]) not in monomers:
            message = f"{item['polymer']} ({item['variant']}) não está cadastrado neste projeto."
        elif not polymers:
            message = f"O projeto não tem polímeros na variante {item['variant']}."
        rows = []
        for polymer in polymers:
            for stage in item["stages"]:
                cells = []
                for n in item["n_units"]:
                    o = oligs.get((polymer, item["variant"], n))
                    cell = cell_from(runs.get((o.id, stage)) if o else None,
                                     pipes.get((o.uid, stage)) if o else None)
                    cell.update(n=n, oligomer_uid=o.uid if o else None)
                    counts[cell["status"]] += 1
                    cells.append(cell)
                rows.append({"polymer": polymer, "stage": stage, "cells": cells})
        items.append({**item, "rows": rows, "message": message})
    total = sum(counts.values())
    summary = {**counts, "total": total, "progress": (counts["done"] + counts["warning"]) / total if total else 0.0}
    labels = {sid: MODULES[sid].name for sid in STAGES if sid in MODULES}
    return {"plan": plan_dict(plan), "summary": summary, "items": items, "stage_labels": labels}


def list_plans(s: Session, project_uid: str) -> list[dict]:
    project = _project(s, project_uid)
    plans = s.scalars(select(WorkPlan).where(WorkPlan.project_id == project.id).order_by(WorkPlan.created_at))
    return [{**plan_dict(p), "summary": plan_status(s, project_uid, p.uid)["summary"]} for p in plans]
