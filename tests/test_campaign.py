"""Descritores como etapa e lista de SMILES (E16-S01: AC-16-1..3)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.db import Database
from polycalc.pipeline.schema import default_config, schema
from polycalc.runners import InlineRunner

from .conftest import login

pytest.importorskip("rdkit")

LONG = "[*:1]c1cc(OCCCCCC)c([*:2])s1"  # cadeia lateral hexila em O
FUR = "[*:1]c1ccc([*:2])o1"


@pytest.fixture()
def client(settings):
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        yield c


def config(desc=("rdkit",), **stages):
    cfg = default_config()
    cfg["stages"]["desc"]["params"]["modules"] = list(desc)
    for sid in ("xtb", "dft", "stda", "tddft"):
        cfg["stages"][sid]["enabled"] = False
    cfg["stages"]["oligomer"]["params"]["n_units"] = [1, 2]
    return cfg


def post(client, project, polymers, **extra):
    body = {"project_uid": project, "mode": "package", "config": config(), "polymers": polymers, **extra}
    return client.post("/api/pipeline/batch", json=body)


def new_project(client):
    return client.post("/api/projects", json={"name": "Lista"}).json()["uid"]


# ---------------------------------------------------------------- AC-16-1


def test_ac16_1_descriptor_stage_is_second_visible_and_on_by_default(neutral_presets):
    ids = [s["id"] for s in schema()["stages"]]
    assert ids[:2] == ["oligomer", "desc"]
    stage = next(s for s in schema()["stages"] if s["id"] == "desc")
    assert stage["status"] == "available"
    assert default_config()["stages"]["desc"]["enabled"] is True
    assert set(default_config()["stages"]["desc"]["params"]["modules"]) == {"rdkit"}  # neutro: o mordred é opcional


def test_ac16_1_the_stage_never_enters_the_cluster_run_script():
    from polycalc.pipeline import inputs

    assert "desc" not in inputs.RUN_ORDER and "desc" not in inputs.STAGE_DIRS


# ---------------------------------------------------------------- AC-16-2


def test_ac16_2_one_smiles_gives_full_and_ch3_capped_variants_and_runs_the_capped_one(client):
    project = new_project(client)
    r = post(client, project, [{"name": "TMET", "smiles": LONG}])
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["failed"] == [] and len(out["created"]) == 1
    assert out["created"][0]["name"] == "TMET" and len(out["created"][0]["oligomer_uids"]) == 2
    monomers = {m["variant"]: m for m in client.get(f"/api/projects/{project}/monomers").json()}
    assert set(monomers) == {"full", "truncated"}
    assert "OCCCCCC" in monomers["full"]["input_smiles"]
    assert "OCCCCCC" not in monomers["truncated"]["input_smiles"] and "COc" in monomers["truncated"]["input_smiles"]


def test_ac16_2_a_list_runs_every_valid_row_and_reports_the_bad_ones(client):
    project = new_project(client)
    out = post(client, project, [
        {"name": "LONG", "smiles": LONG}, {"name": "FUR", "smiles": FUR},
        {"name": "SEM-PONTAS", "smiles": "c1ccsc1"}, {"name": "RUIM", "smiles": "isso não é smiles"},
        {"name": "", "smiles": FUR}]).json()
    assert sorted(p["name"] for p in out["created"]) == ["FUR", "LONG"]
    reasons = {f["name"]: f["reason"] for f in out["failed"]}
    assert set(reasons) == {"SEM-PONTAS", "RUIM", ""} and all(reasons.values())


def test_ac16_2_capped_smiles_can_be_given_and_variant_full_skips_capping(client):
    project = new_project(client)
    out = post(client, project, [{"name": "A", "smiles": LONG, "capped_smiles": "[*:1]c1cc(OC)c([*:2])s1"}]).json()
    assert len(out["created"]) == 1
    project2 = new_project(client)
    out = post(client, project2, [{"name": "B", "smiles": LONG}], variant="full").json()
    assert out["created"][0]["name"] == "B"
    assert {m["variant"] for m in client.get(f"/api/projects/{project2}/monomers").json()} == {"full"}


def test_ac16_2_same_list_twice_does_not_duplicate_the_structures(client):
    project = new_project(client)
    post(client, project, [{"name": "TMET", "smiles": LONG}])
    out = post(client, project, [{"name": "TMET", "smiles": LONG}]).json()
    assert len(out["created"]) == 1
    assert len(client.get(f"/api/projects/{project}/monomers").json()) == 2


def test_ac16_2_empty_list_is_an_error(client):
    project = new_project(client)
    r = post(client, project, [])
    assert r.status_code == 400


# ---------------------------------------------------------------- AC-16-3


def test_ac16_3_rdkit_descriptors_are_stored_for_the_full_chain_only(client):
    project = new_project(client)
    out = post(client, project, [{"name": "TMET", "smiles": LONG}]).json()
    assert out["created"]
    rows = client.get(f"/api/projects/{project}/runs?module=rdkit").json()
    assert len(rows) == 2  # N = 1 e 2
    assert {r["variant"] for r in rows} == {"full"} and {r["n_units"] for r in rows} == {1, 2}
    assert all(r["status"] in ("completed", "completed_with_warnings") for r in rows)
    assert client.get(f"/api/projects/{project}/runs?module=mordred").json() == []


def test_ac16_3_mordred_runs_when_chosen(client):
    pytest.importorskip("mordred")
    project = new_project(client)
    cfg = config(desc=("rdkit", "mordred"))
    cfg["stages"]["oligomer"]["params"]["n_units"] = [1]
    out = client.post("/api/pipeline/batch", json={"project_uid": project, "mode": "package", "config": cfg,
                                                   "polymers": [{"name": "FUR", "smiles": FUR}]}).json()
    assert out["created"]
    assert len(client.get(f"/api/projects/{project}/runs?module=mordred").json()) == 1


def test_ac16_3_stage_off_means_no_descriptors(client):
    project = new_project(client)
    cfg = config()
    cfg["stages"]["desc"]["enabled"] = False
    client.post("/api/pipeline/batch", json={"project_uid": project, "mode": "package", "config": cfg,
                                             "polymers": [{"name": "FUR", "smiles": FUR}]})
    assert client.get(f"/api/projects/{project}/runs?module=rdkit").json() == []
