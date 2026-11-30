from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from ..db import Database
from .base import Runner, TaskFn


class LocalRunner(Runner):
    """Executa tarefas em threads na máquina local."""

    def __init__(self, db: Database, workers: int = 2):
        super().__init__(db)
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="polycalc-job")

    def submit(self, kind: str, fn: TaskFn, payload: dict, project_id: int | None = None) -> str:
        job_uid = self.create_job(kind, payload, project_id)
        self.pool.submit(self._execute, job_uid, fn, payload)
        return job_uid

    def shutdown(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)


class InlineRunner(Runner):
    """Executa a tarefa imediatamente (útil em testes e na CLI)."""

    def submit(self, kind: str, fn: TaskFn, payload: dict, project_id: int | None = None) -> str:
        job_uid = self.create_job(kind, payload, project_id)
        self._execute(job_uid, fn, payload)
        return job_uid
