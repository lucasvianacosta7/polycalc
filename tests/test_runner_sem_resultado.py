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


def _local(tmp_path, run_sh: str, n_units=(1,), auto_fix: bool = False):
    """Pacote cujo run.sh é trocado por ``run_sh`` (nenhum programa de química roda)."""
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    runner = InlineRunner(db)
    cfg = {"stages": {**CFG["stages"], "oligomer": {"enabled": True, "params": {"n_units": list(n_units)}}}}
    res = P.start_pipeline(db, settings, runner, {"name": "Tiofeno", "smiles": THIOPHENE, "mode": "package",
                                                  "config": cfg, "project_name": "Tiofeno"})
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=res["uid"]).one()
        pipe.mode = "local"
        pipe.config = {**pipe.config, "auto_fix": auto_fix}       # sem reenvio automático, o que fica é o aviso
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
    assert any("ficaram sem o arquivo de resultado" in e and "veja o Diagnóstico" in e for e in errors), errors
    failed = [n for n in notify._read(settings) if n["kind"] == "failed"]
    assert len(failed) == 1 and "sem o arquivo de resultado" in failed[0]["message"], failed
    assert not [n for n in notify._read(settings) if n["kind"] == "finished"]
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
    assert "diagnosis" in world["conn"].levels, "etapa que nem começou: os logs de erro do cluster também vêm"
    c = world["client"]
    failed = [n for n in c.get("/api/notifications").json() if n["kind"] == "failed"]
    assert len(failed) == 1 and "sem o arquivo de resultado" in failed[0]["message"], failed
    # Censor #65 r4: enviado ao computador de cálculo, o caminho é o Diagnóstico, não o run.sh.
    assert "veja o Diagnóstico" in failed[0]["message"] and "run.sh" not in failed[0]["message"]
    assert [d["rule"] for d in c.get(f"/api/pipeline/{uid}/diagnosis").json()["diagnoses"]] == ["no_result"]
    again = c.post(f"/api/pipeline/{uid}/retry")
    assert again.status_code == 202 and again.json()["record"]["rules"] == ["no_result"]
    retried = [n for n in c.get("/api/notifications").json() if n["kind"] == "retried"]
    assert retried and "sem mudança de parâmetro." in retried[-1]["message"]
    # Venustas #65: o aviso começa pelo título da regra, não pelo nome interno.
    assert retried[-1]["message"].startswith("Etapa terminou sem resultado. ") and "no_result" not in retried[-1]["message"]
    history = c.get(f"/api/pipeline/{uid}/diagnosis").json()["corrections"]
    assert [h["what"] for h in history] == ["Etapa terminou sem resultado"] and history[0]["rules"] == ["no_result"]
    assert "falha do nó" not in retried[-1]["message"], "sem resultado não é falha do nó"
    # Censor #68 (r2, D2): o reenvio remoto diz quantas etapas rodam de novo e não manda calcular nem rodar o run.sh.
    assert "Rodam de novo: 1 etapa(s)" in retried[-1]["message"]
    assert "Falta calcular" not in retried[-1]["message"] and "run.sh" not in retried[-1]["message"]



# ---------------------------------------------------------------- rodada 2 (Venustas e Censor no #65)

MARK_FAILED = ('for d in */01_xtb; do echo failed > "$d/.polycalc_status"; '
               'echo "POLYCALC_NO_RESULT: a etapa terminou sem erro, mas sem o resultado esperado (xtbopt.xyz)." '
               '> "$d/polycalc_no_result.log"; done\n')


