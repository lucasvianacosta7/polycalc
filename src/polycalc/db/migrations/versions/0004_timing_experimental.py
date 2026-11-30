"""Amostras de tempo de cálculo (E09-S01) e valores experimentais (E14).

Revision ID: 0004_timing_experimental
Revises: 0003_project_visibility
Create Date: 2026-11-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_timing_experimental"
down_revision = "0003_project_visibility"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "timing_samples",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("program", sa.String(length=40), nullable=False),
        sa.Column("version", sa.String(length=40), nullable=True),
        sa.Column("method", sa.String(length=80), nullable=False),
        sa.Column("basis", sa.String(length=80), nullable=True),
        sa.Column("task", sa.String(length=20), nullable=False),
        sa.Column("n_atoms", sa.Integer(), nullable=False),
        sa.Column("n_basis", sa.Integer(), nullable=True),
        sa.Column("nprocs", sa.Integer(), nullable=True),
        sa.Column("walltime_s", sa.Float(), nullable=False),
        sa.Column("machine", sa.String(length=120), nullable=True),
        sa.Column("label", sa.String(length=200), nullable=True),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("source_ref", sa.String(length=600), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source", "source_ref", name="uq_timing_source"),
    )
    op.create_table(
        "experimental_values",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uid", sa.String(length=20), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("polymer", sa.String(length=200), nullable=False),
        sa.Column("source_name", sa.String(length=200), nullable=True),
        sa.Column("key", sa.String(length=60), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=True),
        sa.Column("replicate", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=300), nullable=True),
        sa.Column("source_sha256", sa.String(length=64), nullable=True),
        sa.Column("created_by", sa.String(length=20), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("uid"),
    )
    op.create_index("ix_experimental_project_polymer", "experimental_values", ["project_id", "polymer"])


def downgrade() -> None:
    op.drop_index("ix_experimental_project_polymer", table_name="experimental_values")
    op.drop_table("experimental_values")
    op.drop_table("timing_samples")
