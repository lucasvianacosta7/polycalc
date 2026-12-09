"""Etapa morta por sinal (pedido 2026-12-09 07h40, item 3).

Uma etapa encerrada por sinal (falta de memória, guarda térmica, tempo esgotado, kill) não fica "completed": fica
"failed" com o marcador próprio de aborto (``polycalc_aborted.log``), vira pendência a refazer, e o pacote não termina
com "concluído" sem aviso. Nenhum programa de química roda: as etapas são funções de shell e programas de mentira, com
saídas sintéticas.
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


# Resultado gravado e, depois, o programa morto pelo sinal.
WROTE_THEN_KILLED = "stage_morta() {\n  echo x > xtbopt.xyz\n  sh -c 'kill -KILL $$'\n}\n"
GOOD = "stage_boa() {\n  echo x > xtbopt.xyz\n}\n"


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
    assert last.endswith("Rode bash run.sh de novo para refazê-las."), "o rodapé diz o que fazer"
    found = D.diagnose(tmp_path, default_config())
    assert [(d.rule, d.mol_dir, d.stage, d.auto) for d in found] == [("aborted", "A_N1", "xtb", True)]
    assert D.plan(default_config(), found).can_auto, "nada a corrigir: refazer a etapa"


@requires_bash
@pytest.mark.parametrize("program, expected", [("kill -TERM $$", "failed"), ("exit 3", "completed")])
def test_steps_that_may_fail_still_pass_a_kill_up(tmp_path, program, expected):
    """Passos opcionais (``|| true``) seguem com erro comum, mas um sinal (129 a 192) encerra a etapa."""
    stage = _stage(tmp_path)
    body = f"stage_x() {{\n  sh -c '{program}' {inputs.BUSY_OR_GO}\n  echo x > xtbopt.xyz\n}}\n"
    out = _run(tmp_path, body + XTB_CHECK + 'run_stage A_N1 01_xtb "" stage_x result_xtb xtbopt.xyz\n')
    assert _status(stage) == expected, out.stdout
    assert (stage / inputs.ABORTED_LOG).exists() == (expected == "failed")
    if expected == "failed":
        assert "sinal TERM (código 143)" in (stage / inputs.ABORTED_LOG).read_text()


@requires_bash
def test_resume_redoes_an_aborted_stage(tmp_path):
    """A retomada refaz a etapa interrompida (ela é "failed") e pula a concluída; a refeita perde o marcador."""
    aborted, done = _stage(tmp_path), _stage(tmp_path, "C_N1")
    (aborted / ".polycalc_status").write_text("failed\n")
    (aborted / inputs.ABORTED_LOG).write_text(f"{inputs.ABORTED_MARK}: antiga\n")
    (done / ".polycalc_status").write_text("completed\n")
    (done / "xtbopt.xyz").write_text(XYZ)
    out = _run(tmp_path, GOOD + XTB_CHECK + "".join(f'run_stage {m} 01_xtb "" stage_boa result_xtb xtbopt.xyz\n'
                                                    for m in ("A_N1", "C_N1")))
    assert [_status(f) for f in (aborted, done)] == ["completed"] * 2, out.stdout
    assert not (aborted / inputs.ABORTED_LOG).exists(), "a etapa refeita perde o marcador de aborto"
    assert out.stdout.count("já concluída (retomada)") == 1
    assert "pacote concluído" in out.stdout.strip().splitlines()[-1]


FAKE_XTB_KILLED = r"""#!/usr/bin/env bash
# xtb de mentira: grava a geometria e é morto no meio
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
    (tmp_path / "run.sh").write_text(_header() + "stage_lenta() {\n  : > comecou\n  sleep 30\n}\n" + XTB_CHECK
                                     + 'run_stage A_N1 01_xtb "" stage_lenta result_xtb xtbopt.xyz\n')
    proc = subprocess.Popen(["bash", str(tmp_path / "run.sh")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, start_new_session=True)
    deadline = time.monotonic() + 20
    while not (stage / "comecou").is_file():  # a etapa já está no sleep
        assert time.monotonic() < deadline and proc.poll() is None, "a etapa não começou"
        time.sleep(0.05)
    os.killpg(proc.pid, signal.SIGTERM)
    out, _ = proc.communicate(timeout=20)
    assert proc.returncode == 128 + signal.SIGTERM, out
    assert (tmp_path / ".polycalc_status").read_text().strip() == inputs.PACKAGE_ABORTED
    assert _status(stage) == "failed" and "sinal TERM" in (stage / inputs.ABORTED_LOG).read_text()
    assert "pacote INTERROMPIDO pelo sinal TERM" in out and "concluído" not in out
    assert P.package_signal(tmp_path, proc.returncode).startswith("O run.sh foi interrompido pelo sinal TERM")


@requires_bash
def test_signal_between_running_and_the_stage_start_still_marks_the_stage(tmp_path):
    """O sinal chega logo depois do "running" e antes de a função da etapa começar (aqui, no registro do hostname):
    a etapa não fica "running" para sempre; fica com o marcador de aborto, como as outras."""
    stage, fake = _stage(tmp_path), tmp_path / "bin"
    fake.mkdir()
    (fake / "hostname").write_text("#!/bin/sh\nkill -TERM $PPID\necho ficticio\n")
    (fake / "hostname").chmod(0o755)
    (tmp_path / "run.sh").write_text(_header() + "stage_nunca() {\n  : > rodou\n}\n" + XTB_CHECK
                                     + 'run_stage A_N1 01_xtb "" stage_nunca result_xtb xtbopt.xyz\n'
                                     + inputs.RUN_FOOTER + "\n")
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"}
    out = subprocess.run(["bash", str(tmp_path / "run.sh")], capture_output=True, text=True, check=False, env=env)
    assert out.returncode == 128 + signal.SIGTERM, out.stdout + out.stderr
    assert not (stage / "rodou").exists()
    assert _status(stage) == "failed" and "sinal TERM" in (stage / inputs.ABORTED_LOG).read_text()
    assert (tmp_path / ".polycalc_status").read_text().strip() == inputs.PACKAGE_ABORTED


def test_package_signal_reads_the_code_and_the_root_mark(tmp_path):
    assert P.package_signal(tmp_path, 0) is None and P.package_signal(tmp_path, 1) is None
    assert P.package_signal(tmp_path, 75) is None, "ocupado não é sinal"
    assert "pelo sinal KILL" in P.package_signal(tmp_path, -signal.SIGKILL)
    assert "pelo sinal INT" in P.package_signal(tmp_path, 128 + signal.SIGINT)
    (tmp_path / ".polycalc_status").write_text(f"{inputs.PACKAGE_ABORTED}\n")
    assert "por um sinal antes do fim" in P.package_signal(tmp_path, 0)
    (tmp_path / ".polycalc_status").write_bytes(b"\xff\xfe" + b"x" * 5_000_000)  # lixo binário grande
    assert P.package_signal(tmp_path, 0) is None, "lixo no status não é marca nem derruba a leitura"
    (tmp_path / ".polycalc_status").write_bytes(inputs.PACKAGE_ABORTED.encode() + b"\n" + b" " * 40)
    assert "por um sinal antes do fim" in P.package_signal(tmp_path, 0)


def test_end_text_says_the_action_once():
    """run.sh interrompido + etapa morta: o fato do run.sh, e a ação só na frase das etapas (sem repetir)."""
    stopped = P._stopped_text(signal.SIGTERM)
    assert stopped == "O run.sh foi interrompido pelo sinal TERM antes do fim: o pacote não terminou e o que faltou fica " \
                      "para refazer."
    both = P.end_text({"package_signal": stopped, "aborted": ["A_N1 · xTB"]})
    assert both.startswith("O run.sh foi interrompido pelo sinal TERM antes do fim: o pacote não terminou. 1 etapa(s) ")
    assert both.count("refazer") == 1 and both.count("não conta") == 1, both
    assert both.endswith("Para tentar de novo, abra este cálculo e veja o Diagnóstico.")
    assert P.end_text({"package_signal": stopped}) == stopped, "sozinho, o aviso do run.sh diz a consequência"
    assert P.end_text({}) is None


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



# --------------------------------------------------------------------------- rodada 2 (Censor r1)

def test_resend_clears_the_abort_mark_of_the_previous_attempt(tmp_path):
    """Sem isso, uma nova falha sem sinal (ou o reenvio que morre antes da etapa) passaria por interrompida."""
    stage = _stage(tmp_path)
    (stage / ".polycalc_status").write_text("failed\n")
    (stage / inputs.ABORTED_LOG).write_text(f"{inputs.ABORTED_MARK}: a etapa foi encerrada pelo sinal KILL\n")
    assert D.reset_failed_stages(tmp_path, [MOL], default_config()) == [f"{MOL}/01_xtb"]
    assert not (stage / inputs.ABORTED_LOG).exists()


@requires_bash
@pytest.mark.parametrize("rc, aborted", [(137, True), (1, False)], ids=["sinal", "erro_comum"])
def test_orca_in_node_scratch_killed_brings_the_output_back_and_cleans_the_node(tmp_path, rc, aborted):
    """ORCA morto por sinal no disco do nó: a saída volta à pasta da etapa (o diagnóstico lê a causa) e o disco do nó
    fica limpo; a etapa fica interrompida. Erro comum: a mesma cópia e limpeza, e falha sem marcador de sinal."""
    from .test_etapa_set_e import _orca_package

    stage, out = _orca_package(tmp_path, scratch=True, finish=False, rc=rc)
    assert _status(stage) == "failed", out
    assert (stage / "dft.out").is_file() and "VIBRATIONAL FREQUENCIES" in (stage / "dft.out").read_text(), out
    assert list((tmp_path / "scratch").iterdir()) == [], "nada fica no disco do nó"
    assert (stage / inputs.ABORTED_LOG).is_file() is aborted, out


@pytest.mark.rdkit
@requires_bash
def test_stale_package_stopped_warning_goes_away_on_the_next_import(tmp_path):
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, f"#!/usr/bin/env bash\n{MARK_ABORTED}exit 0\n")
    old = "O run.sh foi interrompido pelo sinal TERM antes do fim: o pacote não terminou e o que faltou fica para refazer."
    with db.session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().warnings = [old, "outro aviso"]
    P._run_local(db, settings, uid, root, dirs, config, ctx)
    with db.session() as s:
        warnings = list(s.query(PipelineRun).filter_by(uid=uid).one().warnings or [])
    assert old not in warnings and "outro aviso" in warnings, warnings