@pytest.mark.rdkit
@requires_bash
def test_stage_the_run_script_marked_without_result_is_not_an_imported_result(tmp_path):
    """Venustas 1: o caso principal (o run.sh já gravou "failed" e o aviso) não conta como resultado importado."""
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, f"#!/usr/bin/env bash\n{MARK_FAILED}exit 0\n")
    with db.session() as s:
        before = list(s.query(PipelineRun).filter_by(uid=uid).one().run_uids or [])
    assert P._run_local(db, settings, uid, root, dirs, config, ctx) == "failed"
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        status, errors, runs = pipe.status, list(pipe.errors or []), list(pipe.run_uids or [])
    assert status == "failed" and runs == before, "só a geometria inicial voltou"
    assert any(e.startswith("1 etapa(s) ficaram sem o arquivo de resultado") for e in errors), errors
    kinds = [n["kind"] for n in notify._read(settings)]
    assert "finished" not in kinds and kinds.count("failed") == 1
    failed = next(n for n in notify._read(settings) if n["kind"] == "failed")
    assert before and "0 resultado(s) importado(s)" in failed["message"], "a geometria inicial não conta (Venustas #65)"
    assert "veja o Diagnóstico" in failed["message"] and "run.sh" not in failed["message"], "local: o caminho é o Diagnóstico"
    # O mesmo pacote trazido de volta (.zip ou pasta): a importação reconhece o aviso sem saber do fim do job.
    again = P.import_results(db, settings, uid, root, announce=False)
    assert again["no_result"] == [f"{next(iter(dirs))} · {P.NO_RESULT_NAME['xtb']}"] and again["imported"] == []


# Etapa boa de mentira: a geometria da pré-otimização como resultado (a leitura vem da fixture clean_xtb_reader).
GOOD_XTB = 'cp "$(dirname "$1")/00_ff/geom.xyz" "$1/xtbopt.xyz"; echo completed > "$1/.polycalc_status"\n'
BAD_XTB = {"pending": 'echo pending > "$2/.polycalc_status"\n',
           "marked": ('echo failed > "$2/.polycalc_status"; echo "POLYCALC_NO_RESULT: sem xtbopt.xyz." '
                      '> "$2/polycalc_no_result.log"\n')}


@pytest.fixture
def clean_xtb_reader(monkeypatch):
    """Leitura limpa da etapa xTB boa: sem ela, o cálculo bom sairia "failed" (não há xtb.out) e esconderia se a etapa
    sem resultado conta como problema (Censor r2)."""
    from polycalc.parsers.common import ParseResult

    def read(sid, folder, **_kw):
        parsed = ParseResult(module=sid)
        parsed.add("total_energy_Eh", -10.0, "Eh", source_file="xtb.out")
        return parsed, {"opt_xyz": folder / "xtbopt.xyz"}, None

    monkeypatch.setattr(P, "_parse_stage", read)


def _run_status(db, run_uid: str) -> str:
    from polycalc.db import CalculationRun

    with db.session() as s:
        return s.query(CalculationRun).filter_by(uid=run_uid).one().status


@pytest.mark.rdkit
@requires_bash
@pytest.mark.parametrize("bad_state", ["pending", "marked"])
def test_partial_result_is_completed_with_warnings_and_names_only_the_missing_stage(tmp_path, bad_state,
                                                                                    clean_xtb_reader):
    """Censor 1 (r1 e r2): a etapa boa sai "completed"; só a sem resultado faz o pipeline não sair "completed"."""
    run_sh = f"#!/usr/bin/env bash\nset -- */01_xtb\n{GOOD_XTB}{BAD_XTB[bad_state]}exit 0\n"
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, run_sh, n_units=(1, 2))
    good, bad = sorted(dirs)
    with db.session() as s:
        before = list(s.query(PipelineRun).filter_by(uid=uid).one().run_uids or [])
    outcome = P._run_local(db, settings, uid, root, dirs, config, ctx)
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        status, errors, runs = pipe.status, list(pipe.errors or []), list(pipe.run_uids or [])
    assert len(runs) == len(before) + 1, "a etapa boa entra"
    assert _run_status(db, runs[-1]) == "completed", "o aviso vem só da etapa sem resultado"
    assert outcome == status == "completed_with_warnings"
    message = next(e for e in errors if "sem o arquivo de resultado" in e)
    assert f"{bad} · " in message and f"{good} · " not in message
    finished = [n for n in notify._read(settings) if n["kind"] == "finished"]
    assert len(finished) == 1 and finished[0]["message"].startswith("1 etapa(s) ficaram sem o arquivo de resultado")
    # Venustas #65: só a etapa boa conta; as duas geometrias iniciais (N = 1 e 2) não são resultado que voltou.
    assert len(before) == 2 and " 1 resultado(s) importado(s)." in finished[0]["message"]
    assert finished[0]["title"] == "Tiofeno: cálculos terminaram"


