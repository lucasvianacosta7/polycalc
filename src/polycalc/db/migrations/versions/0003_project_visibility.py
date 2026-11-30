"""Projetos do laboratório ou privados (E11-S02, ADR-006). Projetos existentes viram ``lab``.

Revision ID: 0003_project_visibility
Revises: 0002_users
Create Date: 2026-11-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_project_visibility"
down_revision = "0002_users"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch:
        batch.add_column(sa.Column("visibility", sa.String(length=10), nullable=False, server_default="lab"))


def downgrade() -> None:
    with op.batch_alter_table("projects") as batch:
        batch.drop_column("visibility")
