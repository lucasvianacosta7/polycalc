"""Manifesto de tempo por etapa (pedido 2026-12-20 02h42).

Para cada cálculo (pasta de etapa ``<molécula>/<etapa>`` de um pacote, as mesmas pastas do manifesto de término) o
manifesto guarda, **só lendo**:

- o **tempo de parede** de cada execução do programa na pasta, lido da própria saída, com ``arquivo:linha``: a linha
  ``TOTAL RUN TIME: … days … hours … minutes … seconds … msec`` do ORCA e o bloco ``total:`` / ``* wall-time: … d, … h,
  … min, … sec`` do xtb (a última ocorrência). Programa cuja linha de tempo o PolyCalc não conhece (sTDA, DFTB+) fica
  "sem tempo", com o motivo: nada é inventado;
- os **núcleos** que o programa diz ter usado (processos MPI do ORCA, ``omp threads`` do xtb: o cabeçalho que
  :mod:`polycalc.parsers.execution` lê) e os **núcleos alocados** pelo computador de cálculo, do registro que o run.sh
  grava em ``.polycalc_cores`` (``SLURM_CPUS_ON_NODE``, ``PBS_NP``, ``NCPUS`` ou ``nproc``, com o nome da fonte);
- a **máquina** (campo genérico: o que a saída imprime ou o registro ``.polycalc_host`` do run.sh) e o **programa**,
  com a versão que a saída imprime;
- **onde ficaram os temporários** (``.polycalc_tmp``: a variável de disco local usada ou ``etapa``, a própria pasta).

**Custo e tentativas.** O custo da etapa (``custo_s``) soma o tempo de **todas** as execuções do programa: as
tentativas da otimização (``xtb_<i>.out``), a reotimização (``xtb.out`` diferente da última tentativa,
``troca_recusada/``), as execuções auxiliares (pré-otimização, hessiana, propriedades, teste de sensibilidade) e as das
**rodadas anteriores** da etapa (reinício). Cópia idêntica (mesmo SHA-256: ``xtb.out`` copiado da última tentativa,
``geometria_anterior/``) conta uma vez só. ``tentativas`` conta as execuções distintas do cálculo principal da etapa.

**Rodadas.** Uma rodada nova sobrescreve as saídas da anterior. Por isso o run.sh mantém um diário por etapa
(``.polycalc_runs``): ``inicio``, uma linha ``saida`` por saída nova, com o SHA-256 e a linha de tempo total copiada do
programa, e ``fim`` com o código e o relógio do run.sh. A execução cuja saída não está mais na pasta entra na soma
pelo diário (``fonte``). O relógio do run.sh aparece à parte (``relogio_run_sh``) e nunca entra no custo.

Quando se sabe que falta custo, o cálculo nunca fica "com tempo": rodada interrompida (por sinal ou sem ``fim``),
rodada sem saída registrada, tentativa sem a saída, diário ilegível ou lista de saídas cortada dão "tempo parcial". Não
são custo perdido: o código 75 (computador ocupado, o programa não rodou) e a geometria liberada à mão (a rodada
reaproveita a saída). Máquina, núcleos alocados e temporários são os da última rodada que calculou. O ``g98.out`` do xtb
(lista de modos da hessiana) não é a saída de uma execução e fica de fora.
"""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath

from ..chem.validation import sha256_file
from ..parsers import execution
from ..parsers.execution import STAGE_PROGRAM, clean_text, program_version
from .inputs import LOCAL_TMP_VAR, TMP_FILE
from .swap_guard import OLD_DIR, REJECTED_DIR
from .termination_manifest import (NOT_APPLICABLE, NOT_APPLICABLE_FILE, NOT_APPLICABLE_STAGES, PROOF_FILES,
                                   ManifestError, _calc_folders, _lines)

SCHEMA = "polycalc.manifesto_tempo/1"
WITH_TIME, PARTIAL, NO_TIME = "com tempo", "tempo parcial", "sem tempo"
VERDICTS = (WITH_TIME, PARTIAL, NO_TIME, NOT_APPLICABLE)

