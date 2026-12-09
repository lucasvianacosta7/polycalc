"""Modelo de dados do PolyCalc (SQLAlchemy 2.0).

Entidades (seção 9 do documento inicial):

Projeto → Unidade monomérica → Template de unidade repetitiva → Oligômero
                                                                  ↓
                                         Execução computacional (CalculationRun)
                                           ↓                 ↓
                                     Resultado (Result)   Estados excitados
                                                                  ↓
                                                              Dataset

Princípios:
- a estrutura molecular (Oligomer) nunca é confundida com uma execução;
- todo resultado aponta para a execução que o produziu (método, parâmetros, versões, arquivos);
- valores ausentes são ``NULL`` com status e motivo — nunca zero.

Os identificadores públicos (``uid``) têm prefixo por entidade e são estáveis,
pensados para referência cruzada com outros sistemas.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32 (sem I, L, O, U)


def new_uid(prefix: str) -> str:
    return f"{prefix}-" + "".join(secrets.choice(_ALPHABET) for _ in range(10))


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {dict: JSON, list: JSON}


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(TimestampMixin, Base):
    """Pesquisador que usa o PolyCalc (E11, ADR-006). A senha só existe como hash scrypt."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("USR"))
    name: Mapped[str] = mapped_column(String(120))
    name_key: Mapped[str] = mapped_column(String(120), unique=True)  # nome normalizado (sem diferença de caixa)
    password_hash: Mapped[str] = mapped_column(String(200))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Project(TimestampMixin, Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("PRJ"))
    name: Mapped[str] = mapped_column(String(200))
    code: Mapped[str | None] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(Text)
    purpose: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_projects_owner_id_users"))  # nulo nos projetos da v0.2

    visibility: Mapped[str] = mapped_column(String(10), default="lab", server_default="lab")  # lab | private (E11-S02)

    owner: Mapped[User | None] = relationship()
    monomers: Mapped[list[MonomerUnit]] = relationship(back_populates="project", cascade="all, delete-orphan")
    datasets: Mapped[list[Dataset]] = relationship(back_populates="project", cascade="all, delete-orphan")


class MonomerUnit(TimestampMixin, Base):
    """Estrutura original informada pelo usuário (SMILES preservado sem alteração)."""

    __tablename__ = "monomer_units"
    __table_args__ = (UniqueConstraint("project_id", "name", "variant", name="uq_monomer_name_variant"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("MON"))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))  # nome/código do material, ex.: Polimero1
    variant: Mapped[str] = mapped_column(String(40), default="full")  # full | truncated | outro rótulo
    input_smiles: Mapped[str] = mapped_column(Text)  # exatamente como informado
    input_kind: Mapped[str] = mapped_column(String(30))  # monomer_smiles | wildcard_smiles
    canonical_smiles: Mapped[str] = mapped_column(Text)  # unidade monomérica sem wildcards (canônico)
    formula: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    rdkit_version: Mapped[str | None] = mapped_column(String(40))

    project: Mapped[Project] = relationship(back_populates="monomers")
    templates: Mapped[list[RepeatUnitTemplate]] = relationship(back_populates="monomer", cascade="all, delete-orphan")