@pytest.mark.rdkit
@requires_bash
def test_local_no_result_goes_to_the_automatic_retry(tmp_path, monkeypatch):
    """Censor 3: na fila local, a única falha sendo "sem resultado" também chama o reenvio automático."""
    calls: list[str] = []

    def fake_retry(db, settings, uid, conn=None, ctx=None):
        calls.append(uid)
        return False

    monkeypatch.setattr(P, "_auto_retry", fake_retry)
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, "#!/usr/bin/env bash\nexit 0\n", auto_fix=True)
    assert P._run_local(db, settings, uid, root, dirs, config, ctx) == "failed"
    assert calls == [uid]


@requires_bash
@pytest.mark.parametrize("sid", ["dft", "tddft"])
def test_orca_output_without_its_final_line_is_no_result(tmp_path, sid):
    """Censor 2: um .out não vazio sem a frase final do ORCA não conta como concluído."""
    stage = tmp_path / "A_N1" / inputs.STAGE_DIRS[sid]
    stage.mkdir(parents=True)
    name, check = inputs.STAGE_RESULT[sid]
    _run(tmp_path, f"stage_x() {{\n  echo 'SCF ITERATIONS' > {name}\n}}\n"
                   f"result_{sid}() {{ {check}; }}\n"
                   f'run_stage A_N1 {stage.name} "" stage_x result_{sid} {name}\n')
    assert _status(stage) == "failed" and "POLYCALC_NO_RESULT" in (stage / inputs.NO_RESULT_LOG).read_text()


def test_windows_script_marks_the_scan_as_not_applicable():
    """Censor 5: o run.ps1 não roda a varredura; a pasta dela ganha .not_applicable para não virar "sem resultado"."""
    from polycalc.pipeline import powershell

    config = default_config()
    config["stages"]["scan"]["enabled"] = True
    script = powershell.run_script_ps1("PIPE-X", "0", "agora", config, ["P_N2"], {"P_N2": 0})
    assert f"Join-Path (Join-Path $ROOT $MOL) '{inputs.STAGE_DIRS['scan']}'" in script
    assert "'.not_applicable'" in script
    config["stages"]["scan"]["enabled"] = False
    assert ".not_applicable" not in powershell.run_script_ps1("PIPE-X", "0", "agora", config, ["P_N2"], {"P_N2": 0})


def test_diagnosis_button_says_try_again_when_nothing_is_fixed():
    """Venustas 3: sem nada a corrigir, o botão é "Tentar de novo" (tests/js/diagnostico_botao.mjs)."""
    import json
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado: o botão é verificado onde houver node")
    js = Path(__file__).resolve().parent / "js" / "diagnostico_botao.mjs"
    assets = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web" / "assets"
    out = json.loads(subprocess.run([node, str(js), str(assets)], capture_output=True, text=True, check=True,
                                    timeout=60).stdout)
    toasts, package, history = out.pop("toast"), out.pop("package"), out.pop("history")
    step, skipped = out.pop("step_failed"), out.pop("skipped_text")
    # Falha num passo intermediário: a tela diz quais etapas dependentes foram puladas; sem correção, sem reenvio.
    assert step == {"skipped": ["Etapas puladas por dependerem desta: sTDA e TD-DFT."],
                    "buttons": ["Pedir uma segunda opinião à IA"]}
    assert skipped == {"none": "Nenhuma etapa dependia desta: nada foi pulado.",
                       "one": "Etapa pulada por depender desta: sTDA.",
                       "two": "Etapas puladas por dependerem desta: sTDA e TD-DFT.",
                       "three": "Etapas puladas por dependerem desta: DFT, TD-DFT e dinâmica.",
                       "other_rule": None, "no_data": "Nenhuma etapa dependia desta: nada foi pulado."}
    # Venustas #67: o histórico mostra o que o servidor descreve (motivo da liberação), não o nome interno da regra.
    assert history[0] == ("2026-01-01T00:00:00+00:00 · manual · geometria liberada à mão (MOL_FICT_N1 · xtb), motivo: "
                          "motivo fictício de teste · 1 etapa(s) · anterior em tentativas/t1")
    assert "freq_release" not in history[0]
    assert history[1] == "2026-01-02T00:00:00+00:00 · automático · no_result · 1 etapa(s) · anterior em tentativas/t2", \
        "registro sem o texto: as regras, como antes"
    assert out == {"no_result": "Tentar de novo", "busy_no_result": "Tentar de novo",
                   "no_result_scf": "Corrigir e reenviar", "with_manual": "Corrigir o que dá e reenviar"}
    # Venustas #68: no modo pacote o botão gera o pacote novo; "reenviar" prometeria uma execução que não acontece.
    assert package == {"no_result": "Tentar de novo", "busy_no_result": "Tentar de novo",
                       "no_result_scf": "Corrigir e gerar o pacote", "with_manual": "Corrigir o que dá e gerar o pacote"}
    # Venustas #68: no modo pacote nada roda no PolyCalc; o aviso manda baixar o pacote novo e rodar o run.sh.
    assert toasts["remote"] == "Reenviado: só as etapas que falharam rodam de novo."
    assert toasts["package"].startswith("Pacote atualizado. Falta calcular: baixe o pacote novo e rode `bash run.sh`")
    assert "rodam de novo" not in toasts["package"]