ATTEMPTS_FILE = ".polycalc_attempts"
RUNS_FILE = ".polycalc_runs"
CORES_FILE = ".polycalc_cores"
HOST_FILE = ".polycalc_host"
OUTPUT_SUFFIX = ".out"
NOT_A_RUN = "g98.out"        # lista de modos que o xtb grava na hessiana: não é a saída de uma execução
# Saída do cálculo principal de cada etapa (as tentativas numeradas são <nome>_<i>.out ao lado dela). Só na pasta da
# etapa e nas pastas da troca de geometria: o xtb.out de sens/ é do teste de sensibilidade, uma execução auxiliar.
MAIN_OUTPUT = {**PROOF_FILES, "stda": "stda.out", "dftb": "dftb.out"}
ATTEMPT_DIRS = frozenset({OLD_DIR, REJECTED_DIR})
CORE_SOURCES = ("SLURM_CPUS_ON_NODE", "PBS_NP", "NCPUS", "nproc")
TMP_PLACES = (LOCAL_TMP_VAR, "POLYCALC_SCRATCH", "etapa")
MAX_OUTPUTS = 2000           # saídas lidas por cálculo; acima disso o manifesto para e diz que parou
MAX_RUNS_BYTES = 1024 * 1024  # .polycalc_runs: uma linha curta por saída nova de cada rodada
MAX_SMALL_BYTES = 256        # registros de uma linha do run.sh

_ORCA_TIME = re.compile(r"TOTAL RUN TIME:\s+(\d{1,9}) days\s+(\d{1,9}) hours\s+(\d{1,9}) minutes\s+(\d{1,9}) seconds"
                        r"\s+(\d{1,9}) msec")
_XTB_TIME = re.compile(r"\*\s*wall-time:\s+(\d{1,9}) d,\s+(\d{1,9}) h,\s+(\d{1,9}) min,\s+(\d{1,9}(?:\.\d{1,9})?) sec")
TIME_PROGRAMS = frozenset({"ORCA", "xtb"})
# Linhas do diário da etapa (round_start, round_outputs e round_end do run.sh).
_START_LINE = re.compile(r"inicio rodada=([0-9]{1,6})")
_OUTPUT_LINE = re.compile(r"saida rodada=([0-9]{1,6}) sha256=([0-9a-f]{64}) arquivo=([A-Za-z0-9_./-]{1,300}) "
                          r"linha=([0-9]{1,9}) tempo=([ -~]{0,160})")
_END_LINE = re.compile(r"fim rodada=([0-9]{1,6}) wall_s=([0-9]{1,9}) rc=([0-9]{1,3}) reaproveitou=([01])")
FROM_FILE, FROM_LOG = "saída na pasta", f"diário da etapa ({RUNS_FILE})"
BUSY_CODE = 75               # EX_TEMPFAIL: computador de cálculo ocupado, o programa não rodou
DONE, FAILED, INTERRUPTED, BUSY, REUSED = ("terminou", "falhou", "interrompida", "computador ocupado, não rodou",
                                           "reaproveitou a saída")
_CORES = re.compile(rf"({'|'.join(CORE_SOURCES)})=(\d{{1,6}})")
_COUNT = re.compile(r"\d{1,9}")


def _small(path: Path) -> tuple[str | None, str | None]:
    """Registro curto do run.sh: (texto, None), (None, None) se não existe ou (None, motivo) se não serve."""

    if not os.path.lexists(path):
        return None, None
    if path.is_symlink() or not path.is_file():
        return None, f"{path.name} não é um arquivo comum"
    with open(path, "rb") as fh:
        data = fh.read(MAX_SMALL_BYTES + 1)
    if len(data) > MAX_SMALL_BYTES:
        return None, f"{path.name} ilegível (maior que {MAX_SMALL_BYTES} bytes)"
    text = data.decode("utf-8", errors="replace").strip()
    return (text or None), None   # vazio (o computador não deu a informação) vale como ausente


def _wall(text: str, program: str | None) -> float | None:
    """Segundos da linha de tempo total (a linha inteira, sem os espaços das pontas) do ORCA ou do xtb."""

    if program == "ORCA" and (m := _ORCA_TIME.fullmatch(text)):
        d, h, mi, s, ms = (int(x) for x in m.groups())
        return d * 86400 + h * 3600 + mi * 60 + s + ms / 1000
    if program == "xtb" and (m := _XTB_TIME.fullmatch(text)):
        d, h, mi = (int(x) for x in m.groups()[:3])
        return d * 86400 + h * 3600 + mi * 60 + float(m.group(4))
    return None


