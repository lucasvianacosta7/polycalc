"""Metadados de execução em cada cálculo e as duas energias do ORCA com nomes separados (pedido 2026-12-08 2015, item 2).

Cada cálculo grava onde e como rodou: máquina, sistema operacional e biblioteca numérica (lidos do cabeçalho da saída
do programa; o que ela não imprime vem do registro do run.sh), processos simultâneos e threads por processo. O parser
do ORCA nomeia à parte a "energia final" (num TD-DFT, pode incluir a excitação da raiz seguida) e a "energia SCF do
estado fundamental"; nunca um rótulo só para as duas.

Saídas, máquinas, bibliotecas e energias são fictícias; nenhum programa de química roda.
"""

from __future__ import annotations

import csv
import os
import subprocess
import time
from pathlib import Path

import pytest

from polycalc.modules.registry import MODULES, SCF_GROUND_LABEL
from polycalc.parsers import execution, orca, xtb
from polycalc.pipeline import inputs, service
from polycalc.pipeline.schema import default_config
from polycalc.services.series_consistency import ENERGY_KEYS

from .conftest import requires_bash

HOST = "no-ficticio-01"

ORCA_HEADER = """\
                                 *****************
                                 * O   R   C   A *
                                 *****************

                       Program Version 9.9.9 -  RELEASE  -

 This ORCA versions uses:
   CBLAS   interface :  Fast vector & matrix operations
   LAPACKE interface :  Fast linear algebra routines
   BLAS/LAPACK       :  BibliotecaFicticia 1.2.3  SINGLE_THREADED

================================================================================
                                       INPUT FILE
================================================================================
NAME = calc.inp
|  1> ! METODOFICTICIO BASEFICTICIA
|  2> %tddft nroots 2 iroot 1 end
|  3> * xyz 0 1
|  4> H 0.0 0.0 0.0
|  5> H 0.0 0.0 0.74
|  6> *

           ************************************************************
           *        Program running with 4 parallel MPI-processes     *
           *              working on a common directory               *
           ************************************************************
"""


def _scf_block(total: float) -> str:
    return f"""
----------------
TOTAL SCF ENERGY
----------------

Total Energy       :         {total:.8f} Eh           -9999.99999 eV
"""


ABSORPTION = """
---------------------------------------------------------------------------------------------------
                     ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS
---------------------------------------------------------------------------------------------------
     Transition      Energy     Energy  Wavelength fosc(D2)      D2        DX        DY        DZ
                      (eV)      (cm-1)    (nm)                 (au**2)    (au)      (au)      (au)
---------------------------------------------------------------------------------------------------
  0-1A  ->  1-1A    2.500000   20163.9   495.9   0.100000000   1.0   0.1   0.1   0.1
  0-1A  ->  2-1A    3.000000   24196.6   413.3   0.200000000   1.0   0.1   0.1   0.1
"""


def _cis_total(e_scf: float, de: float, root: int, extra: str = "") -> str:
    return f"""
------------------------------------------------------------------------------
                          CIS/TD-DFT TOTAL ENERGY
------------------------------------------------------------------------------

     E(SCF)  =   {e_scf:.9f} Eh
     DE(CIS) =      {de:.9f} Eh (Root  {root}{extra})
     ----------------------------- ---------
     E(tot)  =   {e_scf + de:.9f} Eh
"""


def _final(value: float) -> str:
    return f"""
-------------------------   --------------------
FINAL SINGLE POINT ENERGY      {value:.9f}
-------------------------   --------------------

                             ****ORCA TERMINATED NORMALLY****
"""


def _tddft_text() -> str:
    """TD-DFT com raiz seguida: a energia final traz a excitação (−100,25 + 0,15) e não é a do estado fundamental."""
    return ORCA_HEADER + _scf_block(-100.25) + ABSORPTION + _cis_total(-100.25, 0.15, 1) + _final(-100.10)


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- energias

