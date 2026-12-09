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

import numpy as np

from ..chem import scan_branch as SB
from ..chem import torsions as T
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


REFERENCE_XYZ = "dimero.xyz"  # partida da varredura (a geometria de referência da troca de ramo)


def _branch_setup(folder: Path, atoms: list[int] | None, check: SB.BranchCheck,
                  result: ParseResult) -> tuple[T.Geometry | None, list[tuple[int, int, int, int]], dict]:
    """Referência e outras torções do esqueleto; sem referência legível, a troca de ramo fica sem conferência."""
    ref_file = folder / REFERENCE_XYZ
    info: dict = {"referencia": REFERENCE_XYZ, "limiar_graus": check.threshold_deg,
                  "faixa_plana_graus": check.sign_band_deg, "conferido": False}
    if not atoms:
        return None, [], info
    try:
        reference = T.read_xyz(ref_file.read_bytes())
        torsions = SB.other_skeleton_torsions(reference, atoms)
    except (OSError, T.TorsionError) as exc:
        detail = "não encontrada" if isinstance(exc, OSError) else str(exc)
        result.warnings.append(f"Sem a geometria de partida da varredura ({REFERENCE_XYZ}: {detail}): a troca de ramo "
                               "das outras torções não foi conferida e a média térmica não é dada.")
        return None, [], info
    info.update(sha256=reference.sha256, conferido=True,
                torcoes=["-".join(str(i + 1) for i in t) for t in torsions], base_indices=1)
    return reference, torsions, info


def parse_xtb_scan(folder: str | Path, *, branch_threshold_deg: float = 0.0, branch_sign_band_deg: float = 5.0,
                   temperature_K: float = 298.15) -> ParseResult:
    folder = Path(folder)
    result = ParseResult(module="scan")
    log = folder / "xtbscan.log"
    if not log.is_file():
        result.errors.append("xtbscan.log não encontrado.")
        return result
    meta = json.loads((folder / "dihedral.json").read_text()) if (folder / "dihedral.json").is_file() else {}
    atoms = meta.get("atoms")
    frames = _frames(log.read_text(errors="replace"))
    check = SB.BranchCheck(threshold_deg=float(branch_threshold_deg or 0.0),
                           sign_band_deg=float(branch_sign_band_deg if branch_sign_band_deg is not None else 5.0))
    reference, torsions, branch = _branch_setup(folder, atoms, check, result)
    profile: list[dict] = []
    for k, (energy, coords) in enumerate(frames, start=1):
        angle = None
        if atoms and len(coords) > max(atoms):
            angle = abs(dihedral_deg(*(coords[i] for i in atoms)))  # 0–180°: o sinal não muda anti/syn
        point: dict = {"ponto": k, "dihedral_deg": angle, "energy_Eh": energy}  # valor completo: vai ao dataset
        if reference is not None:
            if len(coords) == len(reference.symbols):
                point.update(SB.point_report(reference.coords, np.asarray(coords, dtype=float), torsions, check))
            else:
                point["troca_de_ramo"] = None  # quadro com outro número de átomos: sem conferência
        profile.append(point)
    valid: list[dict] = [{**p, "dihedral_deg": float(p["dihedral_deg"]), "energy_Eh": float(p["energy_Eh"])}
                         for p in profile if p["energy_Eh"] is not None and p["dihedral_deg"] is not None]
    if len(valid) < 3:
        result.errors.append("Varredura com menos de 3 pontos legíveis.")
        result.metadata["profile"] = profile
        return result
    e_min = min(p["energy_Eh"] for p in valid)
    for p in valid:
        p["rel_kcal_mol"] = (p["energy_Eh"] - e_min) * HARTREE_TO_KCAL
    best = min(valid, key=lambda p: p["energy_Eh"])
    planar_syn = min(valid, key=lambda p: p["dihedral_deg"])
    planar_anti = max(valid, key=lambda p: p["dihedral_deg"])
    result.add("scan_min_dihedral_deg", best["dihedral_deg"], "°", source_file=log.name)
    result.add("scan_barrier_kcal_mol", max(p["rel_kcal_mol"] for p in valid), "kcal/mol", source_file=log.name,
               derived_from="maior energia relativa da varredura")
    result.add("scan_syn_minus_anti_kcal_mol", (planar_syn["energy_Eh"] - planar_anti["energy_Eh"]) * HARTREE_TO_KCAL,
               "kcal/mol", source_file=log.name, derived_from="E(menor diedro) − E(maior diedro)")
    result.metadata.update(profile=sorted(valid, key=lambda p: p["dihedral_deg"]), bond_type=meta.get("bond_type"), atoms=atoms,
                           preferred="anti" if best["dihedral_deg"] > 90 else "syn")
    _branch_and_average(result, valid, branch, temperature_K, log.name)
    lo, hi = min(p["dihedral_deg"] for p in valid), max(p["dihedral_deg"] for p in valid)
    if hi - lo < 120:
        result.warnings.append(f"A varredura cobriu só {lo:.0f}°–{hi:.0f}°: confira a restrição no scan.out.")
    return result


def _branch_and_average(result: ParseResult, valid: list[dict], branch: dict, temperature_K: float, source: str) -> None:
    """Pontos que trocaram de ramo (aviso) e a média térmica, só com todos no ramo da referência."""
    if branch["conferido"]:
        switched = [p for p in valid if p.get("troca_de_ramo")]
        branch["pontos_com_troca"] = [p["ponto"] for p in switched]
        if switched:
            limit = (f" ou andou mais de {branch['limiar_graus']:g}°" if branch["limiar_graus"] > 0 else "")
            where = ", ".join(f"{p['ponto']} (|φ| = {p['dihedral_deg']:.0f}°)" for p in switched[:8])
            result.warnings.append(
                f"Troca de ramo na varredura: nos pontos {where}{', …' if len(switched) > 8 else ''} outra torção do "
                f"esqueleto passou para o outro lado do plano{limit} em relação à partida. O perfil mistura ramos; "
                "refaça esses pontos partindo da geometria de referência (polycalc estudo partida-da-referencia).")
    result.metadata["branch_check"] = branch
    points = [{"ponto": p["ponto"], "abs_dihedral_deg": p["dihedral_deg"], "rel_kcal_mol": p["rel_kcal_mol"],
               "troca_de_ramo": p.get("troca_de_ramo") if branch["conferido"] else None} for p in valid]
    average = SB.thermal_average(points, float(temperature_K))
    result.metadata["thermal_average"] = average
    if average["valor"] is not None:
        result.add("scan_boltzmann_mean_abs_dihedral_deg", average["valor"], "°", source_file=source,
                   derived_from=f"média de Boltzmann de |φ| sobre os pontos da varredura a {float(temperature_K):g} K "
                                "(todos no mesmo ramo)")
