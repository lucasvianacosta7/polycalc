"""Reclassifica avisos condicionais de método em corridas já importadas (pedido 1654).

Avisos condicionais (ex.: "parâmetros dados à mão são ignorados") cuja palavra-chave citada não está na entrada
saem de ``method_warnings`` e passam para ``method_warnings_info`` sem apagar o aviso do registro. Corridas que
tinham apenas o aviso falso voltam de ``completed_with_warnings`` para ``completed``. Idempotente.

Revision ID: 0008_reclassify_method_warnings
Revises: 0007_experimental_scale
Create Date: 2026-12-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from polycalc.parsers.method_warnings import reclassify_record

revision = "0008_reclassify_method_warnings"
down_revision = "0007_experimental_scale"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    runs = sa.table(
        "calculation_runs",
        sa.column("id", sa.Integer),
        sa.column("status", sa.String),
        sa.column("warnings", sa.JSON),
        sa.column("run_metadata", sa.JSON),
    )
    rows = bind.execute(sa.select(runs.c.id, runs.c.status, runs.c.warnings, runs.c.run_metadata)).fetchall()
    for row in rows:
        changed, meta, warnings, status = reclassify_record(row.run_metadata, row.warnings, row.status)
        if changed:
            bind.execute(
                runs.update()
                .where(runs.c.id == row.id)
                .values(run_metadata=meta, warnings=warnings, status=status)
            )


def downgrade() -> None:
    # Sem mudança de esquema e nenhum aviso foi apagado (só movido para method_warnings_info).
    pass
