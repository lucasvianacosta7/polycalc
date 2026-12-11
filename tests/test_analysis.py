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
    ("xtb", "xtb 6.7.1 | opt: --gxtb --opt tight --chrg 0", None, "g-xTB"),
    ("xtb", "xtb 6.7.1 | opt: --opt tight --chrg 0 | props: --gfn 2 --vipea", None, "xTB GFN2"),
    ("tddft", "ORCA 6.1.1 | ! CAM-B3LYP def2-TZVP RIJCOSX TightSCF | %tddft nroots 10 end | geometria: dftopt", "dftopt",
     "TD-DFT CAM-B3LYP/def2-TZVP · dftopt"),
    ("dft", "ORCA 6.1.0 | ! wB97M-V def2-TZVP RIJCOSX OPT", None, "DFT wB97M-V/def2-TZVP"),
    ("stda", "stda 1.6.2 | faixa: 7.0 eV | ax: ? | geometria: xtbopt", "xtbopt", "sTDA · xtbopt"),
    ("tddft", "ORCA 6.1.1 | ! CAM-B3LYP def2-TZVP RIJCOSX CPCM(Water) | %tddft nroots 10 end", "geo",
     "TD-DFT CAM-B3LYP/def2-TZVP · CPCM(Water) · geo"),
    ("dft", "ORCA 6.1.1 | ! B3LYP def2-SVP smd(toluene)", None, "DFT B3LYP/def2-SVP · SMD(toluene)"),
    # SMD como o pipeline escreve: CPCM(x) na linha "!" + bloco %cpcm smd true (não pode virar o rótulo do CPCM)
    ("dft", 'ORCA 6.1.1 | ! B3LYP def2-SVP CPCM(toluene) | %cpcm smd true SMDsolvent "toluene" end', None,
     "DFT B3LYP/def2-SVP · SMD(toluene)"),
    ("dft", 'ORCA 6.1.1 | ! B3LYP def2-SVP | %cpcm smd true SMDsolvent "toluene" end', None, "DFT B3LYP/def2-SVP · SMD(toluene)"),
    ("dft", "ORCA 6.1.1 | ! B3LYP def2-SVP CPCM | %cpcm epsilon 4.8 end", None, "DFT B3LYP/def2-SVP · CPCM"),
    ("dft", "ORCA 6.1.1 | ! B3LYP def2-SVP CPCMC(toluene)", None, "DFT B3LYP/def2-SVP · CPCMC(toluene)"),
])
def test_u4_short_protocol_labels(module, signature, geometry, expected):
    assert analysis.short_label(module, signature, geometry) == expected


def test_solvent_label_is_linear_on_long_input_echo():
    """O eco do input vem da saída importada, sem limite de tamanho: a leitura do %cpcm não pode ser quadrática."""
    import time

    start = time.perf_counter()
    label = analysis.short_label("dft", "ORCA 6.1.1 | ! B3LYP def2-SVP | " + "%cpcm " * 20000, None)
    assert time.perf_counter() - start < 1.0 and label == "DFT B3LYP/def2-SVP"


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




# ---------------------------------------------------------------- UX v2, lote 1B: gráfico, servidor (dados sintéticos)


def _xtb(polymer, n):
    return {**rec(polymer, n, "xTB GFN2", module="xtb", homo=-5.0, lumo=-3.0), "n_states": 0}


def test_ux2_default_n_is_the_most_complete():
    recs = [_xtb("P3HT", 1), _xtb("P3HT", 2), _xtb("PTQ10", 1), _xtb("PM6", 1), _xtb("D18", 1)]
    ov = analysis.overview(recs, {})
    assert ov["default_n"] == 1                                         # antes: o maior N (2), com 1 de 4
    assert ov["coverage"]["1"]["levels"] == 4 and ov["coverage"]["2"]["levels"] == 1
    tie = analysis.overview([_xtb("A", 1), _xtb("A", 2)], {})
    assert tie["default_n"] == 2                                        # empate: o maior N


