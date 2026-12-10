"""Portão de identidade da estrutura (pedido 0812): fórmula esperada × fórmula do arquivo de saída.

A fórmula esperada de um oligômero é n × unidade de repetição + os dois terminais. É a que o PolyCalc grava ao montar o
pacote (``manifest.json``, campo ``formula`` de cada oligômero) e a que confere na importação. Aqui ficam:

- ``stage_elements``: de onde sai a fórmula obtida em cada etapa (o mesmo arquivo que a importação usa);
- ``audit_folder``: o mesmo portão sobre uma pasta de resultados antigos, **só lendo**. Um relatório por arquivo:
  fórmula esperada × obtida, ok, falha ou não conferida (com o motivo). Nada é gravado, movido ou apagado.

Atalho (symlink), arquivo fora da pasta ou maior que o teto não é lido: viram "não conferida".
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..parsers.geometry import compare_formula, elements_from_orca_echo, elements_from_xyz, hill_formula, strip_charge
from ..files import atomic_write_text, is_within, spreadsheet_rows, write_spreadsheet_header
from .inputs import STAGE_DIRS

OK, FAIL, UNCHECKED = "ok", "falha", "não conferida"
REPORT_COLUMNS = ("pasta", "etapa", "arquivo", "n_units", "formula_esperada", "formula_obtida", "resultado", "motivo")
MAX_XYZ_BYTES = 20 * 1024 * 1024
ORCA_HEAD_BYTES = 8 * 1024 * 1024      # o eco do input fica no começo da saída do ORCA
MAX_MANIFEST_BYTES = 5 * 1024 * 1024
MAX_MOLECULES = 5000
NO_LIMIT = 1 << 62
# Arquivo de geometria de cada etapa, na ordem de preferência (o ORCA também traz o eco do input na saída).
ELEMENT_SOURCES: dict[str, tuple[str, ...]] = {
    "ff": ("geom.xyz",), "xtb": ("xtbopt.xyz",), "stda": ("geom.xyz",), "dftb": ("geo_end.xyz",),
    "dft": ("dft.out", "geom.xyz"), "tddft": ("geom.xyz",), "md": ("geom.xyz",), "scan": ("dimero.xyz",),
}
_FORMULA_RE = re.compile(r"([A-Z][a-z]?)(\d*)")
_N_IN_DIR = re.compile(r"_N(\d+)(?:_|$)")


class IdentityError(ValueError):
    """Entrada inválida para o portão (fórmula ilegível, n inválido)."""


def parse_formula(text: str) -> Counter:
    """``C8H6S2`` → Counter. Aceita a carga no fim (``C4H4S+``), que é ignorada; recusa o que não for fórmula."""
    raw = strip_charge(str(text or "").strip()) or ""
    if not raw or _FORMULA_RE.sub("", raw):
        raise IdentityError(f"Fórmula ilegível: {text!r} (use símbolos e números, ex.: C4H2S).")
    counts: Counter = Counter()
    for symbol, number in _FORMULA_RE.findall(raw):
        counts[symbol] += int(number) if number else 1
    return counts


def expected_formula(n_units: int, unit: str, terminals: str) -> str:
    """n × unidade de repetição + os dois terminais (``terminals`` = soma dos dois, ex.: ``H2``)."""
    if isinstance(n_units, bool) or not isinstance(n_units, int) or not 1 <= n_units <= 1000:
        raise IdentityError(f"n inválido: {n_units!r} (inteiro de 1 a 1000).")
    total: Counter = Counter()
    for symbol, count in parse_formula(unit).items():
        total[symbol] += n_units * count
    total.update(parse_formula(terminals) if terminals else Counter())
    return hill_formula(total)


def _readable(root: Path, path: Path, limit: int) -> str | None:
    """Motivo para não ler ``path`` (atalho, fora da pasta, grande demais); None quando pode ler."""
    if path.is_symlink():
        return "arquivo é um atalho (symlink): não lido"
    if not is_within(root, path):
        return "arquivo fora da pasta: não lido"
    try:
        size = path.stat().st_size
    except OSError as exc:
        return f"arquivo ilegível ({exc.strerror or exc})"
    if size > limit:
        return f"arquivo maior que {limit // (1024 * 1024)} MB: não lido"
    return None


def stage_elements(sid: str, folder: Path, root: Path | None = None) -> tuple[Counter | None, str | None, str | None]:
    """Elementos da estrutura que a etapa ``sid`` calculou: (contagem, arquivo usado, motivo quando não leu)."""
    root = folder if root is None else root
    why = None
    for name in ELEMENT_SOURCES.get(sid, ()):
        path = folder / name
        if not path.is_file() and not path.is_symlink():
            continue
        is_orca = name.endswith(".out")
        why = _readable(root, path, NO_LIMIT if is_orca else MAX_XYZ_BYTES)  # do ORCA só se lê o começo
        if why:
            continue
        try:
            if is_orca:
                from ..parsers.orca import extract_input_echo

                with path.open("rb") as fh:
                    head = fh.read(ORCA_HEAD_BYTES).decode("utf-8", errors="replace")
                counts = elements_from_orca_echo(extract_input_echo(head))
            else:
                counts = elements_from_xyz(path)
        except OSError as exc:
            why = f"arquivo ilegível ({exc.strerror or exc})"
            continue
        if counts:
            return counts, name, None
        why = f"{name} sem coordenadas legíveis"
    return None, None, why or "sem arquivo de geometria nesta etapa"


# --------------------------------------------------------------------------- auditoria de pasta antiga


def _load_manifest(folder: Path) -> tuple[dict | None, str | None]:
    path = folder / "manifest.json"
    if not path.exists() and not path.is_symlink():
        return None, None
    why = _readable(folder, path, MAX_MANIFEST_BYTES)
    if why:
        return None, f"manifest.json: {why}"
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        return None, f"manifest.json ilegível ({exc})"
    return (data, None) if isinstance(data, dict) else (None, "manifest.json não é um objeto")


def _molecule_dirs(folder: Path) -> Iterator[Path]:
    """Subpastas com ao menos uma pasta de etapa (``00_ff``, ``01_xtb``…); a própria pasta se for de uma molécula."""
    stage_names = set(STAGE_DIRS.values())
    if any((folder / d).is_dir() for d in stage_names):
        yield folder
        return
    count = 0
    for child in sorted(folder.iterdir()):
        if child.is_symlink() or not child.is_dir():
            continue
        if any((child / d).is_dir() and not (child / d).is_symlink() for d in stage_names):
            count += 1
            if count > MAX_MOLECULES:
                return
            yield child


def _n_from_dir(name: str) -> int | None:
    m = _N_IN_DIR.search(name)
    return int(m.group(1)) if m else None


def audit_folder(folder: str | Path, *, unit: str | None = None, terminals: str | None = None) -> dict[str, Any]:
    """O portão de identidade sobre uma pasta de resultados (um pacote do PolyCalc ou uma pasta com vários), só lendo.

    A fórmula esperada vem do ``manifest.json`` do pacote. Com ``unit`` (e ``terminals``), ela é recalculada como
    n × unidade + terminais, com o n do manifesto ou do nome da pasta (``…_N4…``). Devolve ``rows`` (um por arquivo)
    e a contagem por resultado."""
    root = Path(folder).expanduser()
    if root.is_symlink():
        raise IdentityError(f"A pasta é um atalho (symlink): {root}. Aponte para a pasta de verdade; a auditoria não "
                            "segue atalhos.")
    if not root.is_dir():
        raise IdentityError(f"Pasta não encontrada: {root}")
    root = root.resolve()
    if unit is not None:
        parse_formula(unit)
        if terminals:
            parse_formula(terminals)
    packages = [root] if (root / "manifest.json").exists() or any((root / d).is_dir() for d in STAGE_DIRS.values()) \
        else [c for c in sorted(root.iterdir()) if c.is_dir() and not c.is_symlink()]
    rows: list[dict[str, Any]] = []
    for pkg in packages:
        manifest, manifest_note = _load_manifest(pkg)
        listed = {str(o.get("dir")): o for o in (manifest or {}).get("oligomers") or [] if isinstance(o, dict)}
        for mol in _molecule_dirs(pkg):
            info = listed.get(mol.name, {})
            n = info.get("n_units") if isinstance(info.get("n_units"), int) else _n_from_dir(mol.name)
            expected, why_expected = info.get("formula") if isinstance(info.get("formula"), str) else None, None
            if unit is not None:
                try:
                    expected = expected_formula(n, unit, terminals or "") if n is not None else None
                except IdentityError as exc:
                    expected, why_expected = None, str(exc)
                if n is None:
                    why_expected = "n não encontrado (nem no manifesto nem no nome da pasta …_N<n>)"
            elif expected is None:
                why_expected = manifest_note or ("pasta sem manifest.json: informe --unidade e --terminais"
                                                 if manifest is None else "oligômero fora do manifest.json")
            for sid, stage_dir in STAGE_DIRS.items():
                stage = mol / stage_dir
                if stage.is_symlink() or not stage.is_dir():
                    continue
                counts, used, why = stage_elements(sid, stage, root)
                check = compare_formula(expected, counts)
                result = (OK if check["match"] else FAIL) if check["checked"] else UNCHECKED
                rows.append({
                    "pasta": str(mol.relative_to(root)) if mol != root else ".", "etapa": sid,
                    "arquivo": f"{stage_dir}/{used}" if used else stage_dir, "n_units": n,
                    "formula_esperada": expected, "formula_obtida": check["observed"], "resultado": result,
                    "motivo": None if result != UNCHECKED else (why_expected if expected is None else why),
                })
    counts_by = Counter(r["resultado"] for r in rows)
    return {"pasta": str(root), "rows": rows, "ok": counts_by[OK], "falha": counts_by[FAIL],
            "nao_conferida": counts_by[UNCHECKED]}


def write_report(result: dict[str, Any], path: str | Path) -> Path:
    """Grava o relatório de ``audit_folder`` em CSV (de uma vez só). Recusa gravar dentro da pasta auditada: a
    auditoria não muda nada ali."""
    out = Path(path).expanduser()
    if out.is_symlink():
        raise IdentityError(f"O relatório não pode ser um atalho (symlink): {out}")
    if is_within(result["pasta"], out):
        raise IdentityError(f"Grave o relatório fora da pasta auditada ({result['pasta']}): a auditoria só lê essa pasta.")
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(REPORT_COLUMNS), lineterminator="\n")
    write_spreadsheet_header(writer)
    writer.writerows(spreadsheet_rows({k: ("" if row.get(k) is None else row[k]) for k in REPORT_COLUMNS}
                                      for row in result["rows"]))
    atomic_write_text(out, buffer.getvalue())
    return out
