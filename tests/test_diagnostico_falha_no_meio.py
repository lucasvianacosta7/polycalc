"""Diagnóstico com regra própria para a "falha no meio da etapa" (efeito do #71).

Desde o #71 a etapa roda com set -e: um passo intermediário que falha (ex.: o --vipea depois da otimização do xTB) para a
etapa, e as que dependem dela são puladas. Antes este caso caía como "unknown". Agora o run_stage grava um aviso quando a
etapa sai com erro depois de gravar o resultado principal, e o diagnóstico mostra a última linha útil das saídas e as
etapas puladas. Tudo com programas de mentira, saídas sintéticas e moléculas fictícias: nenhum cálculo, host ou resultado.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

from polycalc.pipeline import diagnose as D
from polycalc.pipeline import inputs
from polycalc.pipeline.schema import default_config

from .conftest import requires_bash

MOL = "A_N1"
XYZ = "2\nficticia\nH 0.0 0.0 0.0\nH 0.0 0.0 0.74\n"
MARK = "POLYCALC_STEP_FAILED: a etapa saiu com erro (código 1) depois de gravar xtbopt.xyz.\n"


def config(*enabled: str, **geometry: str) -> dict:
    cfg = default_config()
    for sid in inputs.RUN_ORDER:
        cfg["stages"][sid]["enabled"] = sid in enabled
    for sid, geo in geometry.items():
        cfg["stages"][sid]["params"]["geometry"] = geo
    return cfg


def package(tmp_path: Path, status: dict[str, str], files: dict[str, str] | None = None) -> Path:
    root = tmp_path / "PIPE-FICT"
    for sid, value in status.items():
        folder = root / MOL / inputs.STAGE_DIRS[sid]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".polycalc_status").write_text(value + "\n")
    for rel, text in (files or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def only(found: list[D.Diagnosis]) -> D.Diagnosis:
    assert len(found) == 1, [d.rule for d in found]
    return found[0]


# --------------------------------------------------------------------------- 1) o aviso no run.sh

FAKE_XTB = r"""#!/usr/bin/env bash
# xtb de mentira: a otimização copia a entrada e converge; o --vipea escreve um erro fictício e sai com VIPEA_RC
case " $* " in *" --vipea "*)
  echo "propriedades"; echo "erro ficticio: passo extra sem parametros"; echo "#########"; exit "${VIPEA_RC:-0}" ;; esac
