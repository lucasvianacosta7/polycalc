"""Análises e gráficos (E14: AC-14-1..6). Estatística conferida com valores calculados à mão.

Os registros de teste são montados à mão (funções puras); a integração usa as saídas reais de ``tests/fixtures``.
"""

from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from polycalc.services import analysis

from .conftest import login


def rec(polymer, n, label, module="dft", variant="truncated", **values):
    return {"polymer": polymer, "variant": variant, "n_units": n, "module": module, "label": label,
            "protocol": label, "geometry": None, "run_uid": f"RUN-{polymer}-{n}-{label}", "oligomer_uid": f"OLI-{polymer}-{n}",
            "quantities": {k: {"value": v, "origin": "teste"} for k, v in values.items()}}


# ---------------------------------------------------------------- estatística


def test_u1_stats_by_hand():
    out = analysis.stats([1.0, 2.0, 3.0], [2.0, 1.0, 3.0])
    assert out["n"] == 3 and out["r"] == pytest.approx(0.5)          # Σdxdy = 1; √(2·2) = 2
    assert out["mae"] == pytest.approx((1 + 1 + 0) / 3)
    assert out["bias"] == pytest.approx(0.0)                          # média de y − x
    assert out["rmse"] == pytest.approx(math.sqrt(2 / 3))


def test_u1_stats_need_three_points_and_variation():
    assert analysis.stats([1.0, 2.0], [1.0, 2.0]) is None
    flat = analysis.stats([1.0, 1.0, 1.0], [1.0, 2.0, 3.0])
    assert flat["r"] is None and flat["mae"] == pytest.approx(1.0)    # sem variação em x, r não existe


def test_u2_fit_in_inverse_n_by_hand():
    points = [{"n": n, "value": 1.5 + 2.0 / n} for n in (1, 2, 4)]
    fit = analysis.fit_inverse_n(points)
    assert fit["intercept"] == pytest.approx(1.5) and fit["slope"] == pytest.approx(2.0)
    assert fit["r2"] == pytest.approx(1.0) and fit["n"] == 3
    assert analysis.fit_inverse_n(points[:2]) is None                  # AC-08-4: nunca com 2 pontos


def test_u3_quantities_from_each_module():
    xtb = analysis.quantities_of("xtb", {"IP_eV": 6.02, "EA_eV": 3.41, "fundamental_gap_eV": 2.61, "hl_gap_eV": 0.4})
    assert xtb["homo"]["value"] == pytest.approx(-6.02) and "IP" in xtb["homo"]["origin"]
    assert xtb["lumo"]["value"] == pytest.approx(-3.41) and xtb["gap"]["value"] == pytest.approx(2.61)
    dft = analysis.quantities_of("dft", {"HOMO_eV": -5.4, "LUMO_eV": -3.3, "gap_eV": 2.1})
    assert dft["homo"]["value"] == -5.4 and dft["gap"]["value"] == 2.1
    opt = analysis.quantities_of("stda", {"first_allowed_energy_eV": 2.3, "first_allowed_wavelength_nm": 539.0})
    assert opt["e_opt"]["value"] == 2.3 and "homo" not in opt
    assert analysis.quantities_of("xtb", {"IP_eV": None, "EA_eV": 3.0}).get("homo") is None  # ausente continua ausente


@pytest.mark.parametrize(("module", "signature", "geometry", "expected"), [
    ("xtb", "xtb 6.7.1 | opt: --gfn 2 --opt --chrg 0", None, "xTB GFN2"),
    ("tddft", "ORCA 6.1.1 | ! CAM-B3LYP def2-TZVP RIJCOSX TightSCF | %tddft nroots 10 end | geometria: dftopt", "dftopt",
     "TD-DFT CAM-B3LYP/def2-TZVP · dftopt"),
    ("dft", "ORCA 6.1.0 | ! wB97M-V def2-TZVP RIJCOSX OPT", None, "DFT wB97M-V/def2-TZVP"),
    ("stda", "stda 1.6.2 | faixa: 7.0 eV | ax: ? | geometria: xtbopt", "xtbopt", "sTDA · xtbopt"),
])
def test_u4_short_protocol_labels(module, signature, geometry, expected):
    assert analysis.short_label(module, signature, geometry) == expected


