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

A origem da geometria de partida da etapa vai junto: de que etapa veio, o SHA-256 do arquivo de entrada e se a
geometria dele é a da saída daquela etapa (``matches_source``), conferido pelo conteúdo (mesmos átomos na mesma
ordem, desvio máximo ``max_deviation_A`` dentro da tolerância de ``geometry_match``), não pelos bytes do arquivo. Não é igual quando a etapa recomeçou da última geometria de uma
tentativa anterior (``restart_from_last``) ou quando o xTB pré-otimizou com GFN-FF; aí a tela não diz que a geometria
veio da etapa de origem. No DFTB+ a entrada é convertida (``geom.gen``) e a comparação não se aplica (None).

Uma etapa que não otimiza mas calcula frequências na geometria recebida (DFT só de frequências) tem o próprio portão;
o rótulo diz que essas frequências foram feitas sem otimizar naquele nível e por isso não caracterizam o ponto.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..files import is_within
from . import gates, inputs
from . import geometry_match as GM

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


def _sha(root: Path, path: Path) -> str | None:
    # Só dentro do pacote: pasta de etapa ou arquivo que são atalho para fora não entram (o hash seria de outro arquivo)
    if path.is_symlink() or not is_within(root, path) or not path.is_file():
        return None
    try:
        if path.stat().st_size > MAX_INPUT_BYTES:
            return None
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _same_geometry(root: Path, a: Path, b: Path, *, same_bytes: bool) -> tuple[bool | None, float | None]:
    """A entrada da etapa é a geometria que a etapa de origem produziu? Decide pelo conteúdo (``geometry_match``:
    mesmos átomos na mesma ordem e desvio máximo dentro da tolerância), não pelo nome nem pelos bytes: a mesma
    geometria reescrita com outro número de casas ou outro comentário continua sendo a mesma. Arquivos idênticos
    casam sem ler; XYZ ilegível ou impresso com casas de menos para decidir fica sem resposta (None)."""
    if same_bytes:
        return True, 0.0
    ga, _, _ = GM.read_geometry(a, root)
    gb, _, _ = GM.read_geometry(b, root)
    if ga is None or gb is None:
        return None, None
    cmp = GM.compare(ga, gb)
    if cmp["coarse"]:
        return None, cmp["max_deviation_A"]
    return cmp["match"], cmp["max_deviation_A"]


def _imaginary(count: int, tol: float | None) -> str:
    plural = "" if count == 1 else "s"
    return f"{count} modo{plural} imaginário{plural} além de {_num(tol)} cm⁻¹"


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
        state, label = "not_minimum", f"não é mínimo: otimizada por {title}, {_imaginary(count, tol)}"
    folder = root / mol_dir / inputs.STAGE_DIRS[sid]
    own = gates.read_freq_gate(folder) if source != sid else None
    if own is not None:  # frequências nesta etapa, numa geometria que ela não otimizou (DFT só de frequências)
        label = label.replace(", sem frequências", f", sem frequências de {title}")
        own_title = METHOD.get(sid, sid)
        own_count = own["count"]
        found = "não lidas" if own["verdict"] == "missing" or own_count is None else _imaginary(own_count, own["tol_cm"])
        label += (f"; frequências de {own_title} nesta geometria, sem otimizar neste nível ({found}): não "
                  "caracterizam um ponto estacionário")
    try:
        origin_dir = inputs.stage_dependencies(config).get(sid)
    except (KeyError, TypeError):
        origin_dir = None
    by_dir = {folder: stage for stage, folder in inputs.STAGE_DIRS.items()}
    origin_stage = by_dir.get(origin_dir or "", origin_dir)
    sha = _sha(root, folder / INPUT_FILES[sid])
    matches = None
    deviation = None
    if sha is not None and sid != "dftb" and origin_stage in inputs.GEOMETRY_OUTPUT:
        produced = root / mol_dir / inputs.STAGE_DIRS[origin_stage] / inputs.GEOMETRY_OUTPUT[origin_stage]
        source_sha = _sha(root, produced)
        if source_sha is not None:
            matches, deviation = _same_geometry(root, folder / INPUT_FILES[sid], produced,
                                                same_bytes=source_sha == sha)
    origin = {"stage": origin_stage, "file": INPUT_FILES[sid], "sha256": sha, "matches_source": matches,
              "max_deviation_A": deviation}
    return {"state": state, "label": label, "stage": source, "count": count, "tol_cm": tol, "origin": origin}


def downstream_warning(info: dict | None, sid: str) -> str | None:
    """Aviso para um cálculo feito numa geometria que não é mínimo e que veio de outra etapa (a própria etapa já tem
    o portão de frequências nos avisos)."""
    if not info or info["state"] != "not_minimum" or info["stage"] == sid:
        return None
    return (f"Geometria que não é mínimo ({info['label'].removeprefix('não é mínimo: ')}). Os valores deste cálculo "
            "valem para essa geometria, não para um mínimo; confira antes de comparar com cálculos feitos num mínimo.")
