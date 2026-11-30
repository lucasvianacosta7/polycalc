"""Gerenciamento de tarefas, separado da interface e dos mecanismos de execução.

A interface (API/web) cria tarefas; o *runner* decide onde elas rodam. A v1
traz o :class:`LocalRunner` (threads na própria máquina). Um runner para
servidor/cluster (ex.: SLURM via SSH) implementará a mesma interface
``submit`` sem mudar a API nem os serviços.
"""

from __future__ import annotations

import logging
import traceback
from abc import ABC, abstractmethod
from typing import Callable

from ..db import Database, Job
from ..db.models import utcnow
from ..logs import mask

logger = logging.getLogger("polycalc.runner")


class JobContext:
    """Entregue à função da tarefa para reportar progresso e mensagens."""

    def __init__(self, db: Database, job_uid: str):
        self.db = db
        self.job_uid = job_uid

    def _update(self, **fields) -> None:
        with self.db.session() as s:
            job = s.query(Job).filter_by(uid=self.job_uid).one()
            for key, value in fields.items():
                setattr(job, key, mask(value) if isinstance(value, str) else value)

    def set_total(self, total: int) -> None:
        self._update(total=total)

    def progress(self, done: int, message: str | None = None) -> None:
        fields: dict[str, int | str] = {"progress": done}
        if message:
            fields["message"] = message
        self._update(**fields)

    def log(self, message: str) -> None:
        with self.db.session() as s:
            job = s.query(Job).filter_by(uid=self.job_uid).one()
            job.log = [*(job.log or []), mask(message)][-500:]


TaskFn = Callable[[JobContext, dict], str | None]


class Runner(ABC):
    def __init__(self, db: Database):
        self.db = db

    def create_job(self, kind: str, payload: dict, project_id: int | None) -> str:
        with self.db.session() as s:
            job = Job(kind=kind, payload=payload, project_id=project_id, status="queued")
            s.add(job)
            s.flush()
            return job.uid

    def _execute(self, job_uid: str, fn: TaskFn, payload: dict) -> None:
        ctx = JobContext(self.db, job_uid)
        ctx._update(status="running", started_at=utcnow())
        logger.info("tarefa %s iniciada", job_uid)
        try:
            outcome = fn(ctx, payload) or "completed"
            ctx._update(status=outcome, finished_at=utcnow())
            logger.info("tarefa %s terminou: %s", job_uid, outcome)
        except Exception as exc:  # a tarefa falha, mas o servidor continua
            ctx.log("".join(traceback.format_exception_only(type(exc), exc)).strip())
            ctx._update(status="failed", message=f"{type(exc).__name__}: {exc}", finished_at=utcnow())
            logger.exception("tarefa %s falhou", job_uid)

    @abstractmethod
    def submit(self, kind: str, fn: TaskFn, payload: dict, project_id: int | None = None) -> str:
        ...

    def shutdown(self) -> None:  # pragma: no cover - opcional
        pass
