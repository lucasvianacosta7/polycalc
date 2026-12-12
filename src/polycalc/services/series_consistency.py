"""Checagens de consistência de séries de oligômeros (``n = 1..N``).

Sinaliza automaticamente duas quebras que costumam indicar troca de mínimo conformacional
(ou inconsistência eletrônica) em um dos tamanhos da série:

1. Quebras bruscas no incremento de energia por unidade ``ΔE(n) − ΔE(n−1)``;
2. Desvios grandes em relação à tendência linear em ``1/n`` nas propriedades eletrônicas
   (HOMO, LUMO, gap, IP, EA, 1ª excitação permitida).

Apenas sinaliza: nunca descarta pontos nem altera os dados da tabela.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from ..constants import EV_TO_KCAL_MOL as EV_TO_KCAL
from ..constants import HARTREE_TO_KCAL_MOL as HARTREE_TO_KCAL

DEFAULT_ENERGY_JUMP_KCAL_MOL = 5.0
DEFAULT_TREND_RESIDUAL_EV = 0.15
MIN_SERIES_POINTS = 3

ENERGY_KEYS = frozenset({"total_energy_Eh", "final_energy_Eh", "scf_ground_energy_Eh"})
ELECTRONIC_KEYS = frozenset({
    "hl_gap_eV",
    "fundamental_gap_eV",
    "IP_eV",
    "EA_eV",
    "HOMO_eV",
    "LUMO_eV",
    "gap_eV",
    "first_allowed_energy_eV",
})


def _check_positive(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) <= 0:
        raise ValueError(f"{name} precisa ser um número positivo.")
    return float(value)


def _clean_points(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_n: dict[int, dict[str, Any]] = {}
    for p in points or []:
        n = p.get("n")
        v = p.get("value")
        if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or int(n) <= 0:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float, np.floating)) or not math.isfinite(float(v)):
            continue
        by_n[int(n)] = {**p, "n": int(n), "value": float(v)}
    return [by_n[k] for k in sorted(by_n)]


def _unit_to_kcal(unit: str | None) -> float:
    if unit == "Eh":
        return HARTREE_TO_KCAL
    if unit == "eV":
        return EV_TO_KCAL
    return 1.0


def _step_span(pts: list[dict[str, Any]]) -> float:
    steps = [
        (b["value"] - a["value"]) / (b["n"] - a["n"])
        for a, b in zip(pts, pts[1:])
    ]
    return float(max(steps) - min(steps)) if len(steps) >= 2 else 0.0


def check_energy_increments(
    points: list[dict[str, Any]],
    *,
    max_jump_kcal_mol: float = DEFAULT_ENERGY_JUMP_KCAL_MOL,
    unit: str = "Eh",
) -> dict[str, Any]:
    """Detecta quebras bruscas em ``ΔE(n) − ΔE(n−1)`` (incremento de energia por unidade)."""
    thr_kcal = _check_positive(max_jump_kcal_mol, "max_jump_kcal_mol")
    pts = _clean_points(points)
    if len(pts) < MIN_SERIES_POINTS:
        return {"checked": False, "n_points": len(pts), "increments": [], "alerts": [], "suspect_n": None}

    scale = _unit_to_kcal(unit)
    increments: list[dict[str, Any]] = []
    per_unit_full: list[float] = []  # o salto é a diferença dos incrementos completos, não dos arredondados
    for a, b in zip(pts, pts[1:]):
        dn = b["n"] - a["n"]
        delta = b["value"] - a["value"]
        per_unit = delta / dn
        per_unit_full.append(per_unit)
        increments.append({
            "from_n": a["n"],
            "to_n": b["n"],
            "dn": dn,
            "delta": round(delta, 8),
            "per_unit": round(per_unit, 8),
            "unit": unit,
        })

    alerts: list[dict[str, Any]] = []
    for i, (prev, curr) in enumerate(zip(increments, increments[1:])):
        jump = per_unit_full[i + 1] - per_unit_full[i]
        jump_kcal = abs(jump) * scale
        if jump_kcal >= thr_kcal:
            alerts.append({
                "prev_step": [prev["from_n"], prev["to_n"]],
                "curr_step": [curr["from_n"], curr["to_n"]],
                "prev_per_unit": prev["per_unit"],
                "curr_per_unit": curr["per_unit"],
                "jump": round(jump, 8),
                "unit": unit,
                "jump_kcal_mol": round(jump_kcal, 2),
                "threshold_kcal_mol": thr_kcal,
                "margin_kcal_mol": round(thr_kcal - jump_kcal, 2),  # zero ou negativa: quanto o salto passou
            })

    suspect_n: int | None = None
    if alerts and len(pts) >= 4:
        full_span = _step_span(pts)
        ranked = sorted(
            ((_step_span(pts[:i] + pts[i + 1:]), pts[i]["n"]) for i in range(len(pts))),
            key=lambda item: item[0],
        )
        best_span, best_n = ranked[0]
        second_span = ranked[1][0]
        if best_span * scale < thr_kcal and best_span < 0.5 * full_span and best_span < 0.5 * second_span:
            suspect_n = int(best_n)

    return {
        "checked": True,
        "n_points": len(pts),
        "increments": increments,
        "alerts": alerts,
        "suspect_n": suspect_n,
    }


def check_inverse_n_trend(
    points: list[dict[str, Any]],
    *,
    max_residual: float = DEFAULT_TREND_RESIDUAL_EV,
) -> dict[str, Any]:
    """Detecta desvios grandes em relação à tendência linear em ``1/n`` (com diagnóstico leave-one-out)."""
    thr = _check_positive(max_residual, "max_residual")
    pts = _clean_points(points)
    k = len(pts)
    if k < MIN_SERIES_POINTS:
        return {"checked": False, "n_points": k, "fit": None, "outliers": []}

    x = np.asarray([1.0 / p["n"] for p in pts], dtype=float)
    y = np.asarray([p["value"] for p in pts], dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    pred = intercept + slope * x
    resid_ols = y - pred
    ss_res = float(np.sum(resid_ols ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    rmse_all = float(np.sqrt(ss_res / k))
    fit = {
        "slope": float(slope),
        "intercept": float(intercept),
        "r2": 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0,
        "rmse": round(rmse_all, 6),
        "n": k,
    }

    outliers: list[dict[str, Any]] = []
    if k == 3:
        worst_idx = int(np.argmax(np.abs(resid_ols)))
        if abs(float(resid_ols[worst_idx])) >= thr:
            outliers.append({
                "n": pts[worst_idx]["n"],
                "value": round(float(y[worst_idx]), 6),
                "expected": round(float(pred[worst_idx]), 6),
                "residual": round(float(resid_ols[worst_idx]), 6),
                "method": "ols",
                "threshold": thr,
                "margin": round(thr - abs(float(resid_ols[worst_idx])), 6),  # zero ou negativa: quanto o resíduo passou
            })
        return {"checked": True, "n_points": k, "fit": fit, "outliers": outliers}

    # k >= 4: diagnóstico leave-one-out para evitar mascaramento e efeito de alavancagem em N=1.
    loo_rows: list[dict[str, Any]] = []
    for i in range(k):
        mask = np.arange(k) != i
        s_i, b_i = np.polyfit(x[mask], y[mask], 1)
        pred_i = float(b_i + s_i * x[i])
        r_loo = float(y[i] - pred_i)
        resid_others = y[mask] - (b_i + s_i * x[mask])
        rmse_others = float(np.sqrt(np.mean(resid_others ** 2)))
        max_other = float(np.max(np.abs(resid_others)))
        loo_rows.append({
            "idx": i,
            "n": pts[i]["n"],
            "value": float(y[i]),
            "expected": pred_i,
            "residual_loo": r_loo,
            "residual_ols": float(resid_ols[i]),
            "rmse_others": rmse_others,
            "max_other": max_other,
        })

    isolated = [
        row for row in loo_rows
        if abs(row["residual_loo"]) >= thr
        and row["rmse_others"] < 0.5 * rmse_all
        and abs(row["residual_loo"]) > 3.0 * max(row["rmse_others"], 0.005)
    ]
    if isolated:
        best = min(isolated, key=lambda r: (r["rmse_others"], -abs(r["residual_loo"])))
        if best["max_other"] < thr:
            outliers.append({
                "n": best["n"],
                "value": round(best["value"], 6),
                "expected": round(best["expected"], 6),
                "residual": round(best["residual_loo"], 6),
                "residual_ols": round(best["residual_ols"], 6),
                "method": "loo",
                "threshold": thr,
                "margin": round(thr - abs(best["residual_loo"]), 6),  # zero ou negativa: quanto o resíduo passou
            })
            return {"checked": True, "n_points": k, "fit": fit, "outliers": outliers}

    for i in range(k):
        if abs(float(resid_ols[i])) >= thr:
            outliers.append({
                "n": pts[i]["n"],
                "value": round(float(y[i]), 6),
                "expected": round(float(pred[i]), 6),
                "residual": round(float(resid_ols[i]), 6),
                "method": "ols",
                "threshold": thr,
                "margin": round(thr - abs(float(resid_ols[i])), 6),  # zero ou negativa: quanto o resíduo passou
            })
    return {"checked": True, "n_points": k, "fit": fit, "outliers": outliers}


def check_dataframe_series(
    df: pd.DataFrame,
    columns_meta: list[dict[str, Any]],
    *,
    energy_jump_kcal_mol: float = DEFAULT_ENERGY_JUMP_KCAL_MOL,
    trend_residual_eV: float = DEFAULT_TREND_RESIDUAL_EV,
) -> dict[str, Any]:
    """Verifica consistência das séries ``n=1..N`` num DataFrame de dataset (modo ``oligomer``)."""
    e_thr = _check_positive(energy_jump_kcal_mol, "energy_jump_kcal_mol")
    t_thr = _check_positive(trend_residual_eV, "trend_residual_eV")
    if df.empty or "n_units" not in df.columns or "polymer" not in df.columns:
        return {"energy": [], "trend": [], "warnings": []}

    energy_alerts: list[dict[str, Any]] = []
    trend_alerts: list[dict[str, Any]] = []
    warnings: list[str] = []

    for col_info in columns_meta:
        if col_info.get("kind") != "feature":
            continue
        col = col_info.get("column")
        key = col_info.get("key")
        if not col or col not in df.columns or key not in (ENERGY_KEYS | ELECTRONIC_KEYS):
            continue
        unit = col_info.get("unit") or ("Eh" if key in ENERGY_KEYS else "eV")
        prefix = col[:-len(key)] if col.endswith(key) else ""
        proto_col = f"{prefix}protocol" if prefix and f"{prefix}protocol" in df.columns else None
        group_cols = [c for c in ("polymer", "variant", proto_col) if c and c in df.columns]

        for grp_key, sub in df.groupby(group_cols, dropna=False, sort=True):
            keys_tuple = grp_key if isinstance(grp_key, tuple) else (grp_key,)
            gdict = dict(zip(group_cols, keys_tuple))
            raw_poly = gdict.get("polymer")
            raw_var = gdict.get("variant")
            raw_proto = gdict.get(proto_col) if proto_col else None
            polymer = "" if raw_poly is None or pd.isna(raw_poly) else str(raw_poly)
            variant = "" if raw_var is None or pd.isna(raw_var) else str(raw_var)
            protocol = None if raw_proto is None or pd.isna(raw_proto) else str(raw_proto)
            points = [
                {"n": int(row["n_units"]), "value": float(row[col])}
                for _, row in sub.iterrows()
                if pd.notna(row.get("n_units")) and pd.notna(row.get(col))
            ]
            label = f"{polymer} ({variant})" if variant else polymer
            if key in ENERGY_KEYS:
                res = check_energy_increments(points, max_jump_kcal_mol=e_thr, unit=unit)
                if res["alerts"]:
                    worst = max(res["alerts"], key=lambda a: a["jump_kcal_mol"])
                    suspect = res["suspect_n"]
                    hint = (f" possível troca de mínimo conformacional em N={suspect}" if suspect is not None
                            else " possível troca de mínimo conformacional na série")
                    msg = (
                        f"{label} · {col}: quebra no incremento de energia ΔE(n)−ΔE(n−1) de "
                        f"{worst['jump_kcal_mol']:.2f} kcal/mol entre N={worst['prev_step'][0]}→{worst['prev_step'][1]} "
                        f"e N={worst['curr_step'][0]}→{worst['curr_step'][1]} (limite {e_thr:.1f} kcal/mol);{hint}."
                    )
                    energy_alerts.append({
                        "polymer": polymer,
                        "variant": variant,
                        "protocol": protocol,
                        "column": col,
                        "module": col_info.get("module"),
                        "suspect_n": suspect,
                        "alerts": res["alerts"],
                        "message": msg,
                    })
                    warnings.append(msg)
            else:
                res = check_inverse_n_trend(points, max_residual=t_thr)
                if res["outliers"]:
                    ns = ", ".join(f"N={o['n']} ({o['residual']:+.3f} {unit})" for o in res["outliers"])
                    msg = (
                        f"{label} · {col}: desvio da tendência em 1/n em {ns} "
                        f"(limite {t_thr:.2f} {unit}); possível troca de mínimo conformacional."
                    )
                    trend_alerts.append({
                        "polymer": polymer,
                        "variant": variant,
                        "protocol": protocol,
                        "column": col,
                        "module": col_info.get("module"),
                        "fit": res["fit"],
                        "outliers": res["outliers"],
                        "message": msg,
                    })
                    warnings.append(msg)

    return {"energy": energy_alerts, "trend": trend_alerts, "warnings": warnings}
