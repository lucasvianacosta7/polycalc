"""Casar uma geometria com a saída que a gerou pelo conteúdo, não pelo nome (pedido 1616, adendo 2).

O nome da pasta ou do arquivo não prova de onde veio uma geometria: uma pasta renomeada, uma cópia ou um recomeço
trocam o nome sem trocar o conteúdo, e o contrário também acontece. Aqui duas geometrias são a mesma quando:

1. têm os **mesmos elementos na mesma ordem** (nada de reordenar átomos: outra ordem é outra entrada);
2. o **desvio máximo** entre coordenadas correspondentes, ``max |Δx|, |Δy|, |Δz|`` em Å, sem alinhar nem girar,
   fica dentro da tolerância.

A tolerância é configurável (``tol_A``; padrão ``DEFAULT_TOLERANCE_A``) e nunca fica abaixo do que a precisão
impressa permite distinguir: um valor impresso com ``d`` casas está arredondado em até meia unidade da última casa,
então duas impressões do mesmo número podem diferir em até ``(passo_a + passo_b) / 2``. Esse piso
(``rounding_A``) entra sozinho: o ORCA imprime a geometria com 6 casas (passo 10⁻⁶ Å) e um ``.xyz`` pode ter 8 ou
10; a mesma geometria casa nas duas formas. O piso tem teto (``MAX_ROUNDING_A``): com um arquivo impresso com tão poucas
casas que o piso passaria do teto (``1.e+00`` tem passo de 1 Å), um desvio dentro do arredondamento não prova nada e
sai como ``precisão insuficiente``, nunca como ``casa``; um desvio maior que a tolerância efetiva,
``max(tol_A, rounding_A)``, ainda é ``não casa``. Coordenadas em bohr (``CARTESIAN COORDINATES (A.U.)``) viram Å com a
constante única ``constants.BOHR_TO_ANGSTROM`` (CODATA 2018), e o passo vai junto (passo em bohr × a₀).

O hash (``sha256``) é o mesmo das geometrias de partida (``geometry_store.coords_sha256``: coordenadas em Å com 4
casas). Hash igual quer dizer igual até 10⁻⁴ Å; ele vai no relatório para rastrear, mas quem decide é o desvio:
dois valores dos dois lados de um arredondamento dão hash diferente com desvio de 10⁻⁹ Å.

Só lê: nada é gravado, movido ou apagado na pasta procurada. Atalho (symlink), arquivo fora da pasta ou maior que o
teto não é lido e sai com o motivo.
"""

from __future__ import annotations

import csv
import io
import math
import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..constants import BOHR_TO_ANGSTROM
from ..files import atomic_write_text, is_within, spreadsheet_rows, write_spreadsheet_header
from .geometry_store import coords_sha256

DEFAULT_TOLERANCE_A = 1.0e-5      # 10 × o passo com que o ORCA imprime a geometria (10⁻⁶ Å)
MAX_TOLERANCE_A = 1.0
MAX_ROUNDING_A = 1.0e-3        # piso maior que isto: impressão grosseira demais para decidir
MAX_ATOMS = 20000
MAX_XYZ_BYTES = 20 * 1024 * 1024
MAX_OUT_BYTES = 200 * 1024 * 1024
MAX_FILES = 20000
SUFFIXES = (".xyz", ".out")

MATCH, NO_MATCH, OTHER_MOLECULE, UNREAD = "casa", "não casa", "outra molécula", "não lida"
COARSE = "precisão insuficiente"
REPORT_COLUMNS = ("arquivo", "tipo", "resultado", "desvio_max_A", "tolerancia_A", "mesmo_hash", "motivo")

_NUMBER = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d{1,3})?$")
_ORCA_ANGSTROM = "CARTESIAN COORDINATES (ANGSTROEM)"
_ORCA_BOHR = "CARTESIAN COORDINATES (A.U.)"
_ORCA_OPT = re.compile(r"GEOMETRY OPTIMIZATION CYCLE|THE OPTIMIZATION HAS CONVERGED|OPTIMIZATION RUN DONE")
_SYMBOL = re.compile(r"^([A-Z][a-z]?)")


