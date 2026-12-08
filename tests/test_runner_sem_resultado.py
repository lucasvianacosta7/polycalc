"""Runner: sucesso só com o arquivo de resultado (pedido 2026-12-08, item 3).

Um job (ou um programa) que sai com código 0 sem o arquivo de resultado esperado não é gravado como sucesso: a etapa
fica "failed" com o aviso POLYCALC_NO_RESULT, o diagnóstico a reconhece e o reenvio a roda de novo. Vale para a fila
local e para a remota (Slurm/PBS). Nenhum programa de química roda: as etapas são funções de shell de mentira.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from polycalc.config import load_settings
from polycalc.db import Database, PipelineRun
from polycalc.db.migrate import ensure_schema
from polycalc.pipeline import diagnose as D
from polycalc.pipeline import inputs, notify
from polycalc.pipeline import service as P
from polycalc.pipeline.schema import default_config
from polycalc.runners import InlineRunner
from polycalc.runners.base import JobContext

from .conftest import requires_bash


def _header() -> str:
    return inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora")


def _run(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    (tmp_path / "run.sh").write_text(_header() + body)
    return subprocess.run(["bash", str(tmp_path / "run.sh")], check=True, capture_output=True, text=True)


def _status(folder: Path) -> str:
    return (folder / ".polycalc_status").read_text().strip()


# ---------------------------------------------------------------- run.sh


@requires_bash
def test_exit_zero_without_the_result_file_is_a_failure_with_a_clear_reason(tmp_path):
    for mol in ("A_N1", "B_N1"):
        (tmp_path / mol / "01_xtb").mkdir(parents=True)
    out = _run(tmp_path,
               "stage_vazia() {\n  echo 'terminei'\n}\n"
               "stage_boa() {\n  echo 'x' > xtbopt.xyz\n}\n"
               "result_xtb() { test -s xtbopt.xyz; }\n"
               'run_stage A_N1 01_xtb "" stage_vazia result_xtb xtbopt.xyz\n'
               'run_stage B_N1 01_xtb "" stage_boa result_xtb xtbopt.xyz\n')
    empty, good = tmp_path / "A_N1" / "01_xtb", tmp_path / "B_N1" / "01_xtb"
    assert _status(empty) == "failed" and _status(good) == "completed", out.stdout
    log = (empty / inputs.NO_RESULT_LOG).read_text()
    assert "POLYCALC_NO_RESULT" in log and "xtbopt.xyz" in log
    assert not (good / inputs.NO_RESULT_LOG).exists()
    found = D.diagnose(tmp_path, default_config())
    assert [(d.rule, d.mol_dir, d.stage) for d in found] == [("no_result", "A_N1", "xtb")]
    plan = D.plan(default_config(), found)
    assert plan.can_auto and plan.changes == [], "nada a corrigir: só rodar de novo"


@requires_bash
def test_completed_stage_without_its_result_runs_again_and_old_warnings_are_cleared(tmp_path):
    stage = tmp_path / "A_N1" / "01_xtb"
    stage.mkdir(parents=True)
    (stage / ".polycalc_status").write_text("completed\n")           # marcada, mas o arquivo sumiu
    (stage / inputs.NO_RESULT_LOG).write_text("POLYCALC_NO_RESULT: antiga\n")
    (stage / "polycalc_busy.log").write_text("POLYCALC_BUSY: antiga\n")
    out = _run(tmp_path, "stage_boa() {\n  echo 'x' > xtbopt.xyz\n}\nresult_xtb() { test -s xtbopt.xyz; }\n"
                         'run_stage A_N1 01_xtb "" stage_boa result_xtb xtbopt.xyz\n'
                         'run_stage A_N1 01_xtb "" stage_boa result_xtb xtbopt.xyz\n')
    assert "roda de novo" in out.stdout and out.stdout.count("já concluída (retomada)") == 1
    assert _status(stage) == "completed"
    assert not (stage / inputs.NO_RESULT_LOG).exists() and not (stage / "polycalc_busy.log").exists()


@requires_bash
def test_four_argument_calls_keep_working(tmp_path):
    """Pacotes e testes antigos chamam o run_stage sem a conferência: o código da etapa decide, como antes."""
    (tmp_path / "A_N1" / "01_xtb").mkdir(parents=True)
    _run(tmp_path, "stage_vazia() {\n  true\n}\n" 'run_stage A_N1 01_xtb "" stage_vazia\n')
    assert _status(tmp_path / "A_N1" / "01_xtb") == "completed"


@requires_bash
def test_scan_that_does_not_apply_is_still_completed(tmp_path):
    """A varredura só roda no dímero; nos outros N a etapa grava .not_applicable e sai com 0: isso não é "sem resultado"."""
    stage = tmp_path / "A_N3" / "07_scan"
    stage.mkdir(parents=True)
    body = inputs.scan_stage_script(default_config()["stages"]["scan"]["params"])
    _run(tmp_path, "stage_scan() {\n" + inputs._indent_stage(body) + "\n}\n"
                   f"result_scan() {{ {inputs.STAGE_RESULT['scan'][1]}; }}\n"
                   'run_stage A_N3 07_scan "" stage_scan result_scan xtbscan.log\n')
    assert _status(stage) == "completed" and (stage / ".not_applicable").is_file()
    assert not (stage / inputs.NO_RESULT_LOG).exists()


def test_every_stage_has_a_result_check_and_the_run_script_passes_it():
    assert set(inputs.STAGE_RESULT) == set(inputs.RUN_ORDER)
    config = default_config()
    for sid in inputs.RUN_ORDER:
        config["stages"][sid]["enabled"] = True
    script = inputs.run_script("PIPE-X", "0", "agora", config, ["P_N2"], {"P_N2": 0})
    for sid in inputs.RUN_ORDER:
        name, check = inputs.STAGE_RESULT[sid]
        assert f"result_{sid}() {{ {check}; }}" in script
        assert re.search(rf'run_stage "\$MOL" {inputs.STAGE_DIRS[sid]} "[^"]*" stage_{sid} result_{sid} {re.escape(name)}$',
                         script, re.M), sid
    assert inputs.NO_RESULT_LOG in inputs.RUN_HEADER
    if subprocess.run(["bash", "--version"], capture_output=True).returncode == 0:
        check = subprocess.run(["bash", "-n"], input=script, capture_output=True, text=True)
        assert check.returncode == 0, check.stderr


# ---------------------------------------------------------------- fila local

THIOPHENE = "[*:1]c1ccc([*:2])s1"
CFG = {"stages": {
    "oligomer": {"enabled": True, "params": {"n_units": [1]}},
    "ff": {"enabled": True, "params": {"builder": "units", "method": "UFF", "dihedral": "anti", "seed": 1}},
    "xtb": {"enabled": True, "params": {"charge": 0, "uhf": 0}},
    **{sid: {"enabled": False} for sid in ("stda", "dft", "tddft", "dftb", "md", "scan", "desc")},
}}


def _local(tmp_path, run_sh: str):
    """Pacote de um oligômero cujo run.sh é trocado por ``run_sh`` (nenhum programa de química roda)."""
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    runner = InlineRunner(db)
    res = P.start_pipeline(db, settings, runner, {"name": "Tiofeno", "smiles": THIOPHENE, "mode": "package",
                                                  "config": CFG, "project_name": "Tiofeno"})
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=res["uid"]).one()
        pipe.mode = "local"
        pipe.config = {**pipe.config, "auto_fix": False}          # sem reenvio automático: o que fica é o aviso
        root, dirs, config = Path(pipe.package_dir), dict(pipe.molecule_dirs), pipe.config
    (root / "run.sh").write_text(run_sh)
    ctx = JobContext(db, runner.create_job("pipeline", {}, None))
    return settings, db, res["uid"], root, dirs, config, ctx


@pytest.mark.rdkit
@requires_bash
@pytest.mark.parametrize("left, why", [("pending", "nem começou"), ("running", "começou e não terminou")])
def test_local_job_that_exits_zero_without_results_is_not_a_success(tmp_path, left, why):
    mark = 'for d in */01_xtb; do echo running > "$d/.polycalc_status"; done\n' if left == "running" else ""
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, f"#!/usr/bin/env bash\n{mark}exit 0\n")
    with db.session() as s:
        before = list(s.query(PipelineRun).filter_by(uid=uid).one().run_uids or [])   # a geometria inicial (FF)
    outcome = P._run_local(db, settings, uid, root, dirs, config, ctx)
    mol = next(iter(dirs))
    stage = root / mol / "01_xtb"
    assert outcome == "failed" and _status(stage) == "failed"
    assert why in (stage / inputs.NO_RESULT_LOG).read_text()
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        status, errors, stage_status, runs = pipe.status, list(pipe.errors or []), pipe.stage_status, pipe.run_uids
    assert status == "failed" and runs == before, "nada novo importado da etapa sem resultado"
    assert stage_status[mol]["xtb"] == "failed"
    assert any("sem o arquivo de resultado" in e and "Corrigir e reenviar" in e for e in errors), errors
    failed = [n for n in notify._read(settings) if n["kind"] == "failed"]
    assert len(failed) == 1 and "sem o arquivo de resultado" in failed[0]["message"], failed
    diag = P.diagnosis(db, settings, uid)
    assert [d["rule"] for d in diag["diagnoses"]] == ["no_result"] and diag["plan"]["can_auto"]
    # O reenvio libera a etapa: o status sai e o aviso antigo não volta no próximo diagnóstico.
    assert D.reset_failed_stages(root, dirs, config) == [f"{mol}/01_xtb"]
    assert not (stage / ".polycalc_status").exists() and not (stage / inputs.NO_RESULT_LOG).exists()


# ---------------------------------------------------------------- fila remota (Slurm/PBS)

from .test_watcher import remote_pipeline, world  # noqa: E402,F401 - cluster falso


def _remote_finished_without_stage_status(world, auto_fix: bool):  # noqa: F811
    _, uid = remote_pipeline(world)
    with world["db"].session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        pipe.config = {**pipe.config, "auto_fix": auto_fix}
    world["conn"].status = "completed\n"     # run.sh chegou ao fim, mas a etapa não deixou status nem resultado
    return uid, P.refresh_remote(world["db"], world["settings"], uid)


def test_remote_package_finished_without_the_stage_result_is_resubmitted(world):  # noqa: F811
    uid, result = _remote_finished_without_stage_status(world, auto_fix=True)
    with world["db"].session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        status, record, mol = pipe.status, pipe.config["corrections"][-1], next(iter(pipe.molecule_dirs))
    assert result.get("retried") and status == "submitted"
    assert record["rules"] == ["no_result"] and record["changes"] == [] and record["rerun"] == [f"{mol}/01_xtb"]
    assert sum("sbatch" in c for c in world["conn"].commands) == 2, "envio original + reenvio"


def test_remote_without_auto_fix_warns_and_the_researcher_can_resend(world):  # noqa: F811
    uid, result = _remote_finished_without_stage_status(world, auto_fix=False)
    assert result["status"] == "failed" and not result.get("retried")
    c = world["client"]
    failed = [n for n in c.get("/api/notifications").json() if n["kind"] == "failed"]
    assert len(failed) == 1 and "sem o arquivo de resultado" in failed[0]["message"], failed
    assert [d["rule"] for d in c.get(f"/api/pipeline/{uid}/diagnosis").json()["diagnoses"]] == ["no_result"]
    again = c.post(f"/api/pipeline/{uid}/retry")
    assert again.status_code == 202 and again.json()["record"]["rules"] == ["no_result"]
