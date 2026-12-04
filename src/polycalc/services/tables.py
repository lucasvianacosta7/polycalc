"""Tabelas de estruturas versionadas com regressão e junção validada por InChIKey.

Implementa duas garantias para preparação de conjuntos de dados sem perdas silenciosas:

1. **Junção por chave canônica (``join_by_inchikey``):** junta tabela de estruturas e tabela de
   alvos estritamente por ``InChIKey`` (nunca por nome), falhando alto quando faltam pares,
   sobram sistemas, a contagem esperada não bate ou algum sistema obrigatório está ausente.
   Também relata quantos itens seriam perdidos (ou colidiriam) se a junção fosse feita por nome.
2. **Tabela de estruturas versionada (``save_structure_table_version``):** gera e valida
   SMILES canônico, ``InChIKey``, cargas formais e radicais, grava cada versão em pasta própria
   (``v1``, ``v2``, …) com SHA-256 sem sobrescrever a anterior e produz regressão automática
   contra a versão anterior (adicionados, removidos, alterados, renomeados e violações do que
   deveria permanecer idêntico).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from ..chem._rdkit import Descriptors, require_rdkit
from ..chem.identity import INCHIKEY_RE, compute_identity
from ..chem.oligomer import build_oligomer
from ..chem.structure import (
    StructureError,
    canonical_smiles,
    count_wildcards,
    formal_charge_info,
    formal_charge_warnings,
    parse_smiles,
)
from ..files import atomic_write_text
from .errors import ServiceError

FORMAT_VERSION = 1
STRUCTURES_FORMAT = "polycalc-estruturas-versionadas"
NAME_CANDIDATES = ("polymer", "mol_name", "name", "nome")
SMILES_CANDIDATES = ("smiles", "smiles_F*", "smiles_F", "repeat_unit_smiles")
SAFE_TABLE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
VERSION_DIR_RE = re.compile(r"^v([1-9]\d*)$")


class TableJoinError(ServiceError):
    """Junção entre tabelas recusada por inconsistência de chaves, contagem ou pertença."""

    def __init__(self, message: str, *, report: dict[str, Any], detail: list[str] | None = None):
        super().__init__(message, code="TABLE_JOIN_FAILED", detail=detail)
        self.report = report


class StructureRegressionError(ServiceError):
    """Regressão detectada na tabela de estruturas contra a versão anterior."""

    def __init__(self, message: str, *, report: dict[str, Any], detail: list[str] | None = None):
        super().__init__(message, code="STRUCTURE_REGRESSION", detail=detail)
        self.report = report


def _clean_str(val: Any) -> str | None:
    if val is None or pd.isna(val):
        return None
    text = str(val).strip()
    return text if text else None


def _check_nonneg_int(val: Any, label: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise ServiceError(f"{label} precisa ser um inteiro >= 0.")
    return int(val)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# =========================================================================== #
# Item 1 — Junção entre tabelas que falha alto (por InChIKey)
# =========================================================================== #


def _extract_keys(df: pd.DataFrame, col: str, table_label: str) -> tuple[list[str], list[dict[str, Any]]]:
    if col not in df.columns:
        raise ServiceError(f"A tabela '{table_label}' não contém a coluna de chave canônica '{col}'.")
    keys: list[str] = []
    invalid: list[dict[str, Any]] = []
    for idx, raw in enumerate(df[col].tolist()):
        text = _clean_str(raw)
        if text is None or not INCHIKEY_RE.fullmatch(text):
            invalid.append({"row": idx, "value": text})
            keys.append("")
        else:
            keys.append(text)
    return keys, invalid


def _compare_name_join(
    structures: pd.DataFrame,
    targets: pd.DataFrame,
    *,
    s_key_col: str,
    t_key_col: str,
    s_name_col: str | None,
    t_name_col: str | None,
) -> dict[str, Any] | None:
    if not s_name_col or not t_name_col or s_name_col not in structures.columns or t_name_col not in targets.columns:
        return None
    s_by_key: dict[str, str] = {}
    for _, row in structures.iterrows():
        k = _clean_str(row[s_key_col])
        n = _clean_str(row[s_name_col])
        if k and n:
            s_by_key[k] = n
    t_by_key: dict[str, set[str]] = {}
    t_by_name: dict[str, set[str]] = {}
    for _, row in targets.iterrows():
        k = _clean_str(row[t_key_col])
        n = _clean_str(row[t_name_col])
        if k and n:
            t_by_key.setdefault(k, set()).add(n)
            t_by_name.setdefault(n, set()).add(k)

    common_keys = sorted(set(s_by_key) & set(t_by_key))
    lost_by_name: list[dict[str, Any]] = []
    for k in common_keys:
        sname = s_by_key[k]
        tnames = sorted(t_by_key[k])
        if sname not in tnames:
            lost_by_name.append({"inchikey": k, "structure_name": sname, "target_names": tnames})

    false_name_matches: list[dict[str, Any]] = []
    for k, sname in sorted(s_by_key.items()):
        t_keys_same_name = sorted(tk for tk in t_by_name.get(sname, set()) if tk != k)
        if t_keys_same_name:
            false_name_matches.append({"name": sname, "structure_inchikey": k, "target_inchikeys": t_keys_same_name})

    return {
        "n_common_by_inchikey": len(common_keys),
        "lost_by_name_count": len(lost_by_name),
        "lost_by_name": lost_by_name,
        "false_name_matches_count": len(false_name_matches),
        "false_name_matches": false_name_matches,
    }


def join_by_inchikey(
    structures: pd.DataFrame,
    targets: pd.DataFrame,
    *,
    key_col: str = "inchikey",
    targets_key_col: str | None = None,
    name_col: str | None = "polymer",
    targets_name_col: str | None = None,
    expected_systems: int | None = None,
    expected_rows: int | None = None,
    required_systems: list[str] | set[str] | None = None,
    allow_extra_structures: bool = False,
    allow_extra_targets: bool = False,
    allow_many_targets: bool = False,
    compare_name_join: bool = True,
) -> dict[str, Any]:
    """Junta ``structures`` e ``targets`` exclusivamente por InChIKey e falha alto em qualquer inconsistência."""
    if expected_systems is not None:
        expected_systems = _check_nonneg_int(expected_systems, "expected_systems")
    if expected_rows is not None:
        expected_rows = _check_nonneg_int(expected_rows, "expected_rows")

    s_key_col = key_col
    t_key_col = targets_key_col or key_col
    t_name_col = targets_name_col or name_col

    s_df = structures.copy()
    t_df = targets.copy()

    s_keys, s_invalid = _extract_keys(s_df, s_key_col, "estruturas")
    t_keys, t_invalid = _extract_keys(t_df, t_key_col, "alvos")
    s_df[s_key_col] = s_keys
    t_df[t_key_col] = t_keys

    problems: list[str] = []
    detail: dict[str, Any] = {
        "invalid_structure_keys": s_invalid,
        "invalid_target_keys": t_invalid,
        "duplicate_structure_keys": [],
        "duplicate_target_keys": [],
        "missing_in_targets": [],
        "missing_in_structures": [],
        "missing_required": [],
        "count_mismatch": {},
    }

    if s_invalid:
        problems.append(f"{len(s_invalid)} linha(s) em estruturas com InChIKey ausente ou inválido.")
    if t_invalid:
        problems.append(f"{len(t_invalid)} linha(s) em alvos com InChIKey ausente ou inválido.")

    valid_s_keys = [k for k in s_keys if k]
    valid_t_keys = [k for k in t_keys if k]
    dup_s = sorted(k for k, cnt in Counter(valid_s_keys).items() if cnt > 1)
    dup_t = sorted(k for k, cnt in Counter(valid_t_keys).items() if cnt > 1)
    if dup_s:
        detail["duplicate_structure_keys"] = dup_s
        problems.append(f"InChIKey duplicado em estruturas: {', '.join(dup_s)}.")
    if dup_t and not allow_many_targets:
        detail["duplicate_target_keys"] = dup_t
        problems.append(f"InChIKey duplicado em alvos: {', '.join(dup_t)} (use allow_many_targets se 1:N for intencional).")

    set_s = set(valid_s_keys)
    set_t = set(valid_t_keys)
    name_by_s_key = (
        {k: _clean_str(n) for k, n in zip(s_keys, s_df[name_col].tolist()) if k}
        if name_col and name_col in s_df.columns
        else {}
    )
    name_by_t_key = (
        {k: _clean_str(n) for k, n in zip(t_keys, t_df[t_name_col].tolist()) if k}
        if t_name_col and t_name_col in t_df.columns
        else {}
    )

    missing_in_targets = sorted(set_s - set_t)
    missing_in_structures = sorted(set_t - set_s)
    if missing_in_targets and not allow_extra_structures:
        detail["missing_in_targets"] = [
            {"inchikey": k, "name": name_by_s_key.get(k)} for k in missing_in_targets
        ]
        labels = [f"{name_by_s_key[k]} ({k})" if name_by_s_key.get(k) else k for k in missing_in_targets]
        problems.append(f"Sem par em alvos ({len(labels)}): {', '.join(labels)}.")
    if missing_in_structures and not allow_extra_targets:
        detail["missing_in_structures"] = [
            {"inchikey": k, "name": name_by_t_key.get(k)} for k in missing_in_structures
        ]
        labels = [f"{name_by_t_key[k]} ({k})" if name_by_t_key.get(k) else k for k in missing_in_structures]
        problems.append(f"Sobram em alvos sem estrutura ({len(labels)}): {', '.join(labels)}.")

    # Comparação com junção por nome (sempre útil no diagnóstico mesmo se falhar).
    name_cmp = (
        _compare_name_join(
            s_df, t_df, s_key_col=s_key_col, t_key_col=t_key_col, s_name_col=name_col, t_name_col=t_name_col
        )
        if compare_name_join
        else None
    )
    detail["name_join_comparison"] = name_cmp

    if problems:
        raise TableJoinError("Junção por InChIKey recusada: " + " ".join(problems), report=detail, detail=problems)

    # Executa a junção exclusivamente pela chave canônica InChIKey.
    if s_key_col == t_key_col:
        joined = pd.merge(s_df, t_df, on=s_key_col, how="inner", suffixes=("", "_alvo"))
    else:
        joined = pd.merge(s_df, t_df, left_on=s_key_col, right_on=t_key_col, how="inner", suffixes=("", "_alvo"))

    n_systems = int(joined[s_key_col].nunique())
    n_rows = int(len(joined))

    # Checagem de pertença (lista de sistemas obrigatórios por InChIKey ou nome).
    if required_systems:
        joined_keys = set(joined[s_key_col].tolist())
        joined_names: set[str] = set()
        if name_col and name_col in joined.columns:
            joined_names = {n for n in (_clean_str(v) for v in joined[name_col].tolist()) if n}
        missing_req: list[str] = []
        for req in sorted({str(item).strip() for item in required_systems if str(item).strip()}):
            if INCHIKEY_RE.fullmatch(req):
                if req not in joined_keys:
                    missing_req.append(req)
            elif req not in joined_names:
                missing_req.append(req)
        if missing_req:
            detail["missing_required"] = missing_req
            problems.append(f"Sistemas obrigatórios ausentes na junção ({len(missing_req)}): {', '.join(missing_req)}.")

    if expected_systems is not None and n_systems != expected_systems:
        detail["count_mismatch"]["systems"] = {"expected": expected_systems, "actual": n_systems}
        problems.append(f"Contagem de sistemas diferente do esperado: esperado {expected_systems}, obtido {n_systems}.")
    if expected_rows is not None and n_rows != expected_rows:
        detail["count_mismatch"]["rows"] = {"expected": expected_rows, "actual": n_rows}
        problems.append(f"Contagem de linhas diferente do esperado: esperado {expected_rows}, obtido {n_rows}.")

    if problems:
        raise TableJoinError("Junção por InChIKey recusada: " + " ".join(problems), report=detail, detail=problems)

    warnings: list[str] = []
    if name_cmp and name_cmp["lost_by_name_count"]:
        warnings.append(
            f"Junção por nome teria perdido {name_cmp['lost_by_name_count']} sistema(s) que casaram por InChIKey."
        )
    if name_cmp and name_cmp["false_name_matches_count"]:
        warnings.append(
            f"Junção por nome teria unido {name_cmp['false_name_matches_count']} par(es) com nomes iguais e InChIKeys diferentes."
        )

    return {
        "data": joined,
        "report": {
            "key_col": s_key_col,
            "n_systems": n_systems,
            "n_rows": n_rows,
            "n_structures_input": len(s_df),
            "n_targets_input": len(t_df),
            "name_join_comparison": name_cmp,
            "warnings": warnings,
        },
    }


# =========================================================================== #
# Item 2 — Tabela de estruturas versionada com validação e regressão
# =========================================================================== #


def _pick_column(df: pd.DataFrame, candidates: tuple[str, ...], explicit: str | None, label: str) -> str:
    if explicit:
        if explicit not in df.columns:
            raise ServiceError(f"Coluna de {label} '{explicit}' não encontrada na tabela.")
        return explicit
    for c in candidates:
        if c in df.columns:
            return c
    raise ServiceError(f"Nenhuma coluna de {label} encontrada (esperado uma de: {', '.join(candidates)}).")


def build_structure_table(
    raw_df: pd.DataFrame,
    *,
    name_col: str | None = None,
    smiles_col: str | None = None,
    strict_radicals: bool = True,
) -> dict[str, Any]:
    """Normaliza e valida uma tabela de estruturas (SMILES canônico, InChIKey, carga formal e radicais)."""
    require_rdkit()
    if raw_df.empty:
        raise ServiceError("A tabela de estruturas está vazia.")
    n_col = _pick_column(raw_df, NAME_CANDIDATES, name_col, "nome")
    s_col = _pick_column(raw_df, SMILES_CANDIDATES, smiles_col, "SMILES")

    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_names: set[str] = set()
    seen_keys: dict[str, str] = {}

    for row_idx, rec in raw_df.iterrows():
        name = _clean_str(rec.get(n_col))
        smi = _clean_str(rec.get(s_col))
        if not name:
            errors.append({"row": int(row_idx) if isinstance(row_idx, int) else str(row_idx), "error": "Nome ausente."})
            continue
        if name in seen_names:
            errors.append({"row": name, "error": f"Nome duplicado na tabela: '{name}'."})
            continue
        seen_names.add(name)
        if not smi:
            errors.append({"row": name, "error": "SMILES ausente."})
            continue

        try:
            mol = parse_smiles(smi)
        except StructureError as exc:
            errors.append({"row": name, "error": f"SMILES inválido: {exc}"})
            continue

        n_wild = count_wildcards(mol)
        if n_wild == 2:
            built = build_oligomer(smi, 1)
            if not built.smiles:
                errors.append({"row": name, "error": f"Falha ao gerar monômero N=1: {built.message}"})
                continue
            eval_smi = built.smiles
            eval_mol = parse_smiles(eval_smi)
            tpl_smi = canonical_smiles(mol)
            kind = "repeat_unit"
        elif n_wild == 0:
            eval_smi = canonical_smiles(mol)
            eval_mol = mol
            tpl_smi = ""
            kind = "molecule"
        else:
            errors.append({"row": name, "error": f"Número inválido de pontos de conexão ([*]): {n_wild} (use 0 ou 2)."})
            continue

        ident = compute_identity(eval_smi)
        if ident.status != "OK" or not ident.inchikey:
            errors.append({"row": name, "error": f"InChIKey inválido ({ident.status}): {ident.details}"})
            continue

        if ident.inchikey in seen_keys:
            errors.append({
                "row": name,
                "error": f"InChIKey duplicado ({ident.inchikey}), já usado por '{seen_keys[ident.inchikey]}'.",
            })
            continue
        seen_keys[ident.inchikey] = name

        radicals = int(Descriptors.NumRadicalElectrons(eval_mol))
        charge_info = formal_charge_info(eval_mol)
        row_warnings: list[str] = []
        if radicals:
            msg = f"{name}: {radicals} elétron(s) desemparelhado(s) (radical)."
            if strict_radicals:
                errors.append({"row": name, "error": msg})
                continue
            row_warnings.append(msg)
            warnings.append(msg)
        for cw in formal_charge_warnings(eval_mol):
            row_warnings.append(cw)
            warnings.append(f"{name}: {cw}")

        rows.append({
            "polymer": name,
            "input_smiles": smi,
            "template_smiles": tpl_smi,
            "canonical_smiles": eval_smi,
            "inchikey": ident.inchikey,
            "inchikey_status": ident.status,
            "structure_kind": kind,
            "formal_charge": int(charge_info["formal_charge"]),
            "has_formal_charges": bool(charge_info["has_formal_charges"]),
            "radical_electrons": radicals,
            "warnings": " | ".join(row_warnings),
        })

    if errors:
        summary = "; ".join(f"{e['row']}: {e['error']}" for e in errors[:5])
        if len(errors) > 5:
            summary += f" (+{len(errors) - 5} erro(s))"
        raise ServiceError(
            f"Tabela de estruturas recusada ({len(errors)} erro(s)): {summary}",
            detail=[f"{e['row']}: {e['error']}" for e in errors],
        )

    out_df = pd.DataFrame(rows).sort_values(["polymer", "inchikey"], kind="stable").reset_index(drop=True)
    return {
        "data": out_df,
        "report": {
            "n_rows": int(len(out_df)),
            "n_formal_charge_warnings": int(out_df["has_formal_charges"].sum()),
            "n_radicals": int((out_df["radical_electrons"] > 0).sum()),
            "warnings": warnings,
        },
    }


def _parse_int_field(raw: Any, field: str, table_label: str, name: str) -> int:
    if raw is None or pd.isna(raw):
        return 0
    if isinstance(raw, bool):
        raise ServiceError(f"Tabela '{table_label}' ({name}): '{field}' precisa ser um inteiro.")
    if isinstance(raw, int):
        return int(raw)
    if isinstance(raw, float):
        if not math.isfinite(raw) or not raw.is_integer():
            raise ServiceError(f"Tabela '{table_label}' ({name}): '{field}' inválido ({raw!r}).")
        return int(raw)
    text = str(raw).strip()
    if not text:
        return 0
    try:
        return int(text)
    except ValueError:
        try:
            fval = float(text)
        except ValueError as exc:
            raise ServiceError(f"Tabela '{table_label}' ({name}): '{field}' inválido ({raw!r}).") from exc
        if not math.isfinite(fval) or not fval.is_integer():
            raise ServiceError(f"Tabela '{table_label}' ({name}): '{field}' inválido ({raw!r}).")
        return int(fval)


def compare_structure_versions(
    previous: pd.DataFrame,
    current: pd.DataFrame,
    *,
    must_be_identical: list[str] | set[str] | None = None,
) -> dict[str, Any]:
    """Regressão automática entre duas versões da tabela de estruturas (o que mudou vs o que deveria ser idêntico)."""
    required_cols = {"polymer", "canonical_smiles", "inchikey"}
    for label, frame in (("anterior", previous), ("atual", current)):
        missing = sorted(required_cols - set(frame.columns))
        if missing:
            raise ServiceError(f"Tabela '{label}' sem colunas obrigatórias: {', '.join(missing)}.")

    has_kind = "structure_kind" in previous.columns or "structure_kind" in current.columns
    has_template = "template_smiles" in previous.columns or "template_smiles" in current.columns
    compare_fields = ["inchikey", "canonical_smiles", "formal_charge", "radical_electrons"]
    if has_kind:
        compare_fields.append("structure_kind")
    if has_template:
        compare_fields.append("template_smiles")

    def _index(df: pd.DataFrame, label: str) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        by_name: dict[str, dict[str, Any]] = {}
        key_to_name: dict[str, str] = {}
        for row_idx, r in df.iterrows():
            name = _clean_str(r["polymer"])
            if not name:
                raise ServiceError(f"Tabela '{label}' (linha {row_idx}): nome de polímero ('polymer') ausente.")
            if name in by_name:
                raise ServiceError(f"Tabela '{label}': nome de polímero duplicado ('{name}').")
            key = _clean_str(r["inchikey"]) or ""
            if key and key in key_to_name:
                raise ServiceError(
                    f"Tabela '{label}': InChIKey duplicado ('{key}') entre '{key_to_name[key]}' e '{name}'."
                )
            smi = _clean_str(r["canonical_smiles"]) or ""
            fc = _parse_int_field(r.get("formal_charge"), "formal_charge", label, name) if "formal_charge" in df.columns else 0
            rad = _parse_int_field(r.get("radical_electrons"), "radical_electrons", label, name) if "radical_electrons" in df.columns else 0
            rec: dict[str, Any] = {
                "polymer": name, "inchikey": key, "canonical_smiles": smi,
                "formal_charge": fc, "radical_electrons": rad,
            }
            if has_kind:
                rec["structure_kind"] = (_clean_str(r.get("structure_kind")) or "") if "structure_kind" in df.columns else ""
            if has_template:
                rec["template_smiles"] = (_clean_str(r.get("template_smiles")) or "") if "template_smiles" in df.columns else ""
            by_name[name] = rec
            if key:
                key_to_name[key] = name
        return by_name, key_to_name

    prev_map, prev_keys = _index(previous, "anterior")
    curr_map, curr_keys = _index(current, "atual")

    unchanged: list[str] = []
    changed: list[dict[str, Any]] = []
    renamed: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []

    for name in sorted(set(prev_map) & set(curr_map)):
        a, b = prev_map[name], curr_map[name]
        diffs = {
            field: {"before": a[field], "after": b[field]}
            for field in compare_fields
            if a[field] != b[field]
        }
        if diffs:
            changed.append({"polymer": name, "diffs": diffs})
        else:
            unchanged.append(name)

    only_prev = sorted(set(prev_map) - set(curr_map))
    only_curr = sorted(set(curr_map) - set(prev_map))
    renamed_prev: set[str] = set()
    renamed_curr: set[str] = set()
    for pname in only_prev:
        pkey = prev_map[pname]["inchikey"]
        if pkey and pkey in curr_keys and curr_keys[pkey] in only_curr:
            cname = curr_keys[pkey]
            renamed.append({"inchikey": pkey, "before": pname, "after": cname})
            renamed_prev.add(pname)
            renamed_curr.add(cname)

    for pname in only_prev:
        if pname not in renamed_prev:
            removed.append({"polymer": pname, "inchikey": prev_map[pname]["inchikey"]})
    for cname in only_curr:
        if cname not in renamed_curr:
            added.append({"polymer": cname, "inchikey": curr_map[cname]["inchikey"]})

    # Verifica invariância nos sistemas marcados como "devem ser idênticos".
    violations: list[dict[str, Any]] = []
    if must_be_identical:
        changed_names = {c["polymer"]: c["diffs"] for c in changed}
        removed_names = {r["polymer"] for r in removed}
        for item in sorted({str(x).strip() for x in must_be_identical if str(x).strip()}):
            target_name = prev_keys.get(item) if INCHIKEY_RE.fullmatch(item) else item
            if not target_name or target_name not in prev_map:
                violations.append({"item": item, "reason": "não existe na versão anterior"})
            elif target_name in removed_names:
                violations.append({"item": item, "polymer": target_name, "reason": "removido na nova versão"})
            elif target_name in changed_names:
                violations.append({
                    "item": item, "polymer": target_name, "reason": "estrutura ou estado alterado",
                    "diffs": changed_names[target_name],
                })
            elif target_name in renamed_prev:
                new_n = next(r["after"] for r in renamed if r["before"] == target_name)
                violations.append({"item": item, "polymer": target_name, "reason": f"renomeado para '{new_n}'"})

    return {
        "n_previous": len(prev_map),
        "n_current": len(curr_map),
        "n_unchanged": len(unchanged),
        "unchanged": unchanged,
        "changed": changed,
        "renamed": renamed,
        "added": added,
        "removed": removed,
        "regression_violations": violations,
        "regression_ok": not violations,
    }


def _latest_version_dir(table_root: Path) -> tuple[int, Path | None]:
    if not table_root.is_dir():
        return 0, None
    found: list[tuple[int, Path]] = []
    for child in table_root.iterdir():
        if child.is_symlink() or not child.is_dir():
            continue
        m = VERSION_DIR_RE.fullmatch(child.name)
        if m:
            found.append((int(m.group(1)), child))
    if not found:
        return 0, None
    found.sort(key=lambda item: item[0])
    return found[-1]


def save_structure_table_version(
    root_dir: Path,
    table_name: str,
    raw_df: pd.DataFrame,
    *,
    name_col: str | None = None,
    smiles_col: str | None = None,
    strict_radicals: bool = True,
    must_be_identical: list[str] | set[str] | None = None,
    fail_on_regression: bool = True,
) -> dict[str, Any]:
    """Valida e grava uma nova versão (``v1``, ``v2``, …) da tabela de estruturas sem sobrescrever a anterior."""
    if not SAFE_TABLE_NAME_RE.fullmatch(table_name or ""):
        raise ServiceError(f"Nome de tabela inválido: '{table_name}'. Use letras, dígitos, '.', '_' ou '-'.")
    base = Path(root_dir).expanduser()
    if base.is_symlink() or (base.exists() and not base.is_dir()):
        raise ServiceError(f"Diretório de tabelas inválido: {base}")
    base.mkdir(parents=True, exist_ok=True)
    table_root = base.resolve() / table_name
    if table_root.is_symlink() or (table_root.exists() and not table_root.is_dir()):
        raise ServiceError(f"Caminho da tabela não é um diretório comum: {table_root}")
    table_root.mkdir(parents=False, exist_ok=True)

    built = build_structure_table(raw_df, name_col=name_col, smiles_col=smiles_col, strict_radicals=strict_radicals)
    curr_df = built["data"]

    prev_ver, prev_dir = _latest_version_dir(table_root)
    prev_sha: str | None = None
    regression: dict[str, Any] | None = None
    if prev_dir is not None:
        prev_csv = prev_dir / "structures.csv"
        if prev_csv.is_symlink() or not prev_csv.is_file() or prev_csv.stat().st_size > 50 * 1024 * 1024:
            raise ServiceError(f"Versão anterior v{prev_ver} sem structures.csv legível.")
        prev_sha = _sha256_bytes(prev_csv.read_bytes())
        prev_df = pd.read_csv(prev_csv, encoding="utf-8-sig")
        regression = compare_structure_versions(prev_df, curr_df, must_be_identical=must_be_identical)
        if fail_on_regression and not regression["regression_ok"]:
            violation_msgs = [f"{v['item']} ({v['reason']})" for v in regression["regression_violations"]]
            raise StructureRegressionError(
                f"Regressão contra v{prev_ver}: {'; '.join(violation_msgs)}. Nova versão não gravada.",
                report=regression,
                detail=violation_msgs,
            )

    csv_text = curr_df.to_csv(index=False, lineterminator="\n")
    csv_sha = _sha256_bytes(csv_text.encode("utf-8"))

    # Aloca pasta v<k> atomicamente tratando FileExistsError para nunca sobrescrever.
    version = prev_ver + 1
    while True:
        if version > 9999:
            raise ServiceError(f"Limite de versões atingido para '{table_name}'.")
        ver_dir = table_root / f"v{version}"
        try:
            ver_dir.mkdir(parents=False, exist_ok=False)
            break
        except FileExistsError:
            version += 1

    csv_path = ver_dir / "structures.csv"
    manifest_path = ver_dir / "manifest.json"
    manifest: dict[str, Any] = {
        "format": STRUCTURES_FORMAT,
        "format_version": FORMAT_VERSION,
        "table_name": table_name,
        "version": version,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sha256": csv_sha,
        "n_rows": built["report"]["n_rows"],
        "n_formal_charge_warnings": built["report"]["n_formal_charge_warnings"],
        "n_radicals": built["report"]["n_radicals"],
        "warnings": built["report"]["warnings"],
        "previous_version": prev_ver if prev_dir is not None else None,
        "previous_sha256": prev_sha,
        "regression": regression,
    }
    atomic_write_text(csv_path, csv_text)
    atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False))

    return {
        "version": version,
        "dir": str(ver_dir),
        "csv": str(csv_path),
        "manifest": str(manifest_path),
        "sha256": csv_sha,
        "previous_version": manifest["previous_version"],
        "previous_sha256": prev_sha,
        "report": built["report"],
        "regression": regression,
    }