def test_ux2_levels_names_what_is_missing():
    recs = [_xtb("P3HT", 1), _xtb("P3HT", 2), _xtb("PTQ10", 1), _xtb("PM6", 1), _xtb("D18", 1)]
    status = {"D18": {"state": "running"}, "PM6": {"state": "failed"}}
    out = analysis.levels(recs, {}, n_units=2, variant="truncated", expected=["D18", "P3HT", "PM6", "PTQ10"], status=status)
    assert [p["polymer"] for p in out["polymers"]] == ["P3HT"]
    assert out["missing"] == [{"polymer": "D18", "reason": "running"}, {"polymer": "PM6", "reason": "failed"},
                              {"polymer": "PTQ10", "reason": "no_n"}]
    assert analysis.levels(recs, {}, n_units=2, variant="truncated")["missing"] == []   # sem lista esperada, nada a dizer


def test_ux2_spectrum_display_window_holds_the_peak():
    states = [{"state": 1, "energy_eV": 5.99, "wavelength_nm": 207.0, "oscillator_strength": 0.4}]
    cur = analysis.display_spectrum(states, fwhm_nm=25)
    k = cur["intensity"].index(max(cur["intensity"]))
    assert 0 < k < len(cur["intensity"]) - 1 and cur["wavelength_nm"][0] < 207 < cur["wavelength_nm"][-1]
    assert cur["window_nm"] == [150.0, 260.0] and cur["sticks"] == states and not cur["cut"]


def test_ux2_display_window_follows_bright_states_only():
    """Estados escuros (f < 0,01) não esticam o eixo; ficam fora e são contados; a curva soma todos os estados."""
    from polycalc.parsers.spectra import gaussian_broaden

    states = [{"state": 1, "energy_eV": 3.1, "wavelength_nm": 400.0, "oscillator_strength": 0.8},
              {"state": 2, "energy_eV": 1.2, "wavelength_nm": 1033.0, "oscillator_strength": 0.001},
              {"state": 3, "energy_eV": 8.0, "wavelength_nm": 155.0, "oscillator_strength": 0.005}]
    cur = analysis.display_spectrum(states, fwhm_nm=25)
    assert cur["window_nm"] == [350.0, 450.0]
    assert (cur["n_below"], cur["n_above"], cur["n_bright_outside"], cur["n_bright"]) == (1, 1, 0, 1)
    same = gaussian_broaden([s["wavelength_nm"] for s in states], [s["oscillator_strength"] for s in states],
                            cur["wavelength_nm"], 25)
    assert cur["intensity"] == pytest.approx(list(same.round(6)), abs=1e-6)   # mesma soma de gaussianas da ciência
    common = analysis.display_spectrum(states, 25, window_nm=(300.0, 700.0))
    assert common["window_nm"] == [300.0, 700.0] and len(common["wavelength_nm"]) == 401


def test_ux2_science_window_untouched():
    from polycalc.parsers.spectra import DEFAULT_SETTINGS, summarize_states

    assert (DEFAULT_SETTINGS.wavelength_min_nm, DEFAULT_SETTINGS.wavelength_max_nm) == (250.0, 1200.0)
    assert DEFAULT_SETTINGS.oscillator_threshold == 0.01 and DEFAULT_SETTINGS.wavelength_step_nm == 1.0
    states = [{"state": 1, "energy_eV": 5.99, "wavelength_nm": 207.0, "oscillator_strength": 0.4}]
    analysis.display_spectrum(states)
    out = summarize_states(states)
    assert out["n_states_in_window"] == 0 and out["strongest_state_in_window"] is None   # descritor continua na janela 250–1200