# ---------------------------------------------------------------- rodada 3 (Venustas r2: pacote trazido de volta)

def _brought_back(tmp_path, run_sh: str, n_units=(1,)):
    """Pacote rodado "lá fora" (o run.sh de mentira roda aqui) e trazido de volta: modo pacote, sem fim de job."""
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, run_sh, n_units=n_units)
    with db.session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().mode = "package"
    subprocess.run(["bash", "run.sh"], cwd=root, check=True, capture_output=True)
    return settings, db, uid, root, dirs


def _errors(db, uid) -> list[str]:
    with db.session() as s:
        return list(s.query(PipelineRun).filter_by(uid=uid).one().errors or [])


@pytest.mark.rdkit
@requires_bash
def test_package_brought_back_with_nothing_warns_that_it_failed(tmp_path):
    settings, db, uid, root, dirs = _brought_back(tmp_path, f"#!/usr/bin/env bash\n{MARK_FAILED}exit 0\n")
    assert P.import_results(db, settings, uid, root)["status"] == "failed"
    notes = notify._read(settings)
    assert [n["kind"] for n in notes] == ["failed"], notes
    assert "1 etapa(s) ficaram sem o arquivo de resultado" in notes[0]["message"]
    # A pasta que voltou é a que o Diagnóstico lê, e ele mostra a etapa sem resultado: a frase aponta para ele.
    assert "veja o Diagnóstico" in notes[0]["message"] and "run.sh" not in notes[0]["message"]


@pytest.mark.rdkit
@requires_bash
def test_package_brought_back_in_part_says_what_is_missing(tmp_path, clean_xtb_reader):
    run_sh = f"#!/usr/bin/env bash\nset -- */01_xtb\n{GOOD_XTB}{BAD_XTB['marked']}exit 0\n"
    settings, db, uid, root, dirs = _brought_back(tmp_path, run_sh, n_units=(1, 2))
    assert P.import_results(db, settings, uid, root)["status"] == "completed_with_warnings"
    finished = [n for n in notify._read(settings) if n["kind"] == "finished"]
    assert len(finished) == 1 and finished[0]["message"].startswith("1 etapa(s) ficaram sem o arquivo de resultado")
    assert finished[0]["title"] == "Tiofeno: cálculos terminaram", "nada falta rodar: o título de sempre"
    assert "veja o Diagnóstico" in finished[0]["message"] and "run.sh" not in finished[0]["message"], \
        "o Diagnóstico lê a pasta que voltou e mostra a etapa sem resultado"
    message = next(e for e in _errors(db, uid) if "sem o arquivo de resultado" in e)
    assert "veja o Diagnóstico" in message and "run.sh" not in message


