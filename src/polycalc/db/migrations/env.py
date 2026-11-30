"""Ambiente do Alembic do PolyCalc.

As migrações rodam sempre pela aplicação (``polycalc.db.migrate``), que entrega a conexão
pronta em ``config.attributes["connection"]``; não há ``alembic.ini`` nem modo offline.
"""

from __future__ import annotations

from alembic import context

from polycalc.db.models import Base

connection = context.config.attributes["connection"]
context.configure(
    connection=connection,
    target_metadata=Base.metadata,
    render_as_batch=connection.dialect.name == "sqlite",
)
with context.begin_transaction():
    context.run_migrations()