class GeometryMatchError(ValueError):
    """Entrada inválida (tolerância fora da faixa, alvo ilegível ou pasta inexistente)."""


@dataclass(frozen=True)
class Geometry:
    """Geometria em Å e o passo da última casa impressa (também em Å)."""

    symbols: tuple[str, ...]
    coords: tuple[tuple[float, float, float], ...]
    step_A: float
    source: str

    @property
    def sha256(self) -> str:
        return coords_sha256(list(self.symbols), list(self.coords))


# --------------------------------------------------------------------------- leitura


def _step(token: str) -> float | None:
    """Passo da última casa de ``token`` (``1.234500`` → 1e-6); None se não for número. Número sem ponto decimal
    (``0``, ``2``) é tomado como exato (passo 0): é como um XYZ escrito à mão marca o zero, e um passo de 1 Å
    afrouxaria a tolerância de toda a comparação. Expoente fora da faixa do ``float`` também não é número."""
    if not _NUMBER.match(token):
        return None
    if "." not in token:
        return 0.0
    mantissa, _, exponent = token.lower().partition("e")
    decimals = len(mantissa.partition(".")[2])
    try:
        return 10.0 ** (int(exponent or 0) - decimals)
    except OverflowError:
        return None


def _atoms(rows: Iterable[list[str]], scale: float, source: str) -> Geometry | None:
    symbols: list[str] = []
    coords: list[tuple[float, float, float]] = []
    step = 0.0
    for parts in rows:
        m = _SYMBOL.match(parts[0])
        steps = [_step(t) for t in parts[1:4]]
        if m is None or any(s is None for s in steps) or len(symbols) >= MAX_ATOMS:
            return None
        xyz = tuple(float(t) * scale for t in parts[1:4])
        if not all(math.isfinite(v) for v in xyz):
            return None
        symbols.append(m.group(1))
        coords.append((xyz[0], xyz[1], xyz[2]))
        step = max(step, *(s for s in steps if s is not None))
    if not symbols:
        return None
    return Geometry(tuple(symbols), tuple(coords), step * scale, source)


def parse_xyz(text: str) -> Geometry | None:
    """Primeiro quadro de um ``.xyz`` (contagem, comentário, átomos); None se não for um XYZ legível."""
    lines = text.splitlines()
    try:
        n = int(lines[0].split()[0])
    except (IndexError, ValueError):
        return None
    if not 1 <= n <= MAX_ATOMS or len(lines) < 2 + n:
        return None
    rows = [line.split() for line in lines[2:2 + n]]
    if any(len(r) < 4 for r in rows):
        return None
    return _atoms(rows, 1.0, "xyz")


def _last_block(lines: list[str], title: str) -> list[list[str]] | None:
    starts = [i for i, line in enumerate(lines) if line.strip() == title]
    if not starts:
        return None
    rows: list[list[str]] = []
    for line in lines[starts[-1] + 2:]:
        parts = line.split()
        if not parts:
            if rows:
                break
            continue
        rows.append(parts)
    return rows


def parse_orca(text: str) -> Geometry | None:
    """Última geometria de uma saída do ORCA: ``CARTESIAN COORDINATES (ANGSTROEM)`` ou, sem ela, a tabela em bohr."""
    lines = text.splitlines()
    rows = _last_block(lines, _ORCA_ANGSTROM)
    if rows is not None:
        return _atoms(rows, 1.0, "ORCA (Å)") if all(len(r) == 4 for r in rows) else None
    rows = _last_block(lines, _ORCA_BOHR)
    if rows is None:
        return None
    # NO LB ZA FRAG MASS X Y Z: pula o cabeçalho; o símbolo é a 2ª coluna e X, Y, Z as três últimas
    atoms = [[r[1], *r[-3:]] for r in rows if len(r) == 8 and r[0].isdigit()]
    return _atoms(atoms, BOHR_TO_ANGSTROM, "ORCA (bohr)") if atoms else None


def is_orca_optimization(text: str) -> bool:
    return bool(_ORCA_OPT.search(text))