# ---------------------------------------------------------------- gráficos (funções puras)


RECORDS = [
    rec("A", 4, "xTB", module="xtb", homo=-6.0, lumo=-3.0, gap=3.0),
    rec("B", 4, "xTB", module="xtb", homo=-5.0, lumo=-3.5, gap=1.5),
    rec("C", 4, "xTB", module="xtb", homo=-5.5, lumo=-3.2, gap=2.3),
    rec("A", 4, "DFT", homo=-5.8, lumo=-2.8, gap=3.0),
    rec("B", 4, "DFT", homo=-5.1, lumo=-3.3, gap=1.8),
    rec("C", 4, "DFT", homo=-5.6, gap=None),
    rec("A", 1, "DFT", homo=-6.5, lumo=-2.0, gap=4.5),
    rec("A", 2, "DFT", homo=-6.1, lumo=-2.5, gap=3.5),
    rec("D", 4, "xTB", module="xtb", variant="full", homo=-9.0, lumo=-1.0, gap=8.0),
]
EXP = {"A": {"HOMO_eV": {"mean": -5.5, "std": 0.1, "n": 3}, "Eg_eV": {"mean": 2.0, "std": None, "n": 1}},
       "B": {"HOMO_eV": {"mean": -5.2, "std": None, "n": 1}, "Eg_eV": {"mean": 1.9, "std": None, "n": 1}},
       "C": {"HOMO_eV": {"mean": -5.4, "std": None, "n": 1}}}


def test_ac_14_1_levels_keep_missing_as_missing_and_experimental_apart():
    out = analysis.levels(RECORDS, EXP, n_units=4, variant="truncated")
    assert [p["polymer"] for p in out["polymers"]] == ["A", "B", "C"]      # D é de outra variante
    c = next(p for p in out["polymers"] if p["polymer"] == "C")
    dft_c = next(s for s in c["series"] if s["label"] == "DFT")
    assert dft_c["homo"] == -5.6 and dft_c["lumo"] is None and dft_c["gap"] is None  # nunca 0
    a = out["polymers"][0]
    assert a["experimental"]["homo"] == {"mean": -5.5, "std": 0.1, "n": 3}
    assert all(s["label"] != "Experimental" for s in a["series"])           # experimental não é série calculada
    assert out["labels"] == ["DFT", "xTB"]


def test_ac_14_3_parity_between_two_protocols():
    out = analysis.parity(RECORDS, "homo", "xTB", "DFT", n_units=4, variant="truncated")
    assert [(p["polymer"], p["x"], p["y"]) for p in out["points"]] == [("A", -6.0, -5.8), ("B", -5.0, -5.1), ("C", -5.5, -5.6)]
    assert out["stats"]["n"] == 3 and out["stats"]["mae"] == pytest.approx((0.2 + 0.1 + 0.1) / 3)
    lumo = analysis.parity(RECORDS, "lumo", "xTB", "DFT", n_units=4, variant="truncated")
    assert len(lumo["points"]) == 2 and lumo["stats"] is None and "3" in lumo["reason"]   # C não tem LUMO no DFT


def test_ac_14_4_versus_experimental_per_protocol():
    out = analysis.versus_experimental(RECORDS, EXP, "homo", "HOMO_eV", n_units=4, variant="truncated")
    by = {s["label"]: s for s in out["series"]}
    assert [(p["polymer"], p["calc"], p["exp"]) for p in by["xTB"]["points"]] == [("A", -6.0, -5.5), ("B", -5.0, -5.2), ("C", -5.5, -5.4)]
    assert by["xTB"]["stats"]["mae"] == pytest.approx((0.5 + 0.2 + 0.1) / 3)
    assert by["xTB"]["points"][0]["exp_std"] == 0.1 and by["xTB"]["points"][0]["exp_n"] == 3
    gap = analysis.versus_experimental(RECORDS, EXP, "gap", "Eg_eV", n_units=4, variant="truncated")
    assert {s["label"]: len(s["points"]) for s in gap["series"]} == {"DFT": 2, "xTB": 2}  # C não tem Eg experimental


