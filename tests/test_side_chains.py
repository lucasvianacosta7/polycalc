"""Cadeias laterais: prévia lado a lado, geometria 3D da tela e capeamento de verdade no pipeline (E19-S01).

AC-19-1: prévia com e sem cadeias laterais (CH3) para a unidade escolhida.
AC-19-2: geometria 3D da unidade, a mesma do construtor do pipeline, com ligações para o visualizador.
AC-19-3: "remover cadeias laterais" num pipeline de um polímero corta as cadeias (antes só mudava o rótulo).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.db import Database, MonomerUnit
from polycalc.runners import InlineRunner

from .conftest import login, with_user_choices

pytest.importorskip("rdkit")

PTQ10 = "CCCCCCCCC(CCCCCC)COC1=NC2=C(C(=C(C(=C2[*:1])F)F)C3=CC=C([*:2])S3)N=C1"
PTQ10_MONOMER = "CCCCCCCCC(CCCCCC)COC1=NC2=C(C(=C(C(=C2)F)F)C3=CC=CS3)N=C1"
FUR = "[*:1]c1ccc([*:2])o1"


@pytest.fixture()
def client(settings):
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        c.app_state = app.state
        yield c


def test_ac19_1_side_by_side_preview_of_full_and_capped_unit(client):
    r = client.post("/api/structures/side-chains", json={"template_smiles": PTQ10})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["changed"] is True and out["removed"] == ["C16H33"]
    assert out["full"]["formula"] != out["capped"]["formula"]
    assert "CCCCCC" not in out["capped"]["template_smiles"] and "[*:1]" in out["capped"]["template_smiles"]
    assert out["full"]["depiction"]["svg"].startswith("<svg") or "svg" in out["full"]["depiction"]
    assert out["capped"]["depiction"]


def test_ac19_1_unit_without_side_chains_is_unchanged(client):
    out = client.post("/api/structures/side-chains", json={"template_smiles": FUR}).json()
    assert out["changed"] is False and out["removed"] == []
    assert out["full"]["template_smiles"] == out["capped"]["template_smiles"]


def test_ac19_1_invalid_unit_is_refused(client):
    r = client.post("/api/structures/side-chains", json={"template_smiles": "C1CC"})
    assert r.status_code == 400


def test_ac19_2_geometry_for_the_viewer_has_hydrogens_and_bonds(client):
    r = client.post("/api/structures/geometry", json={"template_smiles": FUR, "n_units": 2})
    assert r.status_code == 200, r.text
    g = r.json()
    elements = [a[0] for a in g["atoms"]]
    assert elements.count("O") == 2 and elements.count("H") == 6  # bifurano com as duas pontas em H
    assert g["formula"] == "C8H6O2" and g["xyz"].splitlines()[0].strip() == str(len(g["atoms"]))
    assert len(g["bonds"]) == len(g["atoms"]) - 1 + 2  # árvore + 2 anéis
    assert all(0 <= i < len(g["atoms"]) and 0 <= j < len(g["atoms"]) for i, j in g["bonds"])


def test_ac19_2_geometry_limits_n(client):
    r = client.post("/api/structures/geometry", json={"template_smiles": FUR, "n_units": 40})
    assert r.status_code == 400


CHOICES = with_user_choices({})["stages"]  # funcional e base escolhidos (sem padrão neutro)


def _monomer(client, name):
    with client.app_state.db.session() as s:
        m = s.query(MonomerUnit).filter_by(name=name).one()
        return m.variant, m.input_smiles


def test_ac19_3_single_pipeline_with_side_chains_removed_really_caps(client):
    r = client.post("/api/pipeline", json={"name": "PTQ10-cap", "variant": "truncated", "smiles": PTQ10,
                                           "mode": "package", "config": {"stages": {**CHOICES, "oligomer": {"params": {"n_units": [1]}},
                                                                                     "desc": {"enabled": False}}}})
    assert r.status_code == 202, r.text
    variant, smiles = _monomer(client, "PTQ10-cap")
    assert variant == "truncated" and "CCCCCC" not in smiles and "OC" in smiles.replace("CO", "OC")


def test_ac19_3_atom_selection_is_capped_too(client):
    tail, head = 24, 30  # CH do anel benzênico e C-alfa do tiofeno: as pontas do PTQ10 (as mesmas de [*:1]/[*:2])
    assert {tail, head} <= set(client.post("/api/structures/preview", json={"smiles": PTQ10_MONOMER}).json()["selectable_atoms"])
    r = client.post("/api/pipeline", json={"name": "PTQ10-sel", "variant": "truncated", "smiles": PTQ10_MONOMER,
                                           "tail_idx": tail, "head_idx": head, "mode": "package",
                                           "config": {"stages": {**CHOICES, "oligomer": {"params": {"n_units": [1]}},
                                                                 "desc": {"enabled": False}}}})
    assert r.status_code == 202, r.text
    variant, smiles = _monomer(client, "PTQ10-sel")
    assert variant == "truncated" and "CCCCCC" not in smiles and "[*:1]" in smiles


def test_ac19_3_full_chain_keeps_side_chains(client):
    r = client.post("/api/pipeline", json={"name": "PTQ10-full", "variant": "full", "smiles": PTQ10, "mode": "package",
                                           "config": {"stages": {**CHOICES, "oligomer": {"params": {"n_units": [1]}},
                                                                 "desc": {"enabled": False}}}})
    assert r.status_code == 202, r.text
    assert _monomer(client, "PTQ10-full") == ("full", PTQ10)


def test_ac19_1_capping_with_h_is_offered_too(client):
    out = client.post("/api/structures/side-chains", json={"template_smiles": PTQ10}).json()
    ch3, h = out["capped"]["template_smiles"], out["capped_h"]["template_smiles"]
    assert ch3 != h and "CO" in ch3.replace("OC", "CO") and "CCCCCC" not in h
    assert out["capped_h"]["n_heavy_atoms"] == out["capped"]["n_heavy_atoms"] - 1  # a metila a menos


def test_ac19_3_single_pipeline_capped_with_h(client):
    r = client.post("/api/pipeline", json={"name": "PTQ10-h", "variant": "truncated_h", "smiles": PTQ10, "mode": "package",
                                           "config": {"stages": {**CHOICES, "oligomer": {"params": {"n_units": [1]}},
                                                                 "desc": {"enabled": False}}}})
    assert r.status_code == 202, r.text
    variant, smiles = _monomer(client, "PTQ10-h")
    capped_ch3 = client.post("/api/structures/side-chains", json={"template_smiles": PTQ10}).json()["capped"]["template_smiles"]
    assert variant == "truncated_h" and "CCCCCC" not in smiles and smiles != capped_ch3