def test_tddft_final_and_ground_state_scf_energies_have_different_names(tmp_path):
    """Aceite do pedido: saída sintética de TD-DFT; as duas energias saem com nomes diferentes."""
    parsed = orca.parse_orca_tddft(_write(tmp_path, "calc.out", _tddft_text()))
    assert parsed.status == "completed", parsed.errors + parsed.warnings
    energies = {p.key: p.value for p in parsed.properties if p.unit == "Eh"}
    assert energies == {"final_energy_Eh": pytest.approx(-100.10, abs=1e-9),
                        "scf_ground_energy_Eh": pytest.approx(-100.25, abs=1e-9)}
    assert parsed.metadata["final_energy_followed_root"] == 1
    assert any(n.startswith("A energia final inclui a excitação da raiz 1") for n in parsed.metadata["notes"])
    labels = {o.key: o.label for o in MODULES["tddft"].outputs}
    assert labels["final_energy_Eh"] != labels["scf_ground_energy_Eh"]
    assert "excitação" in labels["final_energy_Eh"] and labels["scf_ground_energy_Eh"] == SCF_GROUND_LABEL
    assert all(term in SCF_GROUND_LABEL for term in ("dispersão", "gCP", "SRB")), "3c soma também a SRB após o SCF"


def test_dft_also_names_the_two_energies_apart(tmp_path):
    """No DFT a final (com correções, como a dispersão) e a SCF também têm nomes e rótulos próprios."""
    text = ORCA_HEADER.replace("%tddft nroots 2 iroot 1 end", "%scf maxiter 99 end") + _scf_block(-100.25) + """
-------------------------------------------------------------------------------
DFT DISPERSION CORRECTION
-------------------------------------------------------------------------------
Dispersion correction           -0.010000000
""" + """
------------------
ORBITAL ENERGIES
------------------
  NO   OCC          E(Eh)            E(eV)
   0   2.0000      -0.500000       -13.6057
   1   0.0000       0.100000         2.7211
""" + _final(-100.26)
    parsed = orca.parse_orca_dft(_write(tmp_path, "calc.out", text))
    assert parsed.get("final_energy_Eh") == pytest.approx(-100.26, abs=1e-9)
    assert parsed.get("scf_ground_energy_Eh") == pytest.approx(-100.25, abs=1e-9)
    assert "final_energy_followed_root" not in parsed.metadata and "notes" not in parsed.metadata
    assert parsed.metadata["execution"]["processes"] == 4
    labels = {o.key: o.label for o in MODULES["dft"].outputs}
    assert labels["final_energy_Eh"] != labels["scf_ground_energy_Eh"] == SCF_GROUND_LABEL
    assert {"final_energy_Eh", "scf_ground_energy_Eh"} <= ENERGY_KEYS, "as duas entram na checagem de saltos da série"
    cut = orca.parse_orca_dft(_write(tmp_path, "cut.out", text.split("-------------------------   ")[0]))
    finals = [p for p in cut.properties if p.key == "final_energy_Eh"]
    assert len(finals) == 1 and finals[0].value is None, "o DFT sempre grava a chave da energia final, mesmo vazia"
    assert cut.get("scf_ground_energy_Eh") == pytest.approx(-100.25, abs=1e-9)


def test_scf_energy_is_the_last_block_and_falls_back_to_the_td_summary(tmp_path):
    """Otimização com TD-DFT: vale o último bloco SCF. Sem bloco, o E(SCF) do resumo do TD-DFT; nunca a final."""
    two_blocks = ORCA_HEADER + _scf_block(-100.20) + _cis_total(-100.20, 0.15, 1) + _scf_block(-100.25) + ABSORPTION \
        + _cis_total(-100.25, 0.15, 2) + _final(-100.10)
    parsed = orca.parse_orca_tddft(_write(tmp_path, "a.out", two_blocks))
    assert parsed.get("scf_ground_energy_Eh") == pytest.approx(-100.25, abs=1e-9)
    assert parsed.metadata["final_energy_followed_root"] == 2
    no_block = ORCA_HEADER + ABSORPTION + _cis_total(-100.30, 0.15, 1) + _final(-100.15)
    parsed = orca.parse_orca_tddft(_write(tmp_path, "b.out", no_block))
    assert parsed.get("scf_ground_energy_Eh") == pytest.approx(-100.30, abs=1e-9)
    assert parsed.get("final_energy_Eh") == pytest.approx(-100.15, abs=1e-9)
    longer = ORCA_HEADER + _scf_block(-100.25) + ABSORPTION + _cis_total(-100.25, 0.15, 3, ", mult 1") + _final(-100.10)
    parsed = orca.parse_orca_tddft(_write(tmp_path, "e.out", longer))
    assert parsed.metadata["final_energy_followed_root"] == 3, "o parêntese da raiz pode trazer mais texto"
    assert not any("terminação normal" in n for n in parsed.metadata["notes"])


