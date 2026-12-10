from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from ..db import Database
from .base import Runner, TaskFn


# Tarefas longas: um pipeline fica na thread enquanto calcula (local, às vezes por dias), espera a vez na admissão ou
# acompanha a fila remota. Elas têm um conjunto de threads próprio, para não tomar as vagas das tarefas curtas
# (importar pasta, descritores, varredura de tempos), que continuam rodando enquanto um cálculo longo segue.
LONG_KINDS = frozenset({"pipeline"})
LONG_WORKERS = 64   # teto de pipelines acompanhados ao mesmo tempo; quem espera vaga só dorme, não usa CPU


class LocalRunner(Runner):
    """Executa tarefas em threads na máquina local: as curtas em ``pool`` (``workers``), os pipelines em ``long_pool``."""

    def __init__(self, db: Database, workers: int = 2, long_workers: int = LONG_WORKERS):
        super().__init__(db)
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="polycalc-job")
        self.long_pool = ThreadPoolExecutor(max_workers=long_workers, thread_name_prefix="polycalc-pipeline")

    def submit(self, kind: str, fn: TaskFn, payload: dict, project_id: int | None = None) -> str:
        job_uid = self.create_job(kind, payload, project_id)
        pool = self.long_pool if kind in LONG_KINDS else self.pool
        pool.submit(self._execute, job_uid, fn, payload)
        return job_uid

    def shutdown(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.long_pool.shutdown(wait=False, cancel_futures=True)


class InlineRunner(Runner):
    """Executa a tarefa imediatamente (útil em testes e na CLI)."""

    def submit(self, kind: str, fn: TaskFn, payload: dict, project_id: int | None = None) -> str:
        job_uid = self.create_job(kind, payload, project_id)
        self._execute(job_uid, fn, payload)
        return job_uid
