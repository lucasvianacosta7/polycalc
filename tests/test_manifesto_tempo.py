"""Manifesto de tempo por etapa (pedido 2026-12-20 02h42).

Tudo sintético, gerado aqui: saídas de mentira com as linhas de tempo no formato que o ORCA e o xtb imprimem, pacotes e
moléculas fictícios, máquina "no-sintetico-01" e programas de mentira no run.sh. Nenhum cálculo, host ou resultado real.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

from polycalc import cli
from polycalc.parsers.execution import FROM_JOB, FROM_OUTPUT
from polycalc.pipeline import inputs
from polycalc.pipeline import time_manifest as TT
from polycalc.pipeline.schema import default_config
from polycalc.pipeline.termination_manifest import ManifestError

from .conftest import make_symlink, requires_bash

HOST = "no-sintetico-01"
SHA = [f"{i:064x}" for i in range(1, 10)]   # SHA-256 fictícios, para o diário escrito à mão
XTB_LINE = "* wall-time:     0 d,  0 h,  0 min, {:6.3f} sec"


def orca_out(seconds: tuple[int, int, int, int, int] | None = (0, 1, 2, 3, 456), *, processes: int = 8) -> str:
    lines = ["                                 * O   R   C   A *", "Program Version 0.0.0 - SINTETICO",
             "eco da entrada", f"           *** Program running with {processes} parallel MPI-processes ***",
             "FINAL SINGLE POINT ENERGY      -1.0", "****ORCA TERMINATED NORMALLY****"]
    if seconds is not None:
        d, h, m, s, ms = seconds
        lines.append(f"TOTAL RUN TIME: {d} days {h} hours {m} minutes {s} seconds {ms} msec")
    return "\n".join(lines) + "\n"


def xtb_out(sec: float | None, *, threads: int = 4, host: str | None = HOST, tag: str = "") -> str:
    lines = ["   * xtb version 0.0.0 (sintetico)", f"   omp threads     :  {threads}"]
    if host:
        lines.append(f"   host            : {host}")
    lines += [f"   execução {tag}", " SCC:", " * wall-time:     0 d,  0 h,  9 min,  9.000 sec",
              "   *** GEOMETRY OPTIMIZATION CONVERGED ***", " normal termination of xtb"]
    if sec is not None:
        lines += [" total:", f" * wall-time:     0 d,  0 h,  0 min, {sec:6.3f} sec",
                  " *  cpu-time:     0 d,  0 h,  0 min,  1.000 sec"]
    return "\n".join(lines) + "\n"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _stage(tmp_path: Path, stage_dir: str, pkg: str = "PKG-A", mol: str = "MOL_N1") -> Path:
    folder = tmp_path / pkg / mol / stage_dir
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _measure(folder: Path, stage: str) -> dict:
    return TT.measure(folder, "id", stage)


# --------------------------------------------------------------------------- 1) leitura do tempo e dos núcleos

def test_orca_total_run_time_with_line_cores_machine_and_temporaries(tmp_path):
    folder = _stage(tmp_path, "04_dft")
    _write(folder / "dft.out", orca_out())
    _write(folder / ".polycalc_cores", "SLURM_CPUS_ON_NODE=8\n")
    _write(folder / ".polycalc_host", HOST + "\n")
    _write(folder / ".polycalc_tmp", "POLYCALC_SCRATCH\n")
    calc = _measure(folder, "dft")
    assert calc["verdict"] == TT.WITH_TIME and calc["program"] == "ORCA" and calc["versao"] == ["0.0.0"]
    assert calc["custo_s"] == pytest.approx(3723.456, abs=1e-9)
    (run,) = calc["execucoes"]
    assert run["file"] == "dft.out" and run["line"] == 7 and run["tipo"] == "tentativa"
    assert calc["tentativas"] == 1 and calc["nucleos_programa"] == [8]
    assert calc["nucleos_alocados"] == {"valor": 8, "fonte": "SLURM_CPUS_ON_NODE"}
    assert calc["maquina"] == {"valor": [HOST], "fonte": FROM_JOB}   # o ORCA não imprime a máquina: registro do job
    assert calc["temporarios"] == "POLYCALC_SCRATCH" and calc["reasons"] == []


def test_xtb_total_block_cores_and_machine_from_the_output(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb.out", xtb_out(12.5, threads=6))
    _write(folder / ".polycalc_host", "outro-sintetico\n")
    calc = _measure(folder, "xtb")
    assert calc["verdict"] == TT.WITH_TIME and calc["custo_s"] == pytest.approx(12.5, abs=1e-9)
    assert calc["execucoes"][0]["line"] == 10   # o "* wall-time" do bloco total:, não o do SCC
    assert calc["nucleos_programa"] == [6] and calc["versao"] == ["0.0.0"]
    assert calc["maquina"] == {"valor": [HOST], "fonte": FROM_OUTPUT}   # a saída vale mais que o registro do job


def test_only_the_exact_total_lines_count_and_the_last_one_wins(tmp_path):
    folder = _stage(tmp_path, "04_dft")
    text = orca_out((0, 0, 0, 1, 0)) + "TOTAL RUN TIME: 0 days 0 hours 0 minutes 2 seconds 500 msec\n"
    text += "eco: TOTAL RUN TIME: 9 days 9 hours 9 minutes 9 seconds 9 msec\n"   # não é a linha inteira: não conta
    _write(folder / "dft.out", text)
    assert _measure(folder, "dft")["custo_s"] == pytest.approx(2.5, abs=1e-9)
    xtb = _stage(tmp_path, "01_xtb")
    _write(xtb / "xtb.out", xtb_out(None) + " * wall-time:     0 d,  0 h,  0 min,  3.000 sec\n")
    calc = _measure(xtb, "xtb")
    assert calc["verdict"] == TT.NO_TIME and calc["custo_s"] is None   # wall-time solto, sem "total:", não conta
    assert "sem a linha de tempo total do xtb: xtb.out" in calc["reasons"][0]


@pytest.mark.parametrize(("fields", "seconds"), [
    ((1, 0, 0, 0, 0), 86400.0), ((0, 1, 0, 0, 0), 3600.0), ((0, 0, 1, 0, 0), 60.0), ((0, 0, 0, 1, 0), 1.0),
    ((0, 0, 0, 0, 1), 0.001), ((2, 3, 4, 5, 678), 183845.678)])
def test_every_time_field_is_converted_to_seconds(tmp_path, fields, seconds):
    d, h, m, sec, ms = fields
    orca, xtb = _stage(tmp_path, "04_dft"), _stage(tmp_path, "01_xtb")
    _write(orca / "dft.out", orca_out(fields))
    _write(xtb / "xtb.out", f" total:\n * wall-time: {d:5d} d, {h:2d} h, {m:2d} min, {sec + ms / 1000:6.3f} sec\n")
    assert _measure(orca, "dft")["custo_s"] == pytest.approx(seconds, abs=1e-9)
    assert _measure(xtb, "xtb")["custo_s"] == pytest.approx(seconds, abs=1e-9)


def test_oversized_core_counts_in_the_output_are_ignored(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb.out", xtb_out(4.0).replace("threads     :  4", "threads     :  " + "9" * 3000)
           + "running with " + "9" * 3000 + " parallel MPI-processes\n")
    calc = _measure(folder, "xtb")
    assert calc["custo_s"] == pytest.approx(4.0, abs=1e-9) and calc["nucleos_programa"] == []


# --------------------------------------------------------------------------- 2) tentativas e reotimização

def test_attempts_are_summed_and_the_copy_counts_once(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb_1.out", xtb_out(10.0, tag="1"))
    _write(folder / "xtb_2.out", xtb_out(20.25, tag="2"))
    shutil.copy(folder / "xtb_2.out", folder / "xtb.out")
    _write(folder / ".polycalc_attempts", "2\n")
    calc = _measure(folder, "xtb")
    assert calc["custo_s"] == pytest.approx(30.25, abs=1e-9) and calc["tentativas"] == 2
    assert sorted(e["file"] for e in calc["execucoes"]) == ["xtb.out", "xtb_1.out"]
    assert [e["copias"] for e in calc["execucoes"] if e["file"] == "xtb.out"] == [["xtb_2.out"]]
    assert calc["reasons"] == []


def test_attempt_above_the_recorded_count_counts_and_the_cost_is_partial(tmp_path):
    """Pacote sem o diário das rodadas: a tentativa velha entra na soma, e o que foi sobrescrito é dito."""
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb_1.out", xtb_out(10.0, tag="1"))
    _write(folder / "xtb_2.out", xtb_out(99.0, tag="velha"))
    shutil.copy(folder / "xtb_1.out", folder / "xtb.out")
    _write(folder / ".polycalc_attempts", "1\n")
    calc = _measure(folder, "xtb")
    assert calc["custo_s"] == pytest.approx(109.0, abs=1e-9) and calc["tentativas"] == 2
    assert calc["verdict"] == TT.PARTIAL and "xtb_2.out: de uma rodada anterior" in calc["reasons"][0]


def test_missing_numbered_attempt_makes_the_time_partial(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb_2.out", xtb_out(5.0))
    _write(folder / ".polycalc_attempts", "2\n")
    calc = _measure(folder, "xtb")
    assert calc["verdict"] == TT.PARTIAL and "registrou 2 tentativa(s), mas só 1" in calc["reasons"][0]


def test_numbered_attempts_that_only_the_log_has_are_not_missing(tmp_path):
    """A busca padrão dos resultados traz o xtb.out e o diário, mas não as saídas numeradas."""
    last = xtb_out(4.0)
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb.out", last)
    _write(folder / ".polycalc_attempts", "2\n")
    sha = hashlib.sha256(last.encode()).hexdigest()
    first = _out_line(1, SHA[0], "xtb_1.out", XTB_LINE.format(9.0))
    copies = [_out_line(1, sha, name, XTB_LINE.format(4.0)) for name in ("xtb.out", "xtb_2.out")]
    end = "fim rodada=1 wall_s=14 rc=0 reaproveitou=0"
    _write(folder / ".polycalc_runs", _log("inicio rodada=1", copies[0], first, copies[1], end))
    calc = _measure(folder, "xtb")
    assert calc["verdict"] == TT.WITH_TIME and calc["reasons"] == []
    assert calc["custo_s"] == pytest.approx(13.0, abs=1e-9) and calc["tentativas"] == 2
    _write(folder / ".polycalc_runs", _log("inicio rodada=1", *copies, end))
    calc = _measure(folder, "xtb")
    assert calc["verdict"] == TT.PARTIAL and "registrou 2 tentativa(s), mas só 1" in calc["reasons"][0]


@pytest.mark.parametrize(("second", "lost"), [
    ([("xtb.out", 5.0), ("xtb_2.out", 5.0)], True),          # a xtb_1 da rodada 2 não foi registrada; a da 1 não a prova
    ([("xtb_1.out", 3.0), ("xtb_2.out", 5.0)], False),
    ([("troca_recusada/xtb_1.out", 3.0), ("xtb_2.out", 5.0)], True),
])
def test_attempts_of_an_older_round_do_not_hide_a_lost_one(tmp_path, second, lost):
    _write(_stage(tmp_path, "01_xtb") / ".polycalc_attempts", "2\n")
    calc = _with_log(tmp_path, "inicio rodada=1", _out_line(1, SHA[0], "xtb_1.out", XTB_LINE.format(30.0)),
                     _out_line(1, SHA[1], "xtb_2.out", XTB_LINE.format(20.0)),
                     "fim rodada=1 wall_s=50 rc=1 reaproveitou=0", "inicio rodada=2",
                     *(_out_line(2, SHA[2 + int(sec)], name, XTB_LINE.format(sec)) for name, sec in second),
                     "fim rodada=2 wall_s=9 rc=0 reaproveitou=0")
    assert calc["verdict"] == (TT.PARTIAL if lost else TT.WITH_TIME), calc["reasons"]
    assert any("registrou 2 tentativa(s), mas só 1" in r for r in calc["reasons"]) == lost


def test_attempt_count_stays_with_the_round_that_ran_before_a_busy_one(tmp_path):
    _write(_stage(tmp_path, "01_xtb") / ".polycalc_attempts", "2\n")
    calc = _with_log(tmp_path, "inicio rodada=1", _out_line(1, SHA[0], "xtb_1.out", XTB_LINE.format(30.0)),
                     _out_line(1, SHA[1], "xtb_2.out", XTB_LINE.format(20.0)),
                     "fim rodada=1 wall_s=50 rc=1 reaproveitou=0", "inicio rodada=2", _out_line(2, SHA[2], "xtb_1.out"),
                     "fim rodada=2 wall_s=1 rc=75 reaproveitou=0")
    assert calc["verdict"] == TT.WITH_TIME, calc["reasons"]
    assert calc["custo_s"] == pytest.approx(54.0, abs=1e-9)


def test_an_older_numbered_output_does_not_stand_for_a_missing_attempt(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb_2.out", xtb_out(5.0))
    _write(folder / ".polycalc_attempts", "1\n")
    calc = _measure(folder, "xtb")
    assert calc["verdict"] == TT.PARTIAL and "registrou 1 tentativa(s), mas só 0" in calc["reasons"][0]


def test_the_mode_list_of_the_hessian_is_not_an_execution(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    for name, text in (("xtb.out", xtb_out(4.0)), ("hess/hess.out", xtb_out(3.0)), ("hess/g98.out", "modos\n"),
                       ("hess2/g98.out", "outros modos\n")):
        _write(folder / name, text)
    calc = _measure(folder, "xtb")
    assert calc["verdict"] == TT.WITH_TIME and calc["reasons"] == []
    assert [e["file"] for e in calc["execucoes"]] == ["xtb.out", "hess/hess.out"]
    # também num diário que a tenha: na rodada ocupada, a única saída sem tempo é a do programa que não rodou
    _write(folder / ".polycalc_runs", _log(
        "inicio rodada=1", _out_line(1, SHA[0], "hess/g98.out"), _out_line(1, SHA[1], "props.out"),
        "fim rodada=1 wall_s=9 rc=75 reaproveitou=0", "inicio rodada=2", "fim rodada=2 wall_s=7 rc=0 reaproveitou=0"))
    calc = _measure(folder, "xtb")
    assert calc["verdict"] == TT.WITH_TIME and calc["custo_s"] == pytest.approx(7.0, abs=1e-9), calc["reasons"]


def test_reoptimization_and_rejected_swap_are_attempts_and_auxiliaries_count_in_the_cost(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb_1.out", xtb_out(10.0, tag="1"))
    (folder / "geometria_anterior").mkdir()
    shutil.copy(folder / "xtb_1.out", folder / "geometria_anterior" / "xtb.out")   # cópia: conta uma vez
    _write(folder / "xtb.out", xtb_out(5.0, tag="reotimização"))
    _write(folder / "troca_recusada" / "xtb.out", xtb_out(7.0, tag="recusada"))
    _write(folder / "sens" / "xtb.out", xtb_out(1.5, tag="sensibilidade"))   # teste de sensibilidade: auxiliar
    _write(folder / "gfnff" / "pre.out", xtb_out(0.5, tag="pré"))
    _write(folder / "props.out", xtb_out(0.25, tag="props"))
    _write(folder / ".polycalc_attempts", "1\n")
    calc = _measure(folder, "xtb")
    assert calc["tentativas"] == 3   # xtb_1, a reotimização e a troca recusada
    assert calc["custo_s"] == pytest.approx(10 + 5 + 7 + 1.5 + 0.5 + 0.25, abs=1e-9)
    kinds = {e["file"]: e["tipo"] for e in calc["execucoes"]}
    assert kinds["sens/xtb.out"] == kinds["gfnff/pre.out"] == kinds["props.out"] == "auxiliar"
    assert "geometria_anterior/xtb.out" in next(e["copias"] for e in calc["execucoes"] if e["file"] == "xtb_1.out")


def test_copy_of_an_attempt_found_first_elsewhere_still_counts_as_attempt(tmp_path):
    """A ordem da busca não muda a conta: a cópia achada antes (outra pasta) vira a tentativa que ela copia."""
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "geometria_anterior" / "xtb.out", xtb_out(8.0, tag="anterior"))
    _write(folder / "copia" / "xtb.out", (folder / "geometria_anterior" / "xtb.out").read_text())
    calc = _measure(folder, "xtb")
    assert calc["tentativas"] == 1 and calc["custo_s"] == pytest.approx(8.0, abs=1e-9)
    assert [(e["file"], e["tipo"], e["copias"]) for e in calc["execucoes"]] == [
        ("copia/xtb.out", "tentativa", ["geometria_anterior/xtb.out"])]


# --------------------------------------------------------------------------- 3) sem tempo, parcial, não se aplica

@pytest.mark.parametrize(("stage_dir", "stage", "name", "program"),
                         [("02_stda", "stda", "stda.out", "stda"), ("03_dftb", "dftb", "dftb.out", "DFTB+")])
def test_programs_without_a_known_time_line_are_without_time(tmp_path, stage_dir, stage, name, program):
    """Nada é inventado: nem uma linha que parece a do ORCA vira tempo numa saída do sTDA ou do DFTB+."""
    folder = _stage(tmp_path, stage_dir)
    _write(folder / name, orca_out())
    calc = _measure(folder, stage)
    assert calc["verdict"] == TT.NO_TIME and calc["custo_s"] is None and calc["program"] == program
    assert calc["reasons"][0] == f"o PolyCalc não conhece a linha de tempo total do {program}; nada foi inventado"
    assert all(e["wall_s"] is None for e in calc["execucoes"])


def test_partial_and_empty_folders(tmp_path):
    folder = _stage(tmp_path, "04_dft")
    _write(folder / "dft.out", orca_out())
    _write(folder / "freq.out", orca_out(None))
    calc = _measure(folder, "dft")
    assert calc["verdict"] == TT.PARTIAL and calc["custo_s"] == pytest.approx(3723.456, abs=1e-9)
    assert calc["reasons"][0] == "sem a linha de tempo total do ORCA: freq.out"
    empty = _stage(tmp_path, "05_tddft")
    calc = _measure(empty, "tddft")
    assert calc["verdict"] == TT.NO_TIME and calc["reasons"][0] == "nenhuma saída do programa (.out) na pasta"


def test_scan_not_applicable_is_out_of_the_count(tmp_path):
    folder = _stage(tmp_path, "07_scan")
    _write(folder / ".not_applicable", "N=1\n")
    _write(folder / "aux.out", xtb_out(3.0))
    calc = _measure(folder, "scan")
    assert calc["verdict"] == TT.NOT_APPLICABLE and calc["custo_s"] is None
    _write(folder / "scan.out", xtb_out(None))   # com a saída da varredura, ela rodou: o marcador não vale
    assert _measure(folder, "scan")["verdict"] == TT.PARTIAL
    other = _stage(tmp_path, "01_xtb")
    _write(other / ".not_applicable", "N=1\n")   # nem noutra etapa
    assert _measure(other, "xtb")["verdict"] == TT.NO_TIME
    totals = TT.count([calc])
    assert totals["total"] == 0 and totals["nao_se_aplica"] == 1 and totals["tentativas"] == 0


# --------------------------------------------------------------------------- 4) registros do run.sh

def _log(*lines: str) -> str:
    return "\n".join(lines) + "\n"


def _out_line(n: int, sha: str, name: str, time_line: str = "", line: int = 10) -> str:
    return f"saida rodada={n} sha256={sha} arquivo={name} linha={line if time_line else 0} tempo={time_line}"


def _with_log(tmp_path: Path, *lines: str) -> dict:
    """Etapa xTB com uma saída de 4 s na pasta (a rodada que ficou) e este diário."""
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb.out", xtb_out(4.0))
    _write(folder / ".polycalc_runs", _log(*lines))
    return _measure(folder, "xtb")


def test_overwritten_outputs_of_a_previous_round_enter_the_cost_from_the_log(tmp_path):
    calc = _with_log(tmp_path, "inicio rodada=1", _out_line(1, SHA[0], "xtb.out", XTB_LINE.format(30.0)),
                     _out_line(1, SHA[0], "xtb_1.out", XTB_LINE.format(30.0)),
                     _out_line(1, SHA[1], "props.out", XTB_LINE.format(0.5)),
                     "fim rodada=1 wall_s=33 rc=1 reaproveitou=0", "inicio rodada=2",
                     "fim rodada=2 wall_s=5 rc=0 reaproveitou=0")
    assert calc["verdict"] == TT.WITH_TIME and calc["reasons"] == []
    assert calc["custo_s"] == pytest.approx(34.5, abs=1e-9) and calc["tentativas"] == 2   # o relógio (38 s) não entra
    old = next(e for e in calc["execucoes"] if e["sha256"] == SHA[0])
    assert (old["file"], old["copias"], old["line"], old["rodada"]) == ("xtb.out", ["xtb_1.out"], 10, 1)
    assert old["fonte"] == TT.FROM_LOG and calc["execucoes"][0]["fonte"] == TT.FROM_FILE
    assert calc["relogio_run_sh"] == {"rodadas": 2, "total_s": 38, "execucoes": [
        {"rodada": 1, "situacao": TT.FAILED, "rc": 1, "wall_s": 33},
        {"rodada": 2, "situacao": TT.DONE, "rc": 0, "wall_s": 5}]}


@pytest.mark.parametrize(("first", "reason", "attempts"), [
    ([], "rodada 1 interrompida (sem fim registrado, ou ainda rodando)", 2),
    (["fim rodada=1 wall_s=9 rc=143 reaproveitou=0"], "rodada 1 interrompida (por sinal (código 143))", 2),
    (["fim rodada=1 wall_s=9 rc=1 reaproveitou=0"], "rodada 1 (falhou) sem saída registrada", 2),
    ([_out_line(1, SHA[0], "xtb_1.out"), "fim rodada=1 wall_s=9 rc=1 reaproveitou=0"],
     "sem a linha de tempo total do xtb: xtb_1.out (rodada 1)", 2),
    ([_out_line(1, SHA[0], "xtb_1.out", XTB_LINE.format(9.0)), "fim rodada=1 wall_s=9 rc=137 reaproveitou=0"],
     "rodada 1 interrompida (por sinal (código 137))", 2),
])
def test_a_round_with_unknown_cost_makes_the_time_partial(tmp_path, first, reason, attempts):
    calc = _with_log(tmp_path, "inicio rodada=1", *first, "inicio rodada=2",
                     "fim rodada=2 wall_s=5 rc=0 reaproveitou=0")
    assert calc["verdict"] == TT.PARTIAL and calc["reasons"][0].startswith(reason)
    assert calc["tentativas"] == attempts


def test_outputs_older_than_the_log_count_and_the_time_is_partial(tmp_path):
    calc = _with_log(tmp_path, _out_line(0, SHA[0], "xtb.out", XTB_LINE.format(7.0)), "inicio rodada=1",
                     "fim rodada=1 wall_s=5 rc=0 reaproveitou=0")
    assert calc["custo_s"] == pytest.approx(11.0, abs=1e-9) and calc["verdict"] == TT.PARTIAL
    assert "antes do diário" in calc["reasons"][0] and calc["relogio_run_sh"]["rodadas"] == 1


def test_busy_machine_and_reused_geometry_are_not_lost_attempts(tmp_path):
    """Código 75 (o programa não rodou) e geometria liberada à mão (reaproveita a saída): nada falta no custo."""
    calc = _with_log(tmp_path, "inicio rodada=1", _out_line(1, SHA[0], "xtb_1.out"),
                     "fim rodada=1 wall_s=2 rc=75 reaproveitou=0", "inicio rodada=2",
                     "fim rodada=2 wall_s=5 rc=1 reaproveitou=0", "inicio rodada=3",
                     "fim rodada=3 wall_s=0 rc=0 reaproveitou=1")
    assert [r["situacao"] for r in calc["relogio_run_sh"]["execucoes"]] == [TT.BUSY, TT.FAILED, TT.REUSED]
    assert calc["reasons"] == ["rodada 2 (falhou) sem saída registrada: o tempo dela não está no custo"]
    both = _with_log(tmp_path, "inicio rodada=1", _out_line(1, SHA[0], "xtb_1.out"),
                     "fim rodada=1 wall_s=2 rc=75 reaproveitou=0", "inicio rodada=2",
                     "fim rodada=2 wall_s=0 rc=0 reaproveitou=1")
    assert both["verdict"] == TT.WITH_TIME and both["tentativas"] == 1 and both["reasons"] == []


def test_busy_round_keeps_what_ran_and_two_outputs_without_time_stay_partial(tmp_path):
    end = ["fim rodada=1 wall_s=12 rc=75 reaproveitou=0", "inicio rodada=2", "fim rodada=2 wall_s=5 rc=0 reaproveitou=0"]
    calc = _with_log(tmp_path, "inicio rodada=1", _out_line(1, SHA[0], "xtb_1.out", XTB_LINE.format(10.0)),
                     _out_line(1, SHA[1], "props.out"), *end)
    assert calc["verdict"] == TT.WITH_TIME and calc["custo_s"] == pytest.approx(14.0, abs=1e-9)
    calc = _with_log(tmp_path, "inicio rodada=1", _out_line(1, SHA[0], "xtb_1.out"), _out_line(1, SHA[1], "xtb_2.out"),
                     *end)
    assert calc["verdict"] == TT.PARTIAL and calc["tentativas"] == 3   # uma das duas rodou e não disse o tempo
    assert "xtb_1.out (rodada 1), xtb_2.out (rodada 1)" in calc["reasons"][0]


@pytest.mark.parametrize(("name", "text", "why"), [
    (".polycalc_cores", "SLURM_CPUS_ON_NODE=oito", ".polycalc_cores ilegível"),
    (".polycalc_cores", "SLURM_CPUS_ON_NODE=0", ".polycalc_cores ilegível"),
    (".polycalc_tmp", "/um/caminho/qualquer", ".polycalc_tmp ilegível"),
    (".polycalc_tmp", "x" * 300, ".polycalc_tmp ilegível (maior que 256 bytes)"),
    (".polycalc_attempts", "dois", ".polycalc_attempts ilegível"),
    (".polycalc_runs", "rm -rf /\ninicio rodada=" + "9" * 5000 + "\n",
     ".polycalc_runs: 2 linha(s) ilegível(is); pode faltar rodada"),
    (".polycalc_runs", "inicio rodada=1\n" * 70000, ".polycalc_runs ilegível (maior que 1024 KB); pode faltar rodada"),
])
def test_malformed_records_are_said_and_not_used(tmp_path, name, text, why):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb.out", xtb_out(4.0))
    _write(folder / name, text)
    calc = _measure(folder, "xtb")
    assert why in calc["reasons"]
    assert calc["verdict"] == (TT.PARTIAL if name == ".polycalc_runs" else TT.WITH_TIME)
    assert calc["nucleos_alocados"] is None and calc["temporarios"] is None and calc["relogio_run_sh"] is None


def test_empty_records_are_absent_and_links_are_not_followed(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb.out", xtb_out(4.0, host=None))
    _write(folder / ".polycalc_cores", "")   # o computador não deu a informação
    _write(folder / ".polycalc_host", "\n")
    outside = _write(tmp_path / "fora" / "x.txt", "SLURM_CPUS_ON_NODE=4")
    make_symlink(folder / ".polycalc_tmp", outside)
    make_symlink(folder / "link.out", _write(tmp_path / "fora" / "y.out", xtb_out(50.0)))
    calc = _measure(folder, "xtb")
    assert calc["nucleos_alocados"] is None and calc["maquina"] is None and calc["temporarios"] is None
    assert calc["reasons"] == [".polycalc_tmp não é um arquivo comum"]
    assert [e["file"] for e in calc["execucoes"]] == ["xtb.out"] and calc["custo_s"] == pytest.approx(4.0)


def test_output_cap_stops_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(TT, "MAX_OUTPUTS", 2)
    folder = _stage(tmp_path, "01_xtb")
    for i in range(3):
        _write(folder / f"aux{i}.out", xtb_out(1.0, tag=str(i)))
    calc = _measure(folder, "xtb")
    assert len(calc["execucoes"]) == 2 and "mais de 2 saídas: a lista parou na 2ª" in calc["reasons"]
    assert calc["verdict"] == TT.PARTIAL


# --------------------------------------------------------------------------- 5) conjunto e linha de comando

def _package(tmp_path: Path, pkg: str = "PKG-A") -> Path:
    _write(_stage(tmp_path, "01_xtb", pkg) / "xtb.out", xtb_out(2.0))
    _write(_stage(tmp_path, "04_dft", pkg) / "dft.out", orca_out())
    return tmp_path / pkg


def test_build_and_count(tmp_path):
    manifest = TT.build([_package(tmp_path)])
    assert manifest["schema"] == TT.SCHEMA and manifest["conjunto"] == ["PKG-A"]
    assert [c["id"] for c in manifest["calculos"]] == ["PKG-A/MOL_N1/01_xtb", "PKG-A/MOL_N1/04_dft"]
    totals = manifest["contagem"]
    assert totals["com_tempo"] == totals["total"] == 2 and totals["tentativas"] == 2
    assert totals["custo_s"] == pytest.approx(3725.456, abs=1e-9)
    assert TT.summary(totals) == "2 de 2 com tempo (0 parcial(is), 0 sem tempo); custo 3725.46 s em 2 tentativa(s)"


def test_count_has_the_partial_ones_in_the_total_and_equal_names_are_refused(tmp_path):
    package = _package(tmp_path)
    _write(package / "MOL_N1" / "04_dft" / "freq.out", orca_out(None))
    totals = TT.build([package])["contagem"]
    assert (totals["com_tempo"], totals["tempo_parcial"], totals["total"]) == (1, 1, 2)
    assert TT.summary(totals).startswith("1 de 2 com tempo (1 parcial(is), 0 sem tempo)")
    assert cli.main(["manifesto-tempo", str(package)]) == 1
    with pytest.raises(ManifestError, match="mesmo nome de pasta"):
        TT.build([package, _package(tmp_path / "outro")])


def test_cli_cleans_folder_and_machine_names(tmp_path, capsys):
    folder = _stage(tmp_path, "04_dft", mol="MOL\x1b[31m_N1")
    _write(folder / "dft.out", orca_out())
    _write(folder / ".polycalc_host", "no\x1b]0;x\x07-01\n")
    assert cli.main(["manifesto-tempo", str(tmp_path / "PKG-A")]) == 0
    text = capsys.readouterr().out
    assert "\x1b" not in text and "\x07" not in text and "MOL_N1" in text


def test_cli_exit_codes_and_json(tmp_path, capsys):
    pkg = _package(tmp_path)
    out = tmp_path / "t.json"
    assert cli.main(["manifesto-tempo", str(pkg), "--saida", str(out)]) == 0
    text = capsys.readouterr().out
    assert "COM TEMPO" in text and "Nada foi alterado nas pastas." in text
    assert json.loads(out.read_text(encoding="utf-8"))["schema"] == TT.SCHEMA
    _write(_stage(tmp_path, "02_stda") / "stda.out", "sTDA sintético\x1b[31m\n")
    assert cli.main(["manifesto-tempo", str(pkg)]) == 1
    text = capsys.readouterr().out
    assert "SEM TEMPO" in text and "\x1b" not in text
    assert cli.main(["manifesto-tempo", str(tmp_path / "nao-existe")]) == 2


# --------------------------------------------------------------------------- 6) run.sh: registros e disco local

def _fake(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items()
            if k not in ("POLYCALC_SCRATCH", inputs.LOCAL_TMP_VAR, "SLURM_CPUS_ON_NODE", "PBS_NP", "NCPUS")}


def _run(root: Path, env: dict[str, str]) -> str:
    run = subprocess.run(["bash", str(root / "run.sh")], capture_output=True, text=True, check=True,
                         env={**_clean_env(), **env})
    return run.stdout + run.stderr


@requires_bash
@pytest.mark.parametrize(("env", "expected"), [
    ({"SLURM_CPUS_ON_NODE": "3", "PBS_NP": "5", "NCPUS": "7"}, "SLURM_CPUS_ON_NODE=3"),
    ({"PBS_NP": "5", "NCPUS": "7"}, "PBS_NP=5"), ({"NCPUS": "7"}, "NCPUS=7"), ({}, "nproc=9")])
def test_run_sh_records_allocated_cores_and_resumes_without_a_new_round(tmp_path, env, expected):
    stage = tmp_path / "MOL_N1" / "01_xtb"
    stage.mkdir(parents=True)
    (stage / ".polycalc_tmp").write_text("POLYCALC_SCRATCH\n")   # de uma rodada anterior: não vale para esta
    bins = tmp_path / "bin"
    bins.mkdir()
    _fake(bins, "nproc", "#!/bin/sh\necho 9\n")
    (tmp_path / "run.sh").write_text(inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora") + (
        "stage_x() { echo ok > resultado.txt; }\nresult_x() { test -s resultado.txt; }\n"
        'run_stage MOL_N1 01_xtb "" stage_x result_x resultado.txt\n'))
    env = {**env, "PATH": f"{bins}{os.pathsep}{os.environ['PATH']}"}
    _run(tmp_path, env)
    _run(tmp_path, env)   # já concluída: a retomada não roda a etapa nem conta rodada
    calc = _measure(stage, "xtb")
    source, value = expected.split("=")
    assert calc["nucleos_alocados"] == {"valor": int(value), "fonte": source} and calc["temporarios"] == "etapa"
    assert calc["relogio_run_sh"]["rodadas"] == 1


# O programa de mentira imprime <n>.out na n-ésima chamada e, se houver, roda <n>.sh (sinal, código, espera).
FAKE_PROGRAM = """#!/usr/bin/env bash
n=$(( $(cat "$FAKE_DIR/n" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$FAKE_DIR/n"
echo x > xtbopt.xyz; echo x > dft.xyz
cat "$FAKE_DIR/$n.out"
if [ -f "$FAKE_DIR/$n.sh" ]; then . "$FAKE_DIR/$n.sh"; fi
"""


def _real_package(tmp_path: Path, stage: str, calls: list[tuple[str, str]], **params) -> tuple[Path, Path, dict[str, str]]:
    """Pacote com o script de verdade da etapa (xtb ou dft) e o programa de mentira: (raiz, pasta da etapa, ambiente)."""
    fake = tmp_path / "fake"
    fake.mkdir()
    for n, (text, script) in enumerate(calls, start=1):
        _write(fake / f"{n}.out", text)
        if script:
            _write(fake / f"{n}.sh", script)
    program = str(_fake(fake, "programa", FAKE_PROGRAM))
    root = tmp_path / "pkg"
    folder = root / "MOL_N1" / inputs.STAGE_DIRS[stage]
    folder.mkdir(parents=True)
    prm = {**default_config()["stages"][stage]["params"], **params}
    if stage == "dft":
        prm["geometry"] = "ff"
        _write(folder / "dft.inp", "! SP\n")
        body = inputs.orca_stage_script("dft", prm)
    else:
        prm.update({"hessian_max_n": 0, "vipea": False, "quad_centered": False, "gfnff_preopt_min_n": 0,
                    "sensitivity_shift_deg": 0, **params})
        body = inputs.xtb_stage_script(prm)
    _write(root / "MOL_N1" / "00_ff" / "geom.xyz", "2\nficticia\nH 0 0 0\nH 0 0 0.74\n")
    result = inputs.STAGE_RESULT[stage]
    _write(root / "run.sh", inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora") + (
        f"stage_s() {{\n{body}\n}}\nresult_s() {{ {result[1]}; }}\n"
        f'run_stage MOL_N1 {folder.name} "" stage_s result_s {result[0]}\n'))
    return root, folder, {"XTB": program, "ORCA": program, "FAKE_DIR": str(fake)}


def _failed_orca(seconds: int) -> str:
    return orca_out((0, 0, 0, seconds, 0)).replace("****ORCA TERMINATED NORMALLY****", "erro sintético")


@requires_bash
@pytest.mark.parametrize("scratch", [False, True])
def test_orca_that_failed_and_was_run_again_sums_both_rounds(tmp_path, scratch):
    root, stage, env = _real_package(tmp_path, "dft", [(_failed_orca(40), "exit 1"), (orca_out((0, 0, 0, 10, 0)), "")])
    if scratch:
        (tmp_path / "disco").mkdir()
        env["POLYCALC_SCRATCH"] = str(tmp_path / "disco")
    _run(root, env)
    assert (stage / ".polycalc_status").read_text().strip() == "failed"
    out = _run(root, env)
    assert (stage / ".polycalc_status").read_text().strip() == "completed", out
    calc = _measure(stage, "dft")
    assert calc["verdict"] == TT.WITH_TIME, calc["reasons"]
    assert calc["custo_s"] == pytest.approx(50.0, abs=1e-9) and calc["tentativas"] == 2
    assert [(e["rodada"], e["wall_s"], e["fonte"]) for e in calc["execucoes"]] == [
        (2, 10.0, TT.FROM_FILE), (1, 40.0, TT.FROM_LOG)]
    assert calc["temporarios"] == ("POLYCALC_SCRATCH" if scratch else "etapa")


@requires_bash
def test_xtb_attempts_of_a_round_that_did_not_converge_stay_in_the_cost(tmp_path):
    def unfinished(sec: float, tag: str) -> str:
        return xtb_out(sec, tag=tag).replace("GEOMETRY OPTIMIZATION CONVERGED", "FAILED TO CONVERGE")

    root, stage, env = _real_package(tmp_path, "xtb", [
        (unfinished(10.0, "a").replace("\n", "\r\n"), ""), (unfinished(20.0, "b"), ""), (unfinished(30.0, "c"), ""),
        (xtb_out(40.0, tag="d"), "")], max_restarts=3)
    _run(root, env)
    out = _run(root, env)
    assert (stage / ".polycalc_status").read_text().strip() == "completed", out
    calc = _measure(stage, "xtb")
    assert calc["verdict"] == TT.WITH_TIME, calc["reasons"]
    assert calc["custo_s"] == pytest.approx(100.0, abs=1e-9) and calc["tentativas"] == 4
    assert {e["wall_s"]: e["rodada"] for e in calc["execucoes"]} == {10.0: 1, 20.0: 1, 30.0: 1, 40.0: 2}
    logged = [line.split(" sha256=")[1] for line in (stage / ".polycalc_runs").read_text().splitlines()
              if line.startswith("saida ")]
    assert len(logged) == len(set(logged)) == 6   # a saída que sobrou da rodada 1 não é registrada de novo na 2


@requires_bash
@pytest.mark.parametrize(("sig", "how"), [(signal.SIGTERM, "por sinal (código 143)"),
                                          (signal.SIGKILL, "sem fim registrado, ou ainda rodando")])
def test_job_killed_by_the_queue_and_run_again_is_partial_with_both_attempts(tmp_path, sig, how):
    root, stage, env = _real_package(tmp_path, "dft", [
        ("saída cortada, sintética\n", ': > "$FAKE_DIR/rodando"; sleep 30'), (orca_out((0, 0, 0, 10, 0)), "")])
    proc = subprocess.Popen(["bash", str(root / "run.sh")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True, env={**_clean_env(), **env})
    deadline = time.monotonic() + 20
    while not (tmp_path / "fake" / "rodando").is_file():
        assert time.monotonic() < deadline and proc.poll() is None, "a etapa não começou"
        time.sleep(0.05)
    os.killpg(proc.pid, sig)
    proc.wait(timeout=20)
    first = _measure(stage, "dft")
    assert first["verdict"] == TT.NO_TIME and any(how in r for r in first["reasons"])
    _run(root, env)
    calc = _measure(stage, "dft")
    assert calc["verdict"] == TT.PARTIAL and calc["custo_s"] == pytest.approx(10.0, abs=1e-9)
    assert calc["tentativas"] == 2 and any(f"rodada 1 interrompida ({how})" in r for r in calc["reasons"])


@requires_bash
def test_busy_machine_then_a_good_round_is_complete(tmp_path):
    root, stage, env = _real_package(tmp_path, "dft", [("", "exit 75"), (orca_out((0, 0, 0, 10, 0)), "")])
    _run(root, env)
    first = _measure(stage, "dft")
    assert first["verdict"] == TT.NO_TIME and first["tentativas"] == 0
    _run(root, env)
    calc = _measure(stage, "dft")
    assert calc["verdict"] == TT.WITH_TIME and calc["tentativas"] == 1 and calc["custo_s"] == pytest.approx(10.0)


MACHINE_A = {".polycalc_host": "maquina-a", ".polycalc_os": "sistema-a", ".polycalc_tmp": "POLYCALC_SCRATCH"}


def _on_machine_a(stage: Path) -> None:
    for name, value in MACHINE_A.items():
        _write(stage / name, value + "\n")


def _records(stage: Path) -> dict[str, str]:
    return {name: (stage / name).read_text().strip() for name in MACHINE_A}


@requires_bash
def test_busy_round_keeps_the_machine_of_the_round_that_ran(tmp_path):
    root, stage, env = _real_package(tmp_path, "dft", [(_failed_orca(40), "exit 1"), ("", "exit 75"),
                                                       (orca_out((0, 0, 0, 10, 0)), "")])
    _run(root, {**env, "SLURM_CPUS_ON_NODE": "16"})
    _on_machine_a(stage)
    _run(root, {**env, "SLURM_CPUS_ON_NODE": "2"})
    assert (stage / ".polycalc_exit_code").read_text().strip() == "75" and _records(stage) == MACHINE_A
    calc = _measure(stage, "dft")
    assert calc["verdict"] == TT.WITH_TIME and calc["custo_s"] == pytest.approx(40.0), calc["reasons"]
    assert calc["nucleos_alocados"] == {"valor": 16, "fonte": "SLURM_CPUS_ON_NODE"}
    assert [r["situacao"] for r in calc["relogio_run_sh"]["execucoes"]] == [TT.FAILED, TT.BUSY]
    _run(root, {**env, "SLURM_CPUS_ON_NODE": "2"})   # a rodada que calcula grava a máquina dela
    calc = _measure(stage, "dft")
    assert calc["nucleos_alocados"]["valor"] == 2 and calc["maquina"]["valor"] != ["maquina-a"]
    assert calc["custo_s"] == pytest.approx(50.0)


@requires_bash
def test_busy_first_round_has_no_machine_and_one_that_calculated_before_the_wait_keeps_its_own(tmp_path):
    root, stage, env = _real_package(tmp_path, "xtb", [
        ("", "exit 75"), (xtb_out(5.0).replace("OPTIMIZATION CONVERGED", "SEM CONVERGIR"), ""), ("", "exit 75")],
        max_restarts=3)
    _run(root, {**env, "SLURM_CPUS_ON_NODE": "16"})
    assert not any((stage / f".polycalc_{name}").exists() for name in ("host", "os", "cores", "tmp"))
    _on_machine_a(stage)
    _write(stage / ".polycalc_cores", "SLURM_CPUS_ON_NODE=16\n")
    _run(root, {**env, "SLURM_CPUS_ON_NODE": "2"})   # a 1ª tentativa rodou aqui; a 2ª achou o computador ocupado
    calc = _measure(stage, "xtb")
    assert (stage / ".polycalc_exit_code").read_text().strip() == "75"
    assert calc["nucleos_alocados"]["valor"] == 2 and calc["temporarios"] == "etapa"
    assert calc["verdict"] == TT.WITH_TIME and calc["custo_s"] == pytest.approx(5.0), calc["reasons"]


@requires_bash
def test_released_xtb_geometry_keeps_the_machine_and_the_hessian_is_complete(tmp_path):
    modes = 'echo " Frequencies --  -50.0  10.0  20.0" > g98.out'
    root, stage, env = _real_package(tmp_path, "xtb", [(xtb_out(10.0, tag="opt", host=None), ""),
                                                       (xtb_out(3.0, tag="hess", host=None), modes)], hessian_max_n=2)
    _run(root, {**env, "SLURM_CPUS_ON_NODE": "16"})
    assert (stage / ".polycalc_status").read_text().strip() == "failed"   # modo imaginário: espera a decisão
    assert "g98.out" not in (stage / ".polycalc_runs").read_text()
    _on_machine_a(stage)
    _write(stage / ".polycalc_freq_release", "motivo=sintético\nimaginary_cm=-50.0\n")
    out = _run(root, {**env, "SLURM_CPUS_ON_NODE": "2"})
    assert (stage / ".polycalc_status").read_text().strip() == "completed", out
    calc = _measure(stage, "xtb")
    assert _records(stage) == MACHINE_A and calc["maquina"] == {"valor": ["maquina-a"], "fonte": FROM_JOB}
    assert calc["nucleos_alocados"] == {"valor": 16, "fonte": "SLURM_CPUS_ON_NODE"}
    assert calc["verdict"] == TT.WITH_TIME and calc["custo_s"] == pytest.approx(13.0), calc["reasons"]
    assert [r["situacao"] for r in calc["relogio_run_sh"]["execucoes"]] == [TT.FAILED, TT.REUSED]


ORCA_TWICE = orca_out((0, 0, 0, 7, 0)) + "\neco\n" + orca_out((1, 2, 3, 4, 567)) + "\nfim\n"
XTB_PARTS = xtb_out(8.0) + "\n total:\n\n * wall-time:     1 d,  2 h,  3 min,  4.567 sec\n SCC:\n" + (
    " * wall-time:     0 d,  0 h,  7 min,  7.000 sec\n")


@requires_bash
@pytest.mark.parametrize("ending", ["\n", "\r\n"])
@pytest.mark.parametrize(("stage", "program", "text", "seconds"), [
    ("dft", "ORCA", ORCA_TWICE, 93784.567), ("xtb", "xtb", XTB_PARTS, 93784.567),
    ("dft", "ORCA", orca_out(None), None), ("xtb", "xtb", xtb_out(None), None)])
def test_run_sh_and_the_manifest_read_the_same_time_and_line(tmp_path, stage, program, text, seconds, ending):
    root, folder, env = _real_package(tmp_path, stage, [(text.replace("\n", ending), "")])
    _run(root, env)
    read = TT.read_output(folder / f"{stage}.out", program)
    logged = TT._runs(folder)[0][1]["saidas"][0]
    assert logged["file"] == f"{stage}.out" and read["wall_s"] == seconds
    assert (TT._wall(logged["text"], program), logged["line"] or None) == (read["wall_s"], read["line"])


@requires_bash
def test_released_geometry_keeps_the_machine_cores_and_place_of_the_round_that_ran(tmp_path):
    root, stage, env = _real_package(tmp_path, "dft", [(orca_out((0, 0, 0, 10, 0)), "")])
    _run(root, {**env, "SLURM_CPUS_ON_NODE": "16"})
    _on_machine_a(stage)
    _write(stage / ".polycalc_freq_release", "motivo=sintético\n")
    _write(stage / ".polycalc_status", "failed\n")
    _run(root, {**env, "SLURM_CPUS_ON_NODE": "2"})
    assert (stage / ".polycalc_status").read_text().strip() == "completed"
    assert _records(stage) == MACHINE_A
    calc = _measure(stage, "dft")
    assert calc["maquina"] == {"valor": ["maquina-a"], "fonte": FROM_JOB}
    assert calc["nucleos_alocados"] == {"valor": 16, "fonte": "SLURM_CPUS_ON_NODE"}
    assert calc["verdict"] == TT.WITH_TIME and calc["tentativas"] == 1 and calc["custo_s"] == pytest.approx(10.0)
    assert [r["situacao"] for r in calc["relogio_run_sh"]["execucoes"]] == [TT.DONE, TT.REUSED]


@requires_bash
def test_log_survives_a_cut_line_old_outputs_and_odd_file_names(tmp_path):
    root, stage, env = _real_package(tmp_path, "dft", [(orca_out((0, 0, 0, 10, 0)).replace("\n", "\r\n"), "")])
    _write(stage / "dft.out", orca_out((0, 0, 0, 5, 0)))   # de antes do diário: a rodada 1 sobrescreve
    _write(stage / "nome com espaço.out", orca_out((0, 0, 0, 2, 0)))
    _write(stage / "a=1.out", orca_out((0, 0, 0, 3, 0)))   # o awk do run.sh não pode ler o nome como atribuição
    (stage / ".polycalc_runs").write_text("saida rodada=0 sha2")   # cortada no meio
    _run(root, env)
    lines = (stage / ".polycalc_runs").read_text().splitlines()
    assert lines[0] == "saida rodada=0 sha2" and "inicio rodada=1" in lines
    assert any(" arquivo=nome_com_espa" in line for line in lines)
    calc = _measure(stage, "dft")
    assert calc["custo_s"] == pytest.approx(20.0, abs=1e-9) and calc["verdict"] == TT.PARTIAL
    assert ".polycalc_runs: 1 linha(s) ilegível(is); pode faltar rodada" in calc["reasons"]


FAKE_XTB4STDA = """#!/usr/bin/env bash
pwd > xtb4stda.out
echo wfn > wfn.xtb
"""
FAKE_STDA = """#!/usr/bin/env bash
ls -ld . | cut -c1-10 > permissao.txt
pwd > "$PWD/stda_pwd.txt"
echo onda > tda.dat
echo "sTDA sintetico" > lixo.tmp
exit "${FAKE_STDA_RC:-0}"
"""


def _stda_package(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    bins = tmp_path / "bin"
    bins.mkdir()
    env = {"XTB4STDA": str(_fake(bins, "xtb4stda", FAKE_XTB4STDA)), "STDA": str(_fake(bins, "stda", FAKE_STDA))}
    root = tmp_path / "pkg"
    _write(root / "MOL_N1" / "01_xtb" / "xtbopt.xyz", "2\nficticia\nH 0 0 0\nH 0 0 0.74\n")
    stage = root / "MOL_N1" / "02_stda"
    stage.mkdir()
    body = inputs.stda_stage_script(default_config()["stages"]["stda"]["params"], 0)
    result = inputs.STAGE_RESULT["stda"]
    (root / "run.sh").write_text(inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora") + (
        "stage_stda() {\n" + body + f"\n}}\nresult_stda() {{ {result[1]}; }}\n"
        f'run_stage MOL_N1 02_stda "" stage_stda result_stda {result[0]}\n'))
    return root, stage, env


@requires_bash
def test_stda_runs_on_the_local_disk_and_brings_everything_back(tmp_path):
    root, stage, env = _stda_package(tmp_path)
    local = tmp_path / "disco_local"
    local.mkdir()
    out = _run(root, {**env, inputs.LOCAL_TMP_VAR: str(local)})
    assert (stage / ".polycalc_status").read_text().strip() == "completed", out
    where = Path((stage / "xtb4stda.out").read_text().strip())
    assert where.parent == local.resolve() or where.parent == local   # rodou no disco local, não na pasta da etapa
    assert where.name.endswith("_MOL_N1_stda")
    assert (stage / "stda_spectrum.dat").read_text() == "onda\n" and (stage / "lixo.tmp").is_file()
    assert list(local.iterdir()) == []   # disco local limpo
    assert (stage / ".polycalc_tmp").read_text().strip() == inputs.LOCAL_TMP_VAR
    assert _measure(stage, "stda")["temporarios"] == inputs.LOCAL_TMP_VAR


@requires_bash
def test_stda_failure_on_the_local_disk_keeps_the_code_and_the_outputs(tmp_path):
    root, stage, env = _stda_package(tmp_path)
    local = tmp_path / "disco_local"
    local.mkdir()
    out = _run(root, {**env, inputs.LOCAL_TMP_VAR: str(local), "FAKE_STDA_RC": "3"})
    assert (stage / ".polycalc_status").read_text().strip() == "failed", out
    assert (stage / ".polycalc_exit_code").read_text().strip() == "3"
    assert (stage / "xtb4stda.out").is_file() and (stage / "tda.dat").is_file()   # voltaram para o diagnóstico
    assert list(local.iterdir()) == []


@requires_bash
@pytest.mark.parametrize("mode", [0o700, 0o755, 0o770])
def test_local_disk_folder_is_private_and_the_stage_keeps_its_permission(tmp_path, mode):
    root, stage, env = _stda_package(tmp_path)
    local = tmp_path / "disco_local"
    local.mkdir()
    stage.chmod(mode)
    _run(root, {**env, inputs.LOCAL_TMP_VAR: str(local)})
    assert (stage / ".polycalc_status").read_text().strip() == "completed"
    assert (stage / "permissao.txt").read_text().strip() == "drwx------"   # a pasta no disco local, durante a etapa
    assert stat.S_IMODE(stage.stat().st_mode) == mode


@requires_bash
def test_local_disk_folder_created_by_someone_else_stops_the_stage(tmp_path):
    """Entre o rm e o mkdir, outro usuário do nó põe um link com o mesmo nome: nada é escrito no alvo dele."""
    root, stage, env = _stda_package(tmp_path)
    local, target = tmp_path / "disco_local", tmp_path / "alvo"
    local.mkdir()
    target.mkdir()
    _fake(tmp_path / "bin", "rm", '#!/bin/sh\n/bin/rm "$@"\ncase "$2" in */disco_local/*) ln -s "$ALVO" "$2" ;; esac\n')
    _run(root, {**env, inputs.LOCAL_TMP_VAR: str(local), "ALVO": str(target),
                "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"})
    assert (stage / ".polycalc_status").read_text().strip() == "failed" and list(target.iterdir()) == []


@requires_bash
def test_outputs_that_do_not_come_back_from_the_local_disk_fail_the_stage(tmp_path):
    root, stage, env = _stda_package(tmp_path)
    local = tmp_path / "disco_local"
    local.mkdir()
    _fake(tmp_path / "bin", "cp", '#!/bin/sh\n[ "$1" = -R ] && { /bin/cp "$@"; exit 1; }\nexec /bin/cp "$@"\n')
    out = _run(root, {**env, inputs.LOCAL_TMP_VAR: str(local),
                      "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"})
    assert (stage / ".polycalc_exit_code").read_text().strip() == "1" and "não voltaram inteiras" in out
    assert (stage / ".polycalc_status").read_text().strip() == "failed"


@pytest.mark.parametrize("value", [None, "nao-existe"])
@requires_bash
def test_stda_without_a_usable_local_disk_runs_in_the_stage_folder(tmp_path, value):
    root, stage, env = _stda_package(tmp_path)
    if value is not None:
        env[inputs.LOCAL_TMP_VAR] = str(tmp_path / value)
    out = _run(root, env)
    assert (stage / ".polycalc_status").read_text().strip() == "completed", out
    assert Path((stage / "xtb4stda.out").read_text().strip()).resolve() == stage.resolve()
    assert (stage / ".polycalc_tmp").read_text().strip() == "etapa"
    assert ("não existe ou não aceita escrita" in out) == (value is not None)
    assert not (tmp_path / "nao-existe").exists()