@pytest.fixture()
def lab_1b(client):
    """Projeto com 3 polímeros: P3HT com ff, rdkit, xTB e TD-DFT (N = 1); PTQ10 com xTB (N = 1); D18 rodando no cluster."""
    from polycalc.db import CalculationRun, ExcitedState, PipelineRun, Project, Result

    from .test_api import new_project, seed

    uid = new_project(client)
    olig = {name: seed(client, uid, name, "truncated", {1: "C4H4S"}) for name in ("P3HT", "PTQ10", "D18")}
    db = client.app.state.db
    with db.session() as s:
        project = s.query(Project).filter_by(uid=uid).one()
        from polycalc.db import Oligomer

        def oid(name):
            return s.query(Oligomer).filter_by(uid=olig[name][1]).one().id

        def add(name, module, results=(), states=()):
            r = CalculationRun(oligomer_id=oid(name), module=module, mode="imported", status="completed",
                               protocol_signature=f"{module} teste")
            s.add(r)
            s.flush()
            for key, value in results:
                s.add(Result(run_id=r.id, oligomer_id=r.oligomer_id, module=module, key=key, value=value, status="ok"))
            for st in states:
                s.add(ExcitedState(run_id=r.id, **st))

        for module in ("ff", "rdkit", "mordred"):
            add("P3HT", module, [("n_atoms", 9.0)])
        for name in ("P3HT", "PTQ10"):
            add(name, "xtb", [("IP_eV", 6.0), ("EA_eV", 3.0), ("fundamental_gap_eV", 3.0)])
        add("P3HT", "tddft", [("HOMO_eV", -5.5), ("LUMO_eV", -2.0), ("gap_eV", 3.5)],
            [{"state": 1, "energy_eV": 6.2, "wavelength_nm": 200.0, "oscillator_strength": 0.5},
             {"state": 2, "energy_eV": 5.0, "wavelength_nm": 248.0, "oscillator_strength": 0.002}])
        d18 = s.query(Oligomer).filter_by(uid=olig["D18"][1]).one()
        s.add(PipelineRun(project_id=project.id, monomer_id=d18.template.monomer_id, name="D18", mode="remote",
                          status="running", stage_status={"D18_truncated_N1": {"xtb": "done", "tddft": "running"}}))
    return uid


def test_ux2_only_quantum_modules_reach_the_charts(client, lab_1b):
    ov = client.get(f"/api/projects/{lab_1b}/analysis/overview").json()
    assert {lb["module"] for lb in ov["labels"]} <= {"xtb", "dft", "tddft", "stda"}   # ff, rdkit, mordred fora
    assert ov["default_n"] == 1 and ov["coverage"]["1"]["spectra_polymers"] == ["P3HT"]
    assert ov["pending"] == ["D18"]
    d18 = next(x for x in ov["status"] if x["polymer"] == "D18")
    assert d18["state"] == "running" and d18["running"] == [{"stage": "tddft", "n_units": 1, "pattern": None}]
    lv = client.get(f"/api/projects/{lab_1b}/analysis/levels?n_units=1").json()
    assert [p["polymer"] for p in lv["polymers"]] == ["P3HT", "PTQ10"]
    assert lv["missing"] == [{"polymer": "D18", "reason": "running"}]
    only = client.get(f"/api/projects/{lab_1b}/analysis/levels?n_units=1&polymers=P3HT").json()
    assert only["missing"] == []                                        # filtro de polímeros vale para o "falta"


def test_ux2_spectra_endpoint_uses_the_display_window(client, lab_1b):
    sp = client.get(f"/api/projects/{lab_1b}/analysis/spectra?polymer=P3HT&n_units=1").json()
    (sr,) = sp["series"]
    assert sr["window_nm"] == [150.0, 250.0] and sr["wavelength_nm"][0] == 150.0     # antes: 250 (pico em 200 fora)
    assert [x["state"] for x in sr["sticks"]] == [1, 2] and sr["n_states"] == 2
    common = client.get(f"/api/projects/{lab_1b}/analysis/spectra?polymer=P3HT&n_units=1&window_min_nm=100&window_max_nm=600").json()
    assert common["series"][0]["window_nm"] == [100.0, 600.0]
    bad = client.get(f"/api/projects/{lab_1b}/analysis/spectra?polymer=P3HT&n_units=1&window_min_nm=10&window_max_nm=600")
    assert bad.status_code == 400
    run = sr["run_uid"]
    one = client.get(f"/api/runs/{run}/spectrum").json()
    assert one["window_nm"] == [150.0, 250.0] and "note" in one