cp "$1" xtbopt.xyz
echo "saída antiga" > aaa_antiga.out   # vem antes na ordem alfabética: a ordem do aviso tem de ser a da data
echo "   *** GEOMETRY OPTIMIZATION CONVERGED AFTER 3 ITERATIONS ***"
echo "normal termination of xtb" >&2
"""


def _vipea_package(tmp_path: Path, vipea_rc: int) -> tuple[Path, str]:
    """Pacote de verdade (run_script) com xTB + sTDA e TD-DFT dependentes; só o xTB chega a rodar."""
    cfg = config("xtb", "dft", "stda", "tddft", stda="xtb", dft="xtb", tddft="dft")
    cfg["stages"]["xtb"]["params"].update({"method": "gfn2", "vipea": True, "vipea_solvents": "", "hessian_max_n": 0,
                                            "gfnff_preopt_min_n": 0, "quad_centered": False})
    root = tmp_path / "pkg"
    for folder in ("00_ff", *(inputs.STAGE_DIRS[s] for s in ("xtb", "dft", "stda", "tddft"))):
        (root / MOL / folder).mkdir(parents=True)
    (root / MOL / "00_ff" / "geom.xyz").write_text(XYZ)
    (root / MOL / "00_ff" / ".polycalc_status").write_text("completed\n")
    (root / "run.sh").write_text(inputs.run_script("PIPE-FICT", "0", "agora", cfg, [MOL], {MOL: 0}))
    fake = tmp_path / "xtb"
    fake.write_text(FAKE_XTB)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = {k: v for k, v in os.environ.items() if k != "POLYCALC_SCRATCH"}
    run = subprocess.run(["bash", str(root / "run.sh")], capture_output=True, text=True, check=False,
                         env={**env, "XTB": str(fake), "VIPEA_RC": str(vipea_rc)})
    return root, run.stdout + run.stderr


@requires_bash
def test_vipea_failure_leaves_the_notice_and_the_diagnosis_says_where_it_stopped(tmp_path):
    root, out = _vipea_package(tmp_path, vipea_rc=1)
    stage = root / MOL / "01_xtb"
    assert (stage / ".polycalc_status").read_text().strip() == "failed", out
    notice = (stage / inputs.STEP_FAILED_LOG).read_text()
    assert notice.startswith(MARK), out
    assert notice.splitlines()[1].split()[:2] == ["saidas:", "props.out"], "a saída do passo que falhou vem primeiro"
    assert "polycalc_" not in notice.splitlines()[1]
    cfg = config("xtb", "dft", "stda", "tddft", stda="xtb", dft="xtb", tddft="dft")
    d = only(D.diagnose(root, cfg))
    assert (d.rule, d.stage, d.mol_dir, d.auto) == ("step_failed", "xtb", MOL, False)
    assert d.evidence == "erro ficticio: passo extra sem parametros", "a última linha útil, sem a moldura de #"
    assert d.file == f"{MOL}/01_xtb/props.out"
    assert d.data == {"code": 1, "skipped": ["dft", "stda", "tddft"]}, "tddft depende do dft, que dependia do xtb"
    assert "parou no meio" in d.title and "não conta como concluída" in d.explanation
    assert D.plan(cfg, [d]).manual == [d], "sem correção automática"


@requires_bash
def test_busy_code_in_the_middle_is_busy_not_step_failed(tmp_path):
    root, out = _vipea_package(tmp_path, vipea_rc=75)
    stage = root / MOL / "01_xtb"
    assert (stage / "polycalc_busy.log").is_file(), out
    assert not (stage / inputs.STEP_FAILED_LOG).exists()


@requires_bash
def test_stage_that_ends_well_leaves_no_notice(tmp_path):
    root, out = _vipea_package(tmp_path, vipea_rc=0)
    stage = root / MOL / "01_xtb"
    assert (stage / ".polycalc_status").read_text().strip() == "completed", out
    assert not (stage / inputs.STEP_FAILED_LOG).exists()


FAKE_MD = r"""#!/usr/bin/env bash
# xtb de mentira para a dinâmica: grava um quadro da trajetória e cai no meio, sem assinatura conhecida
echo "1" > xtb.trj
echo "passo 10 da dinamica ficticia"
echo "erro ficticio: dinamica interrompida" >&2
exit 1
"""


@requires_bash
def test_program_cut_in_the_middle_of_a_growing_result_is_not_called_a_later_step(tmp_path):
    """md (e scan) gravam o resultado aos poucos: a queda do próprio programa também cai na regra, e o texto não pode
    dizer que o programa terminou nem que um passo seguinte falhou."""
    cfg = config("xtb", "md", md="xtb")
    root = tmp_path / "pkg"
    for folder in ("00_ff", "01_xtb", inputs.STAGE_DIRS["md"]):
        (root / MOL / folder).mkdir(parents=True)
    (root / MOL / "00_ff" / "geom.xyz").write_text(XYZ)
    (root / MOL / "01_xtb" / "xtbopt.xyz").write_text(XYZ)
    (root / MOL / "01_xtb" / "xtb.err").write_text(f"{inputs.XTB_NORMAL_END}\n")
    for folder in ("00_ff", "01_xtb"):
        (root / MOL / folder / ".polycalc_status").write_text("completed\n")
    (root / "run.sh").write_text(inputs.run_script("PIPE-FICT", "0", "agora", cfg, [MOL], {MOL: 0}))
    fake = tmp_path / "xtb"
    fake.write_text(FAKE_MD)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = {k: v for k, v in os.environ.items() if k != "POLYCALC_SCRATCH"}
    run = subprocess.run(["bash", str(root / "run.sh")], capture_output=True, text=True, check=False,
                         env={**env, "XTB": str(fake)})
    stage = root / MOL / inputs.STAGE_DIRS["md"]
    out = run.stdout + run.stderr
    assert (stage / ".polycalc_status").read_text().strip() == "failed", out
    assert (stage / inputs.STEP_FAILED_LOG).read_text().startswith(
        "POLYCALC_STEP_FAILED: a etapa saiu com erro (código 1) depois de gravar xtb.trj.\n"), out
    d = only(D.diagnose(root, cfg))
    assert (d.rule, d.stage, d.auto) == ("step_failed", "md", False)
    assert d.evidence == "erro ficticio: dinamica interrompida"
    assert d.data == {"code": 1, "skipped": []}
    assert "interrompido no meio" in d.explanation
    text = (d.title + d.explanation + d.fix).lower()
    assert "programa principal" not in text and "terminou e gravou" not in text and "foram puladas" not in text


def _header() -> str:
    return inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora")


@requires_bash
def test_failure_before_the_main_result_is_not_called_intermediate(tmp_path):
    """Sem o resultado principal, a falha é do programa da etapa: outras regras ou "unknown" explicam, não esta."""
    stage = tmp_path / MOL / "01_xtb"
    stage.mkdir(parents=True)
    (tmp_path / "run.sh").write_text(_header() + (
        "stage_x() {\n  false\n  echo ok > resultado.txt\n}\nresult_x() { test -s resultado.txt; }\n"
        f'run_stage {MOL} 01_xtb "" stage_x result_x resultado.txt\n'))
    subprocess.run(["bash", str(tmp_path / "run.sh")], capture_output=True, text=True, check=True)
    assert (stage / ".polycalc_status").read_text().strip() == "failed"
    assert not (stage / inputs.STEP_FAILED_LOG).exists()


@requires_bash
def test_notice_of_the_previous_attempt_is_cleared_when_the_stage_runs_again(tmp_path):
    stage = tmp_path / MOL / "01_xtb"
    stage.mkdir(parents=True)
    (stage / inputs.STEP_FAILED_LOG).write_text(MARK)
    (tmp_path / "run.sh").write_text(_header() + (
        "stage_x() {\n  echo ok > resultado.txt\n}\nresult_x() { test -s resultado.txt; }\n"
        f'run_stage {MOL} 01_xtb "" stage_x result_x resultado.txt\n'))
    subprocess.run(["bash", str(tmp_path / "run.sh")], capture_output=True, text=True, check=True)
    assert not (stage / inputs.STEP_FAILED_LOG).exists()


def test_run_sh_writes_the_notice_only_outside_the_busy_branch():
    script = inputs.run_script("PIPE-FICT", "0", "agora", config("xtb"), [MOL], {MOL: 0})
    assert script.count("POLYCALC_STEP_FAILED") == 1
    busy, step = script.index('if [ "$rc" = 75 ]'), script.index("POLYCALC_STEP_FAILED")
    assert busy < script.index('elif [ -n "$check" ]', busy) < step


# --------------------------------------------------------------------------- 2) diagnóstico com saídas sintéticas

def test_last_useful_line_comes_from_the_newest_output_and_skips_frames(tmp_path):
    root = package(tmp_path, {"xtb": "failed"}, {
        f"{MOL}/01_xtb/{inputs.STEP_FAILED_LOG}": MARK,
        f"{MOL}/01_xtb/xtb.out": "linha antiga da otimização\n",
        f"{MOL}/01_xtb/props.out": "linha do passo que falhou\n  \n-----\n***\n",
    })
    os.utime(root / MOL / "01_xtb" / "xtb.out", (1_000_000, 1_000_000))
    d = only(D.diagnose(root, config("xtb")))
    assert (d.rule, d.evidence, d.file) == ("step_failed", "linha do passo que falhou", f"{MOL}/01_xtb/props.out")


def test_order_written_by_run_sh_wins_over_the_dates_here(tmp_path):
    """Pelo .zip as datas se perdem (todos os arquivos ficam com a hora da importação): vale a ordem do aviso."""
    root = package(tmp_path, {"xtb": "failed"}, {
        f"{MOL}/01_xtb/{inputs.STEP_FAILED_LOG}": MARK + "saidas: hess2/hess.err xtb.out \n",
        f"{MOL}/01_xtb/xtb.out": "linha antiga da otimização\n",
        f"{MOL}/01_xtb/hess2/hess.err": "erro fictício do passo\n",
    })
    os.utime(root / MOL / "01_xtb" / "hess2" / "hess.err", (1_000_000, 1_000_000))
    d = only(D.diagnose(root, config("xtb")))
    assert (d.evidence, d.file) == ("erro fictício do passo", f"{MOL}/01_xtb/hess2/hess.err")


def test_names_in_the_notice_never_leave_the_stage_folder(tmp_path):
    """O aviso volta do computador de cálculo: nome com "..", absoluto, aviso do PolyCalc ou link para fora não é lido."""
    outside = tmp_path / "fora.txt"
    outside.write_text("conteúdo de fora da pasta\n")
    root = package(tmp_path, {"xtb": "failed"}, {
        f"{MOL}/01_xtb/{inputs.STEP_FAILED_LOG}":
            MARK + f"saidas: ../../../fora.txt {outside} link.err polycalc_freq.log a/b/c.err xtb.err\n",
        f"{MOL}/01_xtb/xtb.err": "erro fictício dentro da pasta\n",
        f"{MOL}/01_xtb/polycalc_freq.log": "POLYCALC_FREQ_RELEASED: aviso do próprio PolyCalc\n",
        f"{MOL}/01_xtb/a/b/c.err": "fundo demais\n",
    })
    (root / MOL / "01_xtb" / "link.err").symlink_to(outside)
    os.utime(root / MOL / "01_xtb" / "xtb.err", (1_000_000, 1_000_000))
    d = only(D.diagnose(root, config("xtb")))
    assert (d.evidence, d.file) == ("erro fictício dentro da pasta", f"{MOL}/01_xtb/xtb.err")


def test_step_without_any_written_line_says_so(tmp_path):
    root = package(tmp_path, {"xtb": "failed"}, {f"{MOL}/01_xtb/{inputs.STEP_FAILED_LOG}": MARK,
                                                 f"{MOL}/01_xtb/vazio.err": "\n  \n"})
    d = only(D.diagnose(root, config("xtb")))
    assert (d.file, d.evidence) == (None, "(nenhuma linha escrita nas saídas desta etapa)")


def test_only_the_dependents_of_the_failed_stage_are_listed(tmp_path):
    """dftb parte da geometria do campo de força: foi pulado por outro motivo e não entra na lista. md já estava
    concluída de uma tentativa anterior (o run.sh não a refaz): também não foi pulada."""
    cfg = config("xtb", "dftb", "stda", "md", stda="xtb", dftb="ff", md="xtb")
    root = package(tmp_path, {"xtb": "failed", "dftb": "skipped", "stda": "skipped", "md": "completed"},
                   {f"{MOL}/01_xtb/{inputs.STEP_FAILED_LOG}": MARK, f"{MOL}/01_xtb/xtb.err": "erro\n"})
    assert only(D.diagnose(root, cfg)).data == {"code": 1, "skipped": ["stda"]}


def test_nothing_skipped_when_no_stage_depends_on_it(tmp_path):
    root = package(tmp_path, {"xtb": "failed"}, {f"{MOL}/01_xtb/{inputs.STEP_FAILED_LOG}": MARK,
                                                 f"{MOL}/01_xtb/xtb.err": "erro\n"})
    assert only(D.diagnose(root, config("xtb"))).data["skipped"] == []


def test_a_specific_rule_of_the_stage_wins(tmp_path):
    root = package(tmp_path, {"xtb": "failed"}, {
        f"{MOL}/01_xtb/{inputs.STEP_FAILED_LOG}": MARK,
        f"{MOL}/01_xtb/xtb.err": "Self consistent charge iterator did not converge\n",
    })
    assert only(D.diagnose(root, config("xtb"))).rule == "xtb_scc"


def test_frequency_gate_messages_win_over_the_generic_notice(tmp_path):
    for text, rule in (("POLYCALC_FREQ_REJECT: 2 modo(s) imaginário(s)", "freq_reject"),
                       ("POLYCALC_FREQ_MISSING: sem frequências", "freq_missing")):
        root = package(tmp_path / rule, {"xtb": "failed"}, {f"{MOL}/01_xtb/{inputs.STEP_FAILED_LOG}": MARK,
                                                            f"{MOL}/01_xtb/polycalc_freq.log": text + "\n"})
        assert only(D.diagnose(root, config("xtb"))).rule == rule


def test_without_the_notice_it_is_still_unknown(tmp_path):
    """Pacotes gerados antes desta versão não têm o aviso: o caso continua "unknown", com as últimas linhas."""
    root = package(tmp_path, {"xtb": "failed"}, {f"{MOL}/01_xtb/xtb.err": "erro qualquer\n"})
    assert only(D.diagnose(root, config("xtb"))).rule == "unknown"


def test_reset_removes_the_notice_of_the_failed_attempt(tmp_path):
    root = package(tmp_path, {"xtb": "failed"}, {f"{MOL}/01_xtb/{inputs.STEP_FAILED_LOG}": MARK})
    assert D.reset_failed_stages(root, [MOL], config("xtb")) == [f"{MOL}/01_xtb"]
    assert not (root / MOL / "01_xtb" / inputs.STEP_FAILED_LOG).exists()
