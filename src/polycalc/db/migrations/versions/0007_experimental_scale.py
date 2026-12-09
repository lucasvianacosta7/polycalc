"""Escala de referência dos valores experimentais (pedido 1205).

Só acrescenta duas colunas que aceitam nulo em ``experimental_values``: o rótulo da escala da fonte e o nível do par
de referência contra o vácuo. Banco antigo fica com nulo (= escala não informada) e nada é convertido. Idempotente:
coluna que já existe não é criada de novo.

Revision ID: 0007_experimental_scale
Revises: 0006_returned_dir
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_experimental_scale"
down_revision = "0006_returned_dir"
branch_labels = None
depends_on = None

COLUMNS = (("scale_label", sa.String(60)), ("ref_vs_vacuum_eV", sa.Float()))


def _existing() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("experimental_values")}


def upgrade() -> None:
    have = _existing()
    for name, kind in COLUMNS:
        if name not in have:
            op.add_column("experimental_values", sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    have = _existing()
    drop = [name for name, _ in COLUMNS if name in have]
    if drop:
        with op.batch_alter_table("experimental_values") as batch:
            for name in drop:
                batch.drop_column(name)
