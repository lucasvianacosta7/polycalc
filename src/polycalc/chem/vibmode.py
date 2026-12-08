"""Caráter de um modo normal: quais átomos e grupos dominam o deslocamento.

Lê os modos de duas saídas: ``g98.out`` (que o xtb grava no ``--ohess``) e o bloco ``NORMAL MODES`` de uma saída do
ORCA com ``Freq``. Para cada modo, o peso de um átomo é a fração do deslocamento total que cai nele (soma dos quadrados
dos três componentes, normalizada para somar 1). Os pesos viram um rótulo descritivo:

- **rotação de metila**: metade ou mais do deslocamento nos grupos CH₃ (carbono com três hidrogênios);
- **torção entre anéis**: metade ou mais nos anéis (com os átomos terminais presos a eles), repartida entre dois
  sistemas de anéis ou mais, cada um com pelo menos 15%;
- **outro**: o resto (movimento do esqueleto, deformação de um anel só, cadeia lateral sem CH₃ dominante).

O rótulo só descreve o modo: não aprova nem reprova nada. Quem reprova é o portão de frequências, com o limite do
pacote de padrões. As ligações saem da distância (raios covalentes × 1,2), sem RDKit.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

SYMBOLS = ("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr "
           "Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe").split()
# Raios covalentes (Å), Cordero et al., Dalton Trans. 2008; 1,5 Å para o que não está na tabela.
COVALENT_RADII = {"H": 0.31, "B": 0.84, "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57, "Si": 1.11, "P": 1.07, "S": 1.05,
                  "Cl": 1.02, "Se": 1.20, "Br": 1.20, "I": 1.39}
BOND_FACTOR = 1.2
TERMINAL = {"H", "F", "Cl", "Br", "I"}
DOMINANT = 0.5        # fração do deslocamento que dá nome ao modo
RING_SHARE_MIN = 0.15  # fração mínima de cada sistema de anéis numa torção entre anéis

METHYL = "rotação de metila"
INTER_RING = "torção entre anéis"
OTHER = "outro"


@dataclass
class Mode:
    freq_cm: float
    disp: list[tuple[float, float, float]]   # um vetor por átomo


@dataclass
class Modes:
    symbols: list[str]
    coords: list[tuple[float, float, float]]
    modes: list[Mode]


# --------------------------------------------------------------------------- #
# Leitura
# --------------------------------------------------------------------------- #

def parse_g98(text: str) -> Modes | None:
    """Modos do ``g98.out`` do xtb (só os de frequência diferente de zero; imaginária vem negativa)."""
    lines = text.splitlines()
    symbols: list[str] = []
    coords: list[tuple[float, float, float]] = []
    for i, line in enumerate(lines):
        if "Standard orientation" in line:
            symbols, coords = [], []
            for row in lines[i + 5:]:
                parts = row.split()
                if len(parts) != 6 or not parts[0].isdigit():
                    break
                z = int(parts[1])
                symbols.append(SYMBOLS[z - 1] if 0 < z <= len(SYMBOLS) else "X")
                coords.append((float(parts[3]), float(parts[4]), float(parts[5])))
    n = len(symbols)
    if not n:
        return None
    modes: list[Mode] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("Frequencies --"):
            freqs = [float(x) for x in line.split("--", 1)[1].split()]
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("Atom AN"):
                j += 1
            block = [r.split() for r in lines[j + 1:j + 1 + n]]
            if len(block) < n or any(len(r) < 2 + 3 * len(freqs) for r in block):
                return None
            for k, f in enumerate(freqs):
                disp = [(float(r[2 + 3 * k]), float(r[3 + 3 * k]), float(r[4 + 3 * k])) for r in block]
                modes.append(Mode(f, disp))
            i = j + 1 + n
            continue
        i += 1
    return Modes(symbols, coords, modes)


_ORCA_FREQ = re.compile(r"^\s*(\d+):\s+(-?\d+\.\d+)\s+cm\*\*-1")


def parse_orca(text: str) -> Modes | None:
    """Modos de uma saída do ORCA com ``Freq``: última geometria em Å, ``VIBRATIONAL FREQUENCIES`` e ``NORMAL MODES``."""
    if "NORMAL MODES" not in text or "VIBRATIONAL FREQUENCIES" not in text:
        return None
    lines = text.splitlines()
    symbols: list[str] = []
    coords: list[tuple[float, float, float]] = []
    for i, line in enumerate(lines):
        if line.strip() == "CARTESIAN COORDINATES (ANGSTROEM)":
            symbols, coords = [], []
            for row in lines[i + 2:]:
                parts = row.split()
                if len(parts) != 4:
                    break
                try:
                    coords.append((float(parts[1]), float(parts[2]), float(parts[3])))
                except ValueError:
                    break
                symbols.append(parts[0].rstrip("0123456789"))
    n = len(symbols)
    if not n:
        return None
    start = max(i for i, line in enumerate(lines) if "VIBRATIONAL FREQUENCIES" in line)
    freqs: dict[int, float] = {}
    for line in lines[start:]:
        m = _ORCA_FREQ.match(line)
        if m:
            freqs[int(m.group(1))] = float(m.group(2))
        elif "NORMAL MODES" in line:
            break
    nm = max(i for i, line in enumerate(lines) if line.strip() == "NORMAL MODES")
    columns: dict[int, list[float]] = {}
    current: list[int] = []
    for line in lines[nm + 1:]:
        parts = line.split()
        if not parts:
            continue
        if columns and parts[0].startswith("---"):  # fim do bloco (IR SPECTRUM vem depois)
            break
        if all(p.isdigit() for p in parts):
            current = [int(p) for p in parts]
            continue
        if current and parts[0].isdigit() and len(parts) == len(current) + 1:
            try:
                values = [float(p) for p in parts[1:]]
            except ValueError:
                continue
            for col, value in zip(current, values):
                columns.setdefault(col, []).append(value)
    modes = []
    for idx, f in sorted(freqs.items()):
        vec = columns.get(idx)
        if abs(f) < 1e-6 or not vec or len(vec) != 3 * n:
            continue
        modes.append(Mode(f, [(vec[3 * a], vec[3 * a + 1], vec[3 * a + 2]) for a in range(n)]))
    return Modes(symbols, coords, modes)


# --------------------------------------------------------------------------- #
# Grafo e grupos
# --------------------------------------------------------------------------- #

def bonds(symbols: list[str], coords: list[tuple[float, float, float]]) -> list[set[int]]:
    n = len(symbols)
    adj: list[set[int]] = [set() for _ in range(n)]
    for a in range(n):
        ra = COVALENT_RADII.get(symbols[a], 1.5)
        for b in range(a + 1, n):
            limit = BOND_FACTOR * (ra + COVALENT_RADII.get(symbols[b], 1.5))
            if math.dist(coords[a], coords[b]) <= limit:
                adj[a].add(b)
                adj[b].add(a)
    return adj


def _connected_without(adj: list[set[int]], a: int, b: int) -> bool:
    seen, stack = {a}, [a]
    while stack:
        u = stack.pop()
        for v in adj[u]:
            if (u, v) in ((a, b), (b, a)) or v in seen:
                continue
            if v == b:
                return True
            seen.add(v)
            stack.append(v)
    return False


def ring_systems(adj: list[set[int]]) -> list[set[int]]:
    """Sistemas de anéis: componentes ligadas só por ligações que estão num ciclo (anéis fundidos ficam juntos)."""
    ring_adj: dict[int, set[int]] = {}
    for a, near in enumerate(adj):
        for b in near:
            if a < b and _connected_without(adj, a, b):
                ring_adj.setdefault(a, set()).add(b)
                ring_adj.setdefault(b, set()).add(a)
    systems: list[set[int]] = []
    seen: set[int] = set()
    for start in ring_adj:
        if start in seen:
            continue
        comp, stack = {start}, [start]
        while stack:
            for v in ring_adj[stack.pop()]:
                if v not in comp:
                    comp.add(v)
                    stack.append(v)
        seen |= comp
        systems.append(comp)
    return systems


def methyl_groups(symbols: list[str], adj: list[set[int]]) -> list[tuple[int, ...]]:
    out = []
    for a, sym in enumerate(symbols):
        hs = sorted(b for b in adj[a] if symbols[b] == "H")
        if sym == "C" and len(hs) == 3 and len(adj[a]) == 4:
            out.append((a, *hs))
    return out


# --------------------------------------------------------------------------- #
# Caráter
# --------------------------------------------------------------------------- #

def weights(disp: list[tuple[float, float, float]]) -> list[float]:
    """Peso de cada átomo no modo: |deslocamento|² normalizado. Usa o deslocamento cartesiano das saídas (o g98.out e o
    NORMAL MODES do ORCA), não o ponderado pela massa: o H de uma metila pesa pelo quanto se move, não pela massa."""
    sq = [dx * dx + dy * dy + dz * dz for dx, dy, dz in disp]
    total = sum(sq)
    return [w / total for w in sq] if total > 0 else [0.0] * len(sq)


def character(symbols: list[str], coords: list[tuple[float, float, float]], disp: list[tuple[float, float, float]]) -> dict:
    """Rótulo, frações por grupo e os átomos que mais se movem (índices a partir de 1, como nas saídas)."""
    w = weights(disp)
    adj = bonds(symbols, coords)
    methyls = methyl_groups(symbols, adj)
    methyl_w = [sum(w[i] for i in g) for g in methyls]
    systems = []
    for ring in ring_systems(adj):
        members = set(ring)
        members |= {b for a in ring for b in adj[a] if symbols[b] in TERMINAL and len(adj[b]) == 1}
        systems.append(members)
    ring_w = sorted((sum(w[i] for i in s) for s in systems), reverse=True)
    methyl_frac, ring_frac = sum(methyl_w), sum(ring_w)
    if methyl_frac >= DOMINANT:
        label = METHYL
    elif ring_frac >= DOMINANT and len(ring_w) >= 2 and ring_w[1] >= RING_SHARE_MIN:
        label = INTER_RING
    else:
        label = OTHER
    top = sorted(range(len(w)), key=lambda i: -w[i])[:5]
    out: dict = {
        "character": label, "methyl_fraction": round(methyl_frac, 3), "ring_fraction": round(ring_frac, 3),
        "ring_systems": len(systems),
        "top_atoms": [{"atom": i + 1, "element": symbols[i], "weight": round(w[i], 3)} for i in top if w[i] > 0],
    }
    if label == METHYL and methyls:
        best = max(range(len(methyls)), key=lambda k: methyl_w[k])
        out["main_group"] = {"carbon": methyls[best][0] + 1, "weight": round(methyl_w[best], 3)}
    return out


def describe(found: Modes | None, below_cm: float) -> list[dict]:
    """Caráter de cada modo com frequência abaixo de ``below_cm`` (negativa = imaginária), do maior módulo ao menor."""
    if found is None:
        return []
    picked = sorted((m for m in found.modes if m.freq_cm < below_cm), key=lambda m: m.freq_cm)
    return [{"freq_cm": round(m.freq_cm, 2), **character(found.symbols, found.coords, m.disp)} for m in picked]


def num(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


def summary(item: dict) -> str:
    """Frase curta de um modo, para a falha do portão: ``-45,1 cm⁻¹: rotação de metila (78% no CH₃ do átomo 12)``."""
    head = f"{num(item['freq_cm'])} cm⁻¹: {item['character']}"
    if item["character"] == METHYL and item.get("main_group"):
        g = item["main_group"]
        return f"{head} ({round(100 * g['weight'])}% no CH₃ do átomo {g['carbon']})"
    if item["character"] == INTER_RING:
        return f"{head} ({round(100 * item['ring_fraction'])}% nos anéis)"
    atoms = ", ".join(f"{a['element']}{a['atom']}" for a in item.get("top_atoms", [])[:3])
    return f"{head} (mais deslocados: {atoms})" if atoms else head
