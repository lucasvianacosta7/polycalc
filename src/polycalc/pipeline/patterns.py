"""Padrões conformacionais num pacote só (pedido 2012, item 1a).

Com o diedro entre unidades ``anti+syn`` (construção por unidades), cada oligômero com N ≥ 2 vira duas pastas,
``<nome>_N<n>_anti`` e ``<nome>_N<n>_syn``: geometria de partida, entradas, execução, cálculo importado e linha do
``manifesto_calculos.csv`` próprios. N = 1 não tem ligação entre unidades e fica numa pasta só, sem padrão.

Nenhum padrão pedido pode sair sem tarefa: sem N ≥ 2 a configuração é recusada, e um padrão cuja geometria de partida
falhou em todos os N trava o pacote antes de gravar qualquer arquivo.

Com ``rotate_second`` na pré-otimização, a geometria syn não é construída do zero: é a anti do mesmo N com cada diedro
entre unidades girado, e nada mais (``geometry.rotate_between_units``).

No manifesto, as torções entre anéis do esqueleto (``chem.torsions``) saem com sinal, átomos na base 1: na geometria
de partida (``00_ff/geom.xyz``) e, nas mesmas quatro posições, depois de cada otimização (xTB e DFT).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Iterable, NamedTuple

if TYPE_CHECKING:
    from ..chem.torsions import Geometry

BOTH = "anti+syn"
PATTERNS = ("anti", "syn")
_DIR_PATTERN = re.compile(r"_N\d+_(anti|syn)\Z")


def _ff(config: dict) -> tuple[bool, dict]:
    ff = ((config or {}).get("stages") or {}).get("ff") or {}
    return bool(ff.get("enabled")), ff.get("params") or {}


def requested(config: dict) -> tuple[str, ...]:
    """Os padrões do pacote, quando ele pede os dois; ``()`` num pacote de um padrão só."""
    enabled, prm = _ff(config)
    return PATTERNS if enabled and prm.get("builder") == "units" and prm.get("dihedral") == BOTH else ()


def rotated_from(pattern: str | None, config: dict) -> str | None:
    """Padrão cuja geometria é girada para dar a deste (``rotate_second``: só o diedro entre unidades muda); ``None``
    quando este padrão é construído do zero."""
    first, *others = requested(config) or (None,)
    return first if pattern in others and _ff(config)[1].get("rotate_second") is True else None


def molecule_dirs(base: str, oligomers: Iterable[tuple[int, str]], patterns: tuple[str, ...]) -> dict[str, str]:
    """Pasta → uid do oligômero. Com padrões, uma pasta por padrão para cada N ≥ 2 (o mesmo oligômero nas duas)."""
    out: dict[str, str] = {}
    for n, uid in oligomers:
        if patterns and n >= 2:
            out.update({f"{base}_N{n}_{p}": uid for p in patterns})
        else:
            out[f"{base}_N{n}"] = uid
    return out


def dir_pattern(mol_dir: str, config: dict) -> str | None:
    """Padrão da pasta num pacote com os dois (o sufixo); ``None`` em N = 1 ou num pacote de um padrão só."""
    if not requested(config):
        return None
    m = _DIR_PATTERN.search(mol_dir)
    return m.group(1) if m else None


def pattern_label(mol_dir: str, config: dict) -> str | None:
    """O que vai na coluna ``padrao_conformacional``: o padrão da pasta; num pacote de um padrão só, o diedro pedido
    na construção por unidades (``anti``, ``syn`` ou ``tabela``); vazio sem diedro pedido (``none``), sem construção
    por unidades ou em N = 1 de um pacote com os dois."""
    if requested(config):
        return dir_pattern(mol_dir, config)
    enabled, prm = _ff(config)
    dihedral = prm.get("dihedral")
    return dihedral if enabled and prm.get("builder") == "units" and dihedral and dihedral != "none" else None


def without_tasks(built: Iterable[str], config: dict) -> list[str]:
    """Padrões pedidos sem nenhuma pasta com geometria de partida (``built``: as pastas que deram certo)."""
    ok = {dir_pattern(d, config) for d in built}
    return [p for p in requested(config) if p not in ok]


class Reference(NamedTuple):
    """Geometria de partida lida uma vez e as quatro posições de cada torção entre anéis do esqueleto (base 0)."""

    geometry: Geometry
    torsions: tuple[tuple[int, int, int, int], ...]


def reference(start: bytes) -> Reference | None:
    """A partida de uma pasta, para medir as torções nela e em cada geometria otimizada sem relê-la; ``None`` se não
    puder ser lida ou sem torção entre anéis do esqueleto."""
    from ..chem import torsions as T

    try:
        geo = T.read_xyz(start)
        atoms = tuple((int(a), int(b), int(c), int(d)) for t in T.inter_ring_torsions(geo)
                      if t["parte"] == "esqueleto" for a, b, c, d in [t["atomos"]])
    except T.TorsionError:
        return None
    return Reference(geo, atoms) if atoms else None


def signed_torsions(start: bytes | Reference, final: bytes | None = None) -> str | None:
    """Torções entre anéis do esqueleto da geometria de partida, ``a-b-c-d:φ`` (base 1, φ com sinal, duas casas),
    separadas por ``;``. Com ``final``, as mesmas quatro posições medidas nela. ``None`` se alguma geometria não puder
    ser lida, se as duas não tiverem os mesmos elementos na mesma ordem, ou sem torção entre anéis."""
    from ..chem import torsions as T

    ref = reference(start) if isinstance(start, bytes) else start
    if ref is None:
        return None
    try:
        geo = T.read_xyz(final) if final is not None else ref.geometry
        if list(geo.symbols) != list(ref.geometry.symbols):
            return None
        return ";".join(f"{T.label(atoms, 1)}:{_signed(T.measure(geo.coords, atoms))}" for atoms in ref.torsions)
    except T.TorsionError:
        return None


def _signed(phi: float) -> str:
    from ..chem.torsions import fmt_deg

    text = fmt_deg(phi)
    return text if text.startswith("-") or text == "0.00" else f"+{text}"
