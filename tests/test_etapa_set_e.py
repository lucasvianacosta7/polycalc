"""Censor 6: a etapa roda com set -e de verdade; falha no meio para a etapa.

Antes, o run_stage chamava a etapa à esquerda de "||", e ali o bash ignora o set -e: o estado final dependia só do
último comando (uma falha do --vipea do xTB podia terminar como "completed"). Tudo com programas de mentira e
moléculas fictícias: nenhum cálculo, host ou resultado real.
"""

from __future__ import annotations

import os
import re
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
# ORCA de mentira: imprime um bloco de frequências com uma imaginária; o término normal e o código vêm do teste
cp geom.xyz dft.xyz
cat <<'SAIDA'
VIBRATIONAL FREQUENCIES
   0:         0.00 cm**-1
   1:       -30.00 cm**-1
   2:       100.00 cm**-1
SAIDA
[ "${FAKE_FINISH:-0}" = 1 ] && echo "****ORCA TERMINATED NORMALLY****"
exit "${FAKE_RC:-0}"
"""


def _orca_package(tmp_path: Path, scratch: bool, finish: bool, rc: int = 0, with_input: bool = True) -> tuple[Path, str]:
    cfg = default_config()
    prm = {**cfg["stages"]["dft"]["params"], "imag_tol_cm": 0, "imag_max_count": 5}
    root = tmp_path / "pkg"
    xtb_dir, dft_dir = root / "A_N1" / inputs.STAGE_DIRS["xtb"], root / "A_N1" / inputs.STAGE_DIRS["dft"]
    xtb_dir.mkdir(parents=True)
    dft_dir.mkdir()
    (xtb_dir / ".polycalc_status").write_text("completed\n")
    (xtb_dir / "xtbopt.xyz").write_text(XYZ)
    if with_input:
        (dft_dir / "dft.inp").write_text("! B3LYP def2-SVP Opt Freq\n* xyzfile 0 1 geom.xyz\n")
    orca = _fake(tmp_path, "orca", FAKE_ORCA)
    body = _header() + "stage_dft() {\n" + inputs._indent_stage(inputs.orca_stage_script("dft", prm)) + "\n}\n"
    body += f"result_dft() {{ {inputs.STAGE_RESULT['dft'][1]}; }}\n"
    body += f'run_stage A_N1 {dft_dir.name} "{xtb_dir.name}" stage_dft result_dft dft.out\n'
    (root / "run.sh").write_text(body)
    extra = {"ORCA": str(orca), "FAKE_FINISH": "1" if finish else "0", "FAKE_RC": str(rc)}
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


def _stage_bodies(text: str) -> list[str]:
    lines, inside = [], False
    for line in text.splitlines():
        if re.match(r"stage_\w+\(\) \{$", line):
            inside = True
        elif inside and line == "}":
            inside = False
        elif inside:
            lines.append(line)
    return lines


def test_no_silent_and_list_inside_the_stages():
    """Censor #71 r1, item 2: sob set -e, a falha à esquerda de "&&" não para a etapa (ex.: "test -s tda.dat && mv …"
    deixava a etapa concluída sem o espectro). Só vale "&&" em condição de "if", no "( cd pasta && …)" com BUSY_OR_* e
    no repasse do 75."""
    gxtb = inputs.xtb_stage_script({**default_config()["stages"]["xtb"]["params"], "method": "gxtb"})
    body = _stage_bodies(_full_run_sh() + "\nstage_gxtb() {\n" + gxtb + "\n}\n")
    assert len(body) > 50
    silent = []
    for line in body:
        rest = line.replace(inputs.BUSY_OR_GO, "").replace(inputs.BUSY_OR_FAIL, "")
        rest = re.sub(r"\(\s*cd \S+ &&", "(", rest)
        rest = re.sub(r"\b(el)?if\b.*?\bthen\b", "", rest)
        if "&&" in rest:
            silent.append(line)
    assert not silent, silent


# --------------------------------------------------------------------------- falhas permitidas: seguem de verdade

FAKE_XTB_FLEX = r"""#!/usr/bin/env bash
# xtb de mentira: falha onde o teste manda (pasta, 1ª otimização ou reotimização) e, no --ohess, grava um g98.out
# com ou sem modo imaginário (na pasta hess, conforme HESS_IMAG; na hess2, sempre sem)
here="$(basename "$PWD")"
if [ -n "${FAIL_DIR:-}" ] && [ "$here" = "$FAIL_DIR" ]; then exit 1; fi
if [ "${FAIL_REOPT:-0}" = 1 ] && [ "$1" = hess2/xtbopt.xyz ]; then : > NOT_CONVERGED; echo "FAILED TO CONVERGE"; exit 1; fi
if [ "${FAIL_FIRST_OPT:-0}" = 1 ] && [ "$here" = 01_xtb ] && [ ! -e "$FAKE_DIR/falhou" ]; then
  : > "$FAKE_DIR/falhou"; cp "$1" xtblast.xyz; : > NOT_CONVERGED; exit 1