class RepeatUnitTemplate(TimestampMixin, Base):
    """Unidade repetitiva com [*:1] (cauda) e [*:2] (cabeça) + regra de propagação."""

    __tablename__ = "repeat_unit_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("TPL"))
    monomer_id: Mapped[int] = mapped_column(ForeignKey("monomer_units.id", ondelete="CASCADE"))
    template_smiles: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30))  # atom_selection | wildcard_smiles
    tail_atom_idx: Mapped[int] = mapped_column(Integer)  # no SMILES canônico do monômero
    head_atom_idx: Mapped[int] = mapped_column(Integer)
    input_tail_atom_idx: Mapped[int | None] = mapped_column(Integer)  # no SMILES informado (seleção)
    input_head_atom_idx: Mapped[int | None] = mapped_column(Integer)
    bond_type: Mapped[str] = mapped_column(String(20))
    wildcard_convention: Mapped[str] = mapped_column(String(120), default="[*:1]=cauda (unidade anterior); [*:2]=cabeça (próxima unidade)")
    propagation_rule: Mapped[str] = mapped_column(Text)
    identity_status: Mapped[str] = mapped_column(String(40), default="WILDCARD_REMAINS")
    identity_details: Mapped[str] = mapped_column(Text, default="Representação com wildcards: InChIKey não aplicável; usa-se o uid interno.")
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    rdkit_version: Mapped[str | None] = mapped_column(String(40))
    polycalc_version: Mapped[str | None] = mapped_column(String(20))

    monomer: Mapped[MonomerUnit] = relationship(back_populates="templates")
    oligomers: Mapped[list[Oligomer]] = relationship(back_populates="template", cascade="all, delete-orphan")


class Oligomer(TimestampMixin, Base):
    __tablename__ = "oligomers"
    __table_args__ = (
        UniqueConstraint("template_id", "n_units", "end_group_treatment", name="uq_oligomer_n"),
        Index("ix_oligomer_inchikey", "inchikey"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("OLI"))
    template_id: Mapped[int] = mapped_column(ForeignKey("repeat_unit_templates.id", ondelete="CASCADE"))
    n_units: Mapped[int] = mapped_column(Integer)
    smiles: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30))  # ok | ok_with_warnings | failed
    message: Mapped[str | None] = mapped_column(Text)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    end_group_treatment: Mapped[str] = mapped_column(String(40), default="hydrogen")
    propagation_rule: Mapped[str] = mapped_column(Text)
    generator: Mapped[str] = mapped_column(String(120))
    inchikey: Mapped[str | None] = mapped_column(String(27))
    inchi: Mapped[str | None] = mapped_column(Text)
    inchikey_status: Mapped[str] = mapped_column(String(40))
    inchikey_details: Mapped[str | None] = mapped_column(Text)
    formula: Mapped[str | None] = mapped_column(String(120))
    molecular_weight: Mapped[float | None] = mapped_column(Float)
    heavy_atoms: Mapped[int | None] = mapped_column(Integer)
    rdkit_version: Mapped[str | None] = mapped_column(String(40))
    polycalc_version: Mapped[str | None] = mapped_column(String(20))

    template: Mapped[RepeatUnitTemplate] = relationship(back_populates="oligomers")
    runs: Mapped[list[CalculationRun]] = relationship(back_populates="oligomer", cascade="all, delete-orphan")


class CalculationRun(TimestampMixin, Base):
    """Uma execução (calculada ou importada) de um módulo sobre um oligômero."""

    __tablename__ = "calculation_runs"
    __table_args__ = (Index("ix_run_oligomer_module", "oligomer_id", "module"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("RUN"))
    oligomer_id: Mapped[int] = mapped_column(ForeignKey("oligomers.id", ondelete="CASCADE"))
    module: Mapped[str] = mapped_column(String(30))
    mode: Mapped[str] = mapped_column(String(20))  # computed | imported
    # queued | running | completed | completed_with_warnings | failed
    status: Mapped[str] = mapped_column(String(30), default="queued")
    parameters: Mapped[dict] = mapped_column(JSON, default=dict)
    software: Mapped[dict] = mapped_column(JSON, default=dict)
    protocol_signature: Mapped[str | None] = mapped_column(Text)
    run_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    source_dir: Mapped[str | None] = mapped_column(Text)
    job_uid: Mapped[str | None] = mapped_column(String(20))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    polycalc_version: Mapped[str | None] = mapped_column(String(20))
    superseded: Mapped[bool] = mapped_column(Boolean, default=False)

    oligomer: Mapped[Oligomer] = relationship(back_populates="runs")
    files: Mapped[list[RunFile]] = relationship(back_populates="run", cascade="all, delete-orphan")
    results: Mapped[list[Result]] = relationship(back_populates="run", cascade="all, delete-orphan")
    states: Mapped[list[ExcitedState]] = relationship(back_populates="run", cascade="all, delete-orphan")


class RunFile(Base):
    __tablename__ = "run_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("calculation_runs.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(40))  # main_out | props_out | opt_xyz | spectrum_dat | ...
    original_path: Mapped[str] = mapped_column(Text)
    stored_path: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int | None] = mapped_column(Integer)

    run: Mapped[CalculationRun] = relationship(back_populates="files")


