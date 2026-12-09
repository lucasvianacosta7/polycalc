"""Etapa morta por sinal (pedido 2026-12-09 07h40, item 3; 2026-12-03 03h20, item 10; 2026-12-08 08h30, item 3).

Uma etapa encerrada por sinal (falta de memória, guarda térmica, tempo esgotado, kill) não grava o marcador de fim
normal: fica "failed" com o marcador próprio de aborto (``polycalc_aborted.log``), vira pendência a refazer, e o pacote
não termina com "concluído" sem aviso. A retomada confere o marcador **e** a saída (linha de término normal do
programa). Nenhum programa de química roda: as etapas são funções de shell e programas de mentira, com saídas
sintéticas.
"""

from __future__ import annotations

import os
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

from polycalc.db import PipelineRun
from polycalc.pipeline import diagnose as D
from polycalc.pipeline import inputs, notify
from polycalc.pipeline import service as P
from polycalc.pipeline.schema import default_config

from .conftest import requires_bash
from .test_runner_sem_resultado import _local
from .test_watcher import remote_pipeline, world  # noqa: F401 - cluster falso

MOL = "A_N1"
XYZ = "2\nficticia\nH 0.0 0.0 0.0\nH 0.0 0.0 0.74\n"
XTB_CHECK = f"result_xtb() {{ {inputs.STAGE_RESULT['xtb'][1]}; }}\n"


def _header() -> str:
    return inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora")


