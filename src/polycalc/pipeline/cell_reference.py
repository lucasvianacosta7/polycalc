"""Conferir a geometria de cada célula (sistema × nível × método) contra a referência declarada para o nível.

Ao consolidar uma marca ou um valor por célula, a saída que o produziu precisa estar na geometria combinada para
aquele nível. O nome da pasta não prova isso; o conteúdo, sim. Um manifesto em JSON (fica com o usuário, fora do
repositório) declara:

- ``tol_A``: desvio máximo por coordenada, em Å, sem padrão (ou ``--tol-A`` na linha de comando);
- ``niveis``: para cada nível, ``referencia`` (``.xyz`` ou saída do ORCA, caminho escolhido pelo usuário) e,
  se quiser, um ``tol_A`` próprio, que vale mais que o geral;
- ``celulas``: ``sistema``, ``nivel``, ``metodo``, ``saidas`` (uma ou mais cópias) e, se houver, ``marca`` (texto,
  número ou verdadeiro/falso) a consolidar. Duas entradas com o mesmo trio são cópias da mesma célula e se juntam.

Cada saída é comparada com a referência do nível e com as outras cópias da célula pelo casamento por conteúdo de
``geometry_match`` (mesmos átomos na mesma ordem, desvio máximo dentro de ``max(tol_A, arredondamento)``; bohr → Å
pela constante única ``constants.BOHR_TO_ANGSTROM``). Falha fechada: a célula só é aceita, e só então leva a marca,
quando tudo bate. Fica **sinalizada, sem marca**, se:

- o nível não tem referência declarada, ou a referência não se lê;
- a célula não tem saída, ou uma saída não se lê;
- uma saída discorda da referência (outros átomos, outra ordem, desvio acima da tolerância ou impressão grosseira
  demais para decidir);
- duas cópias discordam entre si (mesmos critérios) ou trazem marcas diferentes, ou a marca vem só em parte das
  entradas da célula.

Relatório por célula: referência usada (e o hash dela), desvio máximo contra a referência, desvio máximo entre as
cópias e o motivo de cada sinalização. Só lê: nada é gravado nas pastas das saídas.
"""

from __future__ import annotations

import csv
import io
import json
import math
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Any

from ..files import atomic_write_text, spreadsheet_rows, write_spreadsheet_header
from . import geometry_match as GM

ACCEPTED, FLAGGED = "aceita", "sinalizada"
MAX_MANIFEST_BYTES = 5 * 1024 * 1024
MAX_CELLS = 20000
MAX_COPIES = 50
MAX_NAME = 200
REPORT_COLUMNS = ("sistema", "nivel", "metodo", "estado", "marca", "referencia", "referencia_sha256", "tolerancia_A",
                  "desvio_max_A", "desvio_entre_copias_A", "saidas", "motivo")

_TOP_KEYS = {"tol_A", "niveis", "celulas"}
_LEVEL_KEYS = {"referencia", "tol_A"}
_CELL_KEYS = {"sistema", "nivel", "metodo", "saidas", "marca"}


class CellReferenceError(ValueError):
    """Manifesto inválido (formato, tolerância ausente ou fora da faixa, limites)."""


@dataclass
class _Cell:
    key: tuple[str, str, str]
    outputs: list[str] = field(default_factory=list)
    marks: list[Any] = field(default_factory=list)
    entries: int = 0


