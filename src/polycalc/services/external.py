"""Grandezas calculadas fora do PolyCalc (ΔSCF, tripletos, análise de transferência de carga, ...).

Ficam num CSV local da home (``grandezas_externas.csv``), nunca no banco nem no código: cada linha traz o estudo,
o polímero, N, o método, a grandeza, o valor, a unidade, o arquivo de origem e o SHA-256 dele. O PolyCalc só lê,
confere o formato e mostra; não recalcula nem converte nada.
"""

from __future__ import annotations

import csv
import math
import re
from pathlib import Path

from ..db import Project

FILE_NAME = "grandezas_externas.csv"
COLUMNS = ("estudo", "polimero", "variante", "n", "metodo", "grandeza", "valor", "unidade", "fonte", "sha256", "nota")
REQUIRED = ("estudo", "polimero", "n", "metodo", "grandeza", "valor", "unidade", "fonte")
_SHA = re.compile(r"^[0-9a-f]{64}$")


def _parse_row(raw: dict[str, str], line: int) -> tuple[dict | None, str | None]:
    row = {k: (raw.get(k) or "").strip() for k in COLUMNS}
    missing = [k for k in REQUIRED if not row[k]]
    if missing:
        return None, f"linha {line}: faltam {', '.join(missing)}"
    try:
        n = int(row["n"])
        value = float(row["valor"].replace(",", "."))
    except ValueError:
        return None, f"linha {line}: N deve ser inteiro e valor deve ser número"
    if n < 1 or not math.isfinite(value):
        return None, f"linha {line}: N deve ser ≥ 1 e o valor finito"
    sha = row["sha256"].lower()
    if sha and not _SHA.match(sha):
        return None, f"linha {line}: sha256 deve ter 64 caracteres hexadecimais"
    return {"study": row["estudo"], "polymer": row["polimero"], "variant": row["variante"] or None, "n_units": n,
            "method": row["metodo"], "quantity": row["grandeza"], "value": value, "unit": row["unidade"],
            "source": row["fonte"], "sha256": sha or None, "note": row["nota"] or None}, None


def read(home: Path | None) -> tuple[list[dict], list[str]]:
    """Todas as linhas válidas do arquivo e a lista de linhas recusadas (com o motivo). Sem arquivo: nada."""
    if home is None:
        return [], []
    path = Path(home) / FILE_NAME
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return [], []
    reader = csv.DictReader(text.splitlines())
    absent = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
    if absent:
        return [], [f"{FILE_NAME}: faltam as colunas {', '.join(absent)}"]
    rows: list[dict] = []
    errors: list[str] = []
    for line, raw in enumerate(reader, start=2):
        row, error = _parse_row(raw, line)
        if error:
            errors.append(error)
        elif row:
            rows.append(row)
    return rows, errors


def for_project(home: Path | None, project: Project) -> dict:
    """Linhas do estudo (pelo código ou pelo uid), ordenadas por grandeza, método e N."""
    rows, errors = read(home)
    keys = {k for k in (project.code, project.uid) if k}
    mine = [r for r in rows if r["study"] in keys]
    mine.sort(key=lambda r: (r["quantity"], r["method"], r["polymer"], r["n_units"]))
    return {"rows": mine, "errors": errors}
