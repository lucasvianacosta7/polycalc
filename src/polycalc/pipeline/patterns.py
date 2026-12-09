"""Padrões conformacionais num pacote só (pedido 2012, item 1a).

Com o diedro entre unidades ``anti+syn`` (construção por unidades), cada oligômero com N ≥ 2 vira duas pastas,
``<nome>_N<n>_anti`` e ``<nome>_N<n>_syn``: geometria de partida, entradas, execução, cálculo importado e linha do
``manifesto_calculos.csv`` próprios. N = 1 não tem ligação entre unidades e fica numa pasta só, sem padrão.

Nenhum padrão pedido pode sair sem tarefa: sem N ≥ 2 a configuração é recusada, e um padrão cuja geometria de partida
falhou em todos os N trava o pacote antes de gravar qualquer arquivo.

No manifesto, as torções entre anéis do esqueleto (``chem.torsions``) saem com sinal, átomos na base 1: na geometria
de partida (``00_ff/geom.xyz``) e, nas mesmas quatro posições, depois de cada otimização (xTB e DFT).
"""

from __future__ import annotations

import re
from typing import Iterable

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
    na construção por unidades; vazio sem construção por unidades ou em N = 1 de um pacote com os dois."""
    if requested(config):
        return dir_pattern(mol_dir, config)
    enabled, prm = _ff(config)
    return (prm.get("dihedral") or "none") if enabled and prm.get("builder") == "units" else None


def without_tasks(dirs: Iterable[str], built: Iterable[str], config: dict) -> list[str]:
    """Padrões pedidos sem nenhuma pasta com geometria de partida (``built``: as pastas que deram certo)."""
    patterns = requested(config)
    ok = {dir_pattern(d, config) for d in built}
    present = {dir_pattern(d, config) for d in dirs}
    return [p for p in patterns if p not in ok or p not in present]


def signed_torsions(start: bytes, final: bytes | None = None) -> str | None:
    """Torções entre anéis do esqueleto da geometria de partida, ``a-b-c-d:φ`` (base 1, φ com sinal, duas casas),
    separadas por ``;``. Com ``final``, as mesmas quatro posições medidas nela. ``None`` se alguma geometria não puder
    ser lida, se as duas não tiverem os mesmos elementos na mesma ordem, ou sem torção entre anéis."""
    from ..chem import torsions as T

    try:
        ref = T.read_xyz(start)
        geo = T.read_xyz(final) if final is not None else ref
        if list(geo.symbols) != list(ref.symbols):
            return None
        parts = []
        for t in T.inter_ring_torsions(ref):
            if t["parte"] != "esqueleto":
                continue
            atoms = tuple(int(i) for i in t["atomos"])
            parts.append(f"{T.label(atoms, 1)}:{_signed(T.measure(geo.coords, atoms))}")
    except T.TorsionError:
        return None
    return ";".join(parts) or None


def _signed(phi: float) -> str:
    from ..chem.torsions import fmt_deg

    text = fmt_deg(phi)
    return text if text.startswith("-") or text == "0.00" else f"+{text}"