def read_output(path: Path, program: str | None) -> dict:
    """Tempo de parede (a última ocorrência, com a linha), núcleos, máquina e versão que uma saída imprime."""

    head: list[str] = []
    wall: tuple[float, int] | None = None
    processes: int | None = None
    after_total = False
    for number, raw in _lines(path):
        text = raw.decode("utf-8", errors="replace").strip()
        if number <= execution.HEADER_LINES:
            head.append(text)
        elif processes is None and "parallel MPI-processes" in text:   # o ORCA pode imprimir depois do eco da entrada
            processes = execution.from_output(text).get("processes")
        if program == "xtb" and not after_total:   # no xtb só vale o wall-time logo depois de "total:"
            after_total = text == "total:"
        elif text:
            if (seconds := _wall(text, program)) is not None:
                wall = (seconds, number)
            after_total = text == "total:"
    head_text = "\n".join(head)
    record = execution.from_output(head_text)
    processes = record.get("processes") or processes
    threads = record.get("threads_per_process")
    return {"wall_s": round(wall[0], 3) if wall else None, "line": wall[1] if wall else None,
            "cores": (processes or 1) * (threads or 1) if processes or threads else None,
            "host": record.get("host"), "version": program_version(program, head_text) if program else None}


def _is_attempt(rel: PurePosixPath, stage: str) -> int | None:
    """0 para a saída principal, i para a tentativa numerada <nome>_<i>.out, None para as outras."""

    main = MAIN_OUTPUT.get(stage)
    if main is None or len(rel.parts) > 2 or (len(rel.parts) == 2 and rel.parts[0] not in ATTEMPT_DIRS):
        return None
    if rel.name == main:
        return 0
    m = re.fullmatch(re.escape(main[: -len(OUTPUT_SUFFIX)]) + r"_(\d{1,6})" + re.escape(OUTPUT_SUFFIX), rel.name)
    return int(m.group(1)) if m and int(m.group(1)) >= 1 else None


def _outputs(folder: Path) -> tuple[list[Path], str | None]:
    found: list[Path] = []
    for current, dirs, names in os.walk(folder, followlinks=False):
        dirs.sort()
        for name in sorted(names):
            path = Path(current) / name
            if not name.endswith(OUTPUT_SUFFIX) or name == NOT_A_RUN or path.is_symlink() or not path.is_file():
                continue
            if len(found) >= MAX_OUTPUTS:
                return found, f"mais de {MAX_OUTPUTS} saídas: a lista parou na {MAX_OUTPUTS}ª"
            found.append(path)
    return found, None


def _runs(folder: Path) -> tuple[dict[int, dict], str | None]:
    """Diário da etapa: ``{rodada: {"fim": {...} | None, "saidas": [...]}}`` (rodada 0: saídas de antes do diário)."""

    path = folder / RUNS_FILE
    if not os.path.lexists(path):
        return {}, None
    if path.is_symlink() or not path.is_file():
        return {}, f"{RUNS_FILE} não é um arquivo comum"
    with open(path, "rb") as fh:
        data = fh.read(MAX_RUNS_BYTES + 1)
    if len(data) > MAX_RUNS_BYTES:
        return {}, f"{RUNS_FILE} ilegível (maior que {MAX_RUNS_BYTES // 1024} KB)"
    rounds: dict[int, dict] = {}
    bad = 0

    def entry(number: str) -> dict:
        return rounds.setdefault(int(number), {"fim": None, "saidas": []})

    for line in data.decode("ascii", errors="replace").split("\n"):
        if m := _START_LINE.fullmatch(line):
            entry(m.group(1))
        elif m := _OUTPUT_LINE.fullmatch(line):
            if PurePosixPath(m.group(3)).name == NOT_A_RUN:
                continue
            entry(m.group(1))["saidas"].append({"sha256": m.group(2), "file": m.group(3), "line": int(m.group(4)),
                                                "text": m.group(5).strip()})
        elif m := _END_LINE.fullmatch(line):
            entry(m.group(1))["fim"] = {"wall_s": int(m.group(2)), "rc": int(m.group(3)), "reused": m.group(4) == "1"}
        elif line.strip():
            bad += 1
    return dict(sorted(rounds.items())), f"{RUNS_FILE}: {bad} linha(s) ilegível(is)" if bad else None


