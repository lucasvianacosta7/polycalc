"""Diagnóstico das saídas e correção automática (E17-S01: AC-17-1..7).

Os trechos de saída imitam as mensagens do ORCA 6, do xtb 6, do Slurm e do PBS. Nada externo roda.
"""

from __future__ import annotations

import copy
import re
import subprocess
from pathlib import Path

import pytest

from polycalc.pipeline import diagnose as D
from polycalc.pipeline import inputs
from polycalc.pipeline.schema import default_config

from .conftest import requires_bash

MOL = "PTQ10_truncated_N1"


def config(**enabled):
    cfg = default_config()
    for sid in inputs.RUN_ORDER:
        cfg["stages"][sid]["enabled"] = sid in enabled
    for sid, prm in enabled.items():
        cfg["stages"][sid]["params"].update(prm or {})
    return cfg


def package(tmp_path: Path, status: dict[str, str], files: dict[str, str] | None = None) -> Path:
    """Pacote com um oligômero: ``status`` por etapa e ``files`` (caminho relativo -> conteúdo)."""
    root = tmp_path / "PIPE-TESTE"
    for sid, value in status.items():
        folder = root / MOL / inputs.STAGE_DIRS[sid]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".polycalc_status").write_text(value + "\n")
    for rel, text in (files or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def rules(found):
    return [d.rule for d in found]


ORCA_SCF = """
               *****************************************************
               *                     ERROR                         *
               *           SCF NOT CONVERGED AFTER 125 CYCLES      *
               *****************************************************
ORCA finished by error termination in SCF
"""
ORCA_MEMORY = """
Error  (ORCA_SCF): Not enough memory available!
Please increase MaxCore - Skipping calculation
ORCA finished by error termination in SCF
"""
ORCA_MULT = "Error : multiplicity (1) is odd and number of electrons (233) is odd -> impossible\n"
ORCA_GEOM = """
The optimization did not converge but reached the maximum number of
optimization cycles.
Please check your results very carefully.
"""
ORCA_KEYWORD = """
INPUT ERROR
UNRECOGNIZED OR DUPLICATED KEYWORD(S) IN SIMPLE INPUT LINE
    VERYSLOWCONVV
"""
MPI_SLOTS = "There are not enough slots available in the system to satisfy the 16\nslots that were requested\n"
XTB_OPT = """
          :   max. optcycles                    52          :
   *** FAILED TO CONVERGE GEOMETRY OPTIMIZATION IN 52 ITERATIONS ***
"""
XTB_SCC = "[WARNING] Runtime exception occurred\n-1- scf: Self consistent charge iterator did not converge\n"
SLURM_TIME = "slurmstepd: error: *** JOB 4242 ON node1234 CANCELLED AT 2026-11-16T10:00:00 DUE TO TIME LIMIT ***\n"
PBS_TIME = "=>> PBS: job killed: walltime 86410 exceeded limit 86400\n"
SLURM_OOM = "slurmstepd: error: Detected 1 oom-kill event(s) in StepId=4242.batch. Some of your processes may have been killed\n"


# ---------------------------------------------------------------- AC-17-1


def test_ac17_1_failed_stage_becomes_a_diagnosis_with_evidence(tmp_path):
    root = package(tmp_path, {"xtb": "completed", "dft": "failed"}, {f"{MOL}/04_dft/dft.out": ORCA_SCF})
    found = D.diagnose(root, config(xtb={}, dft={}))
    assert rules(found) == ["orca_scf"]
    d = found[0]
    assert (d.stage, d.mol_dir, d.file) == ("dft", MOL, f"{MOL}/04_dft/dft.out")
    assert "SCF NOT CONVERGED" in d.evidence
    assert d.explanation and d.auto
    assert d.as_dict()["rule"] == "orca_scf"


def test_ac17_1_completed_stages_are_not_diagnosed(tmp_path):
    root = package(tmp_path, {"dft": "completed"}, {f"{MOL}/04_dft/dft.out": ORCA_SCF})
    assert D.diagnose(root, config(dft={})) == []


def test_ac17_1_unknown_failure_keeps_the_tail_for_reading(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.out": "linha 1\nalgo estranho aconteceu\n"})
    found = D.diagnose(root, config(dft={}))
    assert rules(found) == ["unknown"] and not found[0].auto
    assert "algo estranho" in found[0].evidence


def test_ac17_1_running_stage_of_a_dead_job_is_diagnosed(tmp_path):
    root = package(tmp_path, {"dft": "running"}, {"polycalc-4242.log": SLURM_TIME})
    found = D.diagnose(root, config(dft={}), scheduler_state="TIMEOUT")
    assert "walltime" in rules(found)


# ---------------------------------------------------------------- AC-17-2


@pytest.mark.parametrize("text, rule", [
    (ORCA_SCF, "orca_scf"), (ORCA_MEMORY, "orca_memory"), (ORCA_GEOM, "orca_geom"), (MPI_SLOTS, "mpi_slots"),
])
def test_ac17_2_orca_signatures(tmp_path, text, rule):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.out": text})
    found = D.diagnose(root, config(dft={}))
    assert rule in rules(found) and all(d.auto for d in found if d.rule == rule)


def test_ac17_2_orca_scf_escalates_and_then_stops(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.out": ORCA_SCF})
    cfg = config(dft={})
    plan = D.plan(cfg, D.diagnose(root, cfg))
    prm = plan.config["stages"]["dft"]["params"]
    assert prm["auto_keywords"] == "SlowConv" and "MaxIter 500" in prm["auto_blocks"]
    again = D.plan(plan.config, D.diagnose(root, plan.config))
    prm = again.config["stages"]["dft"]["params"]
    assert prm["auto_keywords"] == "VerySlowConv" and "MaxIter 1000" in prm["auto_blocks"]
    last = D.plan(again.config, D.diagnose(root, again.config))
    assert not last.changes and last.manual and not last.can_auto


def test_ac17_2_orca_memory_halves_cores_and_doubles_maxcore(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.out": ORCA_MEMORY})
    cfg = config(dft={"nprocs": 8, "maxcore": 2000})
    prm = D.plan(cfg, D.diagnose(root, cfg)).config["stages"]["dft"]["params"]
    assert (prm["nprocs"], prm["maxcore"]) == (4, 4000)
    one = config(dft={"nprocs": 1, "maxcore": 2000})
    plan = D.plan(one, D.diagnose(root, one))
    assert not plan.changes and plan.manual, "com 1 núcleo não há como redistribuir a memória"


def test_ac17_2_orca_geometry_raises_maxiter_and_restarts_from_last_geometry(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.out": ORCA_GEOM})
    cfg = config(dft={})
    prm = D.plan(cfg, D.diagnose(root, cfg)).config["stages"]["dft"]["params"]
    assert "%geom" in prm["auto_blocks"] and "MaxIter 200" in prm["auto_blocks"] and prm["restart_from_last"]


def test_ac17_2_mpi_slots_match_the_cores_requested(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.err": MPI_SLOTS})
    cfg = config(dft={"nprocs": 16})
    plan = D.plan(cfg, D.diagnose(root, cfg), profile={"ntasks": 4})
    assert plan.config["stages"]["dft"]["params"]["nprocs"] == 4


def test_ac17_2_xtb_optimization_doubles_cycles_and_restarts(tmp_path):
    root = package(tmp_path, {"xtb": "failed"}, {f"{MOL}/01_xtb/xtb.out": XTB_OPT})
    cfg = config(xtb={})
    found = D.diagnose(root, cfg)
    assert rules(found) == ["xtb_opt"]
    prm = D.plan(cfg, found).config["stages"]["xtb"]["params"]
    assert prm["cycles"] == 104 and prm["restart_from_last"]


def test_ac17_2_xtb_scc_doubles_iterations(tmp_path):
    root = package(tmp_path, {"xtb": "failed"}, {f"{MOL}/01_xtb/xtb.err": XTB_SCC})
    cfg = config(xtb={"iterations": 1000})
    assert D.plan(cfg, D.diagnose(root, cfg)).config["stages"]["xtb"]["params"]["iterations"] == 2000


@pytest.mark.parametrize("log, name", [(SLURM_TIME, "polycalc-4242.log"), (PBS_TIME, "pc-ABCD1234.o4242")])
def test_ac17_2_walltime_doubles_with_a_ceiling(tmp_path, log, name):
    root = package(tmp_path, {"xtb": "completed", "dft": "running"}, {name: log})
    cfg = config(xtb={}, dft={})
    found = D.diagnose(root, cfg)
    assert rules(found) == ["walltime"] and found[0].stage is None
    plan = D.plan(cfg, found, profile={"walltime": "24:00:00"})
    assert plan.config["resubmit"]["walltime"] == "48:00:00"
    capped = D.plan(cfg, found, profile={"walltime": "5-00:00:00"})
    assert capped.config["resubmit"]["walltime"] == "168:00:00"
    stuck = D.plan(capped.config, found, profile={"walltime": "5-00:00:00"})
    assert not stuck.changes and stuck.manual, "no teto, o tempo não cresce mais"


def test_ac17_2_node_memory_lowers_maxcore_of_the_orca_stages_that_were_running(tmp_path):
    root = package(tmp_path, {"xtb": "completed", "dft": "running"}, {"polycalc-4242.log": SLURM_OOM})
    cfg = config(xtb={}, dft={"maxcore": 4000})
    found = D.diagnose(root, cfg, scheduler_state="OUT_OF_MEMORY")
    assert rules(found) == ["node_memory"]
    assert D.plan(cfg, found).config["stages"]["dft"]["params"]["maxcore"] == 3000


def test_ac17_2_node_failure_is_resubmitted_unchanged(tmp_path):
    root = package(tmp_path, {"dft": "running"})
    cfg = config(dft={})
    found = D.diagnose(root, cfg, scheduler_state="NODE_FAIL")
    plan = D.plan(cfg, found)
    assert rules(found) == ["node_failure"] and plan.can_auto and not plan.changes
    assert plan.config["stages"] == cfg["stages"]


# ---------------------------------------------------------------- AC-17-3


@pytest.mark.parametrize("rel, text, rule", [
    (f"{MOL}/04_dft/dft.out", ORCA_MULT, "orca_multiplicity"),
    (f"{MOL}/04_dft/dft.out", ORCA_KEYWORD, "orca_keyword"),
    (f"{MOL}/04_dft/dft.err", "/tmp/x.sh: line 3: orca: command not found\n", "missing_program"),
    (f"{MOL}/04_dft/dft.err", "write error: No space left on device\n", "disk_full"),
])
def test_ac17_3_model_or_environment_errors_are_manual(tmp_path, rel, text, rule):
    root = package(tmp_path, {"dft": "failed"}, {rel: text})
    cfg = config(dft={})
    found = D.diagnose(root, cfg)
    assert rule in rules(found)
    plan = D.plan(cfg, found)
    assert not plan.can_auto and any(d.rule == rule for d in plan.manual)
    assert plan.config["stages"]["dft"]["params"] == cfg["stages"]["dft"]["params"]


def test_ac17_3_multiplicity_points_to_the_valence_guard(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.out": ORCA_MULT})
    d = D.diagnose(root, config(dft={}))[0]
    assert "233" in d.evidence and "valência" in d.explanation


# ---------------------------------------------------------------- AC-17-4


def test_ac17_4_plan_never_mutates_the_input_and_lists_changes(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.out": ORCA_MEMORY})
    cfg = config(dft={"nprocs": 8, "maxcore": 2000})
    before = copy.deepcopy(cfg)
    plan = D.plan(cfg, D.diagnose(root, cfg))
    assert cfg == before
    assert {"stage": "dft", "param": "nprocs", "before": 8, "after": 4, "rule": "orca_memory"} in plan.changes
    assert plan.can_auto


def test_ac17_4_the_same_rule_in_two_oligomers_changes_the_stage_once(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.out": ORCA_MEMORY})
    other = root / "PTQ10_truncated_N2" / "04_dft"
    other.mkdir(parents=True)
    (other / ".polycalc_status").write_text("failed\n")
    (other / "dft.out").write_text(ORCA_MEMORY)
    cfg = config(dft={"nprocs": 8, "maxcore": 2000})
    found = D.diagnose(root, cfg)
    assert len(found) == 2
    prm = D.plan(cfg, found).config["stages"]["dft"]["params"]
    assert (prm["nprocs"], prm["maxcore"]) == (4, 4000)


# ---------------------------------------------------------------- AC-17-5


def test_ac17_5_auto_keywords_blocks_and_restart_reach_the_inputs():
    prm = {**default_config()["stages"]["dft"]["params"], "functional": "CAM-B3LYP", "basis": "def2-SVP",
           "auto_keywords": "SlowConv", "auto_blocks": "%scf\n  MaxIter 500\nend", "restart_from_last": True}
    text = inputs.orca_dft_input(prm)
    assert text.splitlines()[0].endswith("SlowConv") and "MaxIter 500" in text
    script = inputs.orca_stage_script("dft", prm)
    assert "if [ -s dft.xyz ]; then cp dft.xyz geom.xyz" in script
    xtb = inputs.xtb_stage_script({**default_config()["stages"]["xtb"]["params"], "restart_from_last": True})
    assert "if [ -s xtblast.xyz ]; then cp xtblast.xyz input.xyz" in xtb


@requires_bash
def test_ac17_5_run_sh_skips_stages_already_completed(tmp_path):
    cfg = config(xtb={})
    script = inputs.run_script("PIPE-T", "0", "agora", cfg, [MOL], {MOL: 0})
    (tmp_path / "run.sh").write_text(script)
    for sid in ("ff", "xtb"):
        (tmp_path / MOL / inputs.STAGE_DIRS[sid]).mkdir(parents=True)
        (tmp_path / MOL / inputs.STAGE_DIRS[sid] / ".polycalc_status").write_text("completed\n")
    (tmp_path / MOL / "01_xtb" / "xtbopt.xyz").write_text("1\n\nH 0 0 0\n")   # concluída tem o resultado
    (tmp_path / MOL / "01_xtb" / "xtb.err").write_text(f"{inputs.XTB_NORMAL_END}\n")   # e o término normal
    out = subprocess.run(["bash", "run.sh"], cwd=tmp_path, capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "XTB": "/nao/existe"}).stdout
    assert "já concluída" in out
    assert (tmp_path / MOL / "01_xtb" / ".polycalc_status").read_text().strip() == "completed"


def test_ac17_5_reset_removes_only_the_stages_that_will_run_again(tmp_path):
    root = package(tmp_path, {"xtb": "completed", "dft": "failed", "tddft": "skipped", "stda": "running"})
    reset = D.reset_failed_stages(root, [MOL], config(xtb={}, dft={}, tddft={}, stda={}))
    assert sorted(reset) == [f"{MOL}/02_stda", f"{MOL}/04_dft", f"{MOL}/05_tddft"]
    assert (root / MOL / "01_xtb" / ".polycalc_status").is_file()
    assert not (root / MOL / "04_dft" / ".polycalc_status").exists()


# ---------------------------------------------------------------- AC-17-6


def test_ac17_6_auto_only_when_every_failure_has_a_fix_and_attempts_remain(tmp_path):
    root = package(tmp_path, {"xtb": "failed", "dft": "failed"},
                   {f"{MOL}/01_xtb/xtb.out": XTB_OPT, f"{MOL}/04_dft/dft.out": ORCA_MULT})
    cfg = config(xtb={}, dft={})
    assert not D.plan(cfg, D.diagnose(root, cfg)).can_auto, "o DFT tem um erro manual"
    root2 = package(tmp_path / "b", {"xtb": "failed"}, {f"{MOL}/01_xtb/xtb.out": XTB_OPT})
    cfg = config(xtb={})
    assert D.should_auto_retry(cfg, D.plan(cfg, D.diagnose(root2, cfg)))
    tired = {**cfg, "corrections": [{"auto": True}, {"auto": True}]}
    assert not D.should_auto_retry(tired, D.plan(tired, D.diagnose(root2, tired)))
    off = {**cfg, "auto_fix": False}
    assert not D.should_auto_retry(off, D.plan(off, D.diagnose(root2, off)))


# ---------------------------------------------------------------- serviço: reenvio pelo vigia e pela tela

from polycalc.db import PipelineRun  # noqa: E402
from polycalc.pipeline import service  # noqa: E402

from .test_watcher import remote_pipeline, world  # noqa: E402,F401 - fixture e ajudante do cluster falso


def _pipe(world, uid):
    with world["db"].session() as s:
        p = s.query(PipelineRun).filter_by(uid=uid).one()
        return {"status": p.status, "config": p.config, "root": Path(p.package_dir), "mol": next(iter(p.molecule_dirs))}


def _stage(world, uid, folder, status, files=None):
    info = _pipe(world, uid)
    stage = info["root"] / info["mol"] / folder
    stage.mkdir(parents=True, exist_ok=True)
    (stage / ".polycalc_status").write_text(status + "\n")
    for name, text in (files or {}).items():
        (stage / name).write_text(text)
    return info


def _time_out(world, uid):
    """O job sai da fila por tempo com o xTB ainda rodando (status já baixado do cluster)."""
    _stage(world, uid, "01_xtb", "running")
    conn = world["conn"]
    conn.status, conn.squeue, conn.sacct = "running\n", "", "TIMEOUT\n"
    return service.refresh_remote(world["db"], world["settings"], uid)


def test_ac17_6_timeout_is_resubmitted_alone_with_more_walltime(world):
    _, uid = remote_pipeline(world)
    result = _time_out(world, uid)
    info = _pipe(world, uid)
    assert result.get("retried") and info["status"] == "submitted"
    record = info["config"]["corrections"][-1]
    assert record["auto"] and record["rules"] == ["walltime"] and record["rerun"] == [f"{info['mol']}/01_xtb"]
    assert "#SBATCH -t 48:00:00" in (info["root"] / "submit_slurm.sh").read_text()
    commands = world["conn"].commands
    assert any("rm -f" in c and "01_xtb/.polycalc_status" in c for c in commands)
    assert sum("sbatch" in c for c in commands) == 2, "envio original + reenvio"
    assert any(n["kind"] == "retried" for n in world["client"].get("/api/notifications").json())


def test_ac17_6_third_failure_waits_for_the_researcher(world):
    _, uid = remote_pipeline(world)
    _time_out(world, uid)
    _time_out(world, uid)
    assert _pipe(world, uid)["config"]["resubmit"]["walltime"] == "96:00:00"
    result = _time_out(world, uid)
    info = _pipe(world, uid)
    assert not result.get("retried") and info["status"] == "failed"
    assert len(info["config"]["corrections"]) == 2
    diag = world["client"].get(f"/api/pipeline/{uid}/diagnosis").json()
    assert diag["auto_left"] == 0 and diag["plan"]["can_auto"]
    manual = world["client"].post(f"/api/pipeline/{uid}/retry")
    assert manual.status_code == 202 and manual.json()["record"]["auto"] is False


def test_ac17_6_failed_stage_in_a_finished_package_is_fixed_and_resubmitted(world):
    _, uid = remote_pipeline(world)
    info = _stage(world, uid, "01_xtb", "failed", {"xtb.out": XTB_OPT})
    world["conn"].status = f"completed\n{info['mol']}/01_xtb/.polycalc_status failed\n"
    result = service.refresh_remote(world["db"], world["settings"], uid)
    info = _pipe(world, uid)
    assert result.get("retried") and info["status"] == "submitted"
    assert info["config"]["stages"]["xtb"]["params"]["cycles"] == 104
    run_sh = (info["root"] / "run.sh").read_text()
    assert "--cycles 104" in run_sh and "cp xtblast.xyz input.xyz" in run_sh


def test_ac17_3_unknown_failure_is_not_retried_and_the_route_says_why(world):
    _, uid = remote_pipeline(world)
    info = _stage(world, uid, "01_xtb", "failed", {"xtb.out": "saída estranha\n"})
    world["conn"].status = f"completed\n{info['mol']}/01_xtb/.polycalc_status failed\n"
    result = service.refresh_remote(world["db"], world["settings"], uid)
    assert not result.get("retried") and _pipe(world, uid)["status"] == "completed_with_warnings"
    c = world["client"]
    diag = c.get(f"/api/pipeline/{uid}/diagnosis").json()
    assert [d["rule"] for d in diag["diagnoses"]] == ["unknown"] and "saída estranha" in diag["diagnoses"][0]["evidence"]
    r = c.post(f"/api/pipeline/{uid}/retry")
    assert r.status_code >= 400 and r.json()["error"]["code"] == "NO_FIX"


# ---------------------------------------------------------------- E17-S02: segunda opinião da IA (SDK falso)

def test_ai_is_optional_and_says_how_to_enable(world, monkeypatch):
    import sys

    _, uid = remote_pipeline(world)
    _stage(world, uid, "01_xtb", "failed", {"xtb.out": XTB_OPT})
    monkeypatch.setitem(sys.modules, "anthropic", None)  # pacote ausente
    r = world["client"].post(f"/api/pipeline/{uid}/ask-ai")
    assert r.json()["error"]["code"] == "AI_UNAVAILABLE" and "pip install anthropic" in r.json()["error"]["message"]


def test_ai_receives_evidence_and_parameters_but_no_cluster_profile(world, monkeypatch):
    import sys
    import types

    sent = {}

    class Messages:
        def create(self, **kwargs):
            sent.update(kwargs)
            block = types.SimpleNamespace(type="text", text="Aumente os ciclos.")
            return types.SimpleNamespace(stop_reason="end_turn", content=[block], model=kwargs["model"])

    fake = types.ModuleType("anthropic")
    fake.Anthropic = lambda: types.SimpleNamespace(beta=types.SimpleNamespace(messages=Messages()))
    for name in ("AuthenticationError", "RateLimitError", "APIConnectionError", "APIStatusError"):
        setattr(fake, name, type(name, (Exception,), {}))
    monkeypatch.setitem(sys.modules, "anthropic", fake)

    _, uid = remote_pipeline(world)
    _stage(world, uid, "01_xtb", "failed", {"xtb.out": XTB_OPT})
    out = world["client"].post(f"/api/pipeline/{uid}/ask-ai").json()
    assert out == {"text": "Aumente os ciclos.", "model": "claude-opus-5-5"}
    prompt = sent["messages"][0]["content"]
    assert "FAILED TO CONVERGE" in prompt and '"iterations"' in prompt
    assert "cluster.exemplo" not in prompt and "pesquisador" not in prompt
    assert sent["fallbacks"] == "default"
    config = _pipe(world, uid)["config"]
    assert "corrections" not in config, "a IA nunca altera a configuração"


# ---------------------------------------------------------------- regressões vistas no ensaio da apresentação


def test_package_routes_never_fall_back_to_the_server_folder(world):
    _, uid = remote_pipeline(world)
    with world["db"].session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().package_dir = None  # pacote ainda sendo gerado
    c = world["client"]
    assert c.get(f"/api/pipeline/{uid}/tree").json() == []
    assert c.get(f"/api/pipeline/{uid}/file", params={"path": "pyproject.toml"}).status_code == 404


def test_notifications_link_to_the_project_route(world):
    _, uid = remote_pipeline(world)
    _time_out(world, uid)
    links = {n["link"] for n in world["client"].get("/api/notifications").json() if n.get("pipeline_uid") == uid}
    assert links and all(link.startswith("#/p/PRJ-") for link in links)


# ---------------------------------------------------------------- E17-S03 (AC-17-10): cada tentativa fica guardada

ATTEMPT = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4}_t(\d+)$")


def test_ac17_10_archive_copies_the_failed_attempt_and_keeps_the_stage_as_it_was(tmp_path):
    root = package(tmp_path, {"xtb": "completed", "dft": "failed"},
                   {f"{MOL}/04_dft/dft.out": ORCA_MULT, f"{MOL}/04_dft/dft.inp": "! B97-3c Opt\n"})
    saved = D.archive_attempt(root, [f"{MOL}/04_dft"], "2026-11-18_1432_t1")
    attempt = root / MOL / "04_dft" / "tentativas" / "2026-11-18_1432_t1"
    assert saved == [attempt]
    assert (attempt / "dft.out").read_text() == ORCA_MULT
    assert (attempt / ".polycalc_status").read_text().strip() == "failed"
    assert (root / MOL / "04_dft" / "dft.out").is_file(), "copiar, não mover: a retomada lê a última geometria"
    assert not (root / MOL / "01_xtb" / "tentativas").exists(), "etapa concluída não é arquivada"


def test_ac17_10_second_attempt_does_not_nest_the_first(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.out": "tentativa 1\n"})
    D.archive_attempt(root, [f"{MOL}/04_dft"], "2026-11-18_1432_t1")
    (root / MOL / "04_dft" / "dft.out").write_text("tentativa 2\n")
    D.archive_attempt(root, [f"{MOL}/04_dft"], "2026-11-18_1610_t2")
    attempts = root / MOL / "04_dft" / "tentativas"
    assert sorted(p.name for p in attempts.iterdir()) == ["2026-11-18_1432_t1", "2026-11-18_1610_t2"]
    assert (attempts / "2026-11-18_1432_t1" / "dft.out").read_text() == "tentativa 1\n"
    assert not (attempts / "2026-11-18_1610_t2" / "tentativas").exists()


@requires_bash
def test_ac17_10_cluster_command_archives_the_same_way(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {f"{MOL}/04_dft/dft.out": "tentativa 1\n"})
    D.archive_attempt(root, [f"{MOL}/04_dft"], "2026-11-18_1432_t1")
    (root / MOL / "04_dft" / "dft.out").write_text("tentativa 2\n")
    cmd = D.archive_command([f"{MOL}/04_dft"], "2026-11-18_1610_t2")
    subprocess.run(["bash", "-c", cmd], cwd=root, check=True)
    attempts = root / MOL / "04_dft" / "tentativas"
    assert sorted(p.name for p in attempts.iterdir()) == ["2026-11-18_1432_t1", "2026-11-18_1610_t2"]
    assert (attempts / "2026-11-18_1610_t2" / "dft.out").read_text() == "tentativa 2\n"
    assert (attempts / "2026-11-18_1610_t2" / ".polycalc_status").read_text().strip() == "failed"
    assert not (attempts / "2026-11-18_1610_t2" / "tentativas").exists()


def test_ac17_10_each_retry_is_kept_with_a_dated_name_here_and_on_the_cluster(world):
    _, uid = remote_pipeline(world)
    _time_out(world, uid)
    _time_out(world, uid)
    info = _pipe(world, uid)
    labels = [c["attempt"] for c in info["config"]["corrections"]]
    assert [int(ATTEMPT.match(label).group(1)) for label in labels] == [1, 2]
    attempts = info["root"] / info["mol"] / "01_xtb" / "tentativas"
    assert sorted(p.name for p in attempts.iterdir()) == labels
    assert (attempts / labels[0] / ".polycalc_status").read_text().strip() == "running"
    remote = [c for c in world["conn"].commands if "tentativas" in c]
    assert len(remote) == 2 and all(c.index("tentativas") < c.index("rm -f") for c in remote), \
        "no cluster, arquiva antes de apagar o status"
    notes = [n["message"] for n in world["client"].get("/api/notifications").json() if n["kind"] == "retried"]
    assert any(labels[0] in body for body in notes)