# ---------------------------------------------------------------- UX v2, lote 1B: correções das revisões (THEMIS, IRIS, AEGIS)


@pytest.mark.parametrize(("wl", "window"), [(2300.0, (1900.0, 2000.0)), (30.0, (50.0, 150.0)), (1990.0, (1900.0, 2000.0)),
                                             (60.0, (50.0, 150.0)), (207.0, (150.0, 260.0))])
def test_ux2_display_window_never_inverts_nor_shrinks(wl, window):
    """THEMIS 1: o recorte em 50–2000 nm desloca a janela (lo < hi, vão ≥ 100 nm); antes, 2300 nm dava (2250, 2000)."""
    states = [{"state": 1, "energy_eV": 1239.84 / wl, "wavelength_nm": wl, "oscillator_strength": 0.5}]
    lo, hi = analysis.display_window(states, 25)
    assert (lo, hi) == window and lo < hi and hi - lo >= analysis.DISPLAY_MIN_SPAN_NM
    assert analysis.DISPLAY_LIMITS_NM[0] <= lo and hi <= analysis.DISPLAY_LIMITS_NM[1]
    cur = analysis.display_spectrum(states, 25)
    assert len(cur["wavelength_nm"]) == hi - lo + 1 and cur["n_bright"] == 1
    if not lo <= wl <= hi:                                        # estado claro existe, só está fora do eixo possível
        assert cur["sticks"] == [] and cur["n_bright_outside"] == 1


def test_ux2_package_ready_is_its_own_state(client, lab_1b):
    """IRIS (1B): pipeline em ``ready`` (pacote pronto para baixar) não é "rodando" nem entra em ``pending``."""
    from polycalc.db import MonomerUnit, PipelineRun, Project

    db = client.app.state.db
    with db.session() as s:
        project = s.query(Project).filter_by(uid=lab_1b).one()
        ptq = s.query(MonomerUnit).filter_by(project_id=project.id, name="PTQ10").one()
        s.add(PipelineRun(project_id=project.id, monomer_id=ptq.id, name="PTQ10", mode="package", status="ready",
                          stage_status={"PTQ10_truncated_N2": {"xtb": "pending"}}))
    ov = client.get(f"/api/projects/{lab_1b}/analysis/overview").json()
    assert ov["pending"] == ["D18"]                                     # PTQ10 não "roda"
    assert next(x for x in ov["status"] if x["polymer"] == "PTQ10")["state"] == "ready"
    lv = client.get(f"/api/projects/{lab_1b}/analysis/levels?n_units=2").json()
    assert {"polymer": "PTQ10", "reason": "ready"} in lv["missing"]
    assert ov["coverage"]["1"]["names"] == ["P3HT", "PTQ10"]           # quem tem algum resultado em N = 1


@pytest.mark.parametrize("fwhm", ["0", "-5", "201", "1e9", "nan", "inf"])
def test_ux2_run_spectrum_rejects_bad_fwhm(client, lab_1b, fwhm):
    """AEGIS (1B): /runs/{uid}/spectrum com FWHM fora de 1–200 nm responde 400, como a rota spectra (antes, 0 dava 500)."""
    run = client.get(f"/api/projects/{lab_1b}/analysis/spectra?polymer=P3HT&n_units=1").json()["series"][0]["run_uid"]
    r = client.get(f"/api/runs/{run}/spectrum?fwhm_nm={fwhm}")
    assert r.status_code == 400 and "FWHM" in r.json()["error"]["message"]
    bad = client.get(f"/api/projects/{lab_1b}/analysis/spectra?polymer=P3HT&n_units=1&fwhm_nm={fwhm}")
    assert bad.status_code == 400
    assert client.get(f"/api/runs/{run}/spectrum?fwhm_nm=200").status_code == 200


