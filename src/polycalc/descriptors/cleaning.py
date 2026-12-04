"""Limpeza auditada de descritores 2D (RDKit + Mordred).

Aplica uma sequência determinística e completamente auditada sobre colunas de descritores 2D:

1. Converte para numérico (substituindo ``±inf`` por ausente) e remove colunas vazias,
   incompletas ou constantes, registrando o motivo de cada remoção.
2. Deduplica colunas numericamente idênticas usando uma regra fixa de prioridade
   (``rdk_*`` antes de ``mordred_*``, depois nome mais curto, depois ordem alfabética).
3. Aplica transformação logarítmica declarada (``signed_log1p = sign(x) * log1p(|x|)``)
   às colunas informadas (e opcionalmente às de escala extrema acima do limiar), registrando
   candidatas de escala extrema mesmo quando não transformadas.
4. Calcula o posto numérico da matriz limpa e os grupos conexos de colunas altamente
   correlacionadas (``|r| >= corr_threshold``).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from ..services.errors import ServiceError
from .common import audit_features

DEFAULT_CORR_THRESHOLD = 0.95
DEFAULT_EXTREME_SCALE_THRESHOLD = 1.0e6
DEDUP_TOL = 1.0e-12
DEDUP_RULE_TEXT = "rdk_* antes de mordred_*, depois menor comprimento de nome, depois ordem alfabética"
DESCRIPTOR_PREFIXES = ("rdk_", "mordred_")


def _validate_positive(val: Any, label: str, *, low: float = 0.0, high: float | None = None) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        raise ServiceError(f"{label} precisa ser um número finito.")
    f = float(val)
    if f <= low or (high is not None and f > high):
        bounds = f"({low}, {high}]" if high is not None else f"> {low}"
        raise ServiceError(f"{label} fora do intervalo permitido {bounds}: {f}.")
    return f


def _dedup_priority(col: str) -> tuple[int, int, str]:
    if col.startswith("rdk_"):
        family = 0
    elif col.startswith("mordred_"):
        family = 1
    else:
        family = 2
    return (family, len(col), col)


def _select_feature_columns(df: pd.DataFrame, feature_columns: list[str] | None) -> list[str]:
    if feature_columns is not None:
        missing = [c for c in feature_columns if c not in df.columns]
        if missing:
            raise ServiceError(f"Colunas de descritores ausentes na tabela: {', '.join(missing)}.")
        return list(dict.fromkeys(feature_columns))
    prefixed = [c for c in df.columns if c.startswith(DESCRIPTOR_PREFIXES)]
    if prefixed:
        return prefixed
    return [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]


def _find_correlated_groups(matrix: np.ndarray, cols: list[str], threshold: float) -> list[dict[str, Any]]:
    n_cols = len(cols)
    if n_cols < 2 or matrix.shape[0] < 2:
        return []
    with np.errstate(invalid="ignore", divide="ignore"):
        corr = np.corrcoef(matrix, rowvar=False)
    corr = np.nan_to_num(corr, nan=0.0)
    abs_corr = np.abs(corr)
    adj: list[list[int]] = [[] for _ in range(n_cols)]
    for i in range(n_cols):
        for j in range(i + 1, n_cols):
            if abs_corr[i, j] >= threshold:
                adj[i].append(j)
                adj[j].append(i)

    visited: set[int] = set()
    groups: list[dict[str, Any]] = []
    for start in range(n_cols):
        if start in visited or not adj[start]:
            continue
        stack = [start]
        comp: list[int] = []
        visited.add(start)
        while stack:
            u = stack.pop()
            comp.append(u)
            for v in adj[u]:
                if v not in visited:
                    visited.add(v)
                    stack.append(v)
        comp.sort(key=lambda idx: _dedup_priority(cols[idx]))
        pair_rs = [
            float(abs_corr[comp[a], comp[b]])
            for a in range(len(comp))
            for b in range(a + 1, len(comp))
            if abs_corr[comp[a], comp[b]] >= threshold
        ]
        groups.append({
            "columns": [cols[idx] for idx in comp],
            "representative": cols[comp[0]],
            "size": len(comp),
            "min_abs_r": round(min(pair_rs), 6) if pair_rs else threshold,
            "max_abs_r": round(max(pair_rs), 6) if pair_rs else threshold,
        })
    groups.sort(key=lambda g: (-g["size"], g["representative"]))
    return groups


def clean_descriptors_2d(
    df: pd.DataFrame,
    feature_columns: list[str] | None = None,
    *,
    corr_threshold: float = DEFAULT_CORR_THRESHOLD,
    extreme_scale_threshold: float = DEFAULT_EXTREME_SCALE_THRESHOLD,
    log_columns: list[str] | None = None,
    auto_log_extreme: bool = False,
) -> dict[str, Any]:
    """Limpa e audita uma tabela de descritores 2D sem remover nem transformar nada em silêncio."""
    if df.empty:
        raise ServiceError("A tabela de descritores está vazia.")
    c_thr = _validate_positive(corr_threshold, "corr_threshold", low=0.0, high=1.0)
    scale_thr = _validate_positive(extreme_scale_threshold, "extreme_scale_threshold", low=1.0)

    feat_cols = _select_feature_columns(df, feature_columns)
    if not feat_cols:
        raise ServiceError("Nenhuma coluna de descritores encontrada para limpeza.")

    work = df.copy()
    non_feature_cols = [c for c in work.columns if c not in set(feat_cols)]
    for col in feat_cols:
        numeric = pd.to_numeric(work[col], errors="coerce").astype(float)
        numeric = numeric.mask(~np.isfinite(numeric), np.nan)
        work[col] = numeric

    # 1) Remover vazias, incompletas e constantes (via audit_features).
    feat_audit = audit_features(work, feat_cols)
    dropped_quality: list[dict[str, Any]] = []
    ok_cols: list[str] = []
    for rec in feat_audit.to_dict(orient="records"):
        col = str(rec["feature"])
        status = str(rec["status"])
        if status == "OK":
            ok_cols.append(col)
        else:
            dropped_quality.append({
                "column": col,
                "reason": status,
                "n_missing": int(rec["n_missing"]),
                "n_unique": int(rec["n_unique_nonmissing"]),
            })

    # 2) Deduplicar colunas numericamente idênticas usando regra fixa de prioridade.
    ordered_ok = sorted(ok_cols, key=_dedup_priority)
    kept_cols: list[str] = []
    kept_vectors: list[np.ndarray] = []
    duplicates_dropped: list[dict[str, Any]] = []
    for col in ordered_ok:
        vec = work[col].to_numpy(dtype=float)
        matched_kept: str | None = None
        for kcol, kvec in zip(kept_cols, kept_vectors):
            if np.allclose(vec, kvec, rtol=0.0, atol=DEDUP_TOL):
                matched_kept = kcol
                break
        if matched_kept is not None:
            duplicates_dropped.append({"dropped": col, "kept": matched_kept, "rule": DEDUP_RULE_TEXT})
        else:
            kept_cols.append(col)
            kept_vectors.append(vec)

    # Restaura a ordem original das colunas retidas.
    kept_set = set(kept_cols)
    retained = [c for c in feat_cols if c in kept_set]

    # 3) Transformação logarítmica declarada para escala extrema.
    requested_log = list(dict.fromkeys(str(c).strip() for c in (log_columns or []) if str(c).strip()))
    unknown_log = [c for c in requested_log if c not in kept_set]
    if unknown_log:
        raise ServiceError(
            f"Coluna(s) declarada(s) para log ausente(s) ou removida(s) na limpeza: {', '.join(unknown_log)}."
        )

    extreme_candidates: list[dict[str, Any]] = []
    to_transform: list[str] = list(requested_log)
    for col in retained:
        max_abs = float(np.max(np.abs(work[col].to_numpy(dtype=float))))
        if max_abs >= scale_thr:
            extreme_candidates.append({"column": col, "max_abs": max_abs, "threshold": scale_thr})
            if auto_log_extreme and col not in to_transform:
                to_transform.append(col)

    log_transforms: list[dict[str, Any]] = []
    for col in to_transform:
        arr = work[col].to_numpy(dtype=float)
        max_before = float(np.max(np.abs(arr)))
        transformed = np.sign(arr) * np.log1p(np.abs(arr))
        work[col] = transformed
        max_after = float(np.max(np.abs(transformed)))
        log_transforms.append({
            "column": col,
            "transform": "signed_log1p",
            "declared": col in requested_log,
            "max_abs_before": max_before,
            "max_abs_after": max_after,
        })

    # 4) Posto da matriz e grupos de colunas correlacionadas.
    if retained:
        mat = work[retained].to_numpy(dtype=float)
        std = mat.std(axis=0)
        normed = (mat - mat.mean(axis=0)) / np.where(std > 0, std, 1.0)
        matrix_rank = int(np.linalg.matrix_rank(normed))
        correlated_groups = _find_correlated_groups(mat, retained, c_thr)
    else:
        matrix_rank = 0
        correlated_groups = []

    out_df = work[non_feature_cols + retained].copy()
    dropped_by_status: dict[str, int] = {}
    for item in dropped_quality:
        dropped_by_status[item["reason"]] = dropped_by_status.get(item["reason"], 0) + 1

    audit: dict[str, Any] = {
        "n_rows": int(len(out_df)),
        "n_features_input": len(feat_cols),
        "n_features_retained": len(retained),
        "n_dropped_quality": len(dropped_quality),
        "dropped_by_status": dropped_by_status,
        "dropped_quality": dropped_quality,
        "dedup_rule": DEDUP_RULE_TEXT,
        "n_duplicates_dropped": len(duplicates_dropped),
        "duplicates_dropped": duplicates_dropped,
        "extreme_scale_threshold": scale_thr,
        "extreme_scale_candidates": extreme_candidates,
        "log_transforms": log_transforms,
        "matrix_rank": matrix_rank,
        "corr_threshold": c_thr,
        "correlated_groups": correlated_groups,
    }
    return {"data": out_df, "retained_columns": retained, "audit": audit}