def _readable(root: Path | None, path: Path, limit: int) -> str | None:
    if path.is_symlink():
        return "arquivo é um atalho (symlink): não lido"
    if root is not None and not is_within(root, path):
        return "arquivo fora da pasta: não lido"
    try:
        size = path.stat().st_size
    except OSError as exc:
        return f"arquivo ilegível ({exc.strerror or exc})"
    if size > limit:
        return f"arquivo maior que {limit // (1024 * 1024)} MB: não lido"
    return None


def read_geometry(path: str | Path, root: str | Path | None = None) -> tuple[Geometry | None, str, str | None]:
    """(geometria, tipo, motivo quando não leu) de um ``.xyz`` ou de uma saída do ORCA (``.out``)."""
    p = Path(path)
    is_out = p.suffix.lower() == ".out"
    kind = "saída do ORCA" if is_out else "xyz"
    why = _readable(Path(root) if root is not None else None, p, MAX_OUT_BYTES if is_out else MAX_XYZ_BYTES)
    if why:
        return None, kind, why
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, kind, f"arquivo ilegível ({exc.strerror or exc})"
    if is_out:
        if is_orca_optimization(text):
            kind = "otimização do ORCA"
        geo = parse_orca(text)
        return geo, kind, None if geo else "sem CARTESIAN COORDINATES legíveis"
    geo = parse_xyz(text)
    return geo, kind, None if geo else "XYZ ilegível"


# --------------------------------------------------------------------------- comparação


def check_tolerance(tol_A: Any) -> float:
    """Tolerância em Å: número finito entre 0 e ``MAX_TOLERANCE_A``."""
    if isinstance(tol_A, bool) or not isinstance(tol_A, (int, float)) or not math.isfinite(tol_A) \
            or not 0.0 <= float(tol_A) <= MAX_TOLERANCE_A:
        raise GeometryMatchError(f"Tolerância inválida: {tol_A!r} (use um número de 0 a {MAX_TOLERANCE_A:g} Å).")
    return float(tol_A)


def compare(a: Geometry, b: Geometry, tol_A: float = DEFAULT_TOLERANCE_A) -> dict[str, Any]:
    """``match``, ``coarse``, ``same_atoms``, ``same_hash``, ``max_deviation_A``, ``rounding_A`` e ``tolerance_A`` usada.

    O desvio é comparado com a tolerância efetiva, ``max(tol_A, rounding_A)``. ``coarse``: sem decisão. O piso de
    arredondamento passa de ``MAX_ROUNDING_A`` e o desvio cabe na tolerância efetiva; aí ``match`` é False. Desvio
    maior que a tolerância efetiva é ``não casa`` mesmo com impressão grosseira. Com ``tol_A`` acima do piso, a
    impressão grosseira também fica sem decisão: o piso passou do teto, e o resultado não é ``casa``."""
    tol = check_tolerance(tol_A)
    rounding = (a.step_A + b.step_A) / 2.0
    too_coarse = not rounding <= MAX_ROUNDING_A
    tolerance = max(tol, rounding)   # a que decide, também na impressão grosseira (``tolerance_A`` informa esta)
    same_atoms = a.symbols == b.symbols
    deviation = None
    if same_atoms:
        deviation = max(abs(u - v) for pa, pb in zip(a.coords, b.coords) for u, v in zip(pa, pb))
    within = deviation is not None and deviation <= tolerance
    return {"match": within and not too_coarse, "coarse": within and too_coarse,
            "same_atoms": same_atoms,
            "same_hash": same_atoms and a.sha256 == b.sha256, "max_deviation_A": deviation,
            "rounding_A": rounding, "tolerance_A": tolerance}


def find_sources(target: Geometry, candidates: Iterable[tuple[str, Geometry]],
                 tol_A: float = DEFAULT_TOLERANCE_A) -> list[dict[str, Any]]:
    """Candidatos que casam com ``target``, do menor desvio para o maior (empate: pelo rótulo)."""
    tol = check_tolerance(tol_A)
    found = [{"label": label, **compare(target, geo, tol)} for label, geo in candidates]
    return sorted((f for f in found if f["match"]), key=lambda f: (f["max_deviation_A"], f["label"]))


# --------------------------------------------------------------------------- busca numa pasta


