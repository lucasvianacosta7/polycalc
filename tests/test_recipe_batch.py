"""Receita capeada, lote por projeto e conjuntos xtbopt/dftopt (E15-S03: AC-15-8..10)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.pipeline.schema import default_config
from polycalc.runners import InlineRunner
from polycalc.db import Database

from .conftest import login, with_user_choices

pytest.importorskip("rdkit")

CSV = ("mol_name,smiles_F*,smiles_T*\n"
       "TH,[*:1]c1ccc([*:2])s1,[*:1]c1ccc([*:2])s1\n"
       "TMET,[*:1]c1cc(OCCCCCC)c([*:2])s1,[*:1]c1cc(OC)c([*:2])s1\n"
       "FUR,[*:1]c1ccc([*:2])o1,[*:1]c1ccc([*:2])o1\n")


# ---------------------------------------------------------------- AC-15-8


def test_ac15_8_neutral_recipe(neutral_presets):
    """Sem pacote de padrões: receita neutra; funcional e base ficam para o usuário."""
    st = default_config()["stages"]
    assert st["oligomer"]["params"]["n_units"] == [1]
    assert st["ff"]["enabled"] and st["ff"]["params"]["method"] == "MMFF94" and st["ff"]["params"]["builder"] == "whole"
    assert st["ff"]["params"]["n_conformers"] == 10 and st["ff"]["params"]["seed"] == 42
    assert st["xtb"]["enabled"] and st["xtb"]["params"]["method"] == "gfn2"
    dft = st["dft"]
    assert dft["enabled"] and dft["params"]["functional"] is None and dft["params"]["task"] == "Opt"
    assert dft["params"]["geometry"] == "xtb"
    assert st["stda"]["enabled"] and st["tddft"]["enabled"]
    assert st["desc"]["enabled"]


# ---------------------------------------------------------------- AC-15-9


@pytest.fixture()
def client(settings):
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        yield c


def project_with_polymers(client):
    project = client.post("/api/projects", json={"name": "Receita"}).json()["uid"]
    r = client.post(f"/api/projects/{project}/monomers/import-csv", json={"content": CSV, "n_units": [1]})
    assert r.status_code in (200, 201, 202), r.text
    return project


def batch(client, project, **extra):
    config = with_user_choices(default_config())
    config["stages"]["oligomer"]["params"]["n_units"] = [1, 2, 3, 4]  # escolha do teste: vários N por polímero
    body = {"project_uid": project, "variant": "truncated", "mode": "package", "config": config, **extra}
    return client.post("/api/pipeline/batch", json=body)


def test_ac15_9_batch_creates_one_pipeline_per_polymer_of_the_variant(client):
    project = project_with_polymers(client)
    r = batch(client, project)
    assert r.status_code == 202, r.text
    out = r.json()
    assert sorted(p["name"] for p in out["created"]) == ["FUR", "TH", "TMET"] and out["failed"] == []
    for p in out["created"]:
        assert p["config"]["stages"]["oligomer"]["params"]["n_units"] == [1, 2, 3, 4]
        assert len(p["oligomer_uids"]) == 4  # N = 1 a 4


def test_ac15_9_one_failure_does_not_stop_the_others_and_names_can_be_chosen(client):
    project = project_with_polymers(client)
    out = batch(client, project, names=["TH", "NAO-EXISTE", "FUR"]).json()
    assert sorted(p["name"] for p in out["created"]) == ["FUR", "TH"]
    assert [f["name"] for f in out["failed"]] == ["NAO-EXISTE"] and out["failed"][0]["reason"]


def test_ac15_9_batch_of_an_empty_variant_is_an_error_not_a_silent_success(client):
    project = client.post("/api/projects", json={"name": "Vazio"}).json()["uid"]
    r = batch(client, project)
    assert r.status_code == 400 or (r.status_code == 202 and r.json()["created"] == [] and r.json()["failed"])


def test_ac15_9_screen_offers_all_polymers_of_the_project():
    js = (Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web" / "assets" / "pipeline.js").read_text(encoding="utf-8")
    assert "todos os polímeros do projeto" in js and "/api/pipeline/batch" in js


# ---------------------------------------------------------------- AC-15-10


def fake_package(root: Path):
    for name, dft in (("TH_truncated_N1", True), ("TH_truncated_N2", False)):
        (root / name / "01_xtb").mkdir(parents=True)
        (root / name / "01_xtb" / "xtbopt.xyz").write_text("1\nx\nC 0 0 0\n")
        if dft:
            (root / name / "04_dft").mkdir()
            (root / name / "04_dft" / "dft.xyz").write_text("1\nx\nC 0 0 0.1\n")
    (root / "manifest.json").write_text(json.dumps({"stage_dirs": {"xtb": "01_xtb", "dft": "04_dft"}}))


def test_ac15_10_export_geometries_makes_the_two_subsets_and_reports_what_is_missing(tmp_path, capsys):
    from polycalc.cli import main

    pkg, out = tmp_path / "pacote", tmp_path / "saida"
    fake_package(pkg)
    assert main(["export-geometries", str(pkg), str(out)]) == 0
    assert (out / "xtbopt" / "TH_truncated_N1.xyz").read_text().endswith("C 0 0 0\n")
    assert (out / "xtbopt" / "TH_truncated_N2.xyz").is_file()
    assert (out / "dftopt" / "TH_truncated_N1.xyz").read_text().endswith("C 0 0 0.1\n")
    assert not (out / "dftopt" / "TH_truncated_N2.xyz").exists()
    text = capsys.readouterr().out
    assert "TH_truncated_N2" in text and "dftopt" in text  # avisa o que falta no conjunto dftopt