def test_energies_without_normal_termination_get_a_note(tmp_path):
    """Saída cortada no meio de uma otimização: a final e a SCF podem ser de ciclos diferentes; os metadados avisam."""
    text = _tddft_text().replace("****ORCA TERMINATED NORMALLY****", "")
    parsed = orca.parse_orca_tddft(_write(tmp_path, "calc.out", text))
    assert parsed.get("final_energy_Eh") is not None and parsed.get("scf_ground_energy_Eh") is not None
    assert any(n.startswith("Saída sem terminação normal") for n in parsed.metadata["notes"])


def test_tddft_without_energies_records_neither(tmp_path):
    parsed = orca.parse_orca_tddft(_write(tmp_path, "c.out", ORCA_HEADER + ABSORPTION))
    assert parsed.status == "completed_with_warnings"
    assert not {"final_energy_Eh", "scf_ground_energy_Eh"} & {p.key for p in parsed.properties}
    assert "final_energy_followed_root" not in parsed.metadata
    cut = orca.parse_orca_tddft(_write(tmp_path, "d.out", ORCA_HEADER + ABSORPTION + _cis_total(-100.25, 0.15, 1)))
    assert cut.get("scf_ground_energy_Eh") == pytest.approx(-100.25, abs=1e-9)
    assert "final_energy_followed_root" not in cut.metadata, "sem energia final não há o que dizer sobre ela"


# --------------------------------------------------------------------------- metadados de execução: cabeçalho

def test_orca_header_gives_library_and_processes(tmp_path):
    parsed = orca.parse_orca_tddft(_write(tmp_path, "calc.out", _tddft_text()))
    assert parsed.metadata["execution"] == {
        "numeric_library": "BibliotecaFicticia 1.2.3 SINGLE_THREADED", "processes": 4,
        "sources": {"numeric_library": execution.FROM_OUTPUT, "processes": execution.FROM_OUTPUT}}


XTB_HEADER = f"""\
      -----------------------------------------------------------
     |                   =====================                   |
     |                           x T B                           |
     |                   =====================                   |
      -----------------------------------------------------------

   * xtb version 9.9.9 (ficticia)

           -------------------------------------------------
          |                Calculation Setup                |
           -------------------------------------------------

          program call               : xtb input.xyz --opt
          hostname                   : {HOST}
          coordinate file            : input.xyz
          omp threads                :                     6
"""


def test_xtb_header_gives_host_and_threads(tmp_path):
    out = _write(tmp_path, "xtb.out", XTB_HEADER + "          | TOTAL ENERGY  -10.0000000000 Eh   |\n finished run on\n")
    parsed = xtb.parse_xtb_run(out)
    assert parsed.metadata["execution"] == {"host": HOST, "threads_per_process": 6,
                                            "sources": {"host": execution.FROM_OUTPUT,
                                                        "threads_per_process": execution.FROM_OUTPUT}}


def test_header_reading_is_strict():
    """Só o cabeçalho (as primeiras linhas) conta para máquina e afins; zero não é contagem; caracteres de controle saem."""
    far = "\n" * execution.HEADER_LINES + f"hostname : {HOST}\n"
    assert execution.from_output(far) == {}
    assert execution.from_output("omp threads : 0\nMPI processes : 0\n") == {}
    got = execution.from_output("OS : Sistema\x1b[31m Ficticio\x1b[0m 1.0  \nBLAS : " + "x" * 500 + "\n")
    assert got["os"] == "Sistema Ficticio 1.0" and len(got["numeric_library"]) == execution.MAX_TEXT
    assert execution.from_output("  Os :   0.000  1.000  2.000\n") == {}, "Os é o ósmio numa tabela de átomos"


