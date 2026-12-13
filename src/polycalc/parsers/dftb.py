"""Parser mínimo de saídas DFTB+ (``detailed.out`` e ``band.out``).

Novo no PolyCalc (não havia notebook de referência): energia total, nível de
Fermi e bordas HOMO/LUMO (ou banda de valência/condução no caso periódico).
"""

from __future__ import annotations

import re
from pathlib import Path

from ..constants import HARTREE_TO_EV
from . import execution
from .common import ParseResult, read_text



def parse_band_out(text: str) -> dict:
    occupied, empty = [], []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0].isdigit():
            try:
                energy, occ = float(parts[1]), float(parts[2])
            except ValueError:
                continue
            if occ > 1e-3:
                occupied.append(energy)
            else:
                empty.append(energy)
    if not occupied or not empty:
        return {}
    homo, lumo = max(occupied), min(empty)
    return {"HOMO_eV": homo, "LUMO_eV": lumo, "gap_eV": lumo - homo}


def parse_dftb_run(folder: str | Path) -> ParseResult:
    folder = Path(folder)
    result = ParseResult(module="dftb")
    detailed = folder / "detailed.out"
    if not detailed.is_file():
        result.errors.append("detailed.out não encontrado.")
        return result
    text = read_text(detailed)
    result.files.append(str(detailed))
    m = re.findall(r"Total energy:\s+(-?\d+\.\d+)\s+H", text)
    result.add("total_energy_Eh", float(m[-1]) if m else None, "Eh", source_file="detailed.out")
    m = re.findall(r"Fermi level:\s+(-?\d+\.\d+)\s+H", text)
    result.add("fermi_level_eV", float(m[-1]) * HARTREE_TO_EV if m else None, "eV", source_file="detailed.out")
    band = folder / "band.out"
    edges = parse_band_out(read_text(band)) if band.is_file() else {}
    if band.is_file():
        result.files.append(str(band))
    for key in ("HOMO_eV", "LUMO_eV", "gap_eV"):
        result.add(key, edges.get(key), "eV", source_file="band.out" if edges else None)
    if "SCC is NOT converged" in text or "SCC NOT converged" in text:
        result.warnings.append("O ciclo SCC do DFTB+ não convergiu.")
    out = folder / "dftb.out"
    if out.is_file():
        version = execution.VERSION_PATTERNS["DFTB+"].search(read_text(out))
        if version:
            result.metadata["dftbplus_version"] = execution.clean_text(version.group(1))
    return result
