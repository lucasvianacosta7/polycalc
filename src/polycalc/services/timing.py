"""Base de tempos de cálculo e estimativa por nível de teoria (E09-S01, D5; AC-09-3, AC-09-4, AC-09-5).

Cada amostra é um cálculo real que terminou normalmente: programa, método, base, tarefa, núcleos, número de átomos
e tempo de parede. Para cada combinação (programa, método, base, tarefa, núcleos) com amostras suficientes, ajusta-se

    log(t) = a + b · log(n_átomos)

A estimativa é ``exp(a) · n^b`` e a faixa é ±1 desvio-padrão dos resíduos em log (multiplicativa). Sem amostras
suficientes, ou para outro número de núcleos, a resposta é "sem estimativa (sem dados)": nada é extrapolado
entre combinações em silêncio.
"""

from __future__ import annotations

import csv
import math
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import cast

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import RunFile, TimingSample
from ..parsers.timing import extract_timing

MIN_SAMPLES = 3
MIN_SIZES = 3  # tamanhos distintos: com menos, a lei de potência não é verificável
MIN_R2 = 0.5  # abaixo disso os tempos não acompanham o tamanho; o ajuste aparece, mas não vira estimativa
SCAN_NAMES = re.compile(r"(\.out$|^xtb_out\.txt$)", re.I)
FIELDS = ("program", "version", "method", "basis", "task", "n_atoms", "n_basis", "nprocs", "walltime_s", "machine",
          "label", "source", "source_ref")


def method_key(method: str | None) -> str:
    """Chave de agrupamento que ignora grafia (``CAM-B3LYP`` = ``camb3lyp``)."""
    return re.sub(r"[^a-z0-9]", "", (method or "").lower())


def group_key(row: dict) -> tuple:
    return (row["program"].lower(), method_key(row["method"]), (row.get("basis") or "").lower(), row["task"],
            row.get("nprocs"))


def sample_dict(sample: TimingSample) -> dict:
    return {f: getattr(sample, f) for f in FIELDS}


def list_samples(s: Session) -> list[dict]:
    return [sample_dict(x) for x in s.scalars(select(TimingSample).order_by(TimingSample.id))]


def add_samples(s: Session, rows: list[dict]) -> dict:
    known = {(src, ref) for src, ref in s.execute(select(TimingSample.source, TimingSample.source_ref))}
    added = already = 0
    for row in rows:
        key = (row["source"], row["source_ref"])
        if key in known:
            already += 1
            continue
        known.add(key)
        s.add(TimingSample(**{f: row.get(f) for f in FIELDS}))
        added += 1
    s.flush()
    return {"added": added, "already_known": already}


def usable(t: dict | None) -> bool:
    return bool(t and t.get("normal_termination") and t.get("method") and t.get("n_atoms") and t.get("walltime_s")
                and t["walltime_s"] > 0)


def scan_folder(s: Session, root: str | Path, *, progress=None) -> dict:
    """Percorre uma pasta de saídas (ORCA ``*.out``, xtb ``*.out``/``xtb_out.txt``) e guarda os tempos."""
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"Pasta não encontrada: {root}")
    report: Counter[str]
    rows, report = [], Counter()
    # Saída que já entrou como execução importada (fonte "run") não é contada de novo pela varredura.
    imported = {p for (p,) in s.execute(select(RunFile.original_path)) if p}
    for folder, _dirs, files in os.walk(root):
        for name in sorted(files):
            if not SCAN_NAMES.search(name):
                continue
            path = Path(folder) / name
            report["files_seen"] += 1
            if str(path) in imported or str(path.resolve()) in imported:
                report["already_imported"] += 1
                continue
            t = extract_timing(path)
            if t is None:
                report["skipped_unknown"] += 1
            elif not usable(t):
                report["skipped_failed"] += 1
            else:
                rows.append({**t, "source": "scan", "source_ref": str(path.resolve())})
            if progress and report["files_seen"] % 50 == 0:
                progress(report["files_seen"])
    report.update(add_samples(s, rows))
    return {k: report.get(k, 0) for k in ("files_seen", "added", "already_known", "already_imported", "skipped_failed",
                                          "skipped_unknown")}


def _number(text: str | None) -> float | None:
    text = (text or "").strip().replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def import_benchmark_csv(s: Session, path: str | Path) -> dict:
    """Tabela de benchmark (uma linha por cálculo). Colunas: ``Functional``, ``Basis``, ``N_Atoms``, ``Wall_Time_s``,
    ``N_Cores``, ``Calculation_Status`` e, se houver, ``N_Basis_Functions``, ``ORCA_Version``, ``Molecule``,
    ``Geometry_File``. Aceita vírgula decimal. Só entram linhas com status ``Success``."""
    path = Path(path)
    rows, failed = [], 0
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for i, line in enumerate(csv.DictReader(handle), start=2):
            wall, atoms = _number(line.get("Wall_Time_s")), _number(line.get("N_Atoms"))
            status = (line.get("Calculation_Status") or "Success").strip().lower()
            if status != "success" or not wall or not atoms or wall <= 0 or not (line.get("Functional") or "").strip():
                failed += 1
                continue
            cores, basis_n = _number(line.get("N_Cores")), _number(line.get("N_Basis_Functions"))
            label = (line.get("Geometry_File") or line.get("Molecule") or "").strip() or None
            rows.append({
                "program": "ORCA", "version": (line.get("ORCA_Version") or "").strip() or None,
                "method": line["Functional"].strip(), "basis": (line.get("Basis") or "").strip() or None, "task": "sp",
                "n_atoms": int(atoms), "n_basis": int(basis_n) if basis_n else None, "nprocs": int(cores) if cores else None,
                "walltime_s": wall, "label": label, "source": "csv", "source_ref": f"{path.name}:{i}:{label}",
            })
    report = add_samples(s, rows)
    return {**report, "skipped_failed": failed}