def test_header_reading_is_linear_on_a_line_of_spaces():
    """Uma linha com 100 mil espaços entre duas palavras não pode travar a leitura (sem retrocesso quadrático)."""
    spaces = " " * 100_000
    start = time.perf_counter()
    got = execution.from_output(f"OS : a{spaces}b\nBLAS : a{spaces}b\nhostname : a{spaces}b\n")
    assert time.perf_counter() - start < 1.0
    assert got == {"os": "a b", "numeric_library": "a b",
                   "sources": {"os": execution.FROM_OUTPUT, "numeric_library": execution.FROM_OUTPUT}}


def test_complete_keeps_the_output_and_fills_only_the_gaps():
    record = execution.from_output(XTB_HEADER)
    done = execution.complete(record, host="outro-no-ficticio", os_name="SistemaFicticio 1.0 x86_64", processes=1,
                              threads=8)
    assert done == {"host": HOST, "threads_per_process": 6, "os": "SistemaFicticio 1.0 x86_64", "processes": 1,
                    "sources": {"host": execution.FROM_OUTPUT, "threads_per_process": execution.FROM_OUTPUT,
                                "os": execution.FROM_JOB, "processes": execution.FROM_PARAMS}}
    assert execution.complete({}) == {} and execution.complete(None, host="  ") == {}
    assert execution.complete({}, os_name="Sistema\tFicticio\x07  1.0")["os"] == "Sistema Ficticio 1.0"


# --------------------------------------------------------------------------- pipeline

def test_stage_execution_merges_output_job_record_and_parameters(tmp_path):
    stage = tmp_path / "01_xtb"
    stage.mkdir()
    (stage / "xtb.out").write_text(XTB_HEADER, encoding="utf-8")
    (stage / ".polycalc_host").write_text("outro-no-ficticio\n")
    (stage / ".polycalc_os").write_text("SistemaFicticio 1.0 x86_64\n")
    got = service.stage_execution(stage, "xtb", {"threads": 8})
    assert (got["host"], got["os"], got["processes"], got["threads_per_process"]) == \
        (HOST, "SistemaFicticio 1.0 x86_64", 1, 6)
    assert got["sources"]["processes"] == execution.FROM_LAUNCH, "1 processo vem do modo de lançamento, não de um parâmetro"
    dft = tmp_path / "04_dft"
    dft.mkdir()
    (dft / "dft.out").write_text("ORCA sem moldura de processos\n")
    (dft / ".polycalc_host").write_text(f"{HOST}\n")
    got = service.stage_execution(dft, "dft", {"nprocs": 4})
    assert got == {"host": HOST, "processes": 4,
                   "sources": {"host": execution.FROM_JOB, "processes": execution.FROM_PARAMS}}
    assert "threads_per_process" not in got, "o ORCA não diz as threads: fica sem, nada inventado"
    md = tmp_path / "06_md"
    md.mkdir()
    (md / "md.out").write_text("saida sem cabecalho de execucao\n")
    got = service.stage_execution(md, "md", {"threads": 3})
    assert got == {"processes": 1, "threads_per_process": 3,
                   "sources": {"processes": execution.FROM_LAUNCH, "threads_per_process": execution.FROM_PARAMS}}


@requires_bash
def test_run_stage_records_host_and_os(tmp_path):
    stage = tmp_path / "A_N1" / "01_xtb"
    stage.mkdir(parents=True)
    header = inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora")
    (tmp_path / "run.sh").write_text(header + "stage_x() {\n  echo ok > r.txt\n}\nresult_x() { test -s r.txt; }\n"
                                     'run_stage A_N1 01_xtb "" stage_x result_x r.txt\n')
    env = {k: v for k, v in os.environ.items() if k != "POLYCALC_SCRATCH"}
    subprocess.run(["bash", str(tmp_path / "run.sh")], capture_output=True, text=True, check=True, env=env)
    assert (stage / ".polycalc_status").read_text().strip() == "completed"
    assert (stage / ".polycalc_host").read_text().strip()
    assert (stage / ".polycalc_os").read_text().strip()


