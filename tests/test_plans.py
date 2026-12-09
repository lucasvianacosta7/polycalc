"""Plano de trabalho e acompanhamento dos cálculos (E18-S01: AC-18-1..6).

As execuções e os pipelines são gravados direto no banco (nada externo roda); o status sai só do que está lá.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.db import CalculationRun, Database, PipelineRun
from polycalc.runners import InlineRunner
from polycalc.services import plans
from polycalc.services import structures as S

from .conftest import login

pytest.importorskip("rdkit")

FUR = "[*:1]c1ccc([*:2])o1"
TIO = "[*:1]c1ccc([*:2])s1"
T0 = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def lab(settings):
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        project = c.post("/api/projects", json={"name": "Plano"}).json()["uid"]
        db = app.state.db
        olig = {}
        with db.session() as s:
            p = S.get_project(s, project)
            for name, smi in (("FUR", FUR), ("TIO", TIO)):
                m = S.create_monomer(s, p, name=name, smiles=smi, variant="truncated")
                for o in S.generate_oligomers(s, m.templates[0], [1, 2, 3]):
                    olig[(name, o.n_units)] = (o.id, o.uid)
            pid = p.id
        yield {"c": c, "db": db, "project": project, "olig": olig, "pid": pid}


def run(lab, name, n, module, status, *, errors=(), warnings=(), at=T0, superseded=False):
    with lab["db"].session() as s:
        r = CalculationRun(oligomer_id=lab["olig"][(name, n)][0], module=module, mode="imported", status=status,
                           errors=list(errors), warnings=list(warnings), finished_at=at, superseded=superseded)
        r.created_at = at
        s.add(r)
        s.flush()
        return r.uid


def pipeline(lab, name, ns, stage_status, status="running", at=T0 + timedelta(hours=1), stages=("xtb", "dft")):
    dirs = {f"{name}_truncated_N{n}": lab["olig"][(name, n)][1] for n in ns}
    with lab["db"].session() as s:
        p = PipelineRun(project_id=lab["pid"], name=name, mode="remote", status=status,
                        config={"stages": {sid: {"enabled": sid in stages, "params": {}} for sid in ("xtb", "dft", "stda")}},
                        molecule_dirs=dirs, oligomer_uids=list(dirs.values()),
                        stage_status={d: stage_status for d in dirs}, errors=["O job 42 saiu do cluster sem concluir: TIMEOUT."]
                        if status == "failed" else [])
        p.created_at = at
        s.add(p)
        s.flush()
        return p.uid


def create(lab, items, name="Tese — capítulo 3"):
    r = lab["c"].post(f"/api/projects/{lab['project']}/plans", json={"name": name, "items": items})
    assert r.status_code == 201, r.text
    return r.json()["uid"]


def status(lab, plan):
    r = lab["c"].get(f"/api/projects/{lab['project']}/plans/{plan}/status")
    assert r.status_code == 200, r.text
    return r.json()


def cell(st, polymer, stage, n, item=0):
    rows = [r for r in st["items"][item]["rows"] if r["polymer"] == polymer and r["stage"] == stage]
    return next(c for c in rows[0]["cells"] if c["n"] == n)


# ---------------------------------------------------------------- AC-18-1: o plano é do usuário


def test_ac18_1_plan_is_saved_listed_edited_and_deleted(lab):
    c, project = lab["c"], lab["project"]
    uid = create(lab, [{"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [1, 2], "stages": ["xtb"]},
                       {"kind": "task", "text": "Medir UV-vis do FUR em clorofórmio"}])
    listed = c.get(f"/api/projects/{project}/plans").json()
    assert [p["uid"] for p in listed] == [uid] and listed[0]["summary"]["total"] == 3
    r = c.put(f"/api/projects/{project}/plans/{uid}", json={"name": "Capítulo 3", "items": [
        {"kind": "task", "text": "Medir UV-vis do FUR em clorofórmio", "done": True}]})
    assert r.status_code == 200 and r.json()["name"] == "Capítulo 3"
    assert c.delete(f"/api/projects/{project}/plans/{uid}").status_code == 204
    assert c.get(f"/api/projects/{project}/plans").json() == []


@pytest.mark.parametrize("item, message", [
    ({"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [], "stages": ["xtb"]}, "N"),
    ({"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [1], "stages": ["nada"]}, "etapa"),
    ({"kind": "calc", "polymer": "FUR", "variant": "outra", "n_units": [1], "stages": ["xtb"]}, "variante"),
    ({"kind": "calc", "polymer": "", "variant": "truncated", "n_units": [1], "stages": ["xtb"]}, "polímero"),
    ({"kind": "task", "text": "  "}, "texto"),
    ({"kind": "outro"}, "tipo"),
])
def test_ac18_1_invalid_items_are_refused_with_the_reason(lab, item, message):
    r = lab["c"].post(f"/api/projects/{lab['project']}/plans", json={"name": "x", "items": [item]})
    assert r.status_code == 400 and message in r.json()["error"]["message"]


def test_ac18_1_plan_of_another_project_is_not_reachable(lab):
    uid = create(lab, [{"kind": "task", "text": "algo"}])
    other = lab["c"].post("/api/projects", json={"name": "Outro"}).json()["uid"]
    assert lab["c"].get(f"/api/projects/{other}/plans/{uid}/status").status_code == 404


# ---------------------------------------------------------------- AC-18-2: status lido dos cálculos


def test_ac18_2_each_cell_comes_from_the_latest_run(lab):
    run(lab, "FUR", 1, "xtb", "completed")
    run(lab, "FUR", 2, "xtb", "completed_with_warnings", warnings=["Possível birradical: HOMO 1,97"])
    run(lab, "FUR", 3, "xtb", "failed", errors=["xtb.out não encontrado."], at=T0)
    run(lab, "FUR", 3, "xtb", "completed", at=T0 - timedelta(days=1), superseded=True)
    plan = create(lab, [{"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [1, 2, 3], "stages": ["xtb", "dft"]}])
    st = status(lab, plan)
    assert cell(st, "FUR", "xtb", 1)["status"] == "done"
    warn = cell(st, "FUR", "xtb", 2)
    assert warn["status"] == "warning" and "birradical" in warn["warnings"][0] and warn["run_uid"].startswith("RUN-")
    failed = cell(st, "FUR", "xtb", 3)
    assert failed["status"] == "failed" and failed["errors"] == ["xtb.out não encontrado."]
    assert cell(st, "FUR", "dft", 1)["status"] == "not_started"


def test_ac18_2_running_pipeline_shows_queue_and_progress(lab):
    pipeline(lab, "FUR", [1, 2], {"xtb": "completed", "dft": "running"})
    run(lab, "FUR", 1, "xtb", "completed", at=T0 + timedelta(hours=2))
    plan = create(lab, [{"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [1, 2], "stages": ["xtb", "dft"]}])
    st = status(lab, plan)
    assert cell(st, "FUR", "xtb", 1)["status"] == "done"
    assert cell(st, "FUR", "dft", 1)["status"] == "running" and cell(st, "FUR", "dft", 1)["pipeline_uid"].startswith("PIPE-")
    assert cell(st, "FUR", "xtb", 2)["status"] == "running", "o pipeline diz concluída, mas ainda não foi importada"


def test_ac18_2_newer_retry_overrides_an_older_failure(lab):
    run(lab, "FUR", 1, "dft", "failed", errors=["SCF NOT CONVERGED"], at=T0)
    pipeline(lab, "FUR", [1], {"xtb": "completed", "dft": "pending"}, status="submitted", at=T0 + timedelta(hours=1))
    plan = create(lab, [{"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [1], "stages": ["dft"]}])
    assert cell(status(lab, plan), "FUR", "dft", 1)["status"] == "queued"


def test_ac18_2_failed_pipeline_stage_without_run_carries_the_job_error(lab):
    pipeline(lab, "FUR", [1], {"xtb": "completed", "dft": "failed"}, status="failed")
    plan = create(lab, [{"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [1], "stages": ["dft"]}])
    c = cell(status(lab, plan), "FUR", "dft", 1)
    assert c["status"] == "failed" and "TIMEOUT" in c["errors"][0] and c["pipeline_uid"]


def test_ac18_2_missing_polymer_or_oligomer_is_explained(lab):
    plan = create(lab, [{"kind": "calc", "polymer": "PTQ10", "variant": "truncated", "n_units": [1], "stages": ["xtb"]},
                        {"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [8], "stages": ["xtb"]}])
    st = status(lab, plan)
    assert cell(st, "PTQ10", "xtb", 1)["status"] == "not_started" and "cadastrado" in st["items"][0]["message"]
    assert cell(st, "FUR", "xtb", 8, item=1)["status"] == "not_started"


def test_ac18_2_star_expands_to_every_polymer_of_the_variant(lab):
    plan = create(lab, [{"kind": "calc", "polymer": "*", "variant": "truncated", "n_units": [1], "stages": ["xtb"]}])
    st = status(lab, plan)
    assert sorted(r["polymer"] for r in st["items"][0]["rows"]) == ["FUR", "TIO"]


# ---------------------------------------------------------------- AC-18-3: progresso


def test_ac18_3_summary_counts_and_progress(lab):
    run(lab, "FUR", 1, "xtb", "completed")
    run(lab, "FUR", 2, "xtb", "failed", errors=["x"])
    plan = create(lab, [{"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [1, 2], "stages": ["xtb"]},
                        {"kind": "task", "text": "Escrever a discussão", "done": True},
                        {"kind": "task", "text": "Mandar para a professora"}])
    summary = status(lab, plan)["summary"]
    assert summary["total"] == 4 and summary["done"] == 2 and summary["failed"] == 1 and summary["not_started"] == 1
    assert summary["progress"] == pytest.approx(0.5)


def test_ac18_3_task_items_are_ticked_by_hand(lab):
    plan = create(lab, [{"kind": "task", "text": "Medir UV-vis"}])
    r = lab["c"].post(f"/api/projects/{lab['project']}/plans/{plan}/items/0/done", json={"done": True})
    assert r.status_code == 200
    assert status(lab, plan)["items"][0]["done"] is True


def test_ac18_3_only_task_items_can_be_ticked(lab):
    plan = create(lab, [{"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [1], "stages": ["xtb"]}])
    r = lab["c"].post(f"/api/projects/{lab['project']}/plans/{plan}/items/0/done", json={"done": True})
    assert r.status_code == 400


# ---------------------------------------------------------------- unidade


def test_pure_cell_rules():
    assert plans.cell_from(None, None)["status"] == "not_started"
    assert plans.SUMMARY_KEYS == ("done", "warning", "running", "queued", "failed", "not_started")


def test_screen_files_are_always_revalidated(lab):
    """Depois de atualizar o PolyCalc, o navegador não pode continuar com o JavaScript antigo."""
    r = lab["c"].get("/assets/tracking.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert "Acompanhamento" in lab["c"].get("/assets/app.js").text


def test_ux2_pipeline_knows_its_project(lab):
    """UX v2, lote 2: a janela e a lista do pipeline ligam aos gráficos do projeto (``#/p/<uid>/analysis``)."""
    uid = pipeline(lab, "FUR", [1], {"xtb": "running"})
    assert lab["c"].get(f"/api/pipeline/{uid}").json()["project_uid"] == lab["project"]
    assert {p["uid"]: p["project_uid"] for p in lab["c"].get("/api/pipeline?limit=5").json()}[uid] == lab["project"]



@pytest.mark.parametrize("anti, syn, expected", [
    ("completed", "failed", "failed"), ("failed", "completed", "failed"),
    ("completed", "pending", "queued"), ("pending", "completed", "queued"), ("completed", "completed", "running"),
])
def test_pacote_com_dois_padroes_mostra_o_padrao_menos_adiantado(lab, anti, syn, expected):
    """Pedido 2012, item 1a: as pastas anti e syn são o mesmo oligômero; a célula só anda com as duas."""
    o2 = lab["olig"][("FUR", 2)][1]
    with lab["db"].session() as s:
        p = PipelineRun(project_id=lab["pid"], name="FUR", mode="remote", status="running",
                        config={"stages": {"xtb": {"enabled": True, "params": {}}}},
                        molecule_dirs={"FUR_truncated_N2_anti": o2, "FUR_truncated_N2_syn": o2}, oligomer_uids=[o2],
                        stage_status={"FUR_truncated_N2_anti": {"xtb": anti}, "FUR_truncated_N2_syn": {"xtb": syn}})
        p.created_at = T0
        s.add(p)
    plan = create(lab, [{"kind": "calc", "polymer": "FUR", "variant": "truncated", "n_units": [2], "stages": ["xtb"]}])
    assert cell(status(lab, plan), "FUR", "xtb", 2)["status"] == expected
