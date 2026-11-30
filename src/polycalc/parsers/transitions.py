"""Contribuições orbitais de cada estado excitado (E23): TD-DFT do ORCA e sTDA (std2).

ORCA (bloco "EXCITED STATES (SINGLETS)"):
    STATE  1:  E=   0.040476 au      1.101 eV ...
        69a ->  70a  :     0.455336 (c=  0.67478606)      ← peso já ao quadrado
O HOMO é o último orbital ocupado da tabela ORBITAL ENERGIES.

sTDA (tabela "state    eV      nm       fL ..."):
    1    0.141  8814.6     0.0040    38.3489     0.86( 109-> 110)  0.39( 108-> 110)
Os números antes dos parênteses são amplitudes (peso = amplitude²); a numeração é a dos MOs ativos, e o HOMO é o
último ocupado ativo ("oMOs in TDA").
"""

from __future__ import annotations

import re

ORCA_STATE = re.compile(r"^STATE\s+(\d+):\s+E=\s*\S+\s+au\s+(-?[\d.]+)\s+eV")
ORCA_PAIR = re.compile(r"^\s*(\d+)([ab])\s*->\s*(\d+)([ab])\s*:\s*([\d.]+)")
STDA_HOMO = re.compile(r"oMOs in TDA:\s*(\d+)")
STDA_ROW = re.compile(r"^\s*(\d+)\s+(-?[\d.]+)\s+([\d.]+)\s+([\d.]+)\s+(-?[\d.]+)\s+(.*)$")
STDA_PAIR = re.compile(r"(-?[\d.]+)\(\s*(\d+)\s*->\s*(\d+)\)")


def orbital_label(index: int, homo: int) -> str:
    """Índice do orbital → HOMO, HOMO−1, LUMO, LUMO+1… (LUMO = HOMO + 1)."""
    if index <= homo:
        return "HOMO" if index == homo else f"HOMO−{homo - index}"
    return "LUMO" if index == homo + 1 else f"LUMO+{index - homo - 1}"


def _orca_homo(text: str) -> int | None:
    from .orca import extract_orbital_tables

    tables = extract_orbital_tables(text)
    if not tables:
        return None
    occupied = [no for no, occ, _e in tables[-1] if occ > 0.5]
    return max(occupied) if occupied else None


def orca_transitions(text: str) -> dict:
    homo = _orca_homo(text)
    start = text.find("EXCITED STATES")
    states: dict[int, dict] = {}
    if start < 0:
        return {"homo": homo, "states": states}
    current = None
    for line in text[start:].splitlines()[1:]:
        if "EXCITED STATES" in line or "ABSORPTION SPECTRUM" in line:
            break  # o bloco seguinte (tripletos, espectro) não entra
        m = ORCA_STATE.match(line)
        if m:
            current = int(m.group(1))
            states[current] = {"energy_eV": float(m.group(2)), "pairs": []}
            continue
        p = ORCA_PAIR.match(line)
        if p and current is not None:
            states[current]["pairs"].append((int(p.group(1)), int(p.group(3)), float(p.group(5))))
    return {"homo": homo, "states": states}


def stda_transitions(text: str) -> dict:
    m = STDA_HOMO.search(text)
    homo = int(m.group(1)) if m else None
    states: dict[int, dict] = {}
    start = text.find("state    eV      nm")
    if start < 0:
        return {"homo": homo, "states": states}
    for line in text[start:].splitlines()[1:]:
        row = STDA_ROW.match(line)
        if not row:
            if states:
                break
            continue
        pairs = [(int(i), int(j), float(a) ** 2) for a, i, j in STDA_PAIR.findall(row.group(6))]
        states[int(row.group(1))] = {"energy_eV": float(row.group(2)), "wavelength_nm": float(row.group(3)),
                                     "f": float(row.group(4)), "pairs": pairs}
    return {"homo": homo, "states": states}


def labelled(parsed: dict) -> list[dict]:
    """Estados com cada par já nomeado (HOMO→LUMO…), do maior peso para o menor."""
    homo = parsed["homo"]
    out = []
    for n, st in sorted(parsed["states"].items()):
        pairs = sorted(st["pairs"], key=lambda p: -p[2])
        out.append({"state": n, "energy_eV": st["energy_eV"], "wavelength_nm": st.get("wavelength_nm"), "f": st.get("f"),
                    "contributions": [{"from": orbital_label(i, homo) if homo else str(i),
                                       "to": orbital_label(j, homo) if homo else str(j),
                                       "from_idx": i, "to_idx": j, "weight": round(w, 4)} for i, j, w in pairs]})
    return out