def test_manifest_has_the_execution_columns(tmp_path):
    cfg = default_config()
    stage = tmp_path / "A_N1" / inputs.STAGE_DIRS["xtb"]
    stage.mkdir(parents=True)
    (stage / "xtb.out").write_text(XTB_HEADER, encoding="utf-8")
    (stage / ".polycalc_os").write_text("SistemaFicticio 1.0 x86_64\n")
    (stage / ".polycalc_host").write_text("outro-no-ficticio\n")  # o cabeçalho da saída vence o registro do job
    (tmp_path / "A_N1" / "00_ff").mkdir()
    rows = list(csv.DictReader(service.write_calc_manifest(tmp_path, cfg, {"A_N1": "x"}).open(encoding="utf-8")))
    row = next(r for r in rows if r["etapa"] == "xtb")
    assert (row["maquina"], row["sistema_operacional"], row["biblioteca_numerica"], row["processos"],
            row["threads_por_processo"]) == (HOST, "SistemaFicticio 1.0 x86_64", "", "1", "6")


def test_import_records_the_execution_in_the_calculation(tmp_path):
    """Pipeline sintético no modo pacote: o cálculo importado guarda os metadados de execução com a fonte de cada um."""
    pytest.importorskip("rdkit")
    from sqlalchemy import select

    from polycalc.config import load_settings
    from polycalc.db import CalculationRun, Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.runners import InlineRunner
    from polycalc.services import structures as S

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        project_uid = S.create_project(s, {"name": "ExecFicticia", "code": "EF1"}).uid
    off = {"enabled": False}
    cfg = {"stages": {"oligomer": {"enabled": True, "params": {"n_units": [1]}},
                      "ff": {"enabled": True, "params": {"builder": "units", "method": "UFF", "dihedral": "syn",
                                                         "seed": 7}},
                      "xtb": {"enabled": True, "params": {"charge": 0, "uhf": 0, "hessian_max_n": 0, "threads": 8}},
                      "stda": off, "dft": off, "tddft": off, "dftb": off, "md": off, "scan": off, "desc": off}}
    pipe = service.start_pipeline(db, settings, InlineRunner(db), {
        "project_uid": project_uid, "name": "Exec", "smiles": "[*:1]c1ccc([*:2])s1", "mode": "package", "config": cfg})
    pkg = Path(pipe["package_dir"])
    mol_dir = next(iter(pipe["molecule_dirs"]))
    stage = pkg / mol_dir / "01_xtb"
    stage.mkdir(parents=True, exist_ok=True)
    geom = (pkg / mol_dir / "00_ff" / "geom.xyz").read_text(encoding="utf-8")
    (stage / "xtbopt.xyz").write_text(geom, encoding="utf-8")
    (stage / "xtb.out").write_text(
        XTB_HEADER + "   GEOMETRY OPTIMIZATION CONVERGED AFTER 5 ITERATIONS\n"
        "          | TOTAL ENERGY  -10.0000000000 Eh   |\n"
        "         | HOMO-LUMO GAP               3.000000 eV   |\n finished run on\n", encoding="utf-8")
    (stage / ".polycalc_os").write_text("SistemaFicticio 1.0 x86_64\n")
    (stage / ".polycalc_status").write_text("completed\n")
    imported = service.import_results(db, settings, pipe["uid"], pkg, announce=False)
    assert len(imported["imported"]) == 1
    with db.session() as s:
        run = s.scalars(select(CalculationRun).where(CalculationRun.uid.in_(imported["imported"]))).one()
        assert run.run_metadata["execution"] == {
            "host": HOST, "threads_per_process": 6, "os": "SistemaFicticio 1.0 x86_64", "processes": 1,
            "sources": {"host": execution.FROM_OUTPUT, "threads_per_process": execution.FROM_OUTPUT,
                        "os": execution.FROM_JOB, "processes": execution.FROM_LAUNCH}}
