"""Censor 6: a etapa roda com set -e de verdade; falha no meio para a etapa.

Antes, o run_stage chamava a etapa à esquerda de "||", e ali o bash ignora o set -e: o estado final dependia só do
último comando (uma falha do --vipea do xTB podia terminar como "completed"). Tudo com programas de mentira e
moléculas fictícias: nenhum cálculo, host ou resultado real.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from polycalc.pipeline import inputs
from polycalc.pipeline.schema import default_config

from .conftest import requires_bash

XYZ = "2\nficticia\nH 0.0 0.0 0.0\nH 0.0 0.0 0.74\n"


def _header() -> str:
    return inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora")


def _fake(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def _run(root: Path, extra_env: dict[str, str] | None = None) -> str:
    env = {k: v for k, v in os.environ.items() if k != "POLYCALC_SCRATCH"}
    run = subprocess.run(["bash", str(root / "run.sh")], capture_output=True, text=True, check=True,
                         env={**env, **(extra_env or {})})
    return run.stdout + run.stderr


def _status(stage: Path) -> str:
    return (stage / ".polycalc_status").read_text().strip()


# --------------------------------------------------------------------------- 1) falha no meio da etapa

@requires_bash
def test_failure_in_the_middle_stops_the_stage(tmp_path):
    """Um comando que falha no meio para a etapa: o resto não roda e ela não fica "completed", mesmo que o último
    comando e a conferência do resultado passassem."""
    stage = tmp_path / "A_N1" / "01_xtb"
    stage.mkdir(parents=True)
    (tmp_path / "run.sh").write_text(_header() + (
        "stage_x() {\n  echo antes > antes.txt\n  false\n  echo continuou\n  echo ok > resultado.txt\n}\n"
        "result_x() { test -s resultado.txt; }\n"
        'run_stage A_N1 01_xtb "" stage_x result_x resultado.txt\n'))
    out = _run(tmp_path)
    assert _status(stage) == "failed", out
    assert (stage / "antes.txt").is_file() and not (stage / "resultado.txt").exists()
    assert "continuou" not in out and "A_N1] 01_xtb: FALHOU" in out
    assert not (stage / "polycalc_busy.log").exists(), "falha comum não é computador ocupado"


@requires_bash
def test_stage_that_ends_well_is_still_completed(tmp_path):
    stage = tmp_path / "A_N1" / "01_xtb"
    stage.mkdir(parents=True)
    (tmp_path / "run.sh").write_text(_header() + (
        "stage_x() {\n  echo ok > resultado.txt\n}\nresult_x() { test -s resultado.txt; }\n"
        'run_stage A_N1 01_xtb "" stage_x result_x resultado.txt\n'))
    out = _run(tmp_path)
    assert _status(stage) == "completed", out


# --------------------------------------------------------------------------- 2) xTB com --vipea

FAKE_XTB = r"""#!/usr/bin/env bash
# xtb de mentira: a otimização copia a entrada e converge; o --vipea sai com o código pedido em VIPEA_RC
case " $* " in *" --vipea "*) echo "propriedades"; exit "${VIPEA_RC:-0}" ;; esac
cp "$1" xtbopt.xyz
echo "   *** GEOMETRY OPTIMIZATION CONVERGED AFTER 3 ITERATIONS ***"
"""


def _xtb_package(tmp_path: Path, vipea_rc: int, solvents: str = "") -> tuple[Path, str]:
    cfg = default_config()
    prm = {**cfg["stages"]["xtb"]["params"], "method": "gfn2", "vipea": True, "vipea_solvents": solvents,
           "hessian_max_n": 0, "gfnff_preopt_min_n": 0, "quad_centered": False}
    root = tmp_path / "pkg"
    (root / "A_N1" / "00_ff").mkdir(parents=True)
    (root / "A_N1" / "00_ff" / "geom.xyz").write_text(XYZ)
    (root / "A_N1" / "01_xtb").mkdir()
    (root / "A_N1" / "00_ff" / ".polycalc_status").write_text("completed\n")
    fake = _fake(tmp_path, "xtb", FAKE_XTB)
    (root / "run.sh").write_text(_header() + "stage_xtb() {\n" + inputs._indent_stage(inputs.xtb_stage_script(prm))
                                 + "\n}\nresult_xtb() { test -s xtbopt.xyz; }\n"
                                 'run_stage A_N1 01_xtb "00_ff" stage_xtb result_xtb xtbopt.xyz\n')
    return root / "A_N1" / "01_xtb", _run(root, {"XTB": str(fake), "VIPEA_RC": str(vipea_rc)})


@requires_bash
def test_vipea_failure_fails_the_xtb_stage(tmp_path):
    """O caso do Censor (PR40 r2, item 4): a otimização deu certo, o --vipea falhou. Antes a etapa terminava
    "completed" pelo "test -s xtbopt.xyz" do fim; agora falha e o PolyCalc a mostra (e pode refazer)."""
    stage, out = _xtb_package(tmp_path, vipea_rc=1)
    assert (stage / "xtbopt.xyz").is_file(), out
    assert _status(stage) == "failed", out
    assert not (stage / "polycalc_busy.log").exists()


@requires_bash
def test_vipea_failure_in_one_solvent_also_fails(tmp_path):
    stage, out = _xtb_package(tmp_path, vipea_rc=1, solvents="water")
    assert _status(stage) == "failed", out


@requires_bash
def test_vipea_that_works_keeps_the_stage_completed(tmp_path):
    stage, out = _xtb_package(tmp_path, vipea_rc=0, solvents="water")
    assert _status(stage) == "completed", out
    assert (stage / "props.out").is_file() and (stage / "props_alpb_water.out").is_file()


# --------------------------------------------------------------------------- 3) portão de frequências do ORCA

FAKE_ORCA = r"""#!/usr/bin/env bash
# ORCA de mentira: imprime um bloco de frequências com uma imaginária e para sem "TERMINATED NORMALLY", com código 0
cp geom.xyz dft.xyz
cat <<'SAIDA'
VIBRATIONAL FREQUENCIES
   0:         0.00 cm**-1
   1:       -30.00 cm**-1
   2:       100.00 cm**-1
