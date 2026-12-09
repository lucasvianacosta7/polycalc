"""Comparação entre dois padrões conformacionais do mesmo oligômero (pedido 2012, item 1b).

Dois padrões (por exemplo, todas as junções anti × uma junção syn) servem para medir o custo de **uma** torção: a
escolhida. Se outra torção do esqueleto também mudou entre os dois, a diferença de energia mistura as duas. Aqui as
torções entre anéis do esqueleto (``torsions.inter_ring_torsions``) das duas geometrias são comparadas uma a uma. Uma
torção **mudou** quando:

- a diferença circular Δφ (dobrada para (-180°, 180°]) passa do limiar; +178° → -178° dá Δφ = 4°, a mesma geometria;
- ou φ trocou de lado do plano com os dois valores fora da faixa plana (perto de 0° ou de ±180°, o sinal não conta;
  mesma regra da troca de ramo, ``scan_branch``).

A troca de quadrante (syn, |φ| < 90°, num e anti no outro, os dois fora da faixa em torno de 90°) sai só como
informação. Com a torção escolhida informada, qualquer outra que mude gera aviso; sem ela, o aviso sai quando mais de
uma muda. As duas geometrias precisam ser o mesmo oligômero na mesma numeração, com a mesma lista de torções.

Limiar e faixa vêm do pacote de padrões local (``torsion_patterns`` no ``presets.json``, fora do git) ou dos padrões
genéricos de :data:`polycalc.presets.TORSION_PATTERNS_NEUTRAL`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ..presets import TORSION_PATTERNS_NEUTRAL
from . import torsions as T
from .scan_branch import side_of_plane

DEFAULT_THRESHOLD_DEG = TORSION_PATTERNS_NEUTRAL["threshold_deg"]
DEFAULT_BAND_DEG = TORSION_PATTERNS_NEUTRAL["band_deg"]
# Folga na comparação com o limiar: o diedro medido carrega ruído de ponto flutuante (~1e-9°), e um Δφ igual ao
# limiar não pode virar mudança por arredondamento.
TOLERANCE_DEG = 1e-6


@dataclass(frozen=True)
class PatternCheck:
    threshold_deg: float = DEFAULT_THRESHOLD_DEG   # |Δφ| acima disso: a torção mudou
    band_deg: float = DEFAULT_BAND_DEG   # φ a até isso do plano (ou de 90°) não tem lado (ou quadrante)
    chosen: tuple[int, int, int, int] | None = None   # torção escolhida (base 0); None = não informada


def quadrant_of(phi: float, band: float) -> str | None:
    """``syn`` ou ``anti``; ``None`` a até ``band`` graus de 90° (sem quadrante definido)."""
    mag = abs(phi)
    if abs(mag - 90.0) <= band:
        return None
    return "anti" if mag > 90.0 else "syn"


def above_threshold(delta: float, threshold: float) -> bool:
    """``|Δφ|`` acima do limiar (estrito, com a folga ``TOLERANCE_DEG``): Δφ igual ao limiar não conta."""
    return abs(delta) > threshold + TOLERANCE_DEG


def _bond(t: Sequence[int]) -> tuple[int, int]:
    b, c = int(t[1]), int(t[2])
    return (b, c) if b < c else (c, b)


def _skeleton(geo: T.Geometry) -> list[tuple[int, int, int, int]]:
    out = []
    for t in T.inter_ring_torsions(geo):
        if t["parte"] == "esqueleto":
            a, b, c, d = (int(i) for i in t["atomos"])
            out.append((a, b, c, d))
    return out


def compare(reference: T.Geometry, other: T.Geometry, check: PatternCheck = PatternCheck(), base: int = 0) -> dict:
    """Compara as torções do esqueleto de ``other`` com as de ``reference``.

    Devolve ``torcoes`` (uma linha por torção: átomos, φ nas duas, Δφ, troca de sinal, troca de quadrante, se é a
    escolhida e se mudou), ``mudaram`` (as que mudaram, sem a escolhida), ``escolhida_mudou`` (``None`` sem escolhida)
    e ``aviso`` (True quando o par não mede uma torção só: outra mudou, ou a escolhida não mudou). ``T.TorsionError`` se
    as duas não forem o mesmo oligômero na mesma numeração com as mesmas torções, ou se a escolhida não for uma torção
    do esqueleto; ``base`` só muda os índices escritos nessas mensagens. A escolhida é reconhecida pela ligação
    central (b-c)."""
    if list(reference.symbols) != list(other.symbols):
        raise T.TorsionError("As duas geometrias não são o mesmo oligômero na mesma numeração (elementos diferentes "
                             "ou em outra ordem).")
    torsions, theirs = _skeleton(reference), _skeleton(other)
    if [_bond(t) for t in torsions] != [_bond(t) for t in theirs]:
        mine, other_bonds = {_bond(t) for t in torsions}, {_bond(t) for t in theirs}
        only = sorted(mine ^ other_bonds)
        detail = (f"ligações só numa delas: {', '.join(f'{b + base}-{c + base}' for b, c in only)}" if only
                  else "as mesmas ligações em outra ordem no esqueleto")
        raise T.TorsionError(f"As duas geometrias não têm a mesma lista de torções entre anéis ({len(torsions)} × "
                             f"{len(theirs)}; {detail}). Alguma ligação se formou ou se rompeu pela distância; "
                             "confira as duas antes de comparar.")
    if check.chosen is not None and not any(_bond(check.chosen) == _bond(t) for t in torsions):
        raise T.TorsionError(f"A torção escolhida ({T.label(check.chosen, base)}) não é uma torção entre anéis do "
                             "esqueleto da referência.")
    rows: list[dict] = []
    for atoms in torsions:
        ref, phi = T.measure(reference.coords, atoms), T.measure(other.coords, atoms)
        delta = T._wrap(phi - ref)
        flipped = side_of_plane(ref, check.band_deg) * side_of_plane(phi, check.band_deg) == -1
        q_ref, q_phi = quadrant_of(ref, check.band_deg), quadrant_of(phi, check.band_deg)
        crossed = q_ref is not None and q_phi is not None and q_ref != q_phi
        chosen = check.chosen is not None and _bond(check.chosen) == _bond(atoms)
        above = above_threshold(delta, check.threshold_deg)
        rows.append({"atomos": list(atoms), "phi_ref_graus": ref, "phi_graus": phi, "delta_graus": delta,
                     "acima_do_limiar": above, "troca_de_sinal": flipped,
                     "troca_de_quadrante": crossed, "escolhida": chosen,
                     "mudou": above or flipped})
    changed = [r for r in rows if r["mudou"] and not r["escolhida"]]
    chosen_changed = any(r["mudou"] for r in rows if r["escolhida"]) if check.chosen is not None else None
    warn = bool(changed) or not chosen_changed if check.chosen is not None else len(changed) > 1
    return {"torcoes": rows, "mudaram": changed, "escolhida_mudou": chosen_changed, "aviso": warn}


def warning_text(name_ref: str, name_other: str, result: dict, base: int, chosen_given: bool) -> str | None:
    """Frase do aviso (``None`` sem aviso), com as torções que mudaram na base pedida."""
    if not result["aviso"]:
        return None
    parts = []
    for r in result["mudaram"]:
        what = [w for w, on in (("troca de sinal", r["troca_de_sinal"]), ("troca de quadrante",
                                                                            r["troca_de_quadrante"])) if on]
        extra = f", {' e '.join(what)}" if what else ""
        parts.append(f"{T.label(r['atomos'], base)} ({T.fmt_deg(r['phi_ref_graus'])}° → {T.fmt_deg(r['phi_graus'])}°, "
                     f"Δφ = {T.fmt_deg(r['delta_graus'])}°{extra})")
    if chosen_given and not parts:   # nada além dela mudou, mas ela também não: o par não mede torção nenhuma
        return (f"{name_other} × {name_ref}: a torção escolhida não mudou entre os padrões, então o par não mede o "
                "custo dela; refaça a geometria de partida mudando a torção escolhida.")
    listed = "; ".join(parts)
    if chosen_given and result["escolhida_mudou"] is False:   # ela parada e outra mexendo: o par mede a outra
        others = "outra mudou" if len(parts) == 1 else f"outras {len(parts)} mudaram"
        return (f"{name_other} × {name_ref}: a torção escolhida não mudou, e {others}: {listed}. Os dois padrões não "
                "medem o custo da torção escolhida; refaça a geometria de partida mudando só a torção escolhida.")
    lead = ("além da torção escolhida, " + T.plural(len(parts), "outra torção mudou", "outras torções mudaram")
            if chosen_given else "mais de uma torção mudou")
    fix = "mudando só a torção escolhida" if chosen_given else "mudando só uma torção"
    return (f"{name_other} × {name_ref}: {lead}: {listed}. Os dois padrões não medem o custo de uma torção "
            f"só; refaça a geometria de partida {fix}.")