def test_ac_14_5_convergence_with_n():
    out = analysis.convergence(RECORDS, "gap", "DFT", variant="truncated")
    a = next(p for p in out["polymers"] if p["polymer"] == "A")
    assert [(pt["n"], pt["value"]) for pt in a["points"]] == [(1, 4.5), (2, 3.5), (4, 3.0)]
    assert a["fit"]["n"] == 3 and a["fit"]["intercept"] == pytest.approx(2.5, abs=1e-9)   # gap(N) = 2,5 + 2/N: 4,5 · 3,5 · 3,0
    b = next(p for p in out["polymers"] if p["polymer"] == "B")
    assert b["fit"] is None and "3 pontos" in b["reason"]


def test_ac_14_6_cost_versus_accuracy():
    walltimes = {"RUN-A-4-xTB": 10.0, "RUN-B-4-xTB": 30.0, "RUN-C-4-xTB": 20.0, "RUN-A-4-DFT": 1000.0}
    out = analysis.cost_accuracy(RECORDS, EXP, "homo", "HOMO_eV", walltimes, n_units=4, variant="truncated")
    by = {row["label"]: row for row in out}
    assert by["xTB"]["median_walltime_s"] == 20.0 and by["xTB"]["mae"] == pytest.approx((0.5 + 0.2 + 0.1) / 3)
    assert by["DFT"]["median_walltime_s"] == 1000.0 and by["DFT"]["n_timed"] == 1


# ---------------------------------------------------------------- experimental (CSV)


CSV_EXP = ('CODES,POLÍMEROS,E HOMO (eV),E LUMO (eV),λmax (nm),Eg (eV),Observations\n'
           'L-01,PTQ10,"-5,62","-3,74",540,"1,88",ok\n'
           'L-02,PTQ10,"-5,58","-3,70",542,"1,90",repetição\n'
           'L-03,D18-B,"-5,40",,600,"1,75",\n'
           'L-04,Desconhecido,"-5,00","-3,00",500,"2,00",\n')


@pytest.fixture()
def client(settings):
    from polycalc.api import create_app
    from polycalc.db import Database
    from polycalc.runners import InlineRunner

    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        yield c


def test_i1_experimental_csv_import_means_and_unmatched(client):
    from .test_api import PTQ10_T, new_project, seed

    project = new_project(client)
    seed(client, project, "PTQ10", "truncated", {1: PTQ10_T[1][1]})
    seed(client, project, "D18", "truncated", {1: "C10H10"})
    r = client.post(f"/api/projects/{project}/experimental/import-csv",
                    json={"content": CSV_EXP, "filename": "exp.csv", "name_map": {"D18-B": "D18"}})
    assert r.status_code == 201, r.text
    report = r.json()
    assert report["n_values"] == 15 and report["unmatched"] == ["Desconhecido"]
    assert report["keys"] == ["Eg_eV", "HOMO_eV", "LUMO_eV", "lambda_max_nm"]
    data = client.get(f"/api/projects/{project}/experimental").json()
    ptq = data["polymers"]["PTQ10"]
    assert ptq["HOMO_eV"]["mean"] == pytest.approx(-5.60) and ptq["HOMO_eV"]["n"] == 2
    assert ptq["HOMO_eV"]["std"] == pytest.approx(math.sqrt(((0.02) ** 2 + (0.02) ** 2) / 1))  # desvio amostral
    assert data["polymers"]["D18"]["HOMO_eV"]["mean"] == -5.40
    assert "LUMO_eV" not in data["polymers"]["D18"]                 # célula vazia não vira 0
    again = client.post(f"/api/projects/{project}/experimental/import-csv", json={"content": CSV_EXP, "filename": "exp.csv"})
    assert again.json()["replaced"] == 15                                     # mesma tabela substitui, não duplica


def test_i3_analysis_of_private_project_is_hidden(client, settings):
    from polycalc.api import create_app  # noqa: F401

    private = client.post("/api/projects", json={"name": "Privado", "visibility": "private"}).json()
    with TestClient(client.app) as other:
        login(other, "Bruno")
        for path in ("analysis/overview", "analysis/levels?n_units=1", "experimental"):
            assert other.get(f"/api/projects/{private['uid']}/{path}").status_code == 404