def _files(root: Path, cut: list[bool]) -> Iterator[Path]:
    """``.xyz`` e ``.out`` dentro de ``root``, em ordem; não entra em pasta que é atalho (``followlinks=False``).
    Para no arquivo ``MAX_FILES`` e marca ``cut[0] = True`` se havia mais (a busca não foi completa)."""
    count = 0
    for base, dirs, names in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(names):
            if Path(name).suffix.lower() not in SUFFIXES:
                continue
            count += 1
            if count > MAX_FILES:
                cut[0] = True
                return
            yield Path(base) / name


def scan_folder(target: str | Path, folder: str | Path, tol_A: float = DEFAULT_TOLERANCE_A) -> dict[str, Any]:
    """Procura, só lendo, as saídas (``.out`` do ORCA e ``.xyz``) de ``folder`` com a mesma geometria de ``target``."""
    tol = check_tolerance(tol_A)
    target_path = Path(target).expanduser()
    root = Path(folder).expanduser()
    if root.is_symlink():
        raise GeometryMatchError(f"A pasta é um atalho (symlink): {root}. Aponte para a pasta de verdade.")
    if not root.is_dir():
        raise GeometryMatchError(f"Pasta não encontrada: {root}")
    root = root.resolve()
    if not target_path.is_file():
        raise GeometryMatchError(f"Arquivo não encontrado: {target_path}")
    geo, kind, why = read_geometry(target_path)
    if geo is None:
        raise GeometryMatchError(f"Não consegui ler a geometria de {target_path.name}: {why}.")
    rows: list[dict[str, Any]] = []
    cut = [False]
    for path in _files(root, cut):
        if path.resolve() == target_path.resolve():
            continue
        cand, cand_kind, cand_why = read_geometry(path, root)
        row: dict[str, Any] = {"arquivo": str(path.relative_to(root)), "tipo": cand_kind, "desvio_max_A": None,
                               "tolerancia_A": None, "mesmo_hash": None, "motivo": cand_why}
        if cand is None:
            row["resultado"] = UNREAD
        else:
            cmp = compare(geo, cand, tol)
            row.update(desvio_max_A=cmp["max_deviation_A"], tolerancia_A=cmp["tolerance_A"],
                       mesmo_hash=cmp["same_hash"] if cmp["same_atoms"] else None,
                       resultado=MATCH if cmp["match"] else NO_MATCH if cmp["same_atoms"] else OTHER_MOLECULE,
                       motivo=None if cmp["same_atoms"] else "elementos ou ordem dos átomos diferentes")
            if cmp["same_atoms"] and cmp["coarse"]:
                row.update(resultado=COARSE, motivo=f"impresso com poucas casas: o arredondamento chega a "
                                                    f"{cmp['rounding_A']:.1e} Å, acima de {MAX_ROUNDING_A:g} Å")
        rows.append(row)
    rows.sort(key=lambda r: (r["resultado"] != MATCH, r["desvio_max_A"] is None, r["desvio_max_A"] or 0.0,
                             r["arquivo"]))
    counts = {k: sum(1 for r in rows if r["resultado"] == k)
              for k in (MATCH, NO_MATCH, OTHER_MOLECULE, COARSE, UNREAD)}
    return {"alvo": str(target_path), "alvo_tipo": kind, "alvo_sha256": geo.sha256, "pasta": str(root),
            "tolerancia_pedida_A": tol, "rows": rows, "truncado": cut[0], **counts}


def write_report(result: dict[str, Any], path: str | Path) -> Path:
    """Relatório de ``scan_folder`` em CSV, fora da pasta procurada (a busca não muda nada ali)."""
    out = Path(path).expanduser()
    if out.is_symlink():
        raise GeometryMatchError(f"O relatório não pode ser um atalho (symlink): {out}")
    if is_within(result["pasta"], out):
        raise GeometryMatchError(f"Grave o relatório fora da pasta procurada ({result['pasta']}): a busca só lê essa "
                                 "pasta.")
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(REPORT_COLUMNS), lineterminator="\n")
    write_spreadsheet_header(writer)
    writer.writerows(spreadsheet_rows({k: ("" if row.get(k) is None else row[k]) for k in REPORT_COLUMNS}
                                      for row in result["rows"]))
    atomic_write_text(out, buffer.getvalue())
    return out