@pytest.mark.rdkit
def test_package_import_reads_the_root_abort_mark(tmp_path):
    """run.sh interrompido fora de uma etapa (só "aborted" na raiz): a importação do pacote avisa, não sai "concluído"."""
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, "#!/usr/bin/env bash\nexit 0\n")
    (root / ".polycalc_status").write_text(f"{inputs.PACKAGE_ABORTED}\n")
    result = P.import_results(db, settings, uid, root, announce=False)
    assert result["package_signal"].startswith("O run.sh foi interrompido por um sinal antes do fim")
    assert result["status"] != "completed"
    with db.session() as s:
        warnings = list(s.query(PipelineRun).filter_by(uid=uid).one().warnings or [])
    assert [w for w in warnings if w.startswith(P.PACKAGE_STOPPED)] == [result["package_signal"]], warnings
    assert P.end_text(result).startswith(result["package_signal"])
    (root / ".polycalc_status").write_text("completed\n")
    again = P.import_results(db, settings, uid, root, announce=False)
    with db.session() as s:
        warnings = list(s.query(PipelineRun).filter_by(uid=uid).one().warnings or [])
    assert "package_signal" not in again and not [w for w in warnings if w.startswith(P.PACKAGE_STOPPED)], warnings


@pytest.mark.rdkit
def test_note_package_signal_never_leaves_a_plain_completed(tmp_path):
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, "#!/usr/bin/env bash\nexit 0\n")
    with db.session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().status = "completed"
    result: dict = {}
    P._note_package_signal(db, uid, result, P._stopped_text(signal.SIGTERM))
    assert result["status"] == "completed_with_warnings"
    with db.session() as s:
        assert s.query(PipelineRun).filter_by(uid=uid).one().status == "completed_with_warnings"