def test_gxtb_flag_survives_in_signature_and_label():
    """--gxtb termina em "xtb" mas é flag, não executável: precisa ficar na assinatura e separar o rótulo do GFN2."""
    from polycalc.services.calculations import protocol_signature

    def sig(call):
        return protocol_signature("xtb", {}, {"xtb_version": "6.7.1", "program_call": call}, {})

    gxtb = sig("/opt/exemplo/bin/xtb input.xyz --gxtb --opt tight --chrg 0")
    gfn2 = sig("/opt/exemplo/bin/xtb input.xyz --opt tight --chrg 0")
    assert gxtb == "xtb 6.7.1 | opt: --gxtb --opt tight --chrg 0"
    assert gfn2 == "xtb 6.7.1 | opt: --opt tight --chrg 0"
    assert analysis.short_label("xtb", gxtb, None) == "g-xTB"
    assert analysis.short_label("xtb", gfn2, None) == "xTB GFN2"


def test_convergence_range_with_and_without_smallest_n():
    def rec(n, value):
        return {"polymer": "A", "variant": "v", "n_units": n, "label": "L", "run_uid": f"R{n}", "module": "xtb",
                "quantities": {"gap": {"value": value}}}
    # gap(N) = 2 + 2/N exato nos N ≥ 2 e N = 1 fora da reta: as duas retas dão interceptos diferentes
    out = analysis.convergence([rec(1, 5.0), rec(2, 3.0), rec(3, 2 + 2 / 3), rec(4, 2.5)], "gap", "L")
    p = out["polymers"][0]
    assert p["fit_without_first"]["intercept"] == pytest.approx(2.0, abs=1e-9)
    assert p["range"][0] == pytest.approx(min(p["fit"]["intercept"], 2.0)) and p["range"][1] > p["range"][0]
    three = analysis.convergence([rec(1, 5.0), rec(2, 3.0), rec(4, 2.5)], "gap", "L")["polymers"][0]
    assert three["fit"] is not None and three["fit_without_first"] is None and three["range"] is None


def test_hidden_series_file(tmp_path):
    import json
    from types import SimpleNamespace

    (tmp_path / analysis.HIDDEN_SERIES_FILE).write_text(json.dumps({"EST-A": ["velha"]}), encoding="utf-8")
    analysis.configure_hidden_series(tmp_path)
    try:
        assert analysis.hidden_labels(SimpleNamespace(code="EST-A", uid="X")) == {"velha"}
        assert analysis.hidden_labels(SimpleNamespace(code=None, uid="Y")) == set()
        (tmp_path / analysis.HIDDEN_SERIES_FILE).write_text("{quebrado", encoding="utf-8")
        assert analysis.hidden_labels(SimpleNamespace(code="EST-A", uid="X")) == set()
    finally:
        analysis.configure_hidden_series(None)


def test_hidden_series_only_leave_the_screen(client, lab_1b, settings):
    """series_ocultas.json tira a série das rotas de exibição e diz quais saíram; o collect (exportação, estágio 7) fica completo."""
    import json

    from polycalc.db import Project

    labels = {lb["module"]: lb["label"] for lb in client.get(f"/api/projects/{lab_1b}/analysis/overview").json()["labels"]}
    (settings.home / analysis.HIDDEN_SERIES_FILE).write_text(json.dumps({lab_1b: [labels["tddft"], "de outro estudo"]}),
                                                             encoding="utf-8")
    ov = client.get(f"/api/projects/{lab_1b}/analysis/overview").json()
    assert ov["hidden"] == [labels["tddft"]] and labels["tddft"] not in {lb["label"] for lb in ov["labels"]}
    sp = client.get(f"/api/projects/{lab_1b}/analysis/spectra?polymer=P3HT&n_units=1").json()
    assert sp["series"] == [] and sp["hidden"] == [labels["tddft"]]
    with client.app.state.db.session() as s:
        project = s.query(Project).filter_by(uid=lab_1b).one()
        assert labels["tddft"] in {r["label"] for r in analysis.collect(s, project)}


