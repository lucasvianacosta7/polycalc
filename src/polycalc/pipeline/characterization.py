"""Caracterização da geometria em que um cálculo foi feito (pedido 0320, itens 4 a 6).

Uma otimização sem frequências chega a um ponto estacionário, que pode ser um mínimo ou não: sem a análise
vibracional, ninguém sabe. O rótulo diz o que se sabe da geometria e acompanha todo cálculo feito nela, não só a
etapa que a otimizou.

A etapa que produziu a geometria sai da cadeia de origem do pacote: a própria etapa, quando ela otimiza (xTB, DFT ou
DFTB+ com otimização), ou a etapa de onde ela recebe a geometria (``inputs.stage_dependencies``), subindo até chegar a
uma que otimiza ou à geometria de partida do construtor. O estado vem do registro do portão de frequências
(``.polycalc_freq_gate``) dessa etapa:

- ``minimum``: o portão rodou e não há modo imaginário além da tolerância;
- ``not_minimum``: há modos imaginários além da tolerância (aceitos pelo limite da etapa, liberados à mão ou
  reprovados);
- ``uncharacterized``: sem o registro do portão (otimização sem frequências, ou só a geometria de partida), ou com
  as frequências pedidas e não lidas.

A origem da geometria de partida da etapa (de que etapa veio e o SHA-256 do arquivo de entrada) vai junto.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from . import gates, inputs

# Etapas cujo resultado é uma propriedade de uma geometria (dinâmica e varredura têm muitas geometrias)
APPLIES = ("xtb", "dftb", "dft", "stda", "tddft")
# Arquivo de entrada de cada etapa (o que ela recebeu da etapa de origem)
INPUT_FILES = {"xtb": "input.xyz", "stda": "geom.xyz", "dftb": "geom.gen", "dft": "geom.xyz", "tddft": "geom.xyz"}
MAX_INPUT_BYTES = 20 * 1024 * 1024

STATE_TEXT = {"minimum": "mínimo", "not_minimum": "não é mínimo", "uncharacterized": "não caracterizada"}


METHOD = {"xtb": "xTB", "dft": "DFT", "dftb": "DFTB+"}   # quem otimiza, como aparece no rótulo


def _optimizes(sid: str, params: dict) -> bool:
    if sid == "xtb":
        return True
    if sid == "dft":
        return "Opt" in str(params.get("task") or "")
    if sid == "dftb":
        return params.get("task") == "opt"
    return False


def producer(config: dict, sid: str) -> str:
    """Etapa que produziu a geometria em que ``sid`` calcula (``"ff"``: a geometria de partida, sem otimização)."""
    deps = inputs.stage_dependencies(config)
    by_dir = {folder: stage for stage, folder in inputs.STAGE_DIRS.items()}
    seen: set[str] = set()
    cur = sid
    while cur in config["stages"] and cur not in seen:
        seen.add(cur)
        if _optimizes(cur, config["stages"][cur].get("params") or {}):
            return cur
        nxt = by_dir.get(deps.get(cur, ""))
        if nxt is None:
            break
        cur = nxt
    return "ff"


def _num(value: float | None) -> str:
    return "?" if value is None else f"{value:g}".replace(".", ",")


def _sha(path: Path) -> str | None:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_INPUT_BYTES:
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def characterize(root: Path, mol_dir: str, sid: str, config: dict) -> dict | None:
    """``{"state", "label", "stage", "count", "tol_cm", "origin"}`` da geometria da etapa; None fora de ``APPLIES``."""
    if sid not in APPLIES:
        return None
    try:
        source = producer(config, sid)
    except (KeyError, TypeError):  # configuração antiga sem a origem da geometria
        return None
    title = METHOD.get(source, source)
    gate = gates.read_freq_gate(root / mol_dir / inputs.STAGE_DIRS[source]) if source != "ff" else None
    count = None if gate is None else gate["count"]
    tol = None if gate is None else gate["tol_cm"]
    if source == "ff":
        state, label = "uncharacterized", "não caracterizada: geometria do campo de força, sem otimização quântica nem frequências"
    elif gate is None:
        state, label = "uncharacterized", f"ponto estacionário não caracterizado: otimizada por {title}, sem frequências"
    elif gate["verdict"] == "missing" or count is None:
        state, label = "uncharacterized", (f"não caracterizada: as frequências de {title} foram pedidas, mas não "
                                           "foram lidas")
    elif count == 0:
        state, label = "minimum", f"mínimo: otimizada por {title}, nenhum modo imaginário além de {_num(tol)} cm⁻¹"
    else:
        state, label = "not_minimum", (f"não é mínimo: otimizada por {title}, {count} modo{'' if count == 1 else 's'} "
                                       f"imaginário{'' if count == 1 else 's'} além de {_num(tol)} cm⁻¹")
    try:
        origin_stage = inputs.stage_dependencies(config).get(sid)
    except (KeyError, TypeError):
        origin_stage = None
    by_dir = {folder: stage for stage, folder in inputs.STAGE_DIRS.items()}
    folder = root / mol_dir / inputs.STAGE_DIRS[sid]
    origin = {"stage": by_dir.get(origin_stage or "", origin_stage), "file": INPUT_FILES[sid],
              "sha256": _sha(folder / INPUT_FILES[sid])}
    return {"state": state, "label": label, "stage": source, "count": count, "tol_cm": tol, "origin": origin}


def downstream_warning(info: dict | None, sid: str) -> str | None:
    """Aviso para um cálculo feito numa geometria que não é mínimo e que veio de outra etapa (a própria etapa já tem
    o portão de frequências nos avisos)."""
    if not info or info["state"] != "not_minimum" or info["stage"] == sid:
        return None
    return (f"Geometria que não é mínimo ({info['label'].removeprefix('não é mínimo: ')}). Os valores deste cálculo "
            "valem para essa geometria, não para um mínimo.")