def fit_group(rows: list[dict]) -> dict | None:
    """Ajuste log-log; ``None`` com menos de 3 amostras ou menos de 3 tamanhos distintos."""
    if len(rows) < MIN_SAMPLES or len({r["n_atoms"] for r in rows}) < MIN_SIZES:
        return None
    x = np.log([float(r["n_atoms"]) for r in rows])
    y = np.log([float(r["walltime_s"]) for r in rows])
    slope, intercept = np.polyfit(x, y, 1)
    residuals = y - (intercept + slope * x)
    dof = len(rows) - 2
    std = float(math.sqrt(float(np.sum(residuals ** 2)) / dof)) if dof > 0 else 0.0
    total = float(np.sum((y - y.mean()) ** 2))
    r2 = 1.0 - float(np.sum(residuals ** 2)) / total if total > 0 else 1.0
    return {"exponent": float(slope), "log_prefactor": float(intercept), "residual_std": std, "r2": r2,
            "usable": bool(r2 >= MIN_R2 and slope > 0), "n_samples": len(rows), "n_atoms_min": int(min(r["n_atoms"] for r in rows)),
            "n_atoms_max": int(max(r["n_atoms"] for r in rows))}


def estimate_from_fit(fit: dict, n_atoms: int) -> dict:
    seconds = math.exp(fit["log_prefactor"]) * float(n_atoms) ** fit["exponent"]
    factor = math.exp(fit["residual_std"])
    return {"seconds": seconds, "low": seconds / factor, "high": seconds * factor, "n_samples": fit["n_samples"],
            "extrapolated": not (fit["n_atoms_min"] <= n_atoms <= fit["n_atoms_max"])}


def summary(s: Session) -> list[dict]:
    """Uma entrada por combinação (programa, método, base, tarefa, núcleos), com os pontos e o ajuste."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in list_samples(s):
        groups[group_key(row)].append(row)
    out = []
    for key, rows in groups.items():
        spelling = Counter(r["method"] for r in rows).most_common(1)[0][0]
        basis = Counter(r["basis"] for r in rows).most_common(1)[0][0]
        out.append({
            "program": rows[0]["program"], "method": spelling, "basis": basis, "task": rows[0]["task"], "nprocs": key[4],
            "n_samples": len(rows), "fit": fit_group(rows),
            "median_walltime_s": float(np.median([r["walltime_s"] for r in rows])),
            "sources": dict(Counter(r["source"] for r in rows)),
            "points": [{"n_atoms": r["n_atoms"], "walltime_s": r["walltime_s"], "label": r["label"], "source": r["source"]}
                       for r in sorted(rows, key=lambda r: (r["n_atoms"], r["walltime_s"]))],
        })
    return sorted(out, key=lambda g: (g["program"].lower(), g["task"], method_key(g["method"]), g["basis"] or "", g["nprocs"] or 0))


def estimate(s: Session, *, program: str, method: str, basis: str | None, task: str, nprocs: int | None, n_atoms: int) -> dict:
    wanted = group_key({"program": program, "method": method, "basis": basis, "task": task, "nprocs": nprocs})
    rows = [r for r in list_samples(s) if group_key(r) == wanted]
    fit = fit_group(rows)
    if fit is None:
        return {"seconds": None, "low": None, "high": None, "n_samples": len(rows),
                "reason": f"sem estimativa (sem dados): {len(rows)} amostra(s) para esta combinação; são precisas "
                          f"{MIN_SAMPLES} com {MIN_SIZES} tamanhos diferentes"}
    if not fit["usable"]:
        return {"seconds": None, "low": None, "high": None, "n_samples": len(rows), "fit": fit,
                "reason": f"sem estimativa: os {len(rows)} tempos medidos não acompanham o tamanho do sistema "
                          f"(R² = {fit['r2']:.2f}".replace(".", ",") + "); o ajuste não serve para prever"}
    return {**estimate_from_fit(fit, n_atoms), "fit": fit, "reason": None}


def sample_from_output(path: Path, run_uid: str) -> dict | None:
    """Amostra de uma execução importada no PolyCalc (AC-09-5). Sem rótulo: a execução pode ser de projeto privado."""
    t = extract_timing(path)
    if not usable(t):
        return None
    return {**cast(dict, t), "label": None, "source": "run", "source_ref": run_uid}