def test_series_config_hides_and_renames(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from polycalc.services import analysis as an

    (tmp_path / an.HIDDEN_SERIES_FILE).write_text(json.dumps({
        "EST-A": {"ocultar": ["velha"], "renomear": {"sTDA · xtb": "sTDA · g-xTB", "vazio": " "}},
        "EST-B": ["outra"]}), encoding="utf-8")
    an.configure_hidden_series(tmp_path)
    try:
        a, b = SimpleNamespace(code="EST-A", uid="PRJ-A"), SimpleNamespace(code=None, uid="EST-B")
        assert an.hidden_labels(a) == {"velha"} and an.label_aliases(a) == {"sTDA · xtb": "sTDA · g-xTB"}
        assert an.hidden_labels(b) == {"outra"} and an.label_aliases(b) == {}
    finally:
        an.configure_hidden_series(None)


def test_rename_that_collides_is_refused():
    """Renomear para um rótulo que já existe (ou dar o mesmo nome a duas séries) juntaria séries: fica recusado."""
    import json
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace

    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / analysis.HIDDEN_SERIES_FILE).write_text(json.dumps({"EST-A": {"renomear": {
            "xTB GFN2": "g-xTB", "sTDA · a": "Novo", "sTDA · b": "Novo", "sTDA · c": "Outro"}}}), encoding="utf-8")
        analysis.configure_hidden_series(Path(tmp))
        try:
            valid, refused = analysis.display_names(SimpleNamespace(code="EST-A", uid="X"),
                                                     {"xTB GFN2", "g-xTB", "sTDA · a", "sTDA · b", "sTDA · c"})
        finally:
            analysis.configure_hidden_series(None)
    assert valid == {"sTDA · a": "Novo", "sTDA · c": "Outro"}
    assert len(refused) == 2 and any("g-xTB" in r and "já existe" in r for r in refused) and any("sTDA · b" in r for r in refused)


def test_rename_applies_on_screen_routes_only(client, lab_1b, settings):
    """O nome novo aparece no overview e nos espectros; o collect (exportação, estágio 7) guarda o rótulo original."""
    import json

    from polycalc.db import Project

    labels = {lb["module"]: lb["label"] for lb in client.get(f"/api/projects/{lab_1b}/analysis/overview").json()["labels"]}
    (settings.home / analysis.HIDDEN_SERIES_FILE).write_text(json.dumps({lab_1b: {"renomear": {
        labels["tddft"]: "TD-DFT (nome de exibição)", labels["xtb"]: labels["tddft"]}}}), encoding="utf-8")
    ov = client.get(f"/api/projects/{lab_1b}/analysis/overview").json()
    assert {lb["label"] for lb in ov["labels"]} == {"TD-DFT (nome de exibição)", labels["xtb"]}   # colisão recusada
    assert len(ov["renames_refused"]) == 1
    sp = client.get(f"/api/projects/{lab_1b}/analysis/spectra?polymer=P3HT&n_units=1").json()
    assert [x["label"] for x in sp["series"]] == ["TD-DFT (nome de exibição)"]
    with client.app.state.db.session() as s:
        project = s.query(Project).filter_by(uid=lab_1b).one()
        assert labels["tddft"] in {r["label"] for r in analysis.collect(s, project)}


