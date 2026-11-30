"""Baseline: esquema do PolyCalc v0.2.0 (antes criado por ``create_all``).

Bancos da v0.2 são carimbados nesta revisão (ver ``polycalc.db.migrate``); bancos novos a executam.

Revision ID: 0001_baseline
Revises: (nenhuma)
Create Date: 2026-11-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0001_baseline'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('projects',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('uid', sa.String(length=20), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('code', sa.String(length=80), nullable=True),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('purpose', sa.Text(), nullable=True),
    sa.Column('reference', sa.Text(), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('uid')
    )
    op.create_table('datasets',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('uid', sa.String(length=20), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('config', sa.JSON(), nullable=False),
    sa.Column('n_rows', sa.Integer(), nullable=False),
    sa.Column('n_columns', sa.Integer(), nullable=False),
    sa.Column('files', sa.JSON(), nullable=False),
    sa.Column('report', sa.JSON(), nullable=False),
    sa.Column('polycalc_version', sa.String(length=20), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('uid')
    )
    op.create_table('jobs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('uid', sa.String(length=20), nullable=False),
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('progress', sa.Integer(), nullable=False),
    sa.Column('total', sa.Integer(), nullable=False),
    sa.Column('message', sa.Text(), nullable=True),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('log', sa.JSON(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('uid')
    )
    op.create_table('monomer_units',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('uid', sa.String(length=20), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('variant', sa.String(length=40), nullable=False),
    sa.Column('input_smiles', sa.Text(), nullable=False),
    sa.Column('input_kind', sa.String(length=30), nullable=False),
    sa.Column('canonical_smiles', sa.Text(), nullable=False),
    sa.Column('formula', sa.String(length=120), nullable=True),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('reference', sa.Text(), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('rdkit_version', sa.String(length=40), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id', 'name', 'variant', name='uq_monomer_name_variant'),
    sa.UniqueConstraint('uid')
    )
    op.create_table('pipeline_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('uid', sa.String(length=20), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('monomer_id', sa.Integer(), nullable=True),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('mode', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('config', sa.JSON(), nullable=False),
    sa.Column('parameter_sources', sa.JSON(), nullable=False),
    sa.Column('warnings', sa.JSON(), nullable=False),
    sa.Column('errors', sa.JSON(), nullable=False),
    sa.Column('oligomer_uids', sa.JSON(), nullable=False),
    sa.Column('molecule_dirs', sa.JSON(), nullable=False),
    sa.Column('stage_status', sa.JSON(), nullable=False),
    sa.Column('package_dir', sa.Text(), nullable=True),
    sa.Column('zip_path', sa.Text(), nullable=True),
    sa.Column('profile_name', sa.String(length=120), nullable=True),
    sa.Column('remote_dir', sa.Text(), nullable=True),
    sa.Column('remote_job_id', sa.String(length=80), nullable=True),
    sa.Column('job_uid', sa.String(length=20), nullable=True),
    sa.Column('run_uids', sa.JSON(), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('polycalc_version', sa.String(length=20), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['monomer_id'], ['monomer_units.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('uid')
    )
    op.create_table('repeat_unit_templates',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('uid', sa.String(length=20), nullable=False),
    sa.Column('monomer_id', sa.Integer(), nullable=False),
    sa.Column('template_smiles', sa.Text(), nullable=False),
    sa.Column('source', sa.String(length=30), nullable=False),
    sa.Column('tail_atom_idx', sa.Integer(), nullable=False),
    sa.Column('head_atom_idx', sa.Integer(), nullable=False),
    sa.Column('input_tail_atom_idx', sa.Integer(), nullable=True),
    sa.Column('input_head_atom_idx', sa.Integer(), nullable=True),
    sa.Column('bond_type', sa.String(length=20), nullable=False),
    sa.Column('wildcard_convention', sa.String(length=120), nullable=False),
    sa.Column('propagation_rule', sa.Text(), nullable=False),
    sa.Column('identity_status', sa.String(length=40), nullable=False),
    sa.Column('identity_details', sa.Text(), nullable=False),
    sa.Column('warnings', sa.JSON(), nullable=False),
    sa.Column('rdkit_version', sa.String(length=40), nullable=True),
    sa.Column('polycalc_version', sa.String(length=20), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['monomer_id'], ['monomer_units.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('uid')
    )
    op.create_table('oligomers',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('uid', sa.String(length=20), nullable=False),
    sa.Column('template_id', sa.Integer(), nullable=False),
    sa.Column('n_units', sa.Integer(), nullable=False),
    sa.Column('smiles', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('message', sa.Text(), nullable=True),
    sa.Column('warnings', sa.JSON(), nullable=False),
    sa.Column('end_group_treatment', sa.String(length=40), nullable=False),
    sa.Column('propagation_rule', sa.Text(), nullable=False),
    sa.Column('generator', sa.String(length=120), nullable=False),
    sa.Column('inchikey', sa.String(length=27), nullable=True),
    sa.Column('inchi', sa.Text(), nullable=True),
    sa.Column('inchikey_status', sa.String(length=40), nullable=False),
    sa.Column('inchikey_details', sa.Text(), nullable=True),
    sa.Column('formula', sa.String(length=120), nullable=True),
    sa.Column('molecular_weight', sa.Float(), nullable=True),
    sa.Column('heavy_atoms', sa.Integer(), nullable=True),
    sa.Column('rdkit_version', sa.String(length=40), nullable=True),
    sa.Column('polycalc_version', sa.String(length=20), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['template_id'], ['repeat_unit_templates.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('template_id', 'n_units', 'end_group_treatment', name='uq_oligomer_n'),
    sa.UniqueConstraint('uid')
    )
    with op.batch_alter_table('oligomers', schema=None) as batch_op:
        batch_op.create_index('ix_oligomer_inchikey', ['inchikey'], unique=False)

    op.create_table('calculation_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('uid', sa.String(length=20), nullable=False),
    sa.Column('oligomer_id', sa.Integer(), nullable=False),
    sa.Column('module', sa.String(length=30), nullable=False),
    sa.Column('mode', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('parameters', sa.JSON(), nullable=False),
    sa.Column('software', sa.JSON(), nullable=False),
    sa.Column('protocol_signature', sa.Text(), nullable=True),
    sa.Column('run_metadata', sa.JSON(), nullable=False),
    sa.Column('warnings', sa.JSON(), nullable=False),
    sa.Column('errors', sa.JSON(), nullable=False),
    sa.Column('source_dir', sa.Text(), nullable=True),
    sa.Column('job_uid', sa.String(length=20), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('polycalc_version', sa.String(length=20), nullable=True),
    sa.Column('superseded', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['oligomer_id'], ['oligomers.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('uid')
    )
    with op.batch_alter_table('calculation_runs', schema=None) as batch_op:
        batch_op.create_index('ix_run_oligomer_module', ['oligomer_id', 'module'], unique=False)

    op.create_table('excited_states',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=False),
    sa.Column('state', sa.Integer(), nullable=False),
    sa.Column('energy_eV', sa.Float(), nullable=False),
    sa.Column('wavelength_nm', sa.Float(), nullable=False),
    sa.Column('oscillator_strength', sa.Float(), nullable=False),
    sa.Column('transition', sa.String(length=60), nullable=True),
    sa.ForeignKeyConstraint(['run_id'], ['calculation_runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('excited_states', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_excited_states_run_id'), ['run_id'], unique=False)

    op.create_table('results',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=False),
    sa.Column('oligomer_id', sa.Integer(), nullable=False),
    sa.Column('module', sa.String(length=30), nullable=False),
    sa.Column('key', sa.String(length=160), nullable=False),
    sa.Column('value', sa.Float(), nullable=True),
    sa.Column('unit', sa.String(length=40), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('reason_type', sa.String(length=200), nullable=True),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('source_file', sa.Text(), nullable=True),
    sa.Column('derived_from', sa.String(length=200), nullable=True),
    sa.ForeignKeyConstraint(['oligomer_id'], ['oligomers.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['run_id'], ['calculation_runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('results', schema=None) as batch_op:
        batch_op.create_index('ix_result_lookup', ['oligomer_id', 'module', 'key'], unique=False)

    op.create_table('run_files',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=False),
    sa.Column('role', sa.String(length=40), nullable=False),
    sa.Column('original_path', sa.Text(), nullable=False),
    sa.Column('stored_path', sa.Text(), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('size_bytes', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['run_id'], ['calculation_runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    op.drop_table('run_files')
    with op.batch_alter_table('results', schema=None) as batch_op:
        batch_op.drop_index('ix_result_lookup')

    op.drop_table('results')
    with op.batch_alter_table('excited_states', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_excited_states_run_id'))

    op.drop_table('excited_states')
    with op.batch_alter_table('calculation_runs', schema=None) as batch_op:
        batch_op.drop_index('ix_run_oligomer_module')

    op.drop_table('calculation_runs')
    with op.batch_alter_table('oligomers', schema=None) as batch_op:
        batch_op.drop_index('ix_oligomer_inchikey')

    op.drop_table('oligomers')
    op.drop_table('repeat_unit_templates')
    op.drop_table('pipeline_runs')
    op.drop_table('monomer_units')
    op.drop_table('jobs')
    op.drop_table('datasets')
    op.drop_table('projects')
