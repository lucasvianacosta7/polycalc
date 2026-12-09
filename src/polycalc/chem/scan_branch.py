"""Troca de ramo numa varredura relaxada do diedro entre as unidades.

Na varredura relaxada, cada ponto fixa o diedro varrido e otimiza o resto da molécula partindo do ponto anterior
(partida encadeada). As outras torções do esqueleto (entre anéis, ``torsions.inter_ring_torsions``) podem trocar de
ramo no caminho: passar para o outro lado do plano ou andar muito em relação à geometria de referência (a partida da
varredura). Um perfil com pontos em ramos diferentes mistura duas superfícies; a partida encadeada também cria
histerese (ida e volta dão curvas diferentes).

- Por ponto: as outras torções do esqueleto (os mesmos quatro átomos da referência), φ na referência, φ no ponto e a
  variação Δ em (-180, 180].
- Troca de sinal: φ e o φ da referência em lados opostos do plano, os dois mais longe do plano (syn ou anti) que a
  faixa plana. Perto do plano, -179° e 179° são a mesma torção e não contam.
- Limiar: |Δ| acima de ``threshold_deg`` também é troca de ramo (0 desliga: só a troca de sinal vale).
- Segunda partida: para os pontos escolhidos, a geometria de referência com só o diedro varrido girado até o ângulo
  do ponto (``torsions.rotated_xyz``), com a restrição do diedro para a otimização.
- Média térmica (Boltzmann sobre os pontos da grade): só quando todos os pontos estão no ramo da referência; senão, a
  saída leva o rótulo e não dá um número.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from . import torsions as T

R_KCAL_MOL_K = 1.98720425864083e-3  # constante dos gases em kcal/(mol·K)
ONE_BRANCH = "um ramo"
MIXED = "ramos misturados"
UNCHECKED = "ramo não conferido"


@dataclass(frozen=True)
class BranchCheck:
    threshold_deg: float = 0.0   # |Δ| acima disso é troca de ramo; 0 = desligado (só a troca de sinal)
    sign_band_deg: float = 5.0   # φ a até isso do plano (syn ou anti) não tem lado: não conta como troca de sinal


def other_skeleton_torsions(reference: T.Geometry, scanned: Sequence[int]) -> list[tuple[int, int, int, int]]:
    """Torções do esqueleto da referência (base 0), menos a da ligação varrida."""
    bond = {int(scanned[1]), int(scanned[2])}
    out = []
    for t in T.inter_ring_torsions(reference):
        a, b, c, d = (int(i) for i in t["atomos"])
        if t["parte"] == "esqueleto" and {b, c} != bond:
            out.append((a, b, c, d))
    return out


def side_of_plane(phi: float, band: float) -> int:
    """+1 ou -1 conforme o lado do plano; 0 dentro da faixa plana (perto de 0° ou de 180°)."""
    mag = abs(phi)
    if min(mag, 180.0 - mag) <= band:
        return 0
    return 1 if phi > 0 else -1


def point_report(ref_coords: np.ndarray, coords: np.ndarray, torsions: Sequence[tuple[int, int, int, int]],
                 check: BranchCheck) -> dict:
    """As outras torções num ponto, comparadas com a referência. ``troca_de_ramo`` é None se alguma não tem medida."""
    rows: list[dict] = []
    switched: bool | None = False
    for atoms in torsions:
        try:
            ref, phi = T.measure(ref_coords, atoms), T.measure(coords, atoms)
        except T.TorsionError:
            rows.append({"atomos": list(atoms), "phi_ref_graus": None, "phi_graus": None, "delta_graus": None,
                         "troca_de_sinal": None, "alem_do_limiar": None})
            switched = None
            continue
        delta = T._wrap(phi - ref)
        flipped = side_of_plane(ref, check.sign_band_deg) * side_of_plane(phi, check.sign_band_deg) == -1
        far = check.threshold_deg > 0 and abs(delta) > check.threshold_deg
        rows.append({"atomos": list(atoms), "phi_ref_graus": ref, "phi_graus": phi, "delta_graus": delta,
                     "troca_de_sinal": flipped, "alem_do_limiar": far})
        if switched is not None and (flipped or far):
            switched = True
    return {"torcoes": rows, "troca_de_ramo": switched}


def boltzmann_mean(values: Sequence[float], rel_kcal_mol: Sequence[float], temperature_K: float) -> float:
    """Média de Boltzmann sobre os pontos (pesos exp(-ΔE/RT), ΔE relativo ao mínimo em kcal/mol)."""
    if not values or len(values) != len(rel_kcal_mol):
        raise ValueError("valores e energias precisam ter o mesmo tamanho (e ao menos um ponto)")
    if not (math.isfinite(temperature_K) and temperature_K > 0):
        raise ValueError("a temperatura precisa ser positiva")
    rt = R_KCAL_MOL_K * temperature_K
    low = min(rel_kcal_mol)
    weights = [math.exp(-(e - low) / rt) for e in rel_kcal_mol]
    return sum(w * v for w, v in zip(weights, values)) / sum(weights)


def thermal_average(points: Sequence[dict], temperature_K: float) -> dict:
    """``points``: dicts com ``abs_dihedral_deg``, ``rel_kcal_mol`` e ``troca_de_ramo`` (True, False ou None).
    Dá o número só com todos os pontos no ramo da referência; senão, o rótulo e os pontos fora."""
    out_of_branch = [p["ponto"] for p in points if p.get("troca_de_ramo")]
    unchecked = [p["ponto"] for p in points if p.get("troca_de_ramo") is None]
    base = {"temperatura_K": temperature_K, "grandeza": "|φ| do diedro varrido", "valor": None}
    if out_of_branch:
        return {**base, "rotulo": MIXED, "pontos_fora_do_ramo": out_of_branch}
    if unchecked or not points:
        return {**base, "rotulo": UNCHECKED, "pontos_sem_conferencia": unchecked}
    value = boltzmann_mean([p["abs_dihedral_deg"] for p in points], [p["rel_kcal_mol"] for p in points],
                           temperature_K)
    return {**base, "rotulo": ONE_BRANCH, "valor": value}


def restraint_input(atoms: Sequence[int], target_deg: float, force_constant: float) -> str:
    """Bloco $constrain do xtb que fixa o diedro (índices do xtb começam em 1), como o da varredura, sem o $scan."""
    a, b, c, d = (int(i) + 1 for i in atoms)
    return ("$constrain\n"
            f"   force constant={float(force_constant):g}\n"
            f"   dihedral: {a},{b},{c},{d},{float(target_deg):.1f}\n"
            "$end\n")


def reference_start(reference: T.Geometry, scanned: Sequence[int], target_deg: float,
                    title: str) -> tuple[str, list[dict]]:
    """XYZ da referência com só o diedro varrido girado até ``target_deg`` (rígido, conferido no texto gravado)."""
    a, b, c, d = (int(i) for i in scanned)
    return T.rotated_xyz(reference, [T.Request((a, b, c, d), float(target_deg))], title)