def test_study_files_match_by_uid_and_unique_code_only(client, settings):
    """Dois estudos com o mesmo código: as linhas marcadas com o código não aparecem em nenhum (só pelo uid), com aviso;
    renomeações e séries ocultas marcadas com o código também não valem (o código não é único)."""
    import json

    from polycalc.services import external
    from polycalc.services import structures as S

    with client.app.state.db.session() as s:
        first = S.create_project(s, {"name": "Original", "code": "COD-1"}).uid
        second = S.create_project(s, {"name": "Copia", "code": "COD-1"}).uid
        alone = S.create_project(s, {"name": "Unico", "code": "COD-2"}).uid
    (settings.home / external.FILE_NAME).write_text(
        "estudo,polimero,variante,n,metodo,grandeza,valor,unidade,fonte,sha256,nota\n"
        "COD-1,Poli,,1,M,IP,1.0,eV,privado.csv,,nota privada\n"
        f"{first},Poli,,1,M,EA,2.0,eV,meu.csv,,\n"
        "COD-2,Poli,,1,M,IP,3.0,eV,unico.csv,,\n", encoding="utf-8")
    (settings.home / external.CURVES_FILE).write_text(
        "estudo,polimero,curva,comprimento_nm,intensidade,fonte,sha256,nota\nCOD-1,Poli,Filme,400,1,c.csv,,\n",
        encoding="utf-8")
    (settings.home / analysis.HIDDEN_SERIES_FILE).write_text(
        json.dumps({"COD-1": {"renomear": {"a": "z", "b": "z"}}, "COD-2": {"renomear": {"a": "z", "b": "z"}}}), encoding="utf-8")
    ext = client.get(f"/api/projects/{second}/analysis/external").json()
    assert ext["rows"] == [] and any("mais de um estudo" in e for e in ext["errors"])
    mine = client.get(f"/api/projects/{first}/analysis/external").json()
    assert [r["quantity"] for r in mine["rows"]] == ["EA"]                       # pelo uid, sim; pelo código, não
    curves = client.get(f"/api/projects/{second}/analysis/experimental-curves").json()
    assert curves["curves"] == [] and any("mais de um estudo" in e for e in curves["errors"])
    assert client.get(f"/api/projects/{second}/analysis/overview").json()["renames_refused"] == []
    assert [r["quantity"] for r in client.get(f"/api/projects/{alone}/analysis/external").json()["rows"]] == ["IP"]
    assert len(client.get(f"/api/projects/{alone}/analysis/overview").json()["renames_refused"]) == 1   # código único vale


def test_parity_flags_pair_when_either_side_has_a_flag_and_reports_both_summaries():
    """Pedido 1616 (adendo 2), item 3: par marcado quando qualquer lado tem bandeira; resumo com e sem eles."""
    rows = [rec(p, 4, lab, homo=v) for p, lab, v in (("A", "X", -6.0), ("A", "Y", -5.8), ("B", "X", -5.0),
                                                     ("B", "Y", -5.1), ("C", "X", -5.5), ("C", "Y", -5.6),
                                                     ("E", "X", -6.2), ("E", "Y", -5.2))]
    by = {(r["polymer"], r["label"]): r for r in rows}
    by[("E", "Y")]["status"] = "completed_with_warnings"          # só o lado y
    by[("C", "X")]["structure_match"] = False                     # só o lado x
    out = analysis.parity(rows, "homo", "X", "Y", n_units=4)
    flagged = {p["polymer"]: p["flags"] for p in out["points"] if p["flagged"]}
    assert flagged == {"C": ["X: fórmula da saída não confere com a esperada"], "E": ["Y: concluído com aviso"]}
    assert len(out["points"]) == 4 and out["n_flagged"] == 2           # nenhum par some do gráfico
    assert out["stats"]["n"] == 4 and out["stats"]["mae"] == pytest.approx((0.2 + 0.1 + 0.1 + 1.0) / 4)
    assert out["stats_unflagged"] is None and "2" in out["reason_unflagged"]   # sobram A e B
    by[("C", "X")]["structure_match"] = True
    out = analysis.parity(rows, "homo", "X", "Y", n_units=4)
    assert out["n_flagged"] == 1 and out["stats_unflagged"]["n"] == 3
    assert out["stats_unflagged"]["mae"] == pytest.approx((0.2 + 0.1 + 0.1) / 3)
    assert analysis.record_flags({"status": "completed", "structure_match": None}) == []