@pytest.mark.rdkit
def test_aborted_stage_outside_the_rerun_stays_pending(tmp_path):
    """Reenvio de outras etapas: a interrompida que não entrou no reenvio continua na lista de pendências."""
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, "#!/usr/bin/env bash\nexit 0\n")
    mol = next(iter(dirs))
    stage = root / mol / "01_xtb"
    (stage / ".polycalc_status").write_text("failed\n")
    (stage / inputs.ABORTED_LOG).write_text(f"{inputs.ABORTED_MARK}: a etapa foi encerrada pelo sinal KILL\n")
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        pipe.config = {**pipe.config, "corrections": [{"rerun": [f"{mol}/99_outra"]}]}
    result = P.import_results(db, settings, uid, root, announce=False)
    assert result["aborted"] == [f"{mol} · {P.NO_RESULT_NAME['xtb']}"]


def test_cli_import_of_a_package_whose_run_sh_was_killed_is_pending_not_ok(tmp_path, monkeypatch, capsys,
                                                                           neutral_presets):
    """``polycalc estudo importar-saidas``: tudo o que terminou entra, mas o run.sh interrompido aparece como
    PENDENTE e o código de saída é o de importação parcial (nunca 0 com o aviso escondido)."""
    import json

    from .test_cli_estudo import CSV, cli, only_xtb_config, write_outputs

    pytest.importorskip("rdkit")
    monkeypatch.delenv("POLYCALC_DB_URL", raising=False)
    monkeypatch.delenv("POLYCALC_PRESETS_FILE", raising=False)
    home = str(tmp_path / "dados")
    code, out, _ = cli(capsys, "estudo", "--home", home, "criar", "Estudo sintético", "--json")
    study = out["estudo"]["uid"]
    polymers = tmp_path / "polimeros.csv"
    polymers.write_text(CSV, encoding="utf-8")
    assert cli(capsys, "estudo", "--home", home, "importar-polimeros", study, str(polymers), "--json")[0] == 0
    config = tmp_path / "config.json"
    config.write_text(json.dumps(only_xtb_config()), encoding="utf-8")
    code, out, _ = cli(capsys, "estudo", "--home", home, "pacote", study, "--config", str(config), "--n", "1",
                       "--json")
    package = next(Path(p["pasta"]) for p in out["pacotes"] if p["nome"] == "TH")
    write_outputs(package)
    (package / ".polycalc_status").write_text(f"{inputs.PACKAGE_ABORTED}\n")

    code, text, _ = cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(package))
    assert code == 3  # EXIT_PARCIAL: só por causa do run.sh interrompido (nenhuma etapa falhou)
    pending = [line for line in text.splitlines() if line.strip().startswith("PENDENTE:")]
    assert len(pending) == 1 and P.PACKAGE_STOPPED in pending[0] and "1 resultado(s) importado(s)" in text
    assert pending[0].endswith("Rode `bash run.sh` de novo e importe outra vez.")
    assert pending[0].count("bash run.sh") == 1

    code, out, _ = cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(package), "--json")
    assert code == 3 and out["com_falha"] == 0 and out["interrompidas"] == [] and out["sem_resultado"] == []
    assert out["pacote_interrompido"].startswith(P.PACKAGE_STOPPED)

    # Etapa interrompida (com e sem o run.sh interrompido): uma ação só, a do pacote, nunca o Diagnóstico da tela.
    stage = next(package.glob("*/01_xtb"))
    (stage / ".polycalc_status").write_text("failed\n")
    (stage / inputs.ABORTED_LOG).write_text(f"{inputs.ABORTED_MARK}: a etapa foi encerrada pelo sinal KILL\n")
    for root_status in (inputs.PACKAGE_ABORTED, None):
        if root_status is None:
            (package / ".polycalc_status").unlink()
        code, text, _ = cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(package))
        (line,) = [x for x in text.splitlines() if x.strip().startswith("PENDENTE:")]
        assert code == 3 and P.ABORTED_TEXT in line and "Diagnóstico" not in line, line
        assert line.count("bash run.sh") == 1 and line.endswith("traga a pasta ou o .zip de volta."), line
        assert (P.PACKAGE_STOPPED in line) == (root_status is not None)

    # Etapa sem o arquivo de resultado: também uma ação só.
    (stage / inputs.ABORTED_LOG).unlink()
    (stage / inputs.NO_RESULT_LOG).write_text("o programa saiu sem o arquivo de resultado\n")
    code, text, _ = cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(package))
    (line,) = [x for x in text.splitlines() if x.strip().startswith("PENDENTE:")]
    assert code == 3 and P.NO_RESULT_MARK in line and "Diagnóstico" not in line, line
    assert line.count("bash run.sh") == 1 and line.endswith("traga a pasta ou o .zip de volta."), line