fi
cp "$1" xtbopt.xyz
echo "   *** GEOMETRY OPTIMIZATION CONVERGED AFTER 3 ITERATIONS ***"
echo "          | TOTAL ENERGY  -10.0000000000 Eh   |"  # a mesma energia: a troca depois da reotimização passa
[ "$here" = quad ] && echo "molecular quadrupole (traceless)"
case " $* " in *" --ohess "*)
  if [ "$here" = hess ] && [ "${HESS_IMAG:-0}" = 1 ]; then
    echo " Frequencies --   -30.0000   100.0000   200.0000" > g98.out; cp "$1" xtbhess.xyz
  else
    echo " Frequencies --   100.0000   200.0000   300.0000" > g98.out
  fi ;;
esac
exit 0
"""


def _xtb_flex(tmp_path: Path, method: str = "gfn2", **env: str) -> tuple[Path, str]:
    cfg = default_config()
    prm = {**cfg["stages"]["xtb"]["params"], "method": method, "vipea": False, "hessian_max_n": 4,
           "gfnff_preopt_min_n": 1, "quad_centered": True, "max_restarts": 2, "imag_tol_cm": 5, "imag_max_count": 0}
    root = tmp_path / "pkg"
    (root / "A_N1" / "00_ff").mkdir(parents=True)
    (root / "A_N1" / "00_ff" / "geom.xyz").write_text(XYZ)
    (root / "A_N1" / "00_ff" / ".polycalc_status").write_text("completed\n")
    (root / "A_N1" / ".polycalc_n").write_text("2\n")
    (root / "A_N1" / "01_xtb").mkdir()
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir()
    xtb = _fake(fake_dir, "xtb", FAKE_XTB_FLEX)
    gxtb = _fake(fake_dir, "gxtb", "#!/usr/bin/env bash\nexit \"${GXTB_RC:-0}\"\n")
    (root / "run.sh").write_text(_header() + "stage_xtb() {\n" + inputs._indent_stage(inputs.xtb_stage_script(prm))
                                 + "\n}\nresult_xtb() { test -s xtbopt.xyz; }\n"
                                 'run_stage A_N1 01_xtb "00_ff" stage_xtb result_xtb xtbopt.xyz\n')
    return root / "A_N1" / "01_xtb", _run(root, {"XTB": str(xtb), "GXTB": str(gxtb), "FAKE_DIR": str(fake_dir), **env})


def _gate(stage: Path) -> str:
    path = stage / ".polycalc_freq_gate"
    return path.read_text() if path.is_file() else ""


@requires_bash
def test_xtb_stage_with_nothing_failing(tmp_path):
    stage, out = _xtb_flex(tmp_path)
    assert _status(stage) == "completed", out
    assert "GFN-FF antes: ok" in out and (stage / ".polycalc_hessian").read_text().strip() == "ok"
    assert "verdict=pass" in _gate(stage) and "quadrupolo centrado" not in (stage / "xtb.err").read_text()


@requires_bash
def test_gfnff_preoptimization_may_fail(tmp_path):
    stage, out = _xtb_flex(tmp_path, FAIL_DIR="gfnff")
    assert _status(stage) == "completed", out
    assert "GFN-FF antes: falhou" in out


@requires_bash
def test_one_optimization_attempt_may_fail(tmp_path):
    stage, out = _xtb_flex(tmp_path, FAIL_FIRST_OPT="1")
    assert _status(stage) == "completed", out
    assert (stage / ".polycalc_attempts").read_text().strip() == "2" and (stage / "restart_1.xyz").is_file()


@requires_bash
def test_centered_quadrupole_may_fail(tmp_path):
    stage, out = _xtb_flex(tmp_path, FAIL_DIR="quad")
    assert _status(stage) == "completed", out
    assert "o xtb não imprimiu o quadrupolo" in (stage / "xtb.err").read_text()


@requires_bash
def test_failed_hessian_leaves_the_decision_to_the_gate(tmp_path):
    """O --ohess que falha não para a etapa ali: o portão registra "missing" (com o motivo) e a etapa falha."""
    stage, out = _xtb_flex(tmp_path, FAIL_DIR="hess")
    assert _status(stage) == "failed", out
    assert "verdict=missing" in _gate(stage)


@requires_bash
def test_failed_second_hessian_keeps_the_first_verdict(tmp_path):
    """O hess2 que falha deixa a geometria como "imaginary": o portão julga o hess (com a imaginária) e reprova."""
    stage, out = _xtb_flex(tmp_path, HESS_IMAG="1", FAIL_DIR="hess2")
    assert (stage / ".polycalc_hessian").read_text().strip() == "imaginary", out
    assert _status(stage) == "failed" and "verdict=reject" in _gate(stage), out


@requires_bash
def test_reoptimization_after_a_clean_second_hessian(tmp_path):
    stage, out = _xtb_flex(tmp_path, HESS_IMAG="1")
    assert _status(stage) == "completed", out
    assert (stage / ".polycalc_hessian").read_text().strip() == "reoptimized" and "verdict=pass" in _gate(stage)


@requires_bash
def test_failed_reoptimization_fails_the_stage(tmp_path):
    """Censor #71 r1, item 1: a reotimização depois do hess2 falha. Antes a etapa ficava "completed"/"reoptimized" com
    o portão aprovando o hess2, mas seguia a geometria que o hess reprovou. Agora a etapa falha antes do portão."""
    stage, out = _xtb_flex(tmp_path, HESS_IMAG="1", FAIL_REOPT="1")
    assert _status(stage) == "failed", out
    assert not (stage / ".polycalc_hessian").exists() and _gate(stage) == ""


@requires_bash
def test_final_gxtb_single_point_may_fail(tmp_path):
    stage, out = _xtb_flex(tmp_path, method="gxtb", GXTB_RC="1")
    assert _status(stage) == "completed", out


@requires_bash
def test_orca_on_the_node_disk_may_exit_nonzero_after_finishing(tmp_path):
    """No disco do nó, o código de saída do ORCA não decide: vale o "ORCA TERMINATED NORMALLY" conferido depois."""
    stage, out = _orca_package(tmp_path, scratch=True, finish=True, rc=3)
    assert _status(stage) == "completed", out
    assert not list((tmp_path / "scratch").iterdir()), "a pasta no disco do nó é apagada"


@requires_bash
def test_failed_copy_to_the_node_disk_leaves_nothing_there(tmp_path):
    """Custos #71 r1, O11: se a cópia para o disco do nó falha, a etapa falha e não fica cópia parcial lá."""
    stage, out = _orca_package(tmp_path, scratch=True, finish=True, with_input=False)
    assert _status(stage) == "failed", out
    assert not list((tmp_path / "scratch").iterdir()), out
