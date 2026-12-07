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
from .study_keys import study_keys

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


def _read(home: Path | None) -> tuple[list[dict], list[tuple[str | None, str]]]:
    """Linhas válidas e recusas como (estudo da linha, motivo); ``None`` no estudo = problema do arquivo inteiro."""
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
        return [], [(None, f"{FILE_NAME}: faltam as colunas {', '.join(absent)}")]
    rows: list[dict] = []
    errors: list[tuple[str | None, str]] = []
    try:
        for line, raw in enumerate(reader, start=2):
            row, error = _parse_row(raw, line)
            if error:
                errors.append(((raw.get("estudo") or "").strip(), error))
            elif row:
                rows.append(row)
    except csv.Error as exc:  # campo grande demais, aspas quebradas: o resto do arquivo não é lido, a tela avisa
        errors.append((None, f"{FILE_NAME}: não deu para ler a partir da linha {reader.line_num} ({exc})"))
    return rows, errors


def read(home: Path | None) -> tuple[list[dict], list[str]]:
    """Todas as linhas válidas do arquivo e a lista de linhas recusadas (com o motivo). Sem arquivo: nada."""
    rows, errors = _read(home)
    return rows, [msg for _study, msg in errors]


def for_project(home: Path | None, project: Project) -> dict:
    """Linhas do estudo (pelo uid, ou pelo código quando só este estudo o usa), ordenadas por grandeza, método e N."""
    rows, errors = _read(home)
    keys, ambiguous = study_keys(project)
    mine = [r for r in rows if r["study"] in keys]
    mine.sort(key=lambda r: (r["quantity"], r["method"], r["polymer"], r["n_units"]))
    # Recusas: só as linhas deste estudo e as do arquivo inteiro (colunas faltando); as de outros estudos ficam de fora.
    out_errors = [msg for study, msg in errors if study is None or study in keys]
    if ambiguous and (any(r["study"] == project.code for r in rows) or any(st == project.code for st, _m in errors)):
        out_errors.append(ambiguous)
    return {"rows": mine, "errors": out_errors}


def _rows_or_stop(reader: csv.DictReader, errors: list[str]):
    """Linhas do CSV numeradas; um ``csv.Error`` (campo grande demais, aspas quebradas) para a leitura com aviso."""
    try:
        yield from enumerate(reader, start=2)
    except csv.Error as exc:
        errors.append(f"{CURVES_FILE}: não deu para ler a partir da linha {reader.line_num} ({exc})")


CURVES_FILE = "curvas_experimentais.csv"
CURVE_COLUMNS = ("estudo", "polimero", "curva", "comprimento_nm", "intensidade", "fonte", "sha256", "nota")


def curves_for_project(home: Path | None, project: Project) -> dict:
    """Curvas experimentais (λ × intensidade) do estudo, de ``curvas_experimentais.csv`` na home: uma curva por
    (polímero, nome da curva), pontos em ordem de λ. Só para sobrepor aos espectros; o PolyCalc não ajusta nada."""
    if home is None:
        return {"curves": [], "errors": []}
    try:
        text = (Path(home) / CURVES_FILE).read_text(encoding="utf-8-sig")
    except OSError:
        return {"curves": [], "errors": []}
    reader = csv.DictReader(text.splitlines())
    absent = [c for c in CURVE_COLUMNS[:6] if c not in (reader.fieldnames or [])]
    if absent:
        return {"curves": [], "errors": [f"{CURVES_FILE}: faltam as colunas {', '.join(absent)}"]}
    keys, ambiguous = study_keys(project)
    curves: dict[tuple[str, str], dict] = {}
    errors: list[str] = []
    for line, raw in _rows_or_stop(reader, errors):
        row = {k: (raw.get(k) or "").strip() for k in CURVE_COLUMNS}
        if ambiguous and row["estudo"] == project.code and ambiguous not in errors:
            errors.append(ambiguous)
        if row["estudo"] not in keys:
            continue
        try:
            x = float(row["comprimento_nm"].replace(",", "."))
            y = float(row["intensidade"].replace(",", "."))
        except ValueError:
            errors.append(f"linha {line}: comprimento e intensidade devem ser números")
            continue
        if not (math.isfinite(x) and math.isfinite(y)) or x <= 0 or not row["polimero"] or not row["curva"]:
            errors.append(f"linha {line}: falta polímero ou curva, ou valor inválido")
            continue
        sha = row["sha256"].lower()
        curve = curves.setdefault((row["polimero"], row["curva"]), {
            "polymer": row["polimero"], "label": row["curva"], "source": row["fonte"],
            "sha256": sha if _SHA.match(sha) else None, "note": row["nota"] or None, "points": []})
        curve["points"].append((x, y))
    out = []
    for curve in curves.values():
        pts = sorted(curve.pop("points"))
        out.append({**curve, "wavelength_nm": [p[0] for p in pts], "intensity": [p[1] for p in pts]})
    out.sort(key=lambda c: (c["polymer"], c["label"]))
    return {"curves": out, "errors": errors}
