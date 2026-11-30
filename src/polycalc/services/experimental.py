"""Dados experimentais por projeto (E14, AC-14-4).

Entram por tabela CSV (uma linha por medida; várias linhas por polímero são repetições) e ficam numa tabela à parte:
valor experimental nunca entra na mesma série de um valor calculado. Aceita vírgula decimal; célula vazia ou não
numérica é ignorada (nunca vira zero). Reimportar um arquivo com o mesmo nome substitui o que veio dele.
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import re
import unicodedata
from collections import defaultdict
from typing import cast

from sqlalchemy import CursorResult, delete, select
from sqlalchemy.orm import Session

from ..db import ExperimentalValue, MonomerUnit, Project
from .errors import ServiceError

POLYMER_HEADER = re.compile(r"pol[ií]mero|polymer|mol_name|^name$|^nome$", re.I)
# Cabeçalho da tabela → (chave, unidade). A ordem importa: o primeiro padrão que casa vence.
KNOWN = [
    (re.compile(r"homo", re.I), ("HOMO_eV", "eV")),
    (re.compile(r"lumo", re.I), ("LUMO_eV", "eV")),
    (re.compile(r"eg\s*eletro|egeletro|eg.*electro", re.I), ("Eg_electro_eV", "eV")),
    (re.compile(r"^eg\b|band\s*gap|gap", re.I), ("Eg_eV", "eV")),
    (re.compile(r"max\s*2", re.I), ("lambda_max2_nm", "nm")),
    (re.compile(r"onset.*\(nm\)|onset\s*$", re.I), ("lambda_onset_nm", "nm")),
    (re.compile(r"max", re.I), ("lambda_max_nm", "nm")),
    (re.compile(r"^mn$", re.I), ("Mn", "g/mol")),
    (re.compile(r"^mw$", re.I), ("Mw", "g/mol")),
    (re.compile(r"^pdi$", re.I), ("PDI", None)),
]
LABELS = {"HOMO_eV": "HOMO experimental", "LUMO_eV": "LUMO experimental", "Eg_eV": "Eg experimental",
          "Eg_electro_eV": "Eg eletroquímico", "lambda_max_nm": "λmax", "lambda_onset_nm": "λonset",
          "lambda_max2_nm": "λmax 2", "Mn": "Mn", "Mw": "Mw", "PDI": "PDI"}


def _clean(header: str) -> str:
    text = "".join(ch for ch in unicodedata.normalize("NFKC", header or "") if ch.isprintable() and ch != "​")
    return text.replace("λ", "lambda ").strip()


def header_key(header: str) -> tuple[str, str | None] | None:
    text = _clean(header)
    for pattern, key in KNOWN:
        if pattern.search(text):
            return key
    return None


def _number(cell: str | None) -> float | None:
    text = (cell or "").strip().replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def import_csv(s: Session, project: Project, content: str, filename: str, *, name_map: dict | None = None,
               user_uid: str | None = None) -> dict:
    name_map = {k.casefold(): v for k, v in (name_map or {}).items()}
    reader = csv.DictReader(io.StringIO(content.lstrip("﻿")))
    headers = reader.fieldnames or []
    polymer_col = next((h for h in headers if POLYMER_HEADER.search(_clean(h))), None)
    if polymer_col is None:
        raise ServiceError("A tabela precisa de uma coluna com o nome do polímero (ex.: POLÍMEROS, polymer, mol_name).")
    columns = cast(dict[str, tuple[str, str | None]],
                   {h: header_key(h) for h in headers if h != polymer_col and header_key(h)})
    if not columns:
        raise ServiceError("Nenhuma coluna de propriedade reconhecida (ex.: E HOMO (eV), E LUMO (eV), Eg (eV), λmax (nm)).")
    sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    replaced = cast(CursorResult, s.execute(delete(ExperimentalValue).where(ExperimentalValue.project_id == project.id,
                                                         ExperimentalValue.source == filename))).rowcount
    units = {m.name.casefold(): m.name for m in s.scalars(select(MonomerUnit).where(MonomerUnit.project_id == project.id))}
    counters: dict[tuple, int] = defaultdict(int)
    n_values, keys, unmatched = 0, set(), set()
    for row in reader:
        original = (row.get(polymer_col) or "").strip()
        if not original:
            continue
        mapped = name_map.get(original.casefold(), original)
        polymer = units.get(mapped.casefold(), mapped)
        if mapped.casefold() not in units:
            unmatched.add(original)
        for header, (key, unit) in columns.items():
            value = _number(row.get(header))
            if value is None:
                continue
            counters[(polymer, key)] += 1
            s.add(ExperimentalValue(project_id=project.id, polymer=polymer, source_name=original, key=key, value=value,
                                    unit=unit, replicate=counters[(polymer, key)], source=filename, source_sha256=sha,
                                    created_by=user_uid))
            n_values += 1
            keys.add(key)
    s.flush()
    return {"n_values": n_values, "replaced": replaced, "keys": sorted(keys), "unmatched": sorted(unmatched),
            "n_polymers": len({p for p, _ in counters}), "source_sha256": sha}


def summary(s: Session, project: Project) -> dict[str, dict]:
    """Por polímero e propriedade: média, desvio-padrão amostral (``None`` com uma medida só) e número de medidas."""
    values: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for row in s.scalars(select(ExperimentalValue).where(ExperimentalValue.project_id == project.id)
                         .order_by(ExperimentalValue.polymer, ExperimentalValue.key, ExperimentalValue.replicate)):
        values[row.polymer][row.key].append(row.value)
    out: dict[str, dict] = {}
    for polymer, by_key in values.items():
        out[polymer] = {}
        for key, items in by_key.items():
            mean = sum(items) / len(items)
            std = math.sqrt(sum((v - mean) ** 2 for v in items) / (len(items) - 1)) if len(items) > 1 else None
            out[polymer][key] = {"mean": mean, "std": std, "n": len(items)}
    return out


def keys_of(summary_: dict) -> list[str]:
    return sorted({k for by_key in summary_.values() for k in by_key})
