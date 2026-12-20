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

**Custo e tentativas.** O custo da etapa (``custo_s``) soma o tempo de **todas** as execuções do programa cujas saídas
estão na pasta: as tentativas da otimização (``xtb_<i>.out``), a reotimização (``xtb.out`` diferente da última
tentativa, ``troca_recusada/``) e as execuções auxiliares (pré-otimização, hessiana, propriedades, teste de
sensibilidade). Cópia idêntica (mesmo SHA-256: ``xtb.out`` copiado da última tentativa, ``geometria_anterior/``) conta
uma vez só. ``tentativas`` conta as execuções distintas do cálculo principal da etapa; tentativa numerada acima do
número que o run.sh registrou (``.polycalc_attempts``) é de uma rodada anterior e fica de fora, com o motivo.

Quando o run.sh rodou a etapa mais de uma vez (``.polycalc_runs``, uma linha por rodada com o relógio do run.sh), as
saídas das rodadas anteriores em geral foram sobrescritas: o tempo delas aparece em ``relogio_run_sh`` (relógio do
run.sh, não do programa), separado do ``custo_s``, sem somar os dois (numa geometria liberada à mão a mesma saída
pode valer para duas rodadas).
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
# Saída do cálculo principal de cada etapa (as tentativas numeradas são <nome>_<i>.out ao lado dela). Só na pasta da
# etapa e nas pastas da troca de geometria: o xtb.out de sens/ é do teste de sensibilidade, uma execução auxiliar.
MAIN_OUTPUT = {**PROOF_FILES, "stda": "stda.out", "dftb": "dftb.out"}
ATTEMPT_DIRS = frozenset({OLD_DIR, REJECTED_DIR})
CORE_SOURCES = ("SLURM_CPUS_ON_NODE", "PBS_NP", "NCPUS", "nproc")
TMP_PLACES = (LOCAL_TMP_VAR, "POLYCALC_SCRATCH", "etapa")
MAX_OUTPUTS = 2000           # saídas lidas por cálculo; acima disso o manifesto para e diz que parou
MAX_RUNS_BYTES = 64 * 1024   # .polycalc_runs: uma linha curta por rodada
MAX_SMALL_BYTES = 256        # registros de uma linha do run.sh

_ORCA_TIME = re.compile(r"TOTAL RUN TIME:\s+(\d{1,9}) days\s+(\d{1,9}) hours\s+(\d{1,9}) minutes\s+(\d{1,9}) seconds"
                        r"\s+(\d{1,9}) msec")
_XTB_TIME = re.compile(r"\*\s*wall-time:\s+(\d{1,9}) d,\s+(\d{1,9}) h,\s+(\d{1,9}) min,\s+(\d{1,9}(?:\.\d{1,9})?) sec")
TIME_PROGRAMS = frozenset({"ORCA", "xtb"})
_RUN_LINE = re.compile(r"wall_s=(\d{1,9}) rc=(-?\d{1,3})")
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
        if program == "ORCA" and (m := _ORCA_TIME.fullmatch(text)):
            d, h, mi, s, ms = (int(x) for x in m.groups())
            wall = (d * 86400 + h * 3600 + mi * 60 + s + ms / 1000, number)
        elif program == "xtb":
            if text == "total:":
                after_total = True
            elif text:
                if after_total and (m := _XTB_TIME.fullmatch(text)):
                    d, h, mi = (int(x) for x in m.groups()[:3])
                    wall = (d * 86400 + h * 3600 + mi * 60 + float(m.group(4)), number)
                after_total = False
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
            if not name.endswith(OUTPUT_SUFFIX) or path.is_symlink() or not path.is_file():
                continue
            if len(found) >= MAX_OUTPUTS:
                return found, f"mais de {MAX_OUTPUTS} saídas: a lista parou na {MAX_OUTPUTS}ª"
            found.append(path)
    return found, None


def _runs(folder: Path) -> tuple[dict | None, str | None]:
    path = folder / RUNS_FILE
    if not os.path.lexists(path):
        return None, None
    if path.is_symlink() or not path.is_file():
        return None, f"{RUNS_FILE} não é um arquivo comum"
    with open(path, "rb") as fh:
        data = fh.read(MAX_RUNS_BYTES + 1)
    if len(data) > MAX_RUNS_BYTES:
        return None, f"{RUNS_FILE} ilegível (maior que {MAX_RUNS_BYTES // 1024} KB)"
    runs = []
    for line in data.decode("ascii", errors="replace").splitlines():
        if not line.strip():
            continue
        m = _RUN_LINE.fullmatch(line.strip())
        if not m:
            return None, f"{RUNS_FILE} ilegível (linha fora do formato wall_s=N rc=N)"
        runs.append({"wall_s": int(m.group(1)), "rc": int(m.group(2))})
    if not runs:
        return None, None
    return {"rodadas": len(runs), "ultima_s": runs[-1]["wall_s"],
            "anteriores_s": sum(r["wall_s"] for r in runs[:-1]), "total_s": sum(r["wall_s"] for r in runs),
            "execucoes": runs}, None


