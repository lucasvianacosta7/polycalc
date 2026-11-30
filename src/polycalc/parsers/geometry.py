"""Leitura de geometrias (XYZ e coordenadas ecoadas pelo ORCA) e fórmula molecular.

Usado para verificar se a saída importada corresponde de fato ao oligômero ao
qual está sendo associada (ex.: evitar anexar resultados de uma estrutura com
cadeias laterais truncadas a uma estrutura com cadeias completas).
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

_ELEMENT_RE = re.compile(r"^[A-Z][a-z]?$")


def hill_formula(counts: Counter) -> str:
    def part(symbol: str) -> str:
        n = counts[symbol]
        return symbol + (str(n) if n > 1 else "")

    symbols = [s for s in counts if counts[s] > 0]
    if "C" in counts:
        ordered = ["C"] + (["H"] if "H" in counts else []) + sorted(s for s in symbols if s not in ("C", "H"))
    else:
        ordered = sorted(symbols)
    return "".join(part(s) for s in ordered)


def strip_charge(formula: str | None) -> str | None:
    if formula is None:
        return None
    return re.sub(r"[+-]\d*$", "", formula)


def elements_from_xyz(path: str | Path) -> Counter | None:
    lines = Path(path).read_text(errors="replace").splitlines()
    if len(lines) < 3:
        return None
    try:
        n_atoms = int(lines[0].split()[0])
    except (ValueError, IndexError):
        n_atoms = None
    counts: Counter = Counter()
    for line in lines[2:]:
        parts = line.split()
        if len(parts) >= 4 and _ELEMENT_RE.match(parts[0].capitalize()):
            counts[parts[0].capitalize()] += 1
        if n_atoms and sum(counts.values()) >= n_atoms:
            break
    return counts or None


def elements_from_orca_echo(input_lines: list[str]) -> Counter | None:
    counts: Counter = Counter()
    inside = False
    for line in input_lines:
        stripped = line.strip()
        if stripped.lower().startswith("* xyz"):
            inside = True
            continue
        if inside:
            if stripped.startswith("*"):
                break
            parts = stripped.split()
            if len(parts) >= 4 and _ELEMENT_RE.match(parts[0].capitalize()):
                counts[parts[0].capitalize()] += 1
    return counts or None


def compare_formula(expected: str | None, observed: Counter | None) -> dict:
    if observed is None or not expected:
        return {"checked": False, "match": None, "expected": expected, "observed": None}
    observed_formula = hill_formula(observed)
    return {
        "checked": True,
        "match": strip_charge(expected) == observed_formula,
        "expected": expected,
        "observed": observed_formula,
    }


def atomic_mass(symbol: str) -> float:
    """Massa atômica média (u), da tabela periódica do RDKit."""
    from ..chem._rdkit import Chem

    return float(Chem.GetPeriodicTable().GetAtomicWeight(symbol.capitalize()))


def read_xyz_block(text: str) -> tuple[list[str], list[tuple[float, float, float]]]:
    lines = text.splitlines()
    n = int(lines[0].split()[0])
    symbols, coords = [], []
    for line in lines[2:2 + n]:
        parts = line.split()
        symbols.append(parts[0].capitalize())
        coords.append((float(parts[1]), float(parts[2]), float(parts[3])))
    return symbols, coords


def center_of_mass(symbols: list[str], coords) -> tuple[float, float, float]:
    masses = [atomic_mass(s) for s in symbols]
    total = sum(masses)
    return tuple(sum(m * c[i] for m, c in zip(masses, coords)) / total for i in range(3))
