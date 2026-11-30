"""Migrações do esquema com Alembic e backup automático (ADR-002).

Na inicialização, ``ensure_schema`` decide o que fazer a partir do estado do banco:

- vazio → cria o esquema rodando todas as revisões;
- v0.2 sem ``alembic_version`` → carimba a baseline e atualiza (SQLite: com backup antes);
- atrás da última revisão → atualiza (SQLite: com backup antes; PostgreSQL: recusa e pede
  ``polycalc db upgrade``, porque o backup fica com quem administra o banco);
- desconhecido (tabela da v0.2 faltando, revisão que o pacote não conhece) → recusa sem tocar em nada.

O backup usa a API de backup do SQLite (inclui o que ainda está no WAL) e é gravado num
arquivo temporário renomeado no fim; nunca sobrescreve um backup anterior.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine, make_url

from .. import __version__
from ..platform import LockBusy, exclusive_lock

SCRIPT_LOCATION = Path(__file__).resolve().parent / "migrations"
BASELINE = "0001_baseline"
V02_TABLES = frozenset({
    "projects", "monomer_units", "repeat_unit_templates", "oligomers", "calculation_runs", "run_files",
    "results", "excited_states", "jobs", "datasets", "pipeline_runs",
})


class MigrationError(RuntimeError):
    """Base: o banco não pôde ser preparado; o app não deve subir."""


class SchemaOutOfDate(MigrationError):
    def __init__(self) -> None:
        super().__init__("O banco precisa ser atualizado: rode `polycalc db upgrade` (faça backup antes).")


class SchemaUnknown(MigrationError):
    pass


class BackupFailed(MigrationError):
    pass


class MigrationFailed(MigrationError):
    pass


class MigrationLocked(MigrationError):
    def __init__(self) -> None:
        super().__init__("Outra instância do PolyCalc está atualizando o banco. Tente de novo quando ela terminar.")


def _script(script_location: Path | None = None) -> ScriptDirectory:
    cfg = Config()
    cfg.set_main_option("script_location", str(script_location or SCRIPT_LOCATION))
    return ScriptDirectory.from_config(cfg)


def head_revision(script_location: Path | None = None) -> str | None:
    return _script(script_location).get_current_head()


def detect_schema_state(engine: Engine, script_location: Path | None = None) -> str:
    """``empty`` | ``legacy_v0_2`` | ``current`` | ``behind`` | ``unknown``."""
    tables = set(inspect(engine).get_table_names())
    if not tables:
        return "empty"
    if "alembic_version" not in tables:
        return "legacy_v0_2" if V02_TABLES <= tables else "unknown"
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    script = _script(script_location)
    if current == script.get_current_head():
        return "current"
    known = {rev.revision for rev in script.walk_revisions()}
    return "behind" if current in known else "unknown"


def policy(dialect: str, state: str, in_memory: bool) -> str:
    """O que fazer: ``ok`` | ``upgrade`` | ``backup_and_upgrade`` | ``refuse`` | ``refuse_postgres``."""
    if state == "current":
        return "ok"
    if state == "unknown":
        return "refuse"
    if state == "empty" or in_memory:
        return "upgrade"
    return "backup_and_upgrade" if dialect == "sqlite" else "refuse_postgres"


def backup_path(home: Path, version: str, now: datetime) -> Path:
    folder = Path(home) / "backups"
    base = f"polycalc-{version}-{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"
    candidate, n = folder / f"{base}.db", 1
    while candidate.exists():
        candidate, n = folder / f"{base}-{n}.db", n + 1
    return candidate


def backup_sqlite(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        with sqlite3.connect(src) as source, sqlite3.connect(tmp) as target:
            source.backup(target)
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


@contextmanager
def _migration_lock(home: Path):
    try:
        with exclusive_lock(Path(home) / ".migrate.lock"):
            yield
    except LockBusy:
        raise MigrationLocked() from None


def _transactional_sqlite_engine(url: str) -> Engine:
    """Engine SQLite em que DDL também é transacional (o pysqlite faz commit implícito antes de DDL).

    Sem isso, uma migração que falha no meio deixa tabelas criadas (inclusive ``alembic_version`` vazia).
    """
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _no_implicit_transactions(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin(conn):
        conn.exec_driver_sql("BEGIN")

    return engine


def _run(engine: Engine, script_location: Path | None, stamp_baseline: bool) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(script_location or SCRIPT_LOCATION))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        if stamp_baseline:
            command.stamp(cfg, BASELINE)
        command.upgrade(cfg, "head")


def _missing_v02_tables(engine: Engine) -> list[str]:
    return sorted(V02_TABLES - set(inspect(engine).get_table_names()))


def ensure_schema(settings, engine: Engine | None = None, script_location: Path | None = None) -> Path | None:
    """Deixa o banco na última revisão. Devolve o caminho do backup, quando um foi feito."""
    own = engine is None
    engine = engine or create_engine(settings.db_url)
    try:
        url = make_url(settings.db_url)
        in_memory = url.get_backend_name() == "sqlite" and url.database in (None, "", ":memory:")
        state = detect_schema_state(engine, script_location)
        action = policy(engine.dialect.name, state, in_memory)
        if action == "ok":
            return None
        if action == "refuse":
            missing = _missing_v02_tables(engine)
            detail = f" Tabelas da v0.2 ausentes: {', '.join(missing)}." if missing else ""
            raise SchemaUnknown("O banco não corresponde a nenhuma versão conhecida do PolyCalc e não será alterado."
                                + detail)
        if action == "refuse_postgres":
            raise SchemaOutOfDate()
        backup = None
        with _migration_lock(settings.home):
            if action == "backup_and_upgrade":
                backup = backup_path(settings.home, __version__, datetime.now(timezone.utc))
                try:
                    backup_sqlite(Path(cast(str, url.database)), backup)
                except Exception as exc:
                    raise BackupFailed(f"Não foi possível fazer o backup do banco em {backup.parent}: {exc}") from exc
            runner = engine if in_memory or engine.dialect.name != "sqlite" else _transactional_sqlite_engine(settings.db_url)
            try:
                _run(runner, script_location, stamp_baseline=state == "legacy_v0_2")
            except Exception as exc:
                where = f" O backup está em {backup}." if backup else ""
                raise MigrationFailed(f"A atualização do banco falhou e o PolyCalc não vai iniciar: {exc}.{where}") from exc
            finally:
                if runner is not engine:
                    runner.dispose()
        return backup
    finally:
        if own:
            engine.dispose()