def _run(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    (tmp_path / "run.sh").write_text(_header() + body + inputs.RUN_FOOTER + "\n")
    return subprocess.run(["bash", str(tmp_path / "run.sh")], capture_output=True, text=True, check=False)


def _status(folder: Path) -> str:
    return (folder / ".polycalc_status").read_text().strip()


def _stage(tmp_path: Path, mol: str = MOL) -> Path:
    folder = tmp_path / mol / "01_xtb"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# Resultado completo (com a linha de término normal) e, depois, o programa morto pelo sinal.
WROTE_THEN_KILLED = ("stage_morta() {\n  echo x > xtbopt.xyz\n"
                     f"  echo '{inputs.XTB_NORMAL_END}' > xtb.err\n  sh -c 'kill -KILL $$'\n}}\n")
GOOD = f"stage_boa() {{\n  echo x > xtbopt.xyz\n  echo '{inputs.XTB_NORMAL_END}' > xtb.err\n}}\n"


# --------------------------------------------------------------------------- run.sh

@requires_bash
def test_stage_killed_by_a_signal_gets_its_own_abort_marker_and_never_completed(tmp_path):
    killed, good = _stage(tmp_path), _stage(tmp_path, "B_N1")
    out = _run(tmp_path, WROTE_THEN_KILLED + GOOD + XTB_CHECK
               + 'run_stage A_N1 01_xtb "" stage_morta result_xtb xtbopt.xyz\n'
               + 'run_stage B_N1 01_xtb "" stage_boa result_xtb xtbopt.xyz\n')
    assert out.returncode == 0, out.stderr
    assert _status(killed) == "failed" and _status(good) == "completed", out.stdout
    mark = (killed / inputs.ABORTED_LOG).read_text()
    assert mark.startswith(inputs.ABORTED_MARK) and "sinal KILL (código 137)" in mark and "refazer" in mark
    assert not (killed / inputs.STEP_FAILED_LOG).exists(), "morta por sinal não é 'parou num passo seguinte'"
    assert not (good / inputs.ABORTED_LOG).exists()
    assert "A_N1 01_xtb: INTERROMPIDA por sinal (código 137); fica para refazer" in out.stdout.replace("[", "").replace(
        "]", "")
    last = out.stdout.strip().splitlines()[-1]
    assert "COM 1 etapa(s) interrompida(s) por sinal" in last and "concluído" not in last, "fim nunca sem aviso"
    found = D.diagnose(tmp_path, default_config())
    assert [(d.rule, d.mol_dir, d.stage, d.auto) for d in found] == [("aborted", "A_N1", "xtb", True)]
    assert D.plan(default_config(), found).can_auto, "nada a corrigir: refazer a etapa"


@requires_bash
@pytest.mark.parametrize("program, expected", [("kill -TERM $$", "failed"), ("exit 3", "completed")])
def test_steps_that_may_fail_still_pass_a_kill_up(tmp_path, program, expected):
    """Passos opcionais (``|| true``) seguem com erro comum, mas um sinal (129 a 192) encerra a etapa."""
    stage = _stage(tmp_path)
    body = (f"stage_x() {{\n  sh -c '{program}' {inputs.BUSY_OR_GO}\n  echo x > xtbopt.xyz\n"
            f"  echo '{inputs.XTB_NORMAL_END}' > xtb.err\n}}\n")
    out = _run(tmp_path, body + XTB_CHECK + 'run_stage A_N1 01_xtb "" stage_x result_xtb xtbopt.xyz\n')
    assert _status(stage) == expected, out.stdout
    assert (stage / inputs.ABORTED_LOG).exists() == (expected == "failed")
    if expected == "failed":
        assert "sinal TERM (código 143)" in (stage / inputs.ABORTED_LOG).read_text()


@requires_bash
def test_resume_redoes_an_aborted_stage_and_one_without_the_normal_end(tmp_path):
    """A retomada pula só o que tem o marcador "completed" **e** a saída com a linha de término normal."""
    aborted, no_end, done = _stage(tmp_path), _stage(tmp_path, "B_N1"), _stage(tmp_path, "C_N1")
    (aborted / ".polycalc_status").write_text("failed\n")
    (aborted / inputs.ABORTED_LOG).write_text(f"{inputs.ABORTED_MARK}: antiga\n")
    for folder in (no_end, done):
        (folder / ".polycalc_status").write_text("completed\n")
        (folder / "xtbopt.xyz").write_text(XYZ)
    (no_end / "xtb.err").write_text("o programa parou sem a linha final\n")       # processo morto sem o marcador
    (done / "xtb.err").write_text(f"{inputs.XTB_NORMAL_END}\n")
    out = _run(tmp_path, GOOD + XTB_CHECK + "".join(f'run_stage {m} 01_xtb "" stage_boa result_xtb xtbopt.xyz\n'
                                                    for m in ("A_N1", "B_N1", "C_N1")))
    assert [_status(f) for f in (aborted, no_end, done)] == ["completed"] * 3, out.stdout
    assert not (aborted / inputs.ABORTED_LOG).exists(), "a etapa refeita perde o marcador de aborto"
    assert out.stdout.count("já concluída (retomada)") == 1 and "sem a linha de término normal" in out.stdout
    assert "pacote concluído" in out.stdout.strip().splitlines()[-1]


@pytest.mark.parametrize("sid, ok, cut", [
    ("xtb", {"xtbopt.xyz": XYZ, "xtb.err": inputs.XTB_NORMAL_END}, {"xtbopt.xyz": XYZ, "xtb.err": "parou"}),
    ("dft", {"dft.out": f"****{inputs.ORCA_NORMAL_END}****"}, {"dft.out": "FINAL SINGLE POINT ENERGY -1.0"}),
    ("tddft", {"tddft.out": f"ABSORPTION SPECTRUM\n{inputs.ORCA_NORMAL_END}"}, {"tddft.out": "ABSORPTION SPECTRUM"}),
    ("md", {"xtb.trj": "1", "md.err": inputs.XTB_NORMAL_END}, {"xtb.trj": "1", "md.err": ""}),
    ("scan", {"xtbscan.log": "1", "scan.err": inputs.XTB_NORMAL_END}, {"xtbscan.log": "1"}),
])
@requires_bash
def test_result_check_asks_for_the_normal_end_line(tmp_path, sid, ok, cut):
    for name, files in (("ok", ok), ("cut", cut)):
        folder = tmp_path / name
        folder.mkdir()
        for f, text in files.items():
            (folder / f).write_text(text + "\n")
        check = subprocess.run(["bash", "-c", inputs.STAGE_RESULT[sid][1]], cwd=folder, check=False)
        assert (check.returncode == 0) == (name == "ok"), (sid, name)


FAKE_XTB_KILLED = r"""#!/usr/bin/env bash
# xtb de mentira: grava a geometria e é morto no meio, sem a linha de término normal
cp "$1" xtbopt.xyz
kill -KILL $$
"""


@requires_bash
def test_full_package_with_a_killed_program_skips_dependents_and_ends_with_a_warning(tmp_path):
    cfg = default_config()
    for sid in inputs.RUN_ORDER:
        cfg["stages"][sid]["enabled"] = sid in ("xtb", "stda")
    cfg["stages"]["stda"]["params"]["geometry"] = "xtb"
    cfg["stages"]["xtb"]["params"].update({"method": "gfn2", "vipea": False, "hessian_max_n": 0,
                                            "gfnff_preopt_min_n": 0, "quad_centered": False})
    root = tmp_path / "pkg"
    for folder in ("00_ff", inputs.STAGE_DIRS["xtb"], inputs.STAGE_DIRS["stda"]):
        (root / MOL / folder).mkdir(parents=True)
    (root / MOL / "00_ff" / "geom.xyz").write_text(XYZ)
    (root / MOL / "00_ff" / ".polycalc_status").write_text("completed\n")
    (root / "run.sh").write_text(inputs.run_script("PIPE-FICT", "0", "agora", cfg, [MOL], {MOL: 0}))
    fake = tmp_path / "xtb"
    fake.write_text(FAKE_XTB_KILLED)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = {k: v for k, v in os.environ.items() if k != "POLYCALC_SCRATCH"}
    run = subprocess.run(["bash", str(root / "run.sh")], capture_output=True, text=True, check=False,
                         env={**env, "XTB": str(fake)})
    xtb, stda = root / MOL / inputs.STAGE_DIRS["xtb"], root / MOL / inputs.STAGE_DIRS["stda"]
    assert _status(xtb) == "failed" and (xtb / inputs.ABORTED_LOG).is_file(), run.stdout + run.stderr
    assert _status(stda) == "skipped"
    assert (root / ".polycalc_status").read_text().strip() == "completed", "o run.sh em si chegou ao fim"
    assert "COM 1 etapa(s) interrompida(s) por sinal" in run.stdout.strip().splitlines()[-1]


@requires_bash
def test_package_itself_stopped_by_a_signal_is_marked_aborted(tmp_path):
    """O run.sh recebe TERM (fila, desligamento, Ctrl+C) com uma etapa rodando: a etapa fica com o marcador de aborto,
    a raiz fica "aborted" (não "running" para sempre nem "completed") e o código de saída diz o sinal."""
    stage = _stage(tmp_path)
    (tmp_path / "run.sh").write_text(_header() + "stage_lenta() {\n  sleep 30\n}\n" + XTB_CHECK
                                     + 'run_stage A_N1 01_xtb "" stage_lenta result_xtb xtbopt.xyz\n')
    proc = subprocess.Popen(["bash", str(tmp_path / "run.sh")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, start_new_session=True)
    deadline = time.monotonic() + 20
    while not (stage / ".polycalc_status").is_file() or _status(stage) != "running":
        assert time.monotonic() < deadline and proc.poll() is None, "a etapa não começou"
        time.sleep(0.05)
    time.sleep(0.3)  # o sleep da etapa já está de pé
    os.killpg(proc.pid, signal.SIGTERM)
    out, _ = proc.communicate(timeout=20)
    assert proc.returncode == 128 + signal.SIGTERM, out
    assert (tmp_path / ".polycalc_status").read_text().strip() == inputs.PACKAGE_ABORTED
    assert _status(stage) == "failed" and "sinal TERM" in (stage / inputs.ABORTED_LOG).read_text()
    assert "pacote INTERROMPIDO pelo sinal TERM" in out and "concluído" not in out
    assert P.package_signal(tmp_path, proc.returncode).startswith("O run.sh foi interrompido pelo sinal TERM")


def test_package_signal_reads_the_code_and_the_root_mark(tmp_path):
    assert P.package_signal(tmp_path, 0) is None and P.package_signal(tmp_path, 1) is None
    assert P.package_signal(tmp_path, 75) is None, "ocupado não é sinal"
    assert "pelo sinal KILL" in P.package_signal(tmp_path, -signal.SIGKILL)
    assert "pelo sinal INT" in P.package_signal(tmp_path, 128 + signal.SIGINT)
    (tmp_path / ".polycalc_status").write_text(f"{inputs.PACKAGE_ABORTED}\n")
    assert "por um sinal antes do fim" in P.package_signal(tmp_path, 0)


# --------------------------------------------------------------------------- diagnóstico

def test_job_level_cause_covers_the_aborted_stage(tmp_path):
    """Tempo da fila esgotado explica o sinal: o diagnóstico mostra a causa do job, sem "desconhecido" na etapa."""
    stage = _stage(tmp_path)
    (stage / ".polycalc_status").write_text("failed\n")
    (stage / inputs.ABORTED_LOG).write_text(f"{inputs.ABORTED_MARK}: a etapa foi encerrada pelo sinal TERM\n")
    assert [d.rule for d in D.diagnose(tmp_path, default_config())] == ["aborted"]
    (tmp_path / "slurm-1.out").write_text("slurmstepd: *** JOB 1 CANCELLED DUE TO TIME LIMIT ***\n")
    assert [d.rule for d in D.diagnose(tmp_path, default_config())] == ["walltime"]


def test_other_rule_of_the_stage_wins_over_the_generic_abort(tmp_path):
    stage = _stage(tmp_path)
    (stage / ".polycalc_status").write_text("failed\n")
    (stage / inputs.ABORTED_LOG).write_text(f"{inputs.ABORTED_MARK}: a etapa foi encerrada pelo sinal KILL\n")
    (stage / "xtb.out").write_text("error: command not found\n")
    assert [d.rule for d in D.diagnose(tmp_path, default_config())] == ["missing_program"]


# --------------------------------------------------------------------------- importação e aviso de fim

MARK_ABORTED = ('for d in */01_xtb; do echo failed > "$d/.polycalc_status"; '
                f'echo "{inputs.ABORTED_MARK}: a etapa foi encerrada pelo sinal KILL (código 137)." '
                f'> "$d/{inputs.ABORTED_LOG}"; done\n')


@pytest.mark.rdkit
@requires_bash
def test_local_aborted_stage_is_a_visible_pending_item_not_a_result(tmp_path):
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, f"#!/usr/bin/env bash\n{MARK_ABORTED}exit 0\n")
    with db.session() as s:
        before = list(s.query(PipelineRun).filter_by(uid=uid).one().run_uids or [])
    assert P._run_local(db, settings, uid, root, dirs, config, ctx) == "failed"
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        status, errors, runs = pipe.status, list(pipe.errors or []), list(pipe.run_uids or [])
    assert status == "failed" and runs == before, "nada da etapa interrompida é importado"
    mol = next(iter(dirs))
    assert any(f"1 {P.ABORTED_TEXT}{mol} · xTB)" in e and "ficam para refazer" in e for e in errors), errors
    assert not any("sem o arquivo de resultado" in e for e in errors), "interrompida não é 'sem resultado'"
    failed = [n for n in notify._read(settings) if n["kind"] == "failed"]
    assert len(failed) == 1 and "interrompida(s) por sinal" in failed[0]["message"], failed
    assert [d["rule"] for d in P.diagnosis(db, settings, uid)["diagnoses"]] == ["aborted"]
    assert D.reset_failed_stages(root, dirs, config) == [f"{mol}/01_xtb"], "o reenvio refaz a etapa"


@pytest.mark.rdkit
@requires_bash
def test_local_run_sh_killed_is_never_a_silent_end(tmp_path):
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, "#!/usr/bin/env bash\nkill -KILL $$\n")
    assert P._run_local(db, settings, uid, root, dirs, config, ctx) != "completed"
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        status, warnings = pipe.status, list(pipe.warnings or [])
    assert status != "completed"
    assert any(w.startswith("O run.sh foi interrompido pelo sinal KILL antes do fim") for w in warnings), warnings
    ended = [n for n in notify._read(settings) if n["kind"] in ("failed", "finished")]
    assert ended and all("interrompido pelo sinal KILL" in n["message"] for n in ended), ended