def _name(value: Any, what: str, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_NAME \
            or any(not c.isprintable() for c in value):
        raise CellReferenceError(f"{where}: «{what}» precisa ser um texto de 1 a {MAX_NAME} caracteres imprimíveis.")
    return value


def _path(value: Any, what: str, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(not c.isprintable() for c in value):
        raise CellReferenceError(f"{where}: «{what}» precisa ser o caminho de um arquivo (caracteres imprimíveis).")
    return value


def _mark(value: Any, where: str) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise CellReferenceError(f"{where}: «marca» numérica precisa ser finita.")
        return value
    if isinstance(value, str):
        return _name(value, "marca", where)
    raise CellReferenceError(f"{where}: «marca» precisa ser texto, número ou verdadeiro/falso.")


def _unknown(obj: dict, allowed: set[str], where: str) -> None:
    extra = sorted(set(obj) - allowed)
    if extra:
        raise CellReferenceError(f"{where}: campo(s) desconhecido(s) {', '.join(extra)} (aceitos: "
                                 f"{', '.join(sorted(allowed))}).")


def _tolerance(value: Any, where: str) -> float:
    try:
        return GM.check_tolerance(value)
    except GM.GeometryMatchError as exc:
        raise CellReferenceError(f"{where}: {exc}") from None


def _no_repeated_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Objeto JSON sem chave repetida: com duas declarações do mesmo nível, uma seria descartada sem aviso."""
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise CellReferenceError(f"Manifesto com a chave «{key}» repetida no mesmo objeto: declare uma vez só.")
        obj[key] = value
    return obj


def load_manifest(path: str | Path, tol_A: float | None = None) -> dict[str, Any]:
    """Manifesto validado: ``base`` (pasta do manifesto), ``niveis`` {nível: (referência, tolerância)} e
    ``celulas`` (cópias do mesmo trio juntas). ``tol_A`` da linha de comando troca o geral do manifesto."""
    p = Path(path).expanduser()
    if p.is_symlink():
        raise CellReferenceError(f"O manifesto não pode ser um atalho (symlink): {p}")
    if not p.is_file():
        raise CellReferenceError(f"Manifesto não encontrado: {p}")
    if p.stat().st_size > MAX_MANIFEST_BYTES:
        raise CellReferenceError(f"Manifesto maior que {MAX_MANIFEST_BYTES // (1024 * 1024)} MB.")
    try:
        data = json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=_no_repeated_keys)
    except CellReferenceError:
        raise
    except (ValueError, RecursionError) as exc:   # JSON malformado, número gigante, aninhamento sem fim
        raise CellReferenceError(f"Manifesto não é um JSON legível ({type(exc).__name__}: "
                                 f"{str(exc)[:200]}).") from None
    if not isinstance(data, dict):
        raise CellReferenceError("Manifesto precisa ser um objeto JSON com «niveis» e «celulas».")
    _unknown(data, _TOP_KEYS, "manifesto")

    general = _tolerance(tol_A, "--tol-A") if tol_A is not None else \
        _tolerance(data["tol_A"], "manifesto") if "tol_A" in data else None

    levels_in = data.get("niveis", {})
    if not isinstance(levels_in, dict):
        raise CellReferenceError("«niveis» precisa ser um objeto {nível: {\"referencia\": caminho}}.")
    levels: dict[str, tuple[str | None, float | None]] = {}
    for name, decl in levels_in.items():
        where = f"nível «{name}»"
        _name(name, "nivel", where)
        if not isinstance(decl, dict):
            raise CellReferenceError(f"{where}: precisa ser um objeto com «referencia».")
        _unknown(decl, _LEVEL_KEYS, where)
        ref = decl.get("referencia")
        levels[name] = (None if ref is None else _path(ref, "referencia", where),
                        _tolerance(decl["tol_A"], where) if "tol_A" in decl else general)

    cells_in = data.get("celulas")
    if not isinstance(cells_in, list) or not cells_in:
        raise CellReferenceError("«celulas» precisa ser uma lista com ao menos uma célula.")
    if len(cells_in) > MAX_CELLS:
        raise CellReferenceError(f"Mais de {MAX_CELLS} células: divida o manifesto.")
    cells: dict[tuple[str, str, str], _Cell] = {}
    for k, entry in enumerate(cells_in, 1):
        where = f"célula {k}"
        if not isinstance(entry, dict):
            raise CellReferenceError(f"{where}: precisa ser um objeto.")
        _unknown(entry, _CELL_KEYS, where)
        key = (_name(entry.get("sistema"), "sistema", where), _name(entry.get("nivel"), "nivel", where),
               _name(entry.get("metodo"), "metodo", where))
        outputs = entry.get("saidas", [])
        if not isinstance(outputs, list):
            raise CellReferenceError(f"{where}: «saidas» precisa ser uma lista de caminhos.")
        cell = cells.setdefault(key, _Cell(key))
        cell.outputs += [_path(o, "saidas", where) for o in outputs]
        cell.entries += 1
        if entry.get("marca") is not None:
            cell.marks.append(_mark(entry["marca"], where))

    # nível fora de «niveis» não precisa de tolerância: a célula sai sinalizada por falta de referência
    missing_tol = sorted({c.key[1] for c in cells.values() if c.key[1] in levels and levels[c.key[1]][1] is None})
    if missing_tol:
        raise CellReferenceError(f"Sem tolerância para o(s) nível(is) {', '.join(missing_tol)}: declare «tol_A» no "
                                 "manifesto (geral ou do nível) ou use --tol-A. Não há valor padrão.")
    return {"base": p.parent, "manifesto": p, "niveis": levels, "tol_geral": general, "celulas": list(cells.values())}


class _Reader:
    """Lê cada arquivo uma vez (a mesma referência serve a várias células)."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.cache: dict[Path, tuple[GM.Geometry | None, str | None]] = {}

    def resolve(self, name: str) -> Path:
        p = Path(name).expanduser()
        return p if p.is_absolute() else self.base / p

    def read(self, name: str) -> tuple[GM.Geometry | None, str | None]:
        path = self.resolve(name)
        key = path.absolute()
        if key not in self.cache:
            if not path.exists() and not path.is_symlink():
                self.cache[key] = (None, "arquivo não encontrado")
            else:
                geo, _kind, why = GM.read_geometry(path)
                self.cache[key] = (geo, why)
        return self.cache[key]


def _disagreement(result: dict[str, Any]) -> str | None:
    """Por que duas geometrias não casam (None quando casam)."""
    if result["match"]:
        return None
    if not result["same_atoms"]:
        return "outros átomos ou outra ordem"
    if result["coarse"]:
        return f"{GM.COARSE} para decidir (arredondamento {result['rounding_A']:.1e} Å)"
    return f"desvio {result['max_deviation_A']:.2e} Å > {result['tolerance_A']:.2e} Å"


def _mark_text(mark: Any) -> str:
    return json.dumps(mark, ensure_ascii=False)


def _check_cell(cell: _Cell, levels: dict[str, tuple[str | None, float | None]], general: float | None,
                reader: _Reader) -> dict[str, Any]:
    system, level, method = cell.key
    ref_name, tol = levels.get(level, (None, general))   # tol None só com nível fora de «niveis»
    reasons: list[str] = []

    ref_geo: GM.Geometry | None = None
    if ref_name is None:
        reasons.append(f"nível «{level}» sem referência declarada")
    else:
        ref_geo, why = reader.read(ref_name)
        if ref_geo is None:
            reasons.append(f"referência «{ref_name}» ilegível: {why}")

    outputs: list[str] = []
    seen: set[Path] = set()
    for name in cell.outputs:   # o mesmo arquivo listado duas vezes não é uma segunda cópia
        key = reader.resolve(name).absolute()
        if key not in seen:
            seen.add(key)
            outputs.append(name)
    if not outputs:
        reasons.append("célula sem saídas")
    elif len(outputs) > MAX_COPIES:
        reasons.append(f"mais de {MAX_COPIES} cópias: não conferida")
        outputs = []

    geos: list[tuple[str, GM.Geometry]] = []
    for name in outputs:
        geo, why = reader.read(name)
        if geo is None:
            reasons.append(f"saída «{name}» ilegível: {why}")
        else:
            geos.append((name, geo))

    dev_ref: float | None = None
    if ref_geo is not None and tol is not None:
        for name, geo in geos:
            res = GM.compare(ref_geo, geo, tol)
            if res["max_deviation_A"] is not None:
                dev_ref = max(dev_ref or 0.0, res["max_deviation_A"])
            why = _disagreement(res)
            if why:
                reasons.append(f"saída «{name}» discorda da referência: {why}")

    dev_copies: float | None = None
    for (name_a, a), (name_b, b) in combinations(geos, 2):
        if tol is None:
            break
        res = GM.compare(a, b, tol)
        if res["max_deviation_A"] is not None:
            dev_copies = max(dev_copies or 0.0, res["max_deviation_A"])
        why = _disagreement(res)
        if why:
            reasons.append(f"cópias «{name_a}» e «{name_b}» discordam entre si: {why}")

    declared = cell.marks
    distinct = list(dict.fromkeys(_mark_text(m) for m in declared))
    if len(distinct) > 1:
        reasons.append(f"cópias com marcas diferentes ({' × '.join(distinct)})")
    if declared and len(declared) < cell.entries:
        reasons.append(f"marca declarada em {len(declared)} de {cell.entries} entradas da célula")

    accepted = not reasons
    return {"sistema": system, "nivel": level, "metodo": method, "estado": ACCEPTED if accepted else FLAGGED,
            "marca": declared[0] if accepted and declared else None,
            "referencia": ref_name, "referencia_sha256": ref_geo.sha256 if ref_geo is not None else None,
            "tolerancia_A": tol, "desvio_max_A": dev_ref, "desvio_entre_copias_A": dev_copies,
            "saidas": outputs, "motivo": "; ".join(reasons)}


def check_cells(manifest: str | Path, tol_A: float | None = None) -> dict[str, Any]:
    """Confere todas as células do manifesto; ``rows`` na ordem em que cada trio aparece pela primeira vez."""
    m = load_manifest(manifest, tol_A)
    reader = _Reader(m["base"])
    rows = [_check_cell(cell, m["niveis"], m["tol_geral"], reader) for cell in m["celulas"]]
    accepted = sum(1 for r in rows if r["estado"] == ACCEPTED)
    return {"manifesto": str(m["manifesto"]), "rows": rows, ACCEPTED: accepted, FLAGGED: len(rows) - accepted,
            "lidos": [str(p) for p in reader.cache]}


def write_report(result: dict[str, Any], path: str | Path) -> Path:
    """Relatório por célula em CSV; não sobrescreve o manifesto nem um arquivo lido na conferência."""
    out = Path(path).expanduser()
    if out.is_symlink():
        raise CellReferenceError(f"O relatório não pode ser um atalho (symlink): {out}")
    inputs = {Path(result["manifesto"]).resolve(), *(Path(p).resolve() for p in result["lidos"])}
    if out.resolve() in inputs:
        raise CellReferenceError(f"O relatório não pode sobrescrever um arquivo lido na conferência: {out}")

    def cell(row: dict[str, Any], key: str) -> Any:
        value = row[key]
        if key == "saidas":
            return " | ".join(value)
        if key == "marca":
            return "" if value is None else value if isinstance(value, str) else _mark_text(value)
        return "" if value is None else value

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(REPORT_COLUMNS), lineterminator="\n")
    write_spreadsheet_header(writer)
    writer.writerows(spreadsheet_rows({k: cell(row, k) for k in REPORT_COLUMNS} for row in result["rows"]))
    atomic_write_text(out, buffer.getvalue())
    return out
