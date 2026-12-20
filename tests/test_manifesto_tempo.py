"""Manifesto de tempo por etapa (pedido 2026-12-20 02h42).

Tudo sintético, gerado aqui: saídas de mentira com as linhas de tempo no formato que o ORCA e o xtb imprimem, pacotes e
moléculas fictícios, máquina "no-sintetico-01" e programas de mentira no run.sh. Nenhum cálculo, host ou resultado real.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from polycalc import cli
from polycalc.parsers.execution import FROM_JOB, FROM_OUTPUT
from polycalc.pipeline import inputs
from polycalc.pipeline import time_manifest as TT
from polycalc.pipeline.schema import default_config

from .conftest import make_symlink, requires_bash

HOST = "no-sintetico-01"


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


def test_attempt_above_the_recorded_count_is_from_an_older_run(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb_1.out", xtb_out(10.0, tag="1"))
    _write(folder / "xtb_2.out", xtb_out(99.0, tag="velha"))
    shutil.copy(folder / "xtb_1.out", folder / "xtb.out")
    _write(folder / ".polycalc_attempts", "1\n")
    calc = _measure(folder, "xtb")
    assert calc["custo_s"] == pytest.approx(10.0, abs=1e-9) and calc["tentativas"] == 1
    assert any("xtb_2.out" in r and "fora da conta" in r for r in calc["reasons"])


def test_missing_numbered_attempt_is_said(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb_2.out", xtb_out(5.0))
    _write(folder / ".polycalc_attempts", "2\n")
    calc = _measure(folder, "xtb")
    assert any("registrou 2 tentativa(s), mas só 1" in r for r in calc["reasons"])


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
    totals = TT.count([calc])
    assert totals["total"] == 0 and totals["nao_se_aplica"] == 1 and totals["tentativas"] == 0


# --------------------------------------------------------------------------- 4) registros do run.sh

def test_run_records_previous_runs_are_kept_apart_from_the_cost(tmp_path):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb.out", xtb_out(4.0))
    _write(folder / ".polycalc_runs", "wall_s=30 rc=1\nwall_s=5 rc=0\n")
    calc = _measure(folder, "xtb")
    clock = calc["relogio_run_sh"]
    assert clock["rodadas"] == 2 and clock["anteriores_s"] == 30 and clock["ultima_s"] == 5 and clock["total_s"] == 35
    assert calc["custo_s"] == pytest.approx(4.0, abs=1e-9)   # relógio do run.sh nunca entra no custo
    assert any("2 vezes" in r and "fora do custo_s" in r for r in calc["reasons"])


@pytest.mark.parametrize(("name", "text", "why"), [
    (".polycalc_cores", "SLURM_CPUS_ON_NODE=oito", ".polycalc_cores ilegível"),
    (".polycalc_cores", "SLURM_CPUS_ON_NODE=0", ".polycalc_cores ilegível"),
    (".polycalc_tmp", "/um/caminho/qualquer", ".polycalc_tmp ilegível"),
    (".polycalc_tmp", "x" * 300, ".polycalc_tmp ilegível (maior que 256 bytes)"),
    (".polycalc_attempts", "dois", ".polycalc_attempts ilegível"),
    (".polycalc_runs", "wall_s=1 rc=0\nrm -rf /\n", ".polycalc_runs ilegível (linha fora do formato wall_s=N rc=N)"),
    (".polycalc_runs", "wall_s=1 rc=0\n" * 6000, ".polycalc_runs ilegível (maior que 64 KB)"),
])
def test_malformed_records_are_said_and_not_used(tmp_path, name, text, why):
    folder = _stage(tmp_path, "01_xtb")
    _write(folder / "xtb.out", xtb_out(4.0))
    _write(folder / name, text)
    calc = _measure(folder, "xtb")
    assert why in calc["reasons"] and calc["verdict"] == TT.WITH_TIME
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


def _run(root: Path, env: dict[str, str]) -> str:
    base = {k: v for k, v in os.environ.items()
            if k not in ("POLYCALC_SCRATCH", inputs.LOCAL_TMP_VAR, "SLURM_CPUS_ON_NODE", "PBS_NP", "NCPUS")}
    run = subprocess.run(["bash", str(root / "run.sh")], capture_output=True, text=True, check=True,
                         env={**base, **env})
    return run.stdout + run.stderr


@requires_bash
def test_run_sh_records_allocated_cores_and_one_line_per_run(tmp_path):
    stage = tmp_path / "MOL_N1" / "01_xtb"
    stage.mkdir(parents=True)
    (tmp_path / "run.sh").write_text(inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora") + (
        "stage_x() {\n  if [ -f ../segunda ]; then echo ok > resultado.txt; else touch ../segunda; false; fi\n}\n"
        "result_x() { test -s resultado.txt; }\n"
        'run_stage MOL_N1 01_xtb "" stage_x result_x resultado.txt\n'))
    _run(tmp_path, {"SLURM_CPUS_ON_NODE": "3"})
    _run(tmp_path, {"PBS_NP": "5"})
    assert (stage / ".polycalc_status").read_text().strip() == "completed"
    assert (stage / ".polycalc_cores").read_text().strip() == "PBS_NP=5"   # a rodada que vale
    lines = (stage / ".polycalc_runs").read_text().splitlines()
    assert len(lines) == 2 and lines[0].endswith(" rc=1") and lines[1].endswith(" rc=0")
    _run(tmp_path, {})   # já concluída: a retomada não roda a etapa nem conta rodada
    assert len((stage / ".polycalc_runs").read_text().splitlines()) == 2
    calc = _measure(stage, "xtb")
    assert calc["nucleos_alocados"] == {"valor": 5, "fonte": "PBS_NP"} and calc["relogio_run_sh"]["rodadas"] == 2


FAKE_XTB4STDA = """#!/usr/bin/env bash
pwd > xtb4stda.out
echo wfn > wfn.xtb
"""
FAKE_STDA = """#!/usr/bin/env bash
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


def test_orca_stage_records_where_the_temporaries_went():
    body = inputs.orca_stage_script("dft", default_config()["stages"]["dft"]["params"])
    assert f"echo etapa > {inputs.TMP_FILE}" in body and f"echo POLYCALC_SCRATCH > {inputs.TMP_FILE}" in body
