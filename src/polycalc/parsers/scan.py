"""Varredura torsional do dímero (estágio 2b): perfil de energia em função do diedro entre as unidades.

``xtbscan.log`` é uma sequência de quadros XYZ, um por ponto da varredura, com a energia na linha de comentário
(``energy: -64.63 gnorm: ...``). O diedro de cada quadro é medido nas coordenadas (não suposto pela grade), entre os
mesmos quatro átomos do construtor (``dihedral.json``). A partida preferida da tabela de ligações sai do mínimo:
anti se o mínimo estiver acima de 90°, syn abaixo.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .common import ParseResult

HARTREE_TO_KCAL = 627.509474


def _frames(text: str) -> list[tuple[float | None, list[tuple[float, float, float]]]]:
    lines = text.splitlines()
    out = []
    i = 0
    while i < len(lines):
        head = lines[i].strip()
        if not head.isdigit():
            i += 1
            continue
        n = int(head)
        comment = lines[i + 1] if i + 1 < len(lines) else ""
        m = re.search(r"energy:\s*(-?\d+\.\d+)", comment)
        coords = []
        for line in lines[i + 2:i + 2 + n]:
            parts = line.split()
            if len(parts) >= 4:
                coords.append((float(parts[1]), float(parts[2]), float(parts[3])))
        out.append((float(m.group(1)) if m else None, coords))
        i += 2 + n
    return out


def dihedral_deg(p0, p1, p2, p3) -> float:
    def sub(a, b):
        return (a[0] - b[0], a[1] - b[1], a[2] - b[2])

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

    def dot(a, b):
        return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]

    b0, b1, b2 = sub(p0, p1), sub(p2, p1), sub(p3, p2)
    norm = math.sqrt(dot(b1, b1))
    b1n = (b1[0] / norm, b1[1] / norm, b1[2] / norm)
    v = sub(b0, tuple(dot(b0, b1n) * c for c in b1n))
    w = sub(b2, tuple(dot(b2, b1n) * c for c in b1n))
    x = dot(v, w)
    y = dot(cross(b1n, v), w)
    return math.degrees(math.atan2(y, x))


def parse_xtb_scan(folder: str | Path) -> ParseResult:
    folder = Path(folder)
    result = ParseResult(module="scan")
    log = folder / "xtbscan.log"
    if not log.is_file():
        result.errors.append("xtbscan.log não encontrado.")
        return result
    meta = json.loads((folder / "dihedral.json").read_text()) if (folder / "dihedral.json").is_file() else {}
    atoms = meta.get("atoms")
    frames = _frames(log.read_text(errors="replace"))
    profile: list[dict] = []
    for energy, coords in frames:
        angle = None
        if atoms and len(coords) > max(atoms):
            angle = abs(dihedral_deg(*(coords[i] for i in atoms)))  # 0–180°: o sinal não muda anti/syn
        profile.append({"dihedral_deg": None if angle is None else round(angle, 2), "energy_Eh": energy})
    valid: list[dict] = [{"dihedral_deg": float(p["dihedral_deg"]), "energy_Eh": float(p["energy_Eh"])}
                         for p in profile if p["energy_Eh"] is not None and p["dihedral_deg"] is not None]
    if len(valid) < 3:
        result.errors.append("Varredura com menos de 3 pontos legíveis.")
        result.metadata["profile"] = profile
        return result
    e_min = min(p["energy_Eh"] for p in valid)
    for p in valid:
        p["rel_kcal_mol"] = round((p["energy_Eh"] - e_min) * HARTREE_TO_KCAL, 3)
    best = min(valid, key=lambda p: p["energy_Eh"])
    planar_syn = min(valid, key=lambda p: p["dihedral_deg"])
    planar_anti = max(valid, key=lambda p: p["dihedral_deg"])
    result.add("scan_min_dihedral_deg", best["dihedral_deg"], "°", source_file=log.name)
    result.add("scan_barrier_kcal_mol", max(p["rel_kcal_mol"] for p in valid), "kcal/mol", source_file=log.name,
               derived_from="maior energia relativa da varredura")
    result.add("scan_syn_minus_anti_kcal_mol", round((planar_syn["energy_Eh"] - planar_anti["energy_Eh"]) * HARTREE_TO_KCAL, 3),
               "kcal/mol", source_file=log.name, derived_from="E(menor diedro) − E(maior diedro)")
    result.metadata.update(profile=sorted(valid, key=lambda p: p["dihedral_deg"]), bond_type=meta.get("bond_type"), atoms=atoms,
                           preferred="anti" if best["dihedral_deg"] > 90 else "syn")
    lo, hi = min(p["dihedral_deg"] for p in valid), max(p["dihedral_deg"] for p in valid)
    if hi - lo < 120:
        result.warnings.append(f"A varredura cobriu só {lo:.0f}°–{hi:.0f}°: confira a restrição no scan.out.")
    return result