def measure(folder: str | Path, calc_id: str, stage: str) -> dict:
    """Manifesto de tempo de um cálculo (pasta de etapa)."""

    folder = Path(folder)
    program = STAGE_PROGRAM.get(stage)
    reasons: list[str] = []
    marker = folder / NOT_APPLICABLE_FILE
    skipped = (stage in NOT_APPLICABLE_STAGES and marker.is_file() and not marker.is_symlink()
               and not os.path.lexists(folder / MAIN_OUTPUT[stage]))

    text, why = _small(folder / ATTEMPTS_FILE)
    recorded = int(text) if text is not None and _COUNT.fullmatch(text) else None
    if text is not None and recorded is None:
        why = f"{ATTEMPTS_FILE} ilegível"
    if why:
        reasons.append(why)

    paths, cap = _outputs(folder)
    executions: list[dict] = []
    by_sha: dict[str, dict] = {}
    stale: list[str] = []
    numbered: set[int] = set()   # tentativas numeradas na pasta da etapa, cópias incluídas
    for path in paths:
        rel = PurePosixPath(path.relative_to(folder).as_posix())
        attempt = _is_attempt(rel, stage)
        if attempt and len(rel.parts) == 1:
            if recorded is not None and attempt > recorded:
                stale.append(str(rel))
                continue
            numbered.add(attempt)
        digest = sha256_file(path)
        if digest in by_sha:
            by_sha[digest]["copias"].append(str(rel))
            if attempt is not None:   # a cópia de uma tentativa (xtb.out da última, geometria_anterior/) é tentativa
                by_sha[digest]["tipo"] = "tentativa"
            continue
        read = read_output(path, program)
        entry = {"file": str(rel), "line": read["line"], "wall_s": read["wall_s"], "cores": read["cores"],
                 "host": read["host"], "version": read["version"], "sha256": digest,
                 "tipo": "tentativa" if attempt is not None else "auxiliar", "copias": []}
        by_sha[digest] = entry
        executions.append(entry)
    if stale:
        reasons.append(f"{len(stale)} tentativa(s) acima das {recorded} que o run.sh registrou ({', '.join(stale)}): "
                       "de uma rodada anterior, fora da conta")
    if cap:
        reasons.append(cap)

    attempts = sum(1 for e in executions if e["tipo"] == "tentativa")
    if recorded is not None and len(numbered) < recorded:
        reasons.append(f"o run.sh registrou {recorded} tentativa(s), mas só {len(numbered)} saída(s) numerada(s) "
                       "estão na pasta")

    timed = [e for e in executions if e["wall_s"] is not None]
    if skipped:
        verdict = NOT_APPLICABLE
        reasons.insert(0, f"o run.sh registrou que a etapa não se aplica ({NOT_APPLICABLE_FILE})")
    elif program not in TIME_PROGRAMS:
        verdict = NO_TIME
        reasons.insert(0, f"o PolyCalc não conhece a linha de tempo total do {program}; nada foi inventado"
                       if program else "etapa sem programa conhecido")
    elif not executions:
        verdict = NO_TIME
        reasons.insert(0, "nenhuma saída do programa (.out) na pasta")
    elif len(timed) == len(executions):
        verdict = WITH_TIME
    else:
        missing = [e["file"] for e in executions if e["wall_s"] is None]
        verdict = PARTIAL if timed else NO_TIME
        reasons.insert(0, f"sem a linha de tempo total do {program}: {', '.join(missing)}")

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

    clock, why = _runs(folder)
    if why:
        reasons.append(why)
    elif clock and clock["rodadas"] > 1:
        reasons.append(f"o run.sh rodou a etapa {clock['rodadas']} vezes; o tempo das {clock['rodadas'] - 1} "
                       f"rodada(s) anterior(es) ({clock['anteriores_s']} s) é do relógio do run.sh, fora do custo_s")

    versions = sorted({v for e in executions if (v := e["version"])})
    return {"id": calc_id, "stage": stage, "program": program, "versao": versions, "verdict": verdict,
            "custo_s": round(sum(e["wall_s"] for e in timed), 3) if timed and not skipped else None,
            "tentativas": attempts, "execucoes": executions, "nucleos_programa": cores,
            "nucleos_alocados": allocated, "maquina": machine, "temporarios": temporaries,
            "relogio_run_sh": clock, "reasons": reasons}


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