def _situation(end: dict | None) -> str:
    if end is None or 128 < end["rc"] <= 192:   # sem "fim" (SIGKILL, queda do nó) ou morta por sinal
        return INTERRUPTED
    if end["rc"] == BUSY_CODE:
        return BUSY
    if end["reused"]:
        return REUSED
    return DONE if end["rc"] == 0 else FAILED


def _clock(rounds: dict[int, dict]) -> dict | None:
    listed = [{"rodada": n, "situacao": _situation(r["fim"]), "rc": r["fim"]["rc"] if r["fim"] else None,
               "wall_s": r["fim"]["wall_s"] if r["fim"] else None} for n, r in rounds.items() if n > 0]
    if not listed:
        return None
    return {"rodadas": len(listed), "total_s": sum(r["wall_s"] or 0 for r in listed), "execucoes": listed}


def _from_folder(folder: Path, stage: str, program: str | None, paths: list[Path]) -> dict[str, dict]:
    """Execuções distintas (por SHA-256) das saídas que estão na pasta."""

    by_sha: dict[str, dict] = {}
    for path in paths:
        rel = PurePosixPath(path.relative_to(folder).as_posix())
        attempt = _is_attempt(rel, stage) is not None
        digest = sha256_file(path)
        if digest in by_sha:
            by_sha[digest]["copias"].append(str(rel))
            if attempt:   # a cópia de uma tentativa (xtb.out da última, geometria_anterior/) é tentativa
                by_sha[digest]["tipo"] = "tentativa"
            continue
        read = read_output(path, program)
        by_sha[digest] = {"file": str(rel), "line": read["line"], "wall_s": read["wall_s"], "cores": read["cores"],
                          "host": read["host"], "version": read["version"], "sha256": digest,
                          "tipo": "tentativa" if attempt else "auxiliar", "copias": [], "rodada": None,
                          "fonte": FROM_FILE}
    return by_sha


def _add_rounds(by_sha: dict[str, dict], rounds: dict[int, dict], stage: str, program: str | None) -> None:
    """Junta as execuções do diário: a rodada de cada saída da pasta e as saídas que uma rodada seguinte sobrescreveu."""

    for number, data in rounds.items():
        for out in data["saidas"]:
            attempt = _is_attempt(PurePosixPath(out["file"]), stage) is not None
            known = by_sha.get(out["sha256"])
            if known is None:
                wall = _wall(out["text"], program)
                by_sha[out["sha256"]] = {
                    "file": out["file"], "line": out["line"] if wall is not None else None,
                    "wall_s": round(wall, 3) if wall is not None else None, "cores": None, "host": None,
                    "version": None, "sha256": out["sha256"], "tipo": "tentativa" if attempt else "auxiliar",
                    "copias": [], "rodada": number, "fonte": FROM_LOG}
                continue
            if known["rodada"] is None:
                known["rodada"] = number
            if known["fonte"] == FROM_LOG and out["file"] not in (known["file"], *known["copias"]):
                known["copias"].append(out["file"])
            if attempt:
                known["tipo"] = "tentativa"


def _drop_refused(by_sha: dict[str, dict], rounds: dict[int, dict]) -> None:
    """Tira a saída do programa que não rodou (código 75). A etapa para nele: numa rodada assim, a única saída sem
    tempo é a dele; com mais de uma, não dá para saber qual é, e todas ficam (o cálculo sai "tempo parcial")."""

    for number, data in rounds.items():
        if _situation(data["fim"]) == BUSY:
            untimed = [sha for sha, e in by_sha.items() if e["rodada"] == number and e["wall_s"] is None]
            if len(untimed) == 1:
                del by_sha[untimed[0]]


def _logged_attempts(rounds: dict[int, dict], stage: str, program: str | None) -> set[int]:
    """Tentativas numeradas que o diário tem da última rodada que calculou, a mesma do ``.polycalc_attempts``. As das
    rodadas anteriores não entram: elas não provam que a tentativa de mesmo número da última foi registrada."""

    for data in reversed(rounds.values()):
        found = {n: _wall(out["text"], program) is not None for out in data["saidas"]
                 if "/" not in out["file"] and (n := _is_attempt(PurePosixPath(out["file"]), stage)) is not None}
        if any(found.values()):   # sem tempo em nenhuma: computador ocupado, ou já dito em "sem a linha de tempo"
            return {n for n in found if n}
    return set()


