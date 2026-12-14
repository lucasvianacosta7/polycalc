"""Manifesto de prova de término por cálculo e recontagem de um conjunto (pedido 2026-12-13 19h05).

Uma série pode juntar cálculos feitos em máquinas diferentes. Para cada cálculo (pasta de etapa ``<molécula>/<etapa>``
de um pacote do PolyCalc) o manifesto guarda a prova de que ele terminou:

- a linha literal da saída que prova o término normal, com ``arquivo:linha`` (linha como o editor conta: só ``\\n``
  quebra linha);
- os arquivos de erro padrão (``.err``): tamanho, SHA-256 e as últimas linhas;
- o código de saída que o run.sh gravou em ``.polycalc_exit_code``;
- o SHA-256 de cada arquivo da pasta.

Um cálculo só conta como terminado com as duas provas: a linha de término normal **e** código de saída 0. Faltou uma,
ele fica "sem prova", com o motivo; código diferente de 0 é "falhou". "N de M terminaram" sai só daqui (``count``),
nunca do ``.polycalc_status`` nem de outra bandeira solta. Programa sem linha de término conhecida (DFTB+, sTDA) fica
"sem prova": nada é inventado.

``recount`` refaz o manifesto de um conjunto de pastas com as mesmas funções e compara com um manifesto anterior: o
antes e o depois da contagem, os cálculos que entraram, saíram ou mudaram de veredito e os que mudaram de arquivos.
Só lê: nada é alterado nas pastas.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from ..chem.validation import sha256_file
from ..parsers.execution import STAGE_PROGRAM, clean_text
from ..services.flags import FlagError, parse_flag
from .inputs import RUN_ORDER, STAGE_DIRS

SCHEMA = "polycalc.manifesto_termino/1"
EXIT_CODE_FILE = ".polycalc_exit_code"
PROVED, UNPROVED, FAILED = "provado", "sem prova", "falhou"
VERDICTS = (PROVED, UNPROVED, FAILED)
FLAG = "terminou"

# Linha inteira (sem os espaços das pontas) que o programa só imprime ao terminar normalmente. O eco da entrada do ORCA
# ("|  2> ...") nunca casa com a linha inteira.
PROOF_LINES: dict[str, re.Pattern[str]] = {
    "ORCA": re.compile(r"\*{4}ORCA TERMINATED NORMALLY\*{4}"),
    "xtb": re.compile(r"(?:\* )?finished run on [^\x00-\x1f\x7f]{1,80}|normal termination of xtb"),
}
PROOF_SUFFIXES = (".out", ".err", ".log")
STDERR_SUFFIX = ".err"
STDERR_TAIL_LINES = 5
STDERR_TAIL_BYTES = 4096
MAX_LINE_BYTES = 4096        # linha mais longa que isto não é a linha de término: é contada e pulada sem ir à memória
MAX_FILES = 5000             # por cálculo; acima disto o manifesto para de listar e diz que parou
MAX_MANIFEST_BYTES = 64 * 1024 * 1024
_EXIT_CODE = re.compile(r"-?\d{1,3}")
_STAGE_BY_DIR = {STAGE_DIRS[stage]: stage for stage in RUN_ORDER}


class ManifestError(ValueError):
    """Manifesto ilegível, de outro formato ou com bandeira vazia ou sem prova."""


def _rel(path: Path, base: Path) -> str:
    return path.relative_to(base).as_posix()


def _lines(path: Path):
    """``(número, bytes)`` de cada linha de até ``MAX_LINE_BYTES``; a mais longa conta no número e não é devolvida."""

    with open(path, "rb") as fh:
        number = 0
        while True:
            chunk = fh.readline(MAX_LINE_BYTES + 1)
            if not chunk:
                return
            number += 1
            if len(chunk) > MAX_LINE_BYTES and not chunk.endswith(b"\n"):
                while chunk and not chunk.endswith(b"\n"):
                    chunk = fh.readline(1 << 16)
                continue
            yield number, chunk


def _proof(folder: Path, program: str | None) -> tuple[dict | None, str | None]:
    """Linha de término normal (a última do primeiro arquivo, em ordem de nome, que a tem) ou o motivo de não ter."""

    pattern = PROOF_LINES.get(program or "")
    if pattern is None:
        return None, (f"o PolyCalc não conhece a linha de término normal do {program}; confira a saída à mão"
                      if program else "etapa sem programa conhecido")
    candidates = sorted(p for p in folder.iterdir()
                        if p.suffix in PROOF_SUFFIXES and p.is_file() and not p.is_symlink()
                        and not p.name.startswith("polycalc_"))
    for path in candidates:
        found: tuple[int, str] | None = None
        for number, raw in _lines(path):
            text = raw.decode("utf-8", errors="replace").strip()
            if pattern.fullmatch(text):
                found = (number, text)
        if found:
            return {"file": _rel(path, folder), "line": found[0], "text": found[1]}, None
    return None, f"nenhuma saída tem a linha de término normal do {program}"


def _tail(path: Path) -> list[str]:
    size = path.stat().st_size
    with open(path, "rb") as fh:
        fh.seek(max(0, size - STDERR_TAIL_BYTES))
        data = fh.read()
    lines = [clean_text(line) for line in data.decode("utf-8", errors="replace").splitlines()]
    return [line for line in lines if line][-STDERR_TAIL_LINES:]


def _exit_code(folder: Path) -> tuple[int | None, str | None]:
    path = folder / EXIT_CODE_FILE
    if not path.exists():
        return None, "o run.sh não gravou o código de saída (pacote de uma versão anterior ou etapa que não rodou)"
    if path.is_symlink() or not path.is_file():
        return None, f"{EXIT_CODE_FILE} não é um arquivo comum"
    with open(path, "rb") as fh:
        text = fh.read(32).decode("ascii", errors="replace").strip()
    if not _EXIT_CODE.fullmatch(text):
        return None, f"{EXIT_CODE_FILE} ilegível"
    return int(text), None


def _files(folder: Path) -> tuple[list[dict], list[dict], str | None]:
    """SHA-256 de cada arquivo comum da pasta (com subpastas, sem seguir links) e os ``.err`` entre eles."""

    files: list[dict] = []
    stderr: list[dict] = []
    for current, dirs, names in os.walk(folder, followlinks=False):
        dirs.sort()
        for name in sorted(names):
            path = Path(current) / name
            if path.is_symlink() or not path.is_file():
                continue
            if len(files) >= MAX_FILES:
                return files, stderr, f"mais de {MAX_FILES} arquivos: a lista parou no {MAX_FILES}º"
            entry = {"file": _rel(path, folder), "bytes": path.stat().st_size, "sha256": sha256_file(path)}
            files.append(entry)
            if path.suffix == STDERR_SUFFIX:
                stderr.append({**entry, "empty": entry["bytes"] == 0, "tail": _tail(path)})
    return files, stderr, None


def prove(folder: str | Path, calc_id: str, stage: str) -> dict:
    """Prova de término de um cálculo (pasta de etapa)."""

    folder = Path(folder)
    program = STAGE_PROGRAM.get(stage)
    proof, proof_reason = _proof(folder, program)
    code, code_reason = _exit_code(folder)
    files, stderr, files_reason = _files(folder)
    reasons = [r for r in (proof_reason, code_reason, files_reason) if r]
    if code is not None and code != 0:
        verdict = FAILED
        reasons.insert(0, f"código de saída {code}")
    elif proof is not None and code == 0:
        verdict = PROVED
    else:
        verdict = UNPROVED
    return {"id": calc_id, "stage": stage, "program": program, "verdict": verdict, FLAG: verdict == PROVED,
            "proof": proof, "exit_code": code, "stderr": stderr, "files": files, "reasons": reasons}


def _calc_folders(package: Path):
    for mol in sorted(p for p in package.iterdir() if p.is_dir() and not p.is_symlink()):
        for stage_dir, stage in sorted(_STAGE_BY_DIR.items()):
            folder = mol / stage_dir
            if folder.is_dir() and not folder.is_symlink():
                yield f"{package.name}/{mol.name}/{stage_dir}", stage, folder


def build(packages: list[str | Path]) -> dict:
    """Manifesto de um conjunto de pacotes (pastas com ``<molécula>/<etapa>``), na ordem de nome."""

    calcs: list[dict] = []
    names: list[str] = []
    for package in packages:
        package = Path(package)
        if not package.is_dir():
            raise ManifestError(f"{package}: não é uma pasta de pacote.")
        names.append(package.name)
        calcs.extend(prove(folder, calc_id, stage) for calc_id, stage, folder in _calc_folders(package))
    ids = [c["id"] for c in calcs]
    if len(set(ids)) != len(ids):
        raise ManifestError("Dois pacotes do conjunto têm o mesmo nome de pasta; renomeie um deles antes de contar.")
    manifest: dict[str, Any] = {"schema": SCHEMA, "conjunto": names, "calculos": calcs}
    manifest["contagem"] = count(manifest)
    return manifest


def count(manifest: dict) -> dict:
    """"N de M terminaram", só a partir das provas do manifesto.

    A bandeira ``terminou`` de cada cálculo tem de estar preenchida (vazia é erro) e, quando verdadeira, vir com a linha
    de término e o código de saída 0; senão ``ManifestError``."""

    totals = dict.fromkeys(VERDICTS, 0)
    for i, calc in enumerate(manifest.get("calculos") or [], start=1):
        where = f"cálculo {i} ({clean_text(calc.get('id')) or 'sem id'})"
        try:
            done = parse_flag(calc.get(FLAG), column=FLAG, where=where)
        except FlagError as exc:
            raise ManifestError(str(exc)) from exc
        verdict = calc.get("verdict")
        if verdict not in VERDICTS:
            raise ManifestError(f"{where}: veredito «{clean_text(verdict)}» desconhecido.")
        if done != (verdict == PROVED):
            raise ManifestError(f"{where}: a bandeira '{FLAG}' não bate com o veredito «{verdict}».")
        code = calc.get("exit_code")
        if done and (not isinstance(calc.get("proof"), dict) or type(code) is not int or code != 0):
            raise ManifestError(f"{where}: marcado como terminado sem a linha de término ou sem código de saída 0.")
        totals[verdict] += 1
    return {"terminaram": totals[PROVED], "total": sum(totals.values()), "sem_prova": totals[UNPROVED],
            "falharam": totals[FAILED]}


def load(path: str | Path) -> dict:
    """Lê e valida um manifesto gravado (formato, bandeiras e provas)."""

    path = Path(path)
    if path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ManifestError(f"{path.name}: maior que {MAX_MANIFEST_BYTES // (1024 * 1024)} MB; não é um manifesto.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"{path.name}: não é um JSON legível ({exc.__class__.__name__}).") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("calculos"), list):
        raise ManifestError(f"{path.name}: não é um manifesto de término do PolyCalc ({SCHEMA}).")
    if not all(isinstance(c, dict) and isinstance(c.get("id"), str) for c in data["calculos"]):
        raise ManifestError(f"{path.name}: cada cálculo do manifesto tem de ser um objeto com id em texto.")
    data["contagem"] = count(data)
    return data


def write(manifest: dict, out: str | Path) -> Path:
    out = Path(out)
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out


def _digest(calc: dict) -> list[tuple[Any, Any]]:
    return sorted((f.get("file"), f.get("sha256")) for f in calc.get("files") or [] if isinstance(f, dict))


def recount(packages: list[str | Path], before: str | Path) -> dict:
    """Recontagem de um conjunto: o manifesto novo (mesmas funções de ``build``) e o antes × depois."""

    old = load(before)
    new = build(packages)
    old_by_id = {c.get("id"): c for c in old["calculos"]}
    new_by_id = {c["id"]: c for c in new["calculos"]}
    changed = [{"id": i, "antes": old_by_id[i]["verdict"], "depois": c["verdict"]}
               for i, c in new_by_id.items() if i in old_by_id and old_by_id[i]["verdict"] != c["verdict"]]
    return {
        "manifesto": new,
        "antes": old["contagem"],
        "depois": new["contagem"],
        "entraram": sorted(i for i in new_by_id if i not in old_by_id),
        "sairam": sorted(str(i) for i in old_by_id if i not in new_by_id),
        "mudaram": changed,
        "arquivos_mudaram": sorted(i for i, c in new_by_id.items()
                                   if i in old_by_id and _digest(old_by_id[i]) != _digest(c)),
    }


def summary(totals: dict) -> str:
    return (f"{totals['terminaram']} de {totals['total']} terminaram com prova ({totals['sem_prova']} sem prova, "
            f"{totals['falharam']} falharam)")
