"""Pasta do pacote que voltou (modo pacote): diagnóstico, reenvio e liberação leem dela.

Só acrescenta uma coluna que aceita nulo; banco antigo fica com nulo e continua lendo ``package_dir``. Idempotente:
se a coluna já existir, não faz nada.

Revision ID: 0006_returned_dir
Revises: 0005_work_plans
Create Date: 2026-12-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_returned_dir"
down_revision = "0005_work_plans"
branch_labels = None
depends_on = None


def _has_column() -> bool:
    return "returned_dir" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("pipeline_runs")}


def upgrade() -> None:
    if not _has_column():
        op.add_column("pipeline_runs", sa.Column("returned_dir", sa.Text(), nullable=True))


def downgrade() -> None:
    if _has_column():
        with op.batch_alter_table("pipeline_runs") as batch:
            batch.drop_column("returned_dir")