def _lost_rounds(by_sha: dict[str, dict], rounds: dict[int, dict]) -> tuple[list[str], int]:
    """Motivos de custo que falta por rodada e o número de tentativas sem nenhuma saída registrada."""

    reasons: list[str] = []
    silent = 0
    last = max(rounds, default=0)
    unlogged = any(e["rodada"] is None for e in by_sha.values())   # saídas da pasta que só podem ser da última rodada
    for number, data in rounds.items():
        if number == 0:
            reasons.append("a etapa já tinha saídas antes do diário das rodadas: só elas entram, e pode faltar rodada")
            continue
        situation = _situation(data["fim"])
        empty = not data["saidas"] and not (number == last and unlogged)
        if situation == INTERRUPTED:
            how = f"por sinal (código {data['fim']['rc']})" if data["fim"] else "sem fim registrado, ou ainda rodando"
            reasons.append(f"rodada {number} interrompida ({how}): o tempo do programa que parou não está no custo")
        elif empty and situation in (DONE, FAILED):
            reasons.append(f"rodada {number} ({situation}) sem saída registrada: o tempo dela não está no custo")
        if empty and situation in (DONE, FAILED, INTERRUPTED):
            silent += 1
    return reasons, silent


def measure(folder: str | Path, calc_id: str, stage: str) -> dict:
    """Manifesto de tempo de um cálculo (pasta de etapa)."""

    folder = Path(folder)
    program = STAGE_PROGRAM.get(stage)
    reasons: list[str] = []    # avisos
    missing: list[str] = []    # custo que se sabe que falta: o cálculo não fica "com tempo"
    marker = folder / NOT_APPLICABLE_FILE
    skipped = (stage in NOT_APPLICABLE_STAGES and marker.is_file() and not marker.is_symlink()
               and not os.path.lexists(folder / MAIN_OUTPUT[stage]))

    paths, cap = _outputs(folder)
    if cap:
        missing.append(cap)
    by_sha = _from_folder(folder, stage, program, paths)
    rounds, why = _runs(folder)
    if why:
        missing.append(f"{why}; pode faltar rodada")
    _add_rounds(by_sha, rounds, stage, program)
    _drop_refused(by_sha, rounds)
    lost, silent = _lost_rounds(by_sha, rounds)
    missing += lost
    executions = list(by_sha.values())

    text, why = _small(folder / ATTEMPTS_FILE)
    recorded = int(text) if text is not None and _COUNT.fullmatch(text) else None
    if text is not None and recorded is None:
        why = f"{ATTEMPTS_FILE} ilegível"
    if why:
        reasons.append(why)
    if recorded is not None:
        numbered = {n: path.name for path in paths if path.parent == folder
                    and (n := _is_attempt(PurePosixPath(path.name), stage))}
        # a busca padrão dos resultados traz o xtb.out e o diário, mas não as saídas numeradas
        seen = {n for n in {*numbered, *_logged_attempts(rounds, stage, program)} if n <= recorded}
        if len(seen) < recorded:
            missing.append(f"o run.sh registrou {recorded} tentativa(s), mas só {len(seen)} saída(s) numerada(s) "
                           "estão na pasta ou no diário")
        older = [name for n, name in sorted(numbered.items()) if n > recorded]
        if older and not rounds:   # com o diário, a rodada de cada saída é conhecida
            missing.append(f"{', '.join(older)}: de uma rodada anterior (o run.sh registrou {recorded} tentativa(s) na "
                           "última); entra(m) na soma, mas o resto daquela rodada foi sobrescrito")

    timed = [e for e in executions if e["wall_s"] is not None]
    if skipped:
        verdict = NOT_APPLICABLE
        missing = [f"o run.sh registrou que a etapa não se aplica ({NOT_APPLICABLE_FILE})"]
    elif program not in TIME_PROGRAMS:
        verdict = NO_TIME
        missing.insert(0, f"o PolyCalc não conhece a linha de tempo total do {program}; nada foi inventado"
                       if program else "etapa sem programa conhecido")
    elif not executions:
        verdict = NO_TIME
        missing.insert(0, "nenhuma saída do programa (.out) na pasta")
    else:
        untimed = [e["file"] + (f" (rodada {e['rodada']})" if e["fonte"] == FROM_LOG else "")
                   for e in executions if e["wall_s"] is None]
        if untimed:
            missing.insert(0, f"sem a linha de tempo total do {program}: {', '.join(untimed)}")
        verdict = NO_TIME if not timed else PARTIAL if missing else WITH_TIME

    cores = sorted({e["cores"] for e in executions if e["cores"]})
    text, why = _small(folder / CORES_FILE)
    m = _CORES.fullmatch(text) if text is not None else None
    allocated = {"valor": int(m.group(2)), "fonte": m.group(1)} if m and int(m.group(2)) >= 1 else None
    if text is not None and allocated is None:
        why = f"{CORES_FILE} ilegível"
    if why:
        reasons.append(why)

    hosts = sorted({h for e in executions if (h := e["host"])})
    machine: dict | None = {"valor": hosts, "fonte": execution.FROM_OUTPUT} if hosts else None
    if machine is None:
        text, why = _small(folder / HOST_FILE)
        if text and clean_text(text):
            machine = {"valor": [clean_text(text)], "fonte": execution.FROM_JOB}
        elif why:
            reasons.append(why)

    text, why = _small(folder / TMP_FILE)
    temporaries = text if text in TMP_PLACES else None
    if text is not None and temporaries is None:
        why = f"{TMP_FILE} ilegível"
    if why:
        reasons.append(why)

    versions = sorted({v for e in executions if (v := e["version"])})
    return {"id": calc_id, "stage": stage, "program": program, "versao": versions, "verdict": verdict,
            "custo_s": round(sum(e["wall_s"] for e in timed), 3) if timed and not skipped else None,
            "tentativas": sum(1 for e in executions if e["tipo"] == "tentativa") + silent, "execucoes": executions,
            "nucleos_programa": cores, "nucleos_alocados": allocated, "maquina": machine, "temporarios": temporaries,
            "relogio_run_sh": _clock(rounds), "reasons": missing + reasons}


