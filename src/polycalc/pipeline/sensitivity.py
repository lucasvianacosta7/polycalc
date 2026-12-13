"""Teste de sensibilidade à partida da otimização xTB (pedido 0320, item 7; opção ``sensitivity_shift_deg``).

Uma otimização local termina no mínimo da bacia em que começou. Para saber se a geometria aceita depende da partida,
a etapa reotimiza duas cópias dela: uma com todas as torções entre anéis do esqueleto deslocadas do mesmo ângulo e um
controle sem deslocamento, na mesma máquina e versão. O controle separa o efeito da partida do ruído numérico
(critério de convergência, máquina). O relatório compara as duas no fim:

- estrutura: desvio médio e máximo, em graus, entre os diedros do esqueleto das duas geometrias finais;
- propriedades: energia (kcal/mol) e gap HOMO-LUMO (eV) da deslocada menos os do controle.

As torções saem da geometria de partida no build (``inputs.SENS_TORSIONS``): a ordem dos átomos é a mesma na geometria
aceita. O deslocamento é feito no nó de cálculo (``inputs.SHIFT_TORSIONS_PY``).
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from ..chem import torsions as T
from ..constants import HARTREE_TO_KCAL_MOL as EH_TO_KCAL_MOL
from ..files import is_within
from . import inputs

MAX_READ_BYTES = 20 * 1024 * 1024
_ENERGY = re.compile(r"TOTAL ENERGY\s+([-+]?\d*\.\d+)\s+Eh")
_GAP = re.compile(r"HOMO-LUMO GAP\s+([-+]?\d*\.\d+)\s+eV")
_LINE = re.compile(r"\s*(\d+) (\d+) (\d+) (\d+) :((?: \d+)+)\s*")
# Pedido 0320, item 8: o arquivo declara a base dos índices na 1ª linha (lido com a outra base, os diedros saem errados)
HEADER = "# indices base 0 (primeiro atomo = 0); a b c d : atomos que giram com c"


def torsion_lines(xyz: str) -> str:
    """Torções entre anéis do esqueleto e os átomos que giram com cada uma (o lado do 2º átomo central), base 0.

    Vazio quando não há torção entre anéis ou a geometria não serve (a etapa então não roda o teste)."""
    try:
        geo = T.read_xyz(xyz.encode())
        rows = T.inter_ring_torsions(geo)
    except T.TorsionError:
        return ""
    out = []
    for row in rows:
        a, b, c, d = row["atomos"]
        moving = T.side(geo.adj, c, (b, c))
        if b in moving:  # ligação dentro de um ciclo: girar um lado arrastaria o outro
            return ""
        out.append(f"{a} {b} {c} {d} :" + "".join(f" {i}" for i in sorted(moving)) + "\n")
    return HEADER + "\n" + "".join(out) if out else ""


def _read(root: Path, path: Path) -> bytes | None:
    # Só dentro do pacote, sem atalho e com teto: o que se lê é a saída da própria etapa
    try:
        if path.is_symlink() or not is_within(root, path) or not path.is_file() or path.stat().st_size > MAX_READ_BYTES:
            return None
        return path.read_bytes()
    except OSError:
        return None


def _last(pattern: re.Pattern[str], text: str) -> float | None:
    found = pattern.findall(text)
    if not found:
        return None
    value = float(found[-1])
    return value if math.isfinite(value) else None


def _finite(value: float) -> float | None:
    """Censor (#98 r1): diferença de dois números finitos pode estourar; ``inf`` não vai para os metadados (JSON)."""
    return value if math.isfinite(value) else None


def _end(root: Path, folder: Path) -> dict:
    """Fim de uma das duas reotimizações: convergiu, energia, gap e geometria final (ou None)."""
    out_raw = _read(root, folder / "xtb.out")
    text = out_raw.decode("utf-8", errors="replace") if out_raw else ""
    converged = "GEOMETRY OPTIMIZATION CONVERGED" in text and not (folder / "NOT_CONVERGED").exists()
    geo = None
    raw = _read(root, folder / "xtbopt.xyz")
    if raw and converged:
        try:
            geo = T.read_xyz(raw)
        except T.TorsionError:
            geo = None
    return {"converged": converged and geo is not None, "energy": _last(_ENERGY, text), "gap": _last(_GAP, text),
            "geo": geo}


def summarize(root: Path, folder: Path, params: dict) -> dict | None:
    """Relatório do teste (None quando a opção está desligada ou a etapa não o preparou)."""
    shift = inputs.sensitivity_shift(params)
    raw = _read(root, folder / inputs.SENS_TORSIONS)
    if not shift or not raw:
        return None
    lines = raw.decode("ascii", errors="replace").splitlines()
    if not lines or lines[0] != HEADER:
        return {"state": "incomplete", "shift_deg": shift, "note": "lista de torções sem a base dos índices"}
    rows = []
    for line in lines[1:]:
        match = _LINE.fullmatch(line)
        if not match:
            return {"state": "incomplete", "shift_deg": shift, "note": "lista de torções ilegível"}
        rows.append(tuple(int(match.group(i)) for i in range(1, 5)))
    if not rows:  # Censor (#98 r1): só o cabeçalho (pacote editado); o run.sh normal não roda o teste sem torção
        return {"state": "incomplete", "shift_deg": shift, "note": "lista de torções vazia"}
    base = {"state": "incomplete", "shift_deg": shift, "n_torsions": len(rows)}
    sens = folder / inputs.SENS_DIR
    if not sens.is_dir() or sens.is_symlink():
        return {**base, "note": "o teste não rodou (no run.ps1 do Windows ele não existe; no run.sh, veja o xtb.err "
                                "da etapa)"}
    control, shifted = _end(root, sens / "control"), _end(root, sens / "shifted")
    base["control_converged"], base["shifted_converged"] = control["converged"], shifted["converged"]
    if not control["converged"] or not shifted["converged"]:
        # Venustas (#98 r1): frase sem dois-pontos duplo na tela ("Não concluído: a deslocada não convergiu.").
        which = " e a ".join(n for n, e in (("controle", control), ("deslocada", shifted)) if not e["converged"])
        verb = "não convergiram" if " e a " in which else "não convergiu"
        return {**base, "note": f"{'o' if which.startswith('controle') else 'a'} {which} {verb}"}
    gc, gs = control["geo"], shifted["geo"]
    n = len(gc.symbols)
    if gs.symbols != gc.symbols or any(max(r) >= n for r in rows):
        return {**base, "note": "as duas geometrias finais não têm os mesmos átomos"}
    if T.bond_set(gs.adj) != T.bond_set(gc.adj):  # átomos que encostaram na rotação: outra molécula, não outra partida
        return {**base, "note": "a deslocada terminou com ligações diferentes das do controle; diminua o deslocamento"}
    try:
        dev = [abs(T.wrap(T.measure(gs.coords, r) - T.measure(gc.coords, r))) for r in rows]
    except T.TorsionError:
        return {**base, "note": "diedro sem medida numa das geometrias finais"}
    de = _finite((shifted["energy"] - control["energy"]) * EH_TO_KCAL_MOL) \
        if None not in (shifted["energy"], control["energy"]) else None
    dg = _finite(shifted["gap"] - control["gap"]) if None not in (shifted["gap"], control["gap"]) else None
    return {**base, "state": "ok",
            "dihedral_mean_abs_deg": round(sum(dev) / len(dev), 2), "dihedral_max_abs_deg": round(max(dev), 2),
            "delta_energy_kcal_mol": None if de is None else round(de, 3),
            "delta_gap_eV": None if dg is None else round(dg, 4)}