@pytest.mark.rdkit
@requires_bash
def test_package_still_to_run_points_to_run_sh_not_to_the_diagnosis(tmp_path):
    """Com etapa ainda por rodar, o cálculo fica "falta calcular": o Diagnóstico não aparece ali."""
    run_sh = f"#!/usr/bin/env bash\nset -- */01_xtb\n{BAD_XTB['marked'].replace('$2', '$1')}exit 0\n"
    settings, db, uid, root, dirs = _brought_back(tmp_path, run_sh, n_units=(1, 2))
    assert P.import_results(db, settings, uid, root)["status"] == "ready"
    message = next(e for e in _errors(db, uid) if "sem o arquivo de resultado" in e)
    assert message.endswith("Para rodar de novo, rode `bash run.sh` outra vez e traga a pasta ou o .zip de volta.")
    assert "Diagnóstico" not in message
    finished = [n for n in notify._read(settings) if n["kind"] == "finished"]
    assert finished and "rode `bash run.sh` outra vez" in finished[-1]["message"]
    # Venustas #65: com etapa ainda por rodar, o título não diz que os cálculos terminaram; #69: nem que voltou parte.
    assert finished[-1]["title"] == "Tiofeno: nenhum resultado voltou, falta calcular"


@pytest.mark.rdkit
@requires_bash
def test_package_back_with_one_result_says_part_came_back(tmp_path, clean_xtb_reader):
    """Venustas (#69 r1): um resultado voltou e outra etapa falta rodar: "parte dos resultados voltou"."""
    run_sh = f"#!/usr/bin/env bash\nset -- */01_xtb\n{GOOD_XTB}exit 0\n"
    settings, db, uid, root, dirs = _brought_back(tmp_path, run_sh, n_units=(1, 2))
    assert P.import_results(db, settings, uid, root)["status"] == "ready"
    finished = [n for n in notify._read(settings) if n["kind"] == "finished"]
    assert finished[0]["title"] == "Tiofeno: parte dos resultados voltou, falta calcular"
    assert finished[0]["message"].startswith("1 resultado(s) importado(s).")


@pytest.mark.rdkit
@requires_bash
def test_no_result_message_does_not_pile_up_and_leaves_when_the_stage_works(tmp_path, clean_xtb_reader):
    settings, db, uid, root, dirs = _brought_back(tmp_path, f"#!/usr/bin/env bash\n{MARK_FAILED}exit 0\n")
    for _ in range(2):
        P.import_results(db, settings, uid, root, announce=False)
    assert sum("sem o arquivo de resultado" in e for e in _errors(db, uid)) == 1
    with db.session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().errors = [*_errors(db, uid), "outro erro"]
    (root / "run.sh").write_text(f"#!/usr/bin/env bash\nset -- */01_xtb\n{GOOD_XTB}exit 0\n")
    subprocess.run(["bash", "run.sh"], cwd=root, check=True, capture_output=True)
    (root / next(iter(dirs)) / "01_xtb" / inputs.NO_RESULT_LOG).unlink()   # o run.sh real apaga ao rodar de novo
    assert P.import_results(db, settings, uid, root, announce=False)["no_result"] == []
    assert _errors(db, uid) == ["outro erro"], "a frase sai; os outros erros ficam"



@pytest.mark.rdkit
@requires_bash
def test_stage_left_out_of_a_resend_still_shows_it_has_no_result(tmp_path):
    """A frase de uma importação anterior sai; a etapa que não rodou de novo e segue sem resultado continua nela."""
    settings, db, uid, root, dirs = _brought_back(tmp_path, f"#!/usr/bin/env bash\n{MARK_FAILED}exit 0\n")
    P.import_results(db, settings, uid, root, announce=False)
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        pipe.config = {**pipe.config, "corrections": [{"rerun": []}]}   # reenvio que não incluiu esta etapa
    again = P.import_results(db, settings, uid, root, announce=False)
    assert again["no_result"] == [f"{next(iter(dirs))} · {P.NO_RESULT_NAME['xtb']}"]
    assert sum("sem o arquivo de resultado" in e for e in _errors(db, uid)) == 1
    # Censor #65 r3: fora do reenvio, "failed" sem o polycalc_no_result.log (falhou por outro motivo) não entra na frase.
    (root / next(iter(dirs)) / "01_xtb" / "polycalc_no_result.log").unlink()
    assert P.import_results(db, settings, uid, root, announce=False)["no_result"] == []
    assert not any("sem o arquivo de resultado" in e for e in _errors(db, uid))