def build(packages: list[str | Path]) -> dict:
    """Manifesto de tempo de um conjunto de pacotes (pastas com ``<molécula>/<etapa>``), na ordem de nome."""

    calcs: list[dict] = []
    names: list[str] = []
    for package in packages:
        package = Path(package)
        if not package.is_dir():
            raise ManifestError(f"{package}: não é uma pasta de pacote.")
        names.append(package.name)
        found = [measure(folder, calc_id, stage) for calc_id, stage, folder in _calc_folders(package)]
        if not found:
            raise ManifestError(f"{package}: nenhum cálculo (<molécula>/<etapa>) nesta pasta; é a pasta de um pacote?")
        calcs.extend(found)
    ids = [c["id"] for c in calcs]
    if len(set(ids)) != len(ids):
        raise ManifestError("Dois pacotes do conjunto têm o mesmo nome de pasta; renomeie um deles antes de medir.")
    return {"schema": SCHEMA, "conjunto": names, "calculos": calcs, "contagem": count(calcs)}


def count(calcs: list[dict]) -> dict:
    totals = dict.fromkeys(VERDICTS, 0)
    for calc in calcs:
        totals[calc["verdict"]] += 1
    measured = [c["custo_s"] for c in calcs if c["custo_s"] is not None]
    return {"com_tempo": totals[WITH_TIME], "total": totals[WITH_TIME] + totals[PARTIAL] + totals[NO_TIME],
            "tempo_parcial": totals[PARTIAL], "sem_tempo": totals[NO_TIME], "nao_se_aplica": totals[NOT_APPLICABLE],
            "custo_s": round(sum(measured), 3) if measured else None,
            "tentativas": sum(c["tentativas"] for c in calcs if c["verdict"] != NOT_APPLICABLE)}


def summary(totals: dict) -> str:
    cost = "sem custo medido" if totals["custo_s"] is None else f"custo {totals['custo_s']:g} s"
    skipped = totals["nao_se_aplica"]
    return (f"{totals['com_tempo']} de {totals['total']} com tempo ({totals['tempo_parcial']} parcial(is), "
            f"{totals['sem_tempo']} sem tempo); {cost} em {totals['tentativas']} tentativa(s)"
            + (f"; {skipped} não se aplica(m), fora da conta" if skipped else ""))