def test_remote_package_marked_aborted_is_collected_with_the_warning(world):  # noqa: F811
    """Sem fila (o run.sh roda direto na máquina), "aborted" na raiz é fim: antes, a consulta esperava para sempre."""
    from polycalc.pipeline import environment as env

    from .test_watcher import PROFILE

    _, uid = remote_pipeline(world)
    env.save_profile(world["settings"], {**PROFILE, "scheduler": "none"})
    with world["db"].session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        pipe.config = {**pipe.config, "auto_fix": False}
        mols = list(pipe.molecule_dirs)
    world["conn"].status = f"{inputs.PACKAGE_ABORTED}\n" + "".join(f"{m}/01_xtb/.polycalc_status failed\n" for m in mols)
    result = P.refresh_remote(world["db"], world["settings"], uid)
    assert result["overall"] == inputs.PACKAGE_ABORTED and result["status"] not in ("submitted", "running", "completed")
    assert world["conn"].downloads, "o que terminou é trazido"
    with world["db"].session() as s:
        warnings = list(s.query(PipelineRun).filter_by(uid=uid).one().warnings or [])
    assert any(w.startswith("O run.sh foi interrompido por um sinal antes do fim") for w in warnings), warnings


def test_run_script_separates_written_result_from_normal_end():
    """"Parou no meio" pede só o arquivo gravado; "concluída" pede também a linha de término normal."""
    cfg = default_config()
    for sid in inputs.RUN_ORDER:
        cfg["stages"][sid]["enabled"] = True
    script = inputs.run_script("PIPE-X", "0", "agora", cfg, ["P_N2"], {"P_N2": 0})
    for sid in inputs.RUN_ORDER:
        assert f"wrote_{sid}() {{ {inputs.STAGE_WROTE[sid]}; }}" in script
        assert inputs.STAGE_RESULT[sid][1].startswith(inputs.STAGE_WROTE[sid].split(" || ")[0]), sid