class Result(Base):
    __tablename__ = "results"
    __table_args__ = (Index("ix_result_lookup", "oligomer_id", "module", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("calculation_runs.id", ondelete="CASCADE"))
    oligomer_id: Mapped[int] = mapped_column(ForeignKey("oligomers.id", ondelete="CASCADE"))
    module: Mapped[str] = mapped_column(String(30))
    key: Mapped[str] = mapped_column(String(160))
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20))  # ok | missing
    reason_type: Mapped[str | None] = mapped_column(String(200))
    reason: Mapped[str | None] = mapped_column(Text)
    source_file: Mapped[str | None] = mapped_column(Text)
    derived_from: Mapped[str | None] = mapped_column(String(200))

    run: Mapped[CalculationRun] = relationship(back_populates="results")


class ExcitedState(Base):
    __tablename__ = "excited_states"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("calculation_runs.id", ondelete="CASCADE"), index=True)
    state: Mapped[int] = mapped_column(Integer)
    energy_eV: Mapped[float] = mapped_column(Float)
    wavelength_nm: Mapped[float] = mapped_column(Float)
    oscillator_strength: Mapped[float] = mapped_column(Float)
    transition: Mapped[str | None] = mapped_column(String(60))

    run: Mapped[CalculationRun] = relationship(back_populates="states")


