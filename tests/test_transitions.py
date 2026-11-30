"""Transições dos estados excitados (E23): quem contribui para cada estado (HOMO→LUMO, HOMO−1→LUMO…)."""

from __future__ import annotations


import pytest

from polycalc.parsers import transitions as T

from .conftest import FIXTURES

ORCA_TDDFT = FIXTURES / "tddft" / "dftopt_PTQ10_1_tddft.out"

STDA_EXCERPT = """
 MOs in TDA :           20
 oMOs in TDA:           10
 vMOs in TDA:           10
 excitation energies, transition moments and TDA amplitudes
 state    eV      nm       fL        Rv(corr)
    1    2.000   619.9     0.5000     1.0000     0.90(  10->  11)  0.30(   9->  11) -0.10(  10->  12)
    2    2.500   495.9     0.1000     0.5000     0.70(   8->  11) -0.50(   6->  11)  0.40(   7->  11)

 sTDA done.
"""  # formato do sTDA, valores sintéticos


def test_orbital_labels_relative_to_homo():
    assert [T.orbital_label(i, 69) for i in (69, 68, 70, 71, 65)] == ["HOMO", "HOMO−1", "LUMO", "LUMO+1", "HOMO−4"]


def test_stda_amplitudes_become_weights_and_labels():
    states = T.labelled(T.stda_transitions(STDA_EXCERPT))
    s1 = states[0]
    assert (s1["state"], s1["energy_eV"], s1["wavelength_nm"], s1["f"]) == (1, 2.0, 619.9, 0.5)
    top = s1["contributions"][0]
    assert (top["from"], top["to"]) == ("HOMO", "LUMO") and top["weight"] == pytest.approx(0.90 ** 2, abs=1e-4)
    assert {(c["from"], c["to"]) for c in s1["contributions"]} == {("HOMO", "LUMO"), ("HOMO−1", "LUMO"), ("HOMO", "LUMO+1")}
    assert states[1]["contributions"][0]["from"] == "HOMO−2"


@pytest.mark.skipif(not ORCA_TDDFT.is_file(), reason="saída de TD-DFT de referência ausente")
def test_orca_tddft_block_with_homo_from_the_orbital_table():
    parsed = T.orca_transitions(ORCA_TDDFT.read_text(errors="replace"))
    assert parsed["homo"] == 69
    s1 = T.labelled(parsed)[0]
    assert s1["energy_eV"] == pytest.approx(1.101)
    top = s1["contributions"][0]
    assert (top["from"], top["to"], top["weight"]) == ("HOMO", "LUMO", pytest.approx(0.455336, abs=1e-4))
    assert any(c["from"] == "HOMO−1" and c["to"] == "LUMO" for c in s1["contributions"])
    assert all(len(st["contributions"]) for st in T.labelled(parsed))


@pytest.mark.skipif(not ORCA_TDDFT.is_file(), reason="saída de TD-DFT de referência ausente")
def test_route_reads_the_stored_output_of_an_imported_run(tmp_path):
    from fastapi.testclient import TestClient

    from polycalc.api import create_app
    from polycalc.config import load_settings
    from polycalc.db import CalculationRun, Database
    from polycalc.runners import InlineRunner

    from .conftest import login
    from .test_api import PTQ10_T, make_results_tree, new_project, seed

    settings = load_settings(tmp_path / "home")
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        project = new_project(c)
        seed(c, project, "PTQ10", "truncated", {1: PTQ10_T[1][1], 4: PTQ10_T[4][1]})
        root = make_results_tree(tmp_path / "results")
        c.post(f"/api/projects/{project}/imports", json={"module": "tddft", "root": str(root / "td")})
        with app.state.db.session() as s:
            uid = s.query(CalculationRun).filter_by(module="tddft").first().uid
        out = c.get(f"/api/runs/{uid}/transitions").json()
        assert out["homo_index"] == 69 and out["states"][0]["contributions"][0]["from"] == "HOMO"
        assert out["states"][0]["f"] is not None
