"""Contribuições orbitais de cada estado excitado (E23): TD-DFT do ORCA e sTDA (std2).

ORCA (bloco "EXCITED STATES (SINGLETS)"):
    STATE  1:  E=   0.040476 au      1.101 eV ...
        69a ->  70a  :     0.455336 (c=  0.67478606)      ← peso já ao quadrado
O HOMO é o último orbital ocupado da tabela ORBITAL ENERGIES. Cálculo irrestrito (pares "a" e "b"): cada spin
tem o seu HOMO, e os rótulos levam α ou β.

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


def _orca_homos(text: str) -> dict[str, int | None]:
    """HOMO de cada conjunto da última tabela: ``{"restrito": n}`` ou ``{"alfa": n, "beta": m}``."""
    from .orca import extract_orbital_sets

    sets = extract_orbital_sets(text)
    if not sets:
        return {"restrito": None}
    out: dict[str, int | None] = {}
    for spin, rows in sets[-1].items():
        occupied = [o.no for o in rows if o.occ > 0.5]
        out[spin] = max(occupied) if occupied else None
    return out


def orca_transitions(text: str) -> dict:
    homos = _orca_homos(text)
    unrestricted = "alfa" in homos
    homo = homos["alfa"] if unrestricted else homos["restrito"]
    start = text.find("EXCITED STATES")
    states: dict[int, dict] = {}
    base: dict = {"homo": homo, "states": states}
    if unrestricted:
        base.update(homo_beta=homos["beta"], unrestricted=True)
    if start < 0:
        return base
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
            spin = p.group(2) if unrestricted else ""  # o spin do orbital de partida
            states[current]["pairs"].append((int(p.group(1)), int(p.group(3)), float(p.group(5)), spin))
    return base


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
    """Estados com cada par já nomeado (HOMO→LUMO…), do maior peso para o menor.

    Irrestrito: cada par é nomeado pelo HOMO do seu spin e o rótulo leva α ou β (``HOMO β → LUMO β``)."""
    out = []
    for n, st in sorted(parsed["states"].items()):
        pairs = sorted(st["pairs"], key=lambda p: -p[2])
        out.append({"state": n, "energy_eV": st["energy_eV"], "wavelength_nm": st.get("wavelength_nm"), "f": st.get("f"),
                    "contributions": [_contribution(parsed, *pair) for pair in pairs]})
    return out


SPIN_SYMBOL = {"a": "α", "b": "β"}


def _contribution(parsed: dict, i: int, j: int, w: float, spin: str = "") -> dict:
    homo = parsed.get("homo_beta") if spin == "b" else parsed["homo"]
    suffix = f" {SPIN_SYMBOL[spin]}" if spin else ""
    # "is None", não "not homo": HOMO 0 (um só orbital ocupado no spin) também é HOMO
    names = (str(i), str(j)) if homo is None else (orbital_label(i, homo), orbital_label(j, homo))
    item = {"from": names[0] + suffix, "to": names[1] + suffix,
            "from_idx": i, "to_idx": j, "weight": round(w, 4)}
    if spin:
        item["spin"] = SPIN_SYMBOL[spin]
    return item


def homo_and_note(parsed: dict) -> dict:
    """Índice do HOMO e a nota da tela. Irrestrito: também o HOMO β, e a nota diz que cada spin tem o seu."""
    note = ("Peso de cada par = contribuição na função de onda do estado (ORCA: já ao quadrado; sTDA: amplitude²). "
            "Rótulos relativos ao HOMO do cálculo.")
    if not parsed.get("unrestricted"):
        return {"homo_index": parsed["homo"], "note": note}
    return {"homo_index": parsed["homo"], "homo_index_beta": parsed.get("homo_beta"),
            "note": note.replace("ao HOMO do cálculo.", "ao HOMO de cada spin: cálculo irrestrito, α e β têm HOMO próprio.")}
