"""Congelamento único (2D + quânticos) com SHA-256/diff numérico e reconsolidação parcial de lote.

- **Congelamento único (``freeze_dataset``):** une descritores 2D e propriedades quânticas por
  ``InChIKey`` (aplicando regra de menor energia quando há múltiplos candidatos quânticos para
  o mesmo oligômero), anota marcas por oligômero (origem, aviso, regra de seleção), grava
  procedência por coluna, SHA-256 e diff numérico contra a versão anterior em pastas ``v1``,
  ``v2``, … sem nunca sobrescrever; falha alto se algum número mudar sem ``allow_numeric_changes``.
- **Reconsolidação parcial de lote (``reconcile_partial_batch``):** substitui apenas os sistemas
  refeitos em um lote já consolidado, preservando os registros substituídos em pasta própria
  (``substituted_previous/``) e gravando o novo lote consolidado em versão separada.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..chem.identity import INCHIKEY_RE
from ..files import atomic_write_text
from .errors import ServiceError
from .tables import SAFE_TABLE_NAME_RE, VERSION_DIR_RE, join_by_inchikey

FREEZE_FORMAT = "polycalc-congelamento"
RECONCILE_FORMAT = "polycalc-reconsolidacao"
FORMAT_VERSION = 1
MAX_PREV_BYTES = 50 * 1024 * 1024


class FreezeNumericDiffError(ServiceError):
    """Mudança numérica detectada contra a versão congelada anterior sem autorização explícita."""

    def __init__(self, message: str, *, report: dict[str, Any], detail: list[str] | None = None):
        super().__init__(message, code="FREEZE_NUMERIC_DIFF", detail=detail)
        self.report = report


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _clean_str(val: Any) -> str | None:
    if val is None or pd.isna(val):
        return None
    text = str(val).strip()
    return text if text else None


def _latest_version_dir(root: Path) -> tuple[int, Path | None]:
    if not root.is_dir():
        return 0, None
    found: list[tuple[int, Path]] = []
    for child in root.iterdir():
        if child.is_symlink() or not child.is_dir():
            continue
        m = VERSION_DIR_RE.fullmatch(child.name)
        if m:
            found.append((int(m.group(1)), child))
    if not found:
        return 0, None
    found.sort(key=lambda item: item[0])
    return found[-1]


def _allocate_version_dir(root: Path, start: int) -> tuple[int, Path]:
    ver = start
    while True:
        if ver > 9999:
            raise ServiceError(f"Limite de versões atingido em {root}.")
        candidate = root / f"v{ver}"
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            return ver, candidate
        except FileExistsError:
            ver += 1


def _prepare_target_root(out_root: Path, name: str) -> Path:
    if not SAFE_TABLE_NAME_RE.fullmatch(name or ""):
        raise ServiceError(f"Nome inválido: '{name}'. Use letras, dígitos, '.', '_' ou '-'.")
    base = Path(out_root).expanduser()
    if base.is_symlink() or (base.exists() and not base.is_dir()):
        raise ServiceError(f"Diretório raiz inválido: {base}")
    base.mkdir(parents=True, exist_ok=True)
    target = base.resolve() / name
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise ServiceError(f"Caminho destino não é um diretório comum: {target}")
    target.mkdir(parents=False, exist_ok=True)
    return target


def _select_lowest_energy(
    quantum_df: pd.DataFrame,
    *,
    key_col: str,
    energy_col: str | None,
    origin_col: str | None,
    warning_col: str | None,
) -> pd.DataFrame:
    if quantum_df.empty:
        raise ServiceError("A tabela quântica está vazia.")
    if key_col not in quantum_df.columns:
        raise ServiceError(f"Tabela quântica sem coluna de chave '{key_col}'.")
    q = quantum_df.reset_index(drop=True).copy()
    q[key_col] = [_clean_str(v) or "" for v in q[key_col].tolist()]
    invalid = [i for i, k in enumerate(q[key_col].tolist()) if not INCHIKEY_RE.fullmatch(k)]
    if invalid:
        raise ServiceError(f"{len(invalid)} linha(s) na tabela quântica com InChIKey ausente ou inválido.")

    counts = Counter(q[key_col].tolist())
    has_dups = any(c > 1 for c in counts.values())
    if has_dups and not energy_col:
        dups = sorted(k for k, c in counts.items() if c > 1)
        raise ServiceError(
            f"Há múltiplos candidatos quânticos para {len(dups)} oligômero(s) ({', '.join(dups[:5])}), "
            "mas nenhuma coluna de energia (energy_col) foi informada para aplicar a regra de menor energia."
        )
    if energy_col and energy_col not in q.columns:
        raise ServiceError(f"Coluna de energia '{energy_col}' não encontrada na tabela quântica.")

    chosen_rows: list[dict[str, Any]] = []
    for key, grp in q.groupby(key_col, sort=True):
        grp_pos = grp.reset_index(drop=True)
        if len(grp_pos) == 1:
            row = grp_pos.iloc[0].to_dict()
            rule = "unico"
            n_cand = 1
        else:
            assert energy_col is not None
            energies = pd.to_numeric(grp_pos[energy_col], errors="coerce").to_numpy(dtype=float)
            valid_positions = np.flatnonzero(np.isfinite(energies))
            if valid_positions.size == 0:
                raise ServiceError(f"Oligômero {key} tem {len(grp_pos)} candidatos sem energia finita em '{energy_col}'.")
            best_pos = int(valid_positions[int(np.argmin(energies[valid_positions]))])
            row = grp_pos.iloc[best_pos].to_dict()
            rule = f"menor_energia ({energy_col})"
            n_cand = int(len(grp_pos))

        origin_val = _clean_str(row.get(origin_col)) if origin_col and origin_col in row else None
        warn_val = _clean_str(row.get(warning_col)) if warning_col and warning_col in row else None
        row["oligomer_origin"] = origin_val or "calculado"
        row["oligomer_warning"] = warn_val or ""
        row["energy_selection_rule"] = rule
        row["n_energy_candidates"] = n_cand
        chosen_rows.append(row)

    return pd.DataFrame(chosen_rows)


def _infer_column_provenance(
    joined: pd.DataFrame,
    desc_cols: set[str],
    quantum_cols: set[str],
    extra_provenance: dict[str, dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    meta_cols = {
        "inchikey", "polymer", "variant", "n_units", "smiles", "canonical_smiles",
        "oligomer_origin", "oligomer_warning", "energy_selection_rule", "n_energy_candidates",
    }
    prov: dict[str, dict[str, Any]] = {}
    for col in joined.columns:
        if extra_provenance and col in extra_provenance:
            prov[col] = dict(extra_provenance[col])
            continue
        if col in meta_cols:
            source, family = "metadata", "identificacao"
        elif col.startswith("rdk_"):
            source, family = "2D", "rdkit"
        elif col.startswith("mordred_"):
            source, family = "2D", "mordred"
        elif col.startswith(("xtb", "dft", "tddft", "stda")):
            source, family = "quantum", col.split("_", 1)[0]
        elif col in desc_cols and col not in quantum_cols:
            source, family = "2D", "descritores"
        elif col in quantum_cols:
            source, family = "quantum", "quantico"
        else:
            source, family = "derived", "outro"
        prov[col] = {"source": source, "family": family}
    return prov


def compare_frozen_numeric(
    previous: pd.DataFrame,
    current: pd.DataFrame,
    *,
    key_col: str = "inchikey",
    rtol: float = 1.0e-9,
    atol: float = 1.0e-12,
) -> dict[str, Any]:
    """Calcula o diff numérico entre duas tabelas congeladas sobre todas as chaves e colunas numéricas comuns."""
    if key_col not in previous.columns or key_col not in current.columns:
        raise ServiceError(f"Ambas as tabelas precisam conter a coluna de chave '{key_col}'.")
    prev = previous.copy()
    curr = current.copy()
    prev[key_col] = [_clean_str(v) or "" for v in prev[key_col].tolist()]
    curr[key_col] = [_clean_str(v) or "" for v in curr[key_col].tolist()]
    if prev[key_col].duplicated().any() or curr[key_col].duplicated().any():
        raise ServiceError("Tabela congelada contém chaves duplicadas.")

    prev_idx = prev.set_index(key_col)
    curr_idx = curr.set_index(key_col)
    prev_keys, curr_keys = set(prev_idx.index), set(curr_idx.index)
    common_keys = sorted(prev_keys & curr_keys)
    common_cols = [c for c in prev_idx.columns if c in curr_idx.columns]

    changed_cells: list[dict[str, Any]] = []
    for col in common_cols:
        s_prev = pd.to_numeric(prev_idx.loc[common_keys, col], errors="coerce")
        s_curr = pd.to_numeric(curr_idx.loc[common_keys, col], errors="coerce")
        # Só compara como coluna numérica se ao menos um lado tiver valor numérico finito.
        if s_prev.isna().all() and s_curr.isna().all():
            continue
        for key in common_keys:
            raw_a = s_prev.loc[key]
            raw_b = s_curr.loc[key]
            a = float(raw_a) if pd.notna(raw_a) and math.isfinite(float(raw_a)) else float("nan")
            b = float(raw_b) if pd.notna(raw_b) and math.isfinite(float(raw_b)) else float("nan")
            if math.isnan(a) and math.isnan(b):
                continue
            if math.isnan(a) != math.isnan(b) or not math.isclose(a, b, rel_tol=rtol, abs_tol=atol):
                changed_cells.append({
                    "key": key,
                    "column": col,
                    "before": None if math.isnan(a) else a,
                    "after": None if math.isnan(b) else b,
                    "abs_diff": None if (math.isnan(a) or math.isnan(b)) else abs(b - a),
                })

    return {
        "n_common_keys": len(common_keys),
        "n_changed_cells": len(changed_cells),
        "changed_cells": changed_cells,
        "added_keys": sorted(curr_keys - prev_keys),
        "removed_keys": sorted(prev_keys - curr_keys),
        "added_columns": sorted(set(curr_idx.columns) - set(prev_idx.columns)),
        "removed_columns": sorted(set(prev_idx.columns) - set(curr_idx.columns)),
    }


def freeze_dataset(
    descriptors_df: pd.DataFrame,
    quantum_df: pd.DataFrame,
    out_root: Path,
    freeze_name: str,
    *,
    key_col: str = "inchikey",
    name_col: str | None = "polymer",
    energy_col: str | None = None,
    origin_col: str | None = "origin",
    warning_col: str | None = "warnings",
    expected_systems: int | None = None,
    required_systems: list[str] | set[str] | None = None,
    allow_numeric_changes: bool = False,
    column_provenance: dict[str, dict[str, Any]] | None = None,
    numeric_rtol: float = 1.0e-9,
    numeric_atol: float = 1.0e-12,
) -> dict[str, Any]:
    """Congela descritores 2D + quânticos numa tabela versionada com SHA-256 e diff numérico contra a anterior."""
    target_root = _prepare_target_root(out_root, freeze_name)
    q_selected = _select_lowest_energy(
        quantum_df, key_col=key_col, energy_col=energy_col, origin_col=origin_col, warning_col=warning_col
    )
    joined_res = join_by_inchikey(
        descriptors_df,
        q_selected,
        key_col=key_col,
        name_col=name_col,
        expected_systems=expected_systems,
        required_systems=required_systems,
    )
    frozen_df = joined_res["data"].sort_values([key_col], kind="stable").reset_index(drop=True)

    prev_ver, prev_dir = _latest_version_dir(target_root)
    prev_sha: str | None = None
    numeric_diff: dict[str, Any] | None = None
    if prev_dir is not None:
        prev_csv = prev_dir / "frozen.csv"
        if prev_csv.is_symlink() or not prev_csv.is_file() or prev_csv.stat().st_size > MAX_PREV_BYTES:
            raise ServiceError(f"Versão congelada anterior v{prev_ver} sem frozen.csv legível.")
        prev_sha = _sha256_bytes(prev_csv.read_bytes())
        prev_df = pd.read_csv(prev_csv, encoding="utf-8-sig")
        numeric_diff = compare_frozen_numeric(prev_df, frozen_df, key_col=key_col, rtol=numeric_rtol, atol=numeric_atol)
        if numeric_diff["n_changed_cells"] > 0 and not allow_numeric_changes:
            sample = [
                f"{c['key']}.{c['column']}: {c['before']} -> {c['after']}"
                for c in numeric_diff["changed_cells"][:5]
            ]
            raise FreezeNumericDiffError(
                f"Congelamento recusado: {numeric_diff['n_changed_cells']} célula(s) numérica(s) mudaram em relação "
                f"a v{prev_ver} ({'; '.join(sample)}). Use allow_numeric_changes/--permitir-mudanca-numerica para autorizar.",
                report=numeric_diff,
                detail=sample,
            )

    col_prov = _infer_column_provenance(
        frozen_df, set(descriptors_df.columns), set(q_selected.columns), column_provenance
    )
    csv_text = frozen_df.to_csv(index=False, lineterminator="\n")
    csv_sha = _sha256_bytes(csv_text.encode("utf-8"))

    version, ver_dir = _allocate_version_dir(target_root, prev_ver + 1)
    csv_path = ver_dir / "frozen.csv"
    prov_path = ver_dir / "column_provenance.json"
    diff_path = ver_dir / "numeric_diff.json"
    manifest_path = ver_dir / "manifest.json"

    manifest: dict[str, Any] = {
        "format": FREEZE_FORMAT,
        "format_version": FORMAT_VERSION,
        "name": freeze_name,
        "version": version,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sha256": csv_sha,
        "n_rows": int(len(frozen_df)),
        "n_columns": int(len(frozen_df.columns)),
        "key_col": key_col,
        "energy_col": energy_col,
        "allow_numeric_changes": bool(allow_numeric_changes),
        "previous_version": prev_ver if prev_dir is not None else None,
        "previous_sha256": prev_sha,
        "join_report": joined_res["report"],
        "numeric_diff_summary": None if numeric_diff is None else {
            "n_common_keys": numeric_diff["n_common_keys"],
            "n_changed_cells": numeric_diff["n_changed_cells"],
            "added_keys": numeric_diff["added_keys"],
            "removed_keys": numeric_diff["removed_keys"],
            "added_columns": numeric_diff["added_columns"],
            "removed_columns": numeric_diff["removed_columns"],
        },
    }

    atomic_write_text(csv_path, csv_text)
    atomic_write_text(prov_path, json.dumps(col_prov, ensure_ascii=False, indent=2, allow_nan=False))
    atomic_write_text(diff_path, json.dumps(numeric_diff or {"n_changed_cells": 0, "changed_cells": []},
                                            ensure_ascii=False, indent=2, allow_nan=False))
    atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False))

    return {
        "version": version,
        "dir": str(ver_dir),
        "csv": str(csv_path),
        "column_provenance": str(prov_path),
        "numeric_diff_path": str(diff_path),
        "manifest": str(manifest_path),
        "sha256": csv_sha,
        "previous_version": manifest["previous_version"],
        "previous_sha256": prev_sha,
        "n_rows": manifest["n_rows"],
        "n_columns": manifest["n_columns"],
        "numeric_diff": numeric_diff,
        "join_report": joined_res["report"],
    }


def reconcile_partial_batch(
    current_df: pd.DataFrame,
    replacements_df: pd.DataFrame,
    out_root: Path,
    batch_name: str,
    *,
    key_col: str = "inchikey",
    allow_new_systems: bool = False,
) -> dict[str, Any]:
    """Substitui só os sistemas refeitos num lote consolidado, preservando os antigos em pasta própria."""
    if current_df.empty:
        raise ServiceError("O lote atual está vazio.")
    if replacements_df.empty:
        raise ServiceError("A tabela de sistemas refeitos está vazia.")
    for label, frame in (("lote atual", current_df), ("refeitos", replacements_df)):
        if key_col not in frame.columns:
            raise ServiceError(f"Tabela '{label}' sem coluna de chave '{key_col}'.")

    curr = current_df.copy()
    rep = replacements_df.copy()
    curr[key_col] = [_clean_str(v) or "" for v in curr[key_col].tolist()]
    rep[key_col] = [_clean_str(v) or "" for v in rep[key_col].tolist()]

    for label, frame in (("lote atual", curr), ("refeitos", rep)):
        bad = [i for i, k in enumerate(frame[key_col].tolist()) if not INCHIKEY_RE.fullmatch(k)]
        if bad:
            raise ServiceError(f"Tabela '{label}' tem {len(bad)} chave(s) InChIKey inválida(s).")
        if frame[key_col].duplicated().any():
            dups = sorted(k for k, c in Counter(frame[key_col].tolist()).items() if c > 1)
            raise ServiceError(f"Tabela '{label}' contém InChIKey duplicado: {', '.join(dups)}.")

    curr_keys = set(curr[key_col].tolist())
    rep_keys = set(rep[key_col].tolist())
    unknown_keys = sorted(rep_keys - curr_keys)
    if unknown_keys and not allow_new_systems:
        raise ServiceError(
            f"{len(unknown_keys)} sistema(s) em refeitos não existem no lote atual ({', '.join(unknown_keys[:5])}). "
            "Use allow_new_systems/--permitir-novos para adicioná-los."
        )

    replaced_keys = sorted(rep_keys & curr_keys)
    preserved_keys = sorted(curr_keys - rep_keys)
    previous_replaced_df = curr[curr[key_col].isin(replaced_keys)].sort_values([key_col], kind="stable").reset_index(drop=True)
    untouched_df = curr[curr[key_col].isin(preserved_keys)].copy()

    if unknown_keys:
        missing_for_new = [c for c in curr.columns if c not in rep.columns]
        if missing_for_new:
            raise ServiceError(
                f"Sistemas novos em refeitos ({', '.join(unknown_keys[:5])}) omitem colunas existentes no lote atual: "
                f"{', '.join(missing_for_new)}."
            )

    # Mantém a ordem de colunas do lote atual, acrescentando novas colunas se houver.
    all_cols = list(curr.columns) + [c for c in rep.columns if c not in curr.columns]

    # Para chaves substituídas, preserva colunas do lote atual que não foram informadas em replacements_df.
    curr_by_key = {
        str(row[key_col]): row.to_dict()
        for _, row in curr[curr[key_col].isin(replaced_keys)].iterrows()
    }
    merged_rep_rows: list[dict[str, Any]] = []
    for _, rep_row in rep.iterrows():
        k = str(rep_row[key_col])
        base_row = dict(curr_by_key.get(k, {}))
        base_row.update(rep_row.to_dict())
        merged_rep_rows.append(base_row)
    merged_rep_df = pd.DataFrame(merged_rep_rows)

    consolidated_df = (
        pd.concat([untouched_df, merged_rep_df], ignore_index=True, sort=False)[all_cols]
        .sort_values([key_col], kind="stable")
        .reset_index(drop=True)
    )

    target_root = _prepare_target_root(out_root, batch_name)
    prev_ver, _ = _latest_version_dir(target_root)
    version, ver_dir = _allocate_version_dir(target_root, prev_ver + 1)

    prev_dir_sub = ver_dir / "substituted_previous"
    prev_dir_sub.mkdir(parents=False, exist_ok=False)
    prev_rows_csv = prev_dir_sub / "replaced_rows.csv"
    prev_rows_text = previous_replaced_df.to_csv(index=False, lineterminator="\n")
    prev_rows_sha = _sha256_bytes(prev_rows_text.encode("utf-8"))

    cons_csv = ver_dir / "consolidated.csv"
    cons_text = consolidated_df.to_csv(index=False, lineterminator="\n")
    cons_sha = _sha256_bytes(cons_text.encode("utf-8"))

    numeric_diff = compare_frozen_numeric(curr, consolidated_df, key_col=key_col)
    manifest: dict[str, Any] = {
        "format": RECONCILE_FORMAT,
        "format_version": FORMAT_VERSION,
        "batch_name": batch_name,
        "version": version,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sha256": cons_sha,
        "n_rows": int(len(consolidated_df)),
        "replaced_keys": replaced_keys,
        "added_keys": unknown_keys,
        "preserved_keys": preserved_keys,
        "previous_records_dir": "substituted_previous",
        "previous_replaced_csv": "substituted_previous/replaced_rows.csv",
        "previous_replaced_sha256": prev_rows_sha,
        "numeric_diff": numeric_diff,
    }
    manifest_path = ver_dir / "manifest.json"
    atomic_write_text(prev_rows_csv, prev_rows_text)
    atomic_write_text(cons_csv, cons_text)
    atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False))

    return {
        "version": version,
        "dir": str(ver_dir),
        "csv": str(cons_csv),
        "previous_records_dir": str(prev_dir_sub),
        "previous_replaced_csv": str(prev_rows_csv),
        "manifest": str(manifest_path),
        "sha256": cons_sha,
        "replaced_keys": replaced_keys,
        "added_keys": unknown_keys,
        "preserved_keys": preserved_keys,
        "numeric_diff": numeric_diff,
    }
