"""Projetos, unidades monoméricas, unidades repetitivas e oligômeros."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import asdict
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import __version__
from ..chem import rdkit_version, require_rdkit
from ..db import MonomerUnit, Oligomer, Project, RepeatUnitTemplate
from .errors import NotFound, ServiceError


# --------------------------------------------------------------------------- #
# Consultas utilitárias
# --------------------------------------------------------------------------- #

def get_project(s: Session, uid: str) -> Project:
    obj = s.scalar(select(Project).where(Project.uid == uid))
    if obj is None:
        raise NotFound(f"Projeto {uid} não encontrado.")
    return obj


def get_monomer(s: Session, uid: str) -> MonomerUnit:
    obj = s.scalar(select(MonomerUnit).where(MonomerUnit.uid == uid))
    if obj is None:
        raise NotFound(f"Unidade monomérica {uid} não encontrada.")
    return obj


def get_template(s: Session, uid: str) -> RepeatUnitTemplate:
    obj = s.scalar(select(RepeatUnitTemplate).where(RepeatUnitTemplate.uid == uid))
    if obj is None:
        raise NotFound(f"Unidade repetitiva {uid} não encontrada.")
    return obj


def get_oligomer(s: Session, uid: str) -> Oligomer:
    obj = s.scalar(select(Oligomer).where(Oligomer.uid == uid))
    if obj is None:
        raise NotFound(f"Oligômero {uid} não encontrado.")
    return obj


# --------------------------------------------------------------------------- #
# Serialização
# --------------------------------------------------------------------------- #

def project_dict(p: Project, counts: bool = True) -> dict:
    data: dict[str, Any] = {
        "uid": p.uid, "name": p.name, "code": p.code, "description": p.description, "purpose": p.purpose,
        "reference": p.reference, "notes": p.notes,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "owner": {"uid": p.owner.uid, "name": p.owner.name} if p.owner else None,
        "visibility": p.visibility,
    }
    if counts:
        data["n_monomers"] = len(p.monomers)
        data["n_oligomers"] = sum(len(t.oligomers) for m in p.monomers for t in m.templates)
        data["n_datasets"] = len(p.datasets)
    return data


def template_dict(t: RepeatUnitTemplate) -> dict:
    return {
        "uid": t.uid, "template_smiles": t.template_smiles, "source": t.source,
        "tail_atom_idx": t.tail_atom_idx, "head_atom_idx": t.head_atom_idx,
        "input_tail_atom_idx": t.input_tail_atom_idx, "input_head_atom_idx": t.input_head_atom_idx,
        "bond_type": t.bond_type, "wildcard_convention": t.wildcard_convention,
        "propagation_rule": t.propagation_rule, "identity_status": t.identity_status,
        "identity_details": t.identity_details, "warnings": t.warnings or [],
        "rdkit_version": t.rdkit_version, "polycalc_version": t.polycalc_version,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


def oligomer_dict(o: Oligomer, with_parent: bool = True) -> dict:
    data = {
        "uid": o.uid, "n_units": o.n_units, "smiles": o.smiles, "status": o.status, "message": o.message,
        "warnings": o.warnings or [], "end_group_treatment": o.end_group_treatment,
        "propagation_rule": o.propagation_rule, "generator": o.generator,
        "inchikey": o.inchikey, "inchi": o.inchi, "inchikey_status": o.inchikey_status,
        "inchikey_details": o.inchikey_details, "formula": o.formula, "molecular_weight": o.molecular_weight,
        "heavy_atoms": o.heavy_atoms, "rdkit_version": o.rdkit_version,
        "created_at": o.created_at.isoformat() if o.created_at else None,
        "runs": [
            {"uid": r.uid, "module": r.module, "status": r.status, "mode": r.mode, "superseded": r.superseded}
            for r in o.runs
        ],
    }
    if with_parent:
        t = o.template
        data.update(template_uid=t.uid, monomer_uid=t.monomer.uid, polymer=t.monomer.name, variant=t.monomer.variant)
    return data


def monomer_dict(m: MonomerUnit, deep: bool = True) -> dict:
    data: dict[str, Any] = {
        "uid": m.uid, "project_uid": m.project.uid, "name": m.name, "variant": m.variant,
        "input_smiles": m.input_smiles,
        "input_kind": m.input_kind, "canonical_smiles": m.canonical_smiles, "formula": m.formula,
        "description": m.description, "reference": m.reference, "notes": m.notes,
        "rdkit_version": m.rdkit_version,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }
    if deep:
        data["templates"] = [template_dict(t) for t in m.templates]
        data["oligomers"] = [
            oligomer_dict(o, with_parent=False)
            for t in m.templates for o in sorted(t.oligomers, key=lambda o: o.n_units)
        ]
    return data


# --------------------------------------------------------------------------- #
# Pré-visualização (sem gravar nada)
# --------------------------------------------------------------------------- #

def preview_structure(smiles: str, tail_idx: int | None = None, head_idx: int | None = None) -> dict:
    """Valida o SMILES e devolve desenho 2D com átomos clicáveis.

    - SMILES sem wildcards: devolve os átomos selecionáveis; com ``tail_idx`` e ``head_idx``
      também devolve a unidade repetitiva e uma prévia do dímero.
    - SMILES com ``[*:1]``/``[*:2]``: devolve a unidade interpretada e os átomos de conexão.
    """

    require_rdkit()
    from ..chem.depict import depict
    from ..chem.oligomer import build_oligomer
    from ..chem.repeat_unit import (
        ends_ambiguous,
        ends_warning,
        repeat_unit_from_selection,
        repeat_unit_from_wildcard_smiles,
        selectable_atom_indices,
        suggest_ends,
    )
    from ..chem.structure import StructureError, parse_smiles, summarize

    try:
        mol = parse_smiles(smiles)
    except StructureError as exc:
        return {"valid": False, "error": {"code": exc.code, "message": str(exc), "detail": exc.detail}}

    summary = summarize(mol)
    out: dict = {"valid": True, "input_smiles": smiles, "summary": asdict(summary), "rdkit_version": rdkit_version()}

    try:
        if summary.n_wildcards:
            unit = repeat_unit_from_wildcard_smiles(smiles)
            out["kind"] = "wildcard_smiles"
            monomer = parse_smiles(unit.monomer_smiles)
            # Pontas já vêm no SMILES: ninguém precisa clicar em átomo, então o desenho sai sem os índices.
            out["depiction"] = depict(monomer, highlight={"tail": unit.tail_atom_idx, "head": unit.head_atom_idx},
                                      show_indices=False)
            out["repeat_unit"] = asdict(unit)
        else:
            out["kind"] = "monomer_smiles"
            out["selectable_atoms"] = selectable_atom_indices(mol)
            best = suggest_ends(mol)  # R7 (G2): sugestão para conferir na prévia de 2 unidades
            out["suggested_ends"] = {"tail": best[0], "head": best[1]} if best else None
            out["ends_ambiguous"] = best is None and ends_ambiguous(mol)  # Venustas (#58 r1): a tela diz por quê
            highlight = {}
            if tail_idx is not None:
                highlight["tail"] = tail_idx
            if head_idx is not None:
                highlight["head"] = head_idx
            out["depiction"] = depict(mol, highlight=highlight)
            if tail_idx is not None and head_idx is not None:
                unit = repeat_unit_from_selection(smiles, tail_idx, head_idx)
                out["repeat_unit"] = asdict(unit)
                out["ends_warning"] = ends_warning(mol, tail_idx, head_idx)
    except StructureError as exc:
        out["unit_error"] = {"code": exc.code, "message": str(exc), "detail": exc.detail}
        return out

    if "repeat_unit" in out:
        dimer = build_oligomer(out["repeat_unit"]["template_smiles"], 2)
        out["dimer"] = asdict(dimer)
        if dimer.smiles:
            out["dimer_depiction"] = depict(parse_smiles(dimer.smiles), width=760, height=360, show_indices=False)
    return out


# --------------------------------------------------------------------------- #
# Criação
# --------------------------------------------------------------------------- #

def create_project(s: Session, data: dict, owner_uid: str | None = None) -> Project:
    name = (data.get("name") or "").strip()
    if not name:
        raise ServiceError("Informe o nome do projeto.")
    project = Project(
        name=name, code=data.get("code"), description=data.get("description"), purpose=data.get("purpose"),
        reference=data.get("reference"), notes=data.get("notes"),
        visibility=data.get("visibility") or "lab",
    )
    if owner_uid:
        from ..db import User

        project.owner = s.scalar(select(User).where(User.uid == owner_uid))
    s.add(project)
    s.flush()
    return project


def create_monomer(
    s: Session,
    project: Project,
    *,
    name: str,
    smiles: str,
    tail_idx: int | None = None,
    head_idx: int | None = None,
    variant: str = "full",
    description: str | None = None,
    reference: str | None = None,
    notes: str | None = None,
) -> MonomerUnit:
    """Cria unidade monomérica + template. Aceita seleção de átomos ou SMILES com wildcards."""

    require_rdkit()
    from ..chem.oligomer import PROPAGATION_RULE
    from ..chem.repeat_unit import repeat_unit_from_selection, repeat_unit_from_wildcard_smiles
    from ..chem.structure import StructureError, count_wildcards, parse_smiles, summarize

    name = (name or "").strip()
    if not name:
        raise ServiceError("Informe o nome/código do material.")
    variant = (variant or "full").strip() or "full"
    exists = s.scalar(
        select(MonomerUnit).where(
            MonomerUnit.project_id == project.id, MonomerUnit.name == name, MonomerUnit.variant == variant
        )
    )
    if exists:
        raise ServiceError(f"Já existe '{name}' ({variant}) neste projeto.")

    try:
        mol = parse_smiles(smiles)
        if count_wildcards(mol):
            unit = repeat_unit_from_wildcard_smiles(smiles)
            input_kind = "wildcard_smiles"
        else:
            if tail_idx is None or head_idx is None:
                raise ServiceError("Selecione os dois átomos de conexão (cauda [*:1] e cabeça [*:2]).")
            unit = repeat_unit_from_selection(smiles, int(tail_idx), int(head_idx))
            input_kind = "monomer_smiles"
    except StructureError as exc:
        raise ServiceError(str(exc), code=exc.code, detail=exc.detail) from exc

    monomer_mol = parse_smiles(unit.monomer_smiles)
    monomer = MonomerUnit(
        name=name, variant=variant, input_smiles=smiles, input_kind=input_kind,
        canonical_smiles=unit.monomer_smiles, formula=summarize(monomer_mol).formula,
        description=description, reference=reference, notes=notes, rdkit_version=rdkit_version(),
    )
    project.monomers.append(monomer)
    s.flush()
    template = RepeatUnitTemplate(
        template_smiles=unit.template_smiles, source=unit.source,
        tail_atom_idx=unit.tail_atom_idx, head_atom_idx=unit.head_atom_idx,
        input_tail_atom_idx=tail_idx if input_kind == "monomer_smiles" else None,
        input_head_atom_idx=head_idx if input_kind == "monomer_smiles" else None,
        bond_type=unit.bond_type, propagation_rule=PROPAGATION_RULE, warnings=unit.warnings,
        rdkit_version=rdkit_version(), polycalc_version=__version__,
    )
    monomer.templates.append(template)
    s.flush()
    return monomer


def _refuse_outdated_oligomer(saved: Oligomer, smiles: str | None, message: str) -> None:
    """Oligômero salvo por um gerador antigo só é reaproveitado se a molécula for a mesma que se monta hoje.

    Os cálculos já feitos ficam ligados à molécula salva; por isso ela não é trocada em silêncio.
    """

    from ..chem._rdkit import Chem

    if smiles and Chem.CanonSmiles(saved.smiles) == Chem.CanonSmiles(smiles):
        return
    if smiles:
        reason = ("A molécula salva é diferente da que se monta hoje (faltava hidrogênio na ponta ou um centro quiral "
                  "saiu invertido).")
        next_step = "cadastre o material com outro nome"
    else:  # hoje a montagem recusa a unidade: só trocar o nome repetiria o erro
        reason = f"{message.rstrip('.')}."
        next_step = "corrija a unidade repetitiva e cadastre o material com outro nome"
    raise ServiceError(
        f"O oligômero N={saved.n_units} deste material foi montado por uma versão antiga do PolyCalc e não pode ser "
        f"reaproveitado. {reason} Os cálculos antigos continuam guardados. Para calcular de novo, {next_step}.",
        code="OUTDATED_OLIGOMER",
    )


def generate_oligomers(s: Session, template: RepeatUnitTemplate, n_values: list[int]) -> list[Oligomer]:
    """Gera (ou reaproveita) oligômeros para cada N; calcula InChIKey antes de qualquer cálculo."""

    require_rdkit()
    from ..chem._rdkit import Chem
    from ..chem.identity import compute_identity
    from ..chem.oligomer import GENERATOR, build_oligomer
    from ..chem.structure import summarize

    out = []
    for n in sorted(set(int(v) for v in n_values)):
        if n < 1 or n > 50:
            raise ServiceError("N deve estar entre 1 e 50.")
        existing = s.scalar(
            select(Oligomer).where(Oligomer.template_id == template.id, Oligomer.n_units == n,
                                   Oligomer.end_group_treatment == "hydrogen")
        )
        if existing and existing.generator == GENERATOR:
            out.append(existing)
            continue
        build = build_oligomer(template.template_smiles, n)
        if existing and existing.smiles:
            _refuse_outdated_oligomer(existing, build.smiles, build.message)
            out.append(existing)
            continue
        if existing and existing.runs:
            out.append(existing)
            continue
        if existing:  # a versão antiga não conseguiu montar e nada foi calculado: tenta de novo
            s.delete(existing)
            s.flush()
            s.expire(template, ["oligomers"])
        identity = compute_identity(build.smiles) if build.smiles else None
        summary = summarize(Chem.MolFromSmiles(build.smiles)) if build.smiles else None
        oligomer = Oligomer(
            n_units=n, smiles=build.smiles, status=build.status, message=build.message,
            warnings=build.warnings, end_group_treatment=build.end_group_treatment,
            propagation_rule=build.propagation_rule, generator=build.generator,
            inchikey=identity.inchikey if identity else None, inchi=identity.inchi if identity else None,
            inchikey_status=identity.status if identity else "MISSING_SMILES",
            inchikey_details=identity.details if identity else "Oligômero não gerado.",
            formula=summary.formula if summary else None,
            molecular_weight=summary.molecular_weight if summary else None,
            heavy_atoms=summary.heavy_atoms if summary else None,
            rdkit_version=rdkit_version(), polycalc_version=__version__,
        )
        if identity and identity.inchikey:
            duplicates = s.scalars(select(Oligomer).where(Oligomer.inchikey == identity.inchikey)).all()
            if duplicates:
                names = ", ".join(f"{d.template.monomer.name} N={d.n_units} ({d.uid})" for d in duplicates)
                oligomer.warnings = [*(oligomer.warnings or []), f"Mesmo InChIKey de: {names}."]
                if oligomer.status == "ok":
                    oligomer.status = "ok_with_warnings"
        template.oligomers.append(oligomer)
        s.flush()
        out.append(oligomer)
    return out


# --------------------------------------------------------------------------- #
# Importação em lote (CSV no formato dos notebooks: mol_name, smiles_*)
# --------------------------------------------------------------------------- #

_VARIANT_BY_COLUMN = {"smiles_*": "full", "smiles_f*": "full", "smiles_t*": "truncated"}


def _variant_for_column(column: str) -> str | None:
    key = column.strip().lower()
    if key in _VARIANT_BY_COLUMN:
        return _VARIANT_BY_COLUMN[key]
    if key.startswith("smiles_") and key.endswith("*"):
        return key[len("smiles_"):-1] or "full"
    return None


def import_units_csv(s: Session, project: Project, content: str, n_values: list[int] | None = None) -> dict:
    """Importa unidades a partir de CSV: 1ª coluna = nome; colunas ``smiles_*``/``smiles_F*``/``smiles_T*``."""

    require_rdkit()
    for n in n_values or []:
        if int(n) < 1 or int(n) > 50:
            raise ServiceError("N deve estar entre 1 e 50.")
    sample = content[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(content.lstrip("﻿")), dialect)
    rows = list(reader)
    if not rows or len(rows[0]) < 2:
        raise ServiceError("O CSV deve ter cabeçalho com pelo menos duas colunas (nome e SMILES com wildcards).")
    header = [h.strip() for h in rows[0]]
    smiles_cols = cast(list[tuple[int, str]],
                       [(i, _variant_for_column(h)) for i, h in enumerate(header) if _variant_for_column(h)])
    if not smiles_cols:
        smiles_cols = [(1, "full")]  # como no notebook: 2ª coluna, qualquer nome

    skipped: list[dict]
    created, errors, skipped = [], [], []
    for line_no, row in enumerate(rows[1:], start=2):
        if not row or all(not c.strip() for c in row):
            continue
        name = row[0].strip()
        for col, variant in smiles_cols:
            smi = row[col].strip() if col < len(row) else ""
            if not name or not smi:
                errors.append({"line": line_no, "name": name, "variant": variant, "error": "Nome ou SMILES vazio."})
                continue
            try:
                # create_monomer valida tudo antes de gravar, então uma falha não deixa registros parciais.
                monomer = create_monomer(s, project, name=name, smiles=smi, variant=variant)
                if n_values:
                    generate_oligomers(s, monomer.templates[0], n_values)
                created.append({"line": line_no, "name": name, "variant": variant, "uid": monomer.uid})
            except ServiceError as exc:
                target = skipped if "Já existe" in str(exc) else errors
                target.append({"line": line_no, "name": name, "variant": variant, "error": str(exc)})
    return {"created": created, "errors": errors, "skipped": skipped, "columns": header}


def safe_name(text: str) -> str:
    # R7 (L4): acento sai sem virar "_" ("Polímero 1" → "Polimero_1", não "Pol_mero_1").
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", plain).strip("_") or "item"


# --------------------------------------------------------------------------- #
# Cadeias laterais e geometria 3D da tela (E19)
# --------------------------------------------------------------------------- #

CAP_BY_VARIANT = {"truncated": "CH3", "truncated_h": "H"}  # convenção: "truncated" = CH3
GEOMETRY_MAX_N = 6  # prévia na tela: acima disso o campo de força demora demais para uma resposta interativa


def capped_template(template_smiles: str, cap: str = "CH3") -> str:
    """Unidade com as cadeias laterais alquílicas trocadas por CH3 ou H (mesma regra do lote, ``cap_side_chains``)."""
    require_rdkit()
    from ..chem.capping import cap_side_chains
    from ..chem.repeat_unit import repeat_unit_from_wildcard_smiles

    return repeat_unit_from_wildcard_smiles(cap_side_chains(template_smiles, cap).smiles).template_smiles


def side_chains(template_smiles: str) -> dict:
    """A unidade com e sem cadeias laterais, lado a lado, para o pesquisador ver o que muda antes de calcular."""
    require_rdkit()
    from rdkit.Chem import AddHs
    from rdkit.Chem.rdMolDescriptors import CalcMolFormula

    from ..chem.capping import cap_side_chains
    from ..chem.depict import depict
    from ..chem.repeat_unit import repeat_unit_from_wildcard_smiles
    from ..chem.structure import StructureError, parse_smiles

    def pane(unit) -> dict:
        monomer = parse_smiles(unit.monomer_smiles)
        return {"template_smiles": unit.template_smiles, "formula": CalcMolFormula(AddHs(monomer)),
                "n_heavy_atoms": monomer.GetNumHeavyAtoms(),
                "depiction": depict(monomer, width=420, height=300, show_indices=False,
                                    highlight={"tail": unit.tail_atom_idx, "head": unit.head_atom_idx})}

    try:
        full = repeat_unit_from_wildcard_smiles(template_smiles)
        capping = cap_side_chains(full.template_smiles, "CH3")
        capped = repeat_unit_from_wildcard_smiles(capping.smiles)
        capped_h = repeat_unit_from_wildcard_smiles(cap_side_chains(full.template_smiles, "H").smiles)
    except (StructureError, ValueError) as exc:
        raise ServiceError(f"Unidade inválida: {exc}", code="INVALID_UNIT") from exc
    return {"full": pane(full), "capped": pane(capped), "capped_h": pane(capped_h), "removed": capping.removed_chains,
            "changed": bool(capping.removed_chains)}


def geometry_preview(template_smiles: str, n_units: int = 1) -> dict:
    """Geometria 3D do oligômero para o visualizador: o mesmo construtor do pipeline, com H nas pontas."""
    require_rdkit()
    from ..chem.oligomer import build_oligomer
    from ..chem.valence import BOND_FACTOR, COVALENT_RADII, UNKNOWN_RADIUS
    from ..pipeline.geometry import GeometryError, build_3d

    if not 1 <= int(n_units) <= GEOMETRY_MAX_N:
        raise ServiceError(f"Na prévia 3D, N vai de 1 a {GEOMETRY_MAX_N}.", code="INVALID_N")
    olig = build_oligomer(template_smiles, int(n_units))
    if not olig.smiles:
        raise ServiceError(f"Não consegui montar o oligômero: {olig.message}", code="INVALID_UNIT")
    try:
        geo = build_3d(olig.smiles, "MMFF94", 3, 500, 42, "prévia PolyCalc", template=template_smiles,
                       n_units=int(n_units), builder="units")
    except GeometryError as exc:
        raise ServiceError(f"Não consegui gerar a geometria 3D: {exc}", code="GEOMETRY_FAILED") from exc
    rows = [line.split() for line in geo.xyz.splitlines()[2:] if line.strip()]
    atoms: list[list[Any]] = [[r[0], float(r[1]), float(r[2]), float(r[3])] for r in rows]
    bonds = []
    for i, (ei, *pi) in enumerate(atoms):
        for j in range(i + 1, len(atoms)):
            ej, *pj = atoms[j]
            limit = BOND_FACTOR * (COVALENT_RADII.get(ei, UNKNOWN_RADIUS) + COVALENT_RADII.get(ej, UNKNOWN_RADIUS))
            if sum((a - b) ** 2 for a, b in zip(pi, pj)) < limit ** 2:
                bonds.append([i, j])
    return {"atoms": atoms, "bonds": bonds, "xyz": geo.xyz, "formula": geo.formula, "n_units": int(n_units),
            "warnings": geo.warnings}