class Job(TimestampMixin, Base):
    """Tarefa em segundo plano (cálculo de descritores, importação em lote...)."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("JOB"))
    kind: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(30), default="queued")  # queued | running | completed | completed_with_warnings | failed
    progress: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    log: Mapped[list] = mapped_column(JSON, default=list)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Dataset(TimestampMixin, Base):
    __tablename__ = "datasets"

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("DS"))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    n_rows: Mapped[int] = mapped_column(Integer, default=0)
    n_columns: Mapped[int] = mapped_column(Integer, default=0)
    files: Mapped[dict] = mapped_column(JSON, default=dict)
    report: Mapped[dict] = mapped_column(JSON, default=dict)
    polycalc_version: Mapped[str | None] = mapped_column(String(20))

    project: Mapped[Project] = relationship(back_populates="datasets")


class PipelineRun(TimestampMixin, Base):
    """Execução do pipeline configurado na tela principal (uma unidade, vários N, várias etapas)."""

    __tablename__ = "pipeline_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("PIPE"))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    monomer_id: Mapped[int | None] = mapped_column(ForeignKey("monomer_units.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(200))
    mode: Mapped[str] = mapped_column(String(20))  # package | local | remote
    # preparing | ready | running | submitted | collecting | completed | completed_with_warnings | failed
    status: Mapped[str] = mapped_column(String(30), default="preparing")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    parameter_sources: Mapped[list] = mapped_column(JSON, default=list)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    oligomer_uids: Mapped[list] = mapped_column(JSON, default=list)
    molecule_dirs: Mapped[dict] = mapped_column(JSON, default=dict)  # pasta -> oligomer uid
    stage_status: Mapped[dict] = mapped_column(JSON, default=dict)
    package_dir: Mapped[str | None] = mapped_column(Text)
    # Modo pacote: última pasta trazida de volta (caminho absoluto já resolvido), quando não é a ``package_dir``. O
    # diagnóstico, o reenvio e a liberação leem dela; nula (banco antigo ou pacote importado da própria pasta) = package_dir.
    returned_dir: Mapped[str | None] = mapped_column(Text)
    zip_path: Mapped[str | None] = mapped_column(Text)
    profile_name: Mapped[str | None] = mapped_column(String(120))
    remote_dir: Mapped[str | None] = mapped_column(Text)
    remote_job_id: Mapped[str | None] = mapped_column(String(80))
    job_uid: Mapped[str | None] = mapped_column(String(20))
    run_uids: Mapped[list] = mapped_column(JSON, default=list)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    polycalc_version: Mapped[str | None] = mapped_column(String(20))


class TimingSample(TimestampMixin, Base):
    """Tempo de parede real de um cálculo, para calibrar a estimativa (D5, E09-S01).

    Não pertence a um projeto: é a base de calibração do computador/laboratório. ``source`` diz de onde veio
    (``run`` = execução importada no PolyCalc, ``scan`` = varredura de uma pasta de saídas, ``csv`` = tabela de
    benchmark) e ``source_ref`` identifica a origem sem repetir (caminho do arquivo, uid da execução ou linha do CSV).
    """

    __tablename__ = "timing_samples"
    __table_args__ = (UniqueConstraint("source", "source_ref", name="uq_timing_source"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    program: Mapped[str] = mapped_column(String(40))
    version: Mapped[str | None] = mapped_column(String(40))
    method: Mapped[str] = mapped_column(String(80))
    basis: Mapped[str | None] = mapped_column(String(80))
    task: Mapped[str] = mapped_column(String(20))  # sp | opt | tddft
    n_atoms: Mapped[int] = mapped_column(Integer)
    n_basis: Mapped[int | None] = mapped_column(Integer)
    nprocs: Mapped[int | None] = mapped_column(Integer)
    walltime_s: Mapped[float] = mapped_column(Float)
    machine: Mapped[str | None] = mapped_column(String(120))
    label: Mapped[str | None] = mapped_column(String(200))  # nome do sistema (só para fontes que não são de projeto)
    source: Mapped[str] = mapped_column(String(10))
    source_ref: Mapped[str] = mapped_column(String(600))


class ExperimentalValue(TimestampMixin, Base):
    """Medida experimental de um polímero, importada de tabela (E14, AC-14-4). Nunca se mistura com valor calculado."""

    __tablename__ = "experimental_values"
    __table_args__ = (Index("ix_experimental_project_polymer", "project_id", "polymer"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("EXP"))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    polymer: Mapped[str] = mapped_column(String(200))  # nome da unidade no projeto (depois do mapa de nomes)
    source_name: Mapped[str | None] = mapped_column(String(200))  # nome como está na tabela de origem
    key: Mapped[str] = mapped_column(String(60))  # HOMO_eV | LUMO_eV | Eg_eV ...
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(20))
    replicate: Mapped[int] = mapped_column(Integer, default=1)  # ordem da medida na tabela de origem
    source: Mapped[str | None] = mapped_column(String(300))  # arquivo de origem
    source_sha256: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[str | None] = mapped_column(String(20))
    # Escala de referência da fonte (pedido 1205), só informativa até haver uma escala-alvo: rótulo livre (ex.: o par
    # redox usado) e o nível desse par contra o vácuo, em eV, como a fonte adotou. Nulo = a fonte não informou.
    scale_label: Mapped[str | None] = mapped_column(String(60))
    ref_vs_vacuum_eV: Mapped[float | None] = mapped_column(Float)



class WorkPlan(TimestampMixin, Base):
    """Plano de trabalho do pesquisador (E18): o que ele quer calcular (polímero × N × etapa) e tarefas à mão.

    ``items`` guarda só a intenção; o status de cada cálculo é lido na hora das execuções e dos pipelines."""

    __tablename__ = "work_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(20), unique=True, default=lambda: new_uid("PLN"))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    items: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str | None] = mapped_column(String(20))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
