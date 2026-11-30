from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import __version__, platform
from ...chem import RDKIT_AVAILABLE, rdkit_version
from ...db import Job
from ...modules import list_modules
from ...services.errors import NotFound
from ..deps import get_session, get_settings

router = APIRouter(tags=["sistema"])


@router.get("/health")
def health(settings=Depends(get_settings)):
    try:
        from ...descriptors.mordred_descriptors import MORDRED_AVAILABLE, software
        mordred_version = software().get("version") if MORDRED_AVAILABLE else None
    except Exception:  # pragma: no cover
        MORDRED_AVAILABLE, mordred_version = False, None
    return {
        "app": "PolyCalc",
        "version": __version__,
        "rdkit": {"available": RDKIT_AVAILABLE, "version": rdkit_version()},
        "mordred": {"available": MORDRED_AVAILABLE, "version": mordred_version},
        "data_dir": str(settings.home),
        "os": platform.os_name(),
        "local_script": platform.local_script_name(),
    }


@router.get("/modules")
def modules():
    return list_modules()


def job_dict(job: Job) -> dict:
    return {
        "uid": job.uid, "kind": job.kind, "status": job.status, "progress": job.progress, "total": job.total,
        "message": job.message, "log": job.log or [], "payload": job.payload,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


@router.get("/jobs/{uid}")
def get_job(uid: str, s: Session = Depends(get_session)):
    job = s.scalar(select(Job).where(Job.uid == uid))
    if job is None:
        raise NotFound(f"Tarefa {uid} não encontrada.")
    return job_dict(job)