SAIDA
[ "${FAKE_FINISH:-0}" = 1 ] && echo "****ORCA TERMINATED NORMALLY****"
exit 0
"""


def _orca_package(tmp_path: Path, scratch: bool, finish: bool) -> tuple[Path, str]:
    cfg = default_config()
    prm = {**cfg["stages"]["dft"]["params"], "imag_tol_cm": 0, "imag_max_count": 5}
    root = tmp_path / "pkg"
    xtb_dir, dft_dir = root / "A_N1" / inputs.STAGE_DIRS["xtb"], root / "A_N1" / inputs.STAGE_DIRS["dft"]
    xtb_dir.mkdir(parents=True)
    dft_dir.mkdir()
    (xtb_dir / ".polycalc_status").write_text("completed\n")
    (xtb_dir / "xtbopt.xyz").write_text(XYZ)
    (dft_dir / "dft.inp").write_text("! B3LYP def2-SVP Opt Freq\n* xyzfile 0 1 geom.xyz\n")
    orca = _fake(tmp_path, "orca", FAKE_ORCA)
    body = _header() + "stage_dft() {\n" + inputs._indent_stage(inputs.orca_stage_script("dft", prm)) + "\n}\n"
    body += f"result_dft() {{ {inputs.STAGE_RESULT['dft'][1]}; }}\n"
    body += f'run_stage A_N1 {dft_dir.name} "{xtb_dir.name}" stage_dft result_dft dft.out\n'
    (root / "run.sh").write_text(body)
    extra = {"ORCA": str(orca), "FAKE_FINISH": "1" if finish else "0"}
    if scratch:
        (tmp_path / "scratch").mkdir()
        extra["POLYCALC_SCRATCH"] = str(tmp_path / "scratch")
    return dft_dir, _run(root, extra)


@requires_bash
@pytest.mark.parametrize("scratch", [False, True], ids=["pasta", "disco_do_no"])
def test_frequency_gate_does_not_judge_an_unfinished_orca(tmp_path, scratch):
    """O ORCA saiu com 0, mas sem "ORCA TERMINATED NORMALLY": a etapa falha e o portão não roda sobre a saída."""
    stage, out = _orca_package(tmp_path, scratch, finish=False)
    assert _status(stage) == "failed", out
    assert not (stage / ".polycalc_freq_gate").exists() and not (stage / "polycalc_freq.log").exists(), out


@requires_bash
@pytest.mark.parametrize("scratch", [False, True], ids=["pasta", "disco_do_no"])
def test_finished_orca_goes_through_the_gate(tmp_path, scratch):
    """Controle: com o término normal, o portão roda e aceita (até 5 imaginárias); arquivos que o ORCA não gerou
    (.gbw, .hess…) não param a cópia de volta do disco do nó (o "|| true" comentado)."""
    stage, out = _orca_package(tmp_path, scratch, finish=True)
    assert _status(stage) == "completed", out
    assert "verdict=pass" in (stage / ".polycalc_freq_gate").read_text()


# --------------------------------------------------------------------------- 4) código 75 continua passando

@requires_bash
def test_busy_code_from_a_bare_command_still_reaches_run_stage(tmp_path):
    """Com o set -e valendo, um comando sem BUSY_OR_* que sai com 75 para a etapa com 75: aviso de ocupado."""
    stage = tmp_path / "A_N1" / "01_xtb"
    stage.mkdir(parents=True)
    (tmp_path / "run.sh").write_text(_header() + (
        "stage_x() {\n  sh -c 'exit 75'\n  echo continuou\n}\n"
        'run_stage A_N1 01_xtb "" stage_x\n'))
    out = _run(tmp_path)
    assert _status(stage) == "failed" and (stage / "polycalc_busy.log").is_file(), out
    assert "continuou" not in out


@requires_bash
def test_busy_code_from_vipea_is_busy(tmp_path):
    stage, out = _xtb_package(tmp_path, vipea_rc=75)
    assert _status(stage) == "failed" and (stage / "polycalc_busy.log").is_file(), out


# --------------------------------------------------------------------------- 5) falha permitida é explícita e comentada

def _full_run_sh() -> str:
    cfg = default_config()
    for stage in ("xtb", "dftb", "dft", "stda", "tddft", "md", "scan"):
        cfg["stages"][stage]["enabled"] = True
    cfg["stages"]["xtb"]["params"].update({"hessian_max_n": 4, "gfnff_preopt_min_n": 10, "vipea": True,
                                           "vipea_solvents": "water", "quad_centered": True})
    cfg["stages"]["stda"]["params"]["method"] = "both"
    return inputs.run_script("PIPE-X", "0", "agora", cfg, ["A_N1"], {"A_N1": 0})


def test_every_allowed_failure_is_explicit_and_commented():
    """Só segue depois de falhar o que diz isso na própria linha ("|| true" ou BUSY_OR_GO), com o motivo comentado."""
    gxtb = inputs.xtb_stage_script({**default_config()["stages"]["xtb"]["params"], "method": "gxtb"})
    lines = (_full_run_sh() + "\n" + gxtb).splitlines()
    allowed = [(line, marker) for line in lines for marker in ("|| true", inputs.BUSY_OR_GO) if marker in line]
    assert len(allowed) >= 10, "o run.sh com todas as etapas tem as falhas permitidas da lista"
    missing = [line for line, marker in allowed if not line.split(marker, 1)[1].startswith("  # ")]
    assert not missing, missing


def test_run_stage_calls_the_stage_outside_any_condition():
    """A forma pedida pelo Censor: a etapa roda fora de "if" e de "||", para o bash respeitar o set -e."""
    line = next(x for x in inputs.RUN_HEADER.splitlines() if "$fn" in x and "set -e" in x)
    assert line.strip() == '( cd "$ROOT/$mol/$dir" || exit 1; set -e; $fn ); rc=$?'


def test_full_run_sh_with_every_stage_is_valid_bash(tmp_path):
    (tmp_path / "run.sh").write_text(_full_run_sh())
    if os.name != "nt":
        subprocess.run(["bash", "-n", str(tmp_path / "run.sh")], check=True)
