"""Manifesto de prova de término por cálculo e recontagem de um conjunto (pedido 2026-12-13 19h05).

Uma série pode juntar cálculos feitos em máquinas diferentes. Para cada cálculo (pasta de etapa ``<molécula>/<etapa>``
de um pacote do PolyCalc) o manifesto guarda a prova de que ele terminou:

- a linha literal da saída que prova o término normal, com ``arquivo:linha`` (linha como o editor conta: só ``\\n``
  quebra linha), lida só da saída principal da etapa (``PROOF_FILES``): uma saída auxiliar completa na mesma pasta
  (``props.out``, ``quad.out``...) nunca prova o cálculo;
- os arquivos de erro padrão (``.err``): tamanho, SHA-256 e as últimas linhas;
- o código de saída que o run.sh gravou em ``.polycalc_exit_code``;
- o SHA-256 de cada arquivo da pasta.

Um cálculo só conta como terminado com as duas provas: a linha de término normal **e** código de saída 0. Faltou uma,
ele fica "sem prova", com o motivo; código diferente de 0 é "falhou". Etapa que o run.sh marcou sem o resultado
esperado (``polycalc_no_result.log``) nunca é "provada". A varredura fora do dímero (``.not_applicable``, código 0 e sem
``scan.out``) é "não se aplica" e fica fora do M. "N de M terminaram" sai só daqui (``count``),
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
PROVED, UNPROVED, FAILED, NOT_APPLICABLE = "provado", "sem prova", "falhou", "não se aplica"
VERDICTS = (PROVED, UNPROVED, FAILED, NOT_APPLICABLE)
FLAG = "terminou"

# Linha inteira (sem os espaços das pontas) que o programa só imprime ao terminar normalmente. O eco da entrada do ORCA
# ("|  2> ...") nunca casa com a linha inteira. Na data do xtb não entra controle (C0, C1) nem marca de direção.
PROOF_LINES: dict[str, re.Pattern[str]] = {
    "ORCA": re.compile(r"\*{4}ORCA TERMINATED NORMALLY\*{4}"),
    "xtb": re.compile(r"(?:\* )?finished run on [^\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]{1,80}"
                      r"|normal termination of xtb"),
}
# Saída principal de cada etapa, a única que vale como prova (o run.sh a grava com "> arquivo"). A etapa do xtb roda o
# programa outras vezes na mesma pasta (props.out, quad.out, gxtb_final.out) e junta o stderr de todas no xtb.err:
# nenhum desses prova a otimização.
PROOF_FILES = {"xtb": "xtb.out", "md": "md.out", "scan": "scan.out", "dft": "dft.out", "tddft": "tddft.out"}
NO_RESULT_LOG = "polycalc_no_result.log"
# Etapa que o run.sh registra como "não se aplica" (a varredura só roda no dímero, N = 2) com este arquivo, sem rodar
# o programa. Só vale nas etapas daqui: noutra, o arquivo não tira o cálculo da conta.
NOT_APPLICABLE_FILE = ".not_applicable"
NOT_APPLICABLE_STAGES = frozenset({"scan"})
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


def _proof(folder: Path, stage: str, program: str | None) -> tuple[dict | None, str | None]:
    """Linha de término normal (a última ocorrência) na saída principal da etapa, ou o motivo de não ter."""

    pattern = PROOF_LINES.get(program or "")
    name = PROOF_FILES.get(stage)
    if pattern is None or name is None:
        return None, (f"o PolyCalc não conhece a linha de término normal do {program}; confira a saída à mão"
                      if program else "etapa sem programa conhecido")
    path = folder / name
    if path.is_symlink() or not path.is_file():
        return None, f"falta a saída principal {name} (ou não é um arquivo comum)"
    found: tuple[int, str] | None = None
    for number, raw in _lines(path):
        text = raw.decode("utf-8", errors="replace").strip()
        if pattern.fullmatch(text):
            found = (number, text)
    if found is None:
        return None, f"{name} não tem a linha de término normal do {program}"
    return {"file": name, "line": found[0], "text": found[1]}, None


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
        data = fh.read(33)
    text = data.decode("ascii", errors="replace").strip()
    if len(data) > 32 or not _EXIT_CODE.fullmatch(text):   # o run.sh grava só o número: mais que 32 B não é dele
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
    marker = folder / NOT_APPLICABLE_FILE
    skipped = (stage in NOT_APPLICABLE_STAGES and marker.is_file() and not marker.is_symlink()
               and not os.path.lexists(folder / PROOF_FILES[stage]))
    proof, proof_reason = _proof(folder, stage, program)
    code, code_reason = _exit_code(folder)
    files, stderr, files_reason = _files(folder)
    no_result = (f"o run.sh não achou o resultado esperado ({NO_RESULT_LOG})"
                 if os.path.lexists(folder / NO_RESULT_LOG) else None)
    reasons = [r for r in (proof_reason, code_reason, no_result, files_reason) if r]
    if code is not None and code != 0:
        verdict = FAILED
        reasons.insert(0, f"código de saída {code}")
    elif skipped and code == 0 and no_result is None:
        verdict = NOT_APPLICABLE   # o programa não rodou de propósito: sem linha de término a provar
        reasons = [f"o run.sh registrou que a etapa não se aplica ({NOT_APPLICABLE_FILE})",
                   *(r for r in (files_reason,) if r)]
    elif proof is not None and code == 0 and no_result is None:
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
        found = [prove(folder, calc_id, stage) for calc_id, stage, folder in _calc_folders(package)]
        if not found:
            raise ManifestError(f"{package}: nenhum cálculo (<molécula>/<etapa>) nesta pasta; é a pasta de um pacote?")
        calcs.extend(found)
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
        if code is not None and type(code) is not int:
            raise ManifestError(f"{where}: código de saída que não é um número inteiro.")
        if done and (not isinstance(calc.get("proof"), dict) or code != 0):
            raise ManifestError(f"{where}: marcado como terminado sem a linha de término ou sem código de saída 0.")
        if verdict == FAILED and (code is None or code == 0):
            raise ManifestError(f"{where}: «{FAILED}» sem código de saída diferente de 0.")
        if verdict == NOT_APPLICABLE and code != 0:
            raise ManifestError(f"{where}: «{NOT_APPLICABLE}» sem código de saída 0.")
        if verdict == UNPROVED and code not in (None, 0):
            raise ManifestError(f"{where}: código de saída {code} é «{FAILED}», não «{UNPROVED}».")
        totals[verdict] += 1
    return {"terminaram": totals[PROVED], "total": totals[PROVED] + totals[UNPROVED] + totals[FAILED],
            "sem_prova": totals[UNPROVED], "falharam": totals[FAILED], "nao_se_aplica": totals[NOT_APPLICABLE]}


def load(path: str | Path) -> dict:
    """Lê e valida um manifesto gravado (formato, bandeiras e provas)."""

    path = Path(path)
    if path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ManifestError(f"{path.name}: maior que {MAX_MANIFEST_BYTES // (1024 * 1024)} MB; não é um manifesto.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError) as exc:   # JSON e UTF-8 inválidos, número gigante, aninhamento sem fim
        raise ManifestError(f"{path.name}: não é um JSON legível ({exc.__class__.__name__}).") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("calculos"), list):
        raise ManifestError(f"{path.name}: não é um manifesto de término do PolyCalc ({SCHEMA}).")
    if not all(isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("files"), list)
               for c in data["calculos"]):
        raise ManifestError(f"{path.name}: cada cálculo do manifesto tem de ser um objeto com id em texto e a lista "
                            "de arquivos.")
    ids = [c["id"] for c in data["calculos"]]
    if len(set(ids)) != len(ids):
        raise ManifestError(f"{path.name}: o mesmo cálculo aparece mais de uma vez no manifesto.")
    data["contagem"] = count(data)
    return data


def write(manifest: dict, out: str | Path) -> Path:
    out = Path(out)
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out


def _digest(calc: dict) -> list[tuple[Any, Any]]:
    return sorted((str(f.get("file")), str(f.get("sha256"))) for f in calc["files"] if isinstance(f, dict))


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
    skipped = totals.get("nao_se_aplica") or 0
    return (f"{totals['terminaram']} de {totals['total']} terminaram com prova ({totals['sem_prova']} sem prova, "
            f"{totals['falharam']} falharam)" + (f"; {skipped} não se aplica(m), fora da conta" if skipped else ""))
