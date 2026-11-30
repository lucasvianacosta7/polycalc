"""Conversão de resultados de descritores e auditoria de features.

Reproduz as funções ``convert_descriptor_result``, ``normalize_reason`` e
``create_clean_matrix`` (auditoria por coluna) da célula "RDK + Mordred" do
notebook de origem.

Diferença de comportamento intencional e documentada: no notebook, colunas com
status diferente de ``OK`` eram removidas ao salvar o CSV limpo. No PolyCalc
**nada é removido silenciosamente** — a auditoria é sempre calculada e a
remoção só acontece quando o usuário escolhe explicitamente a opção
"matriz limpa (regra do notebook)" na exportação do dataset, que também grava
o relatório de auditoria.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class DescriptorValue:
    name: str
    value: float | None
    reason_type: str | None = None
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.value is not None and math.isfinite(self.value)


def safe_text(value, max_length: int = 500) -> str:
    try:
        text = str(value).strip()
    except Exception:
        text = "<unprintable result>"
    if not text:
        text = "<empty result>"
    return text[:max_length]


def normalize_reason(reason) -> str:
    text = str(reason)
    text = re.sub(r"(atom\s*#?\s*)\d+", r"\1<N>", text, flags=re.IGNORECASE)
    text = re.sub(r"(index\s*)\d+", r"\1<N>", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip()[:300]


def convert_descriptor_result(raw_value) -> tuple[float, str | None, str | None]:
    """Converte para float finito ou NaN. Devolve ``(valor, reason_type, reason)``."""

    if raw_value is None:
        return np.nan, "NONE_RESULT", "Descriptor returned None."

    raw_type = type(raw_value).__name__
    raw_module = type(raw_value).__module__
    raw_text = safe_text(raw_value)

    try:
        numeric_value = float(raw_value)
    except Exception as exc:
        reason_type = f"{raw_module}.{raw_type}"
        reason = raw_text
        if reason in ("<empty result>", "<unprintable result>"):
            reason = f"Numeric conversion failed: {type(exc).__name__}: {exc}"
        return np.nan, reason_type, reason

    if not np.isfinite(numeric_value):
        if raw_module.startswith("mordred"):
            reason_type = f"{raw_module}.{raw_type}"
            reason = raw_text
        else:
            reason_type = "NON_FINITE_NUMERIC"
            reason = f"Non-finite numerical result: {raw_text}"
        return np.nan, reason_type, reason

    return numeric_value, None, None


FEATURE_STATUSES = ("OK", "HAS_MISSING", "ALL_MISSING", "CONSTANT", "CONSTANT_WITH_MISSING")


def feature_status(values: pd.Series, n_samples: int) -> tuple[str, int, int]:
    numeric = pd.to_numeric(values, errors="coerce")
    missing = int(numeric.isna().sum())
    unique = int(numeric.nunique(dropna=True))
    if missing == n_samples:
        status = "ALL_MISSING"
    elif missing > 0 and unique == 1:
        status = "CONSTANT_WITH_MISSING"
    elif missing > 0:
        status = "HAS_MISSING"
    elif unique <= 1:
        status = "CONSTANT"
    else:
        status = "OK"
    return status, missing, unique


def audit_features(df: pd.DataFrame, feature_columns: list[str]) -> pd.DataFrame:
    """Auditoria por coluna (mesmos status do notebook)."""

    records = []
    for column in feature_columns:
        status, missing, unique = feature_status(df[column], len(df))
        records.append(
            {
                "feature": column,
                "n_samples": len(df),
                "n_missing": missing,
                "n_unique_nonmissing": unique,
                "status": status,
            }
        )
    return pd.DataFrame(records, columns=["feature", "n_samples", "n_missing", "n_unique_nonmissing", "status"])
