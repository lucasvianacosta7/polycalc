"""Escala de referência dos HOMO/LUMO experimentais (pedido 1205).

Tudo aqui é fictício: polímeros P1–P4, escalas "Escala A/B/C" e níveis de referência escolhidos só para a conta
ficar exata à mão (não são valores de nenhum par redox real). A regra testada:
``E_alvo = E_fonte + (ref_alvo − ref_fonte)``, só em HOMO e LUMO absolutos; gap não muda; fonte sem referência nunca
é convertida; a comparação avisa ao juntar escalas ou valores sem escala, sem bloquear.
"""

from __future__ import annotations

import pytest

from polycalc import presets
from polycalc.db import Database, ExperimentalValue
from polycalc.db.migrate import ensure_schema
from polycalc.services import analysis
from polycalc.services import experimental as X
from polycalc.services import structures as S

from .test_analysis import client  # noqa: F401  (fixture do app com login)

CSV = ("polímero,E HOMO (eV),E LUMO (eV),Eg (eV),escala_referencia,ref_vs_vacuo_eV\n"
       'P1,"-20,0","-17,0","3,0",Escala A,"-1,0"\n'
       'P2,"-21,0","-18,5","2,5",Escala B,"-2,0"\n'
       'P3,"-22,0","-19,0","3,0",,\n'
       'P4,"-23,0","-20,0","3,0",Escala C,\n')
TARGET = {"label": "Alvo", "ref_eV": -3.0}


@pytest.fixture()
def project(settings):
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        proj = S.create_project(s, {"name": "Escalas", "code": "ESC"})
        report = X.import_csv(s, proj, CSV, "exp.csv")
        yield s, proj, report


def _rec(polymer, label="M", **values):
    return {"polymer": polymer, "variant": "full", "n_units": 2, "module": "dft", "label": label, "protocol": label,
            "geometry": None, "run_uid": f"RUN-{polymer}-{label}", "oligomer_uid": f"OLI-{polymer}",
            "quantities": {k: {"value": v, "origin": "teste"} for k, v in values.items()}}


RECORDS = [_rec(p, homo=-5.0, lumo=-2.0, gap=3.0) for p in ("P1", "P2", "P3", "P4")]


def test_import_keeps_the_scale_of_each_row(project):
    s, proj, report = project
    rows = {(r.polymer, r.key): r for r in s.query(ExperimentalValue).filter_by(project_id=proj.id)}
    assert report["scale_refused"] == [] and report["keys"] == ["Eg_eV", "HOMO_eV", "LUMO_eV"]  # escala não é grandeza
    assert (rows[("P1", "HOMO_eV")].scale_label, rows[("P1", "HOMO_eV")].ref_vs_vacuum_eV) == ("Escala A", -1.0)
    assert (rows[("P3", "HOMO_eV")].scale_label, rows[("P3", "HOMO_eV")].ref_vs_vacuum_eV) == (None, None)
    assert (rows[("P4", "LUMO_eV")].scale_label, rows[("P4", "LUMO_eV")].ref_vs_vacuum_eV) == ("Escala C", None)


def test_conversion_between_two_fictitious_scales_recovers_the_expected_value(project):
    s, proj, _ = project
    out = X.summary(s, proj, target=TARGET)
    # P1: −20 + (−3 − (−1)) = −22; P2: −21 + (−3 − (−2)) = −22.
    assert out["P1"]["HOMO_eV"]["mean"] == pytest.approx(-22.0) and out["P1"]["LUMO_eV"]["mean"] == pytest.approx(-19.0)
    assert out["P2"]["HOMO_eV"]["mean"] == pytest.approx(-22.0) and out["P2"]["LUMO_eV"]["mean"] == pytest.approx(-19.5)
    # Ida e volta: da escala B para a A dá o mesmo que a fonte A teria escrito.
    back = X.summary(s, proj, target={"label": "Escala A", "ref_eV": -1.0})
    assert back["P1"]["HOMO_eV"]["mean"] == pytest.approx(-20.0) and back["P2"]["HOMO_eV"]["mean"] == pytest.approx(-20.0)
    assert out["P1"]["HOMO_eV"]["n_converted"] == 1 and out["P1"]["HOMO_eV"]["scales"][0]["converted"] is True


def test_gap_and_same_source_differences_do_not_change(project):
    s, proj, _ = project
    plain, conv = X.summary(s, proj), X.summary(s, proj, target=TARGET)
    for p in ("P1", "P2", "P3", "P4"):
        assert conv[p]["Eg_eV"] == plain[p]["Eg_eV"]                                   # gap nunca é convertido
        diff = conv[p]["LUMO_eV"]["mean"] - conv[p]["HOMO_eV"]["mean"]
        assert diff == pytest.approx(plain[p]["LUMO_eV"]["mean"] - plain[p]["HOMO_eV"]["mean"])
    assert "scales" not in conv["P1"]["Eg_eV"]


def test_source_without_reference_is_never_converted(project):
    s, proj, _ = project
    plain, conv = X.summary(s, proj), X.summary(s, proj, target=TARGET)
    for p in ("P3", "P4"):                                       # sem escala; só rótulo, sem número
        assert conv[p]["HOMO_eV"]["mean"] == plain[p]["HOMO_eV"]["mean"]
        assert conv[p]["HOMO_eV"]["n_converted"] == 0
    assert conv["P3"]["HOMO_eV"]["n_without_scale"] == 1 and conv["P4"]["HOMO_eV"]["n_without_scale"] == 0


def test_without_target_nothing_moves(project):
    s, proj, _ = project
    out = X.summary(s, proj)
    assert out["P1"]["HOMO_eV"]["mean"] == pytest.approx(-20.0) and out["P2"]["HOMO_eV"]["mean"] == pytest.approx(-21.0)
    assert all(not sc["converted"] for p in out.values() for sc in p["HOMO_eV"]["scales"])


def test_note_warns_on_mixed_scales_and_on_missing_scale(project):
    s, proj, _ = project
    exp = X.summary(s, proj)
    out = analysis.versus_experimental(RECORDS, exp, "homo", "HOMO_eV", n_units=2)
    note = out["scale_note"]
    assert "escalas de referência diferentes" in note
    assert "Escala A (−1 eV)" in note and "Escala B (−2 eV)" in note and "Escala C" in note
    assert "Sem escala de referência informada: P3." in note
    assert out["series"][0]["stats"] is not None                        # aviso não bloqueia a comparação
    gap = analysis.versus_experimental(RECORDS, exp, "gap", "Eg_eV", n_units=2)
    assert gap["scale_note"] is None                                     # gap não depende da escala


def test_note_with_target_counts_conversions_and_still_flags_unconverted(project):
    s, proj, _ = project
    exp = X.summary(s, proj, target=TARGET)
    only_converted = analysis.versus_experimental(RECORDS[:2], exp, "homo", "HOMO_eV", n_units=2)["scale_note"]
    assert only_converted == "HOMO/LUMO experimentais na escala-alvo Alvo (−3 eV): 2 de 2 valores convertidos."
    note = analysis.levels(RECORDS, exp, n_units=2)["scale_note"]
    assert "4 de 8 valores convertidos" in note                          # HOMO e LUMO de P1 e P2
    assert "Alvo (−3 eV); Escala C" in note                               # P4 tem só o rótulo: fica na escala dela
    assert "Sem escala de referência informada: P3." in note


def test_single_scale_with_every_value_labelled_says_nothing(project):
    s, proj, _ = project
    exp = X.summary(s, proj)
    assert analysis.versus_experimental(RECORDS[:1], exp, "homo", "HOMO_eV", n_units=2)["scale_note"] is None


def test_note_on_hand_built_summary_without_scale_fields_counts_as_missing():
    exp = {"P1": {"HOMO_eV": {"mean": -5.0, "std": None, "n": 1}}}
    note = analysis.versus_experimental(RECORDS[:1], exp, "homo", "HOMO_eV", n_units=2)["scale_note"]
    assert note == "Sem escala de referência informada: P1. Esses valores entram como vieram, sem conversão."


def test_reference_must_be_a_finite_negative_number(settings):
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    csv = ("polymer,HOMO,escala,ref vs vácuo (eV)\n"
           'P1,-20,"Escala\x07 A",1\n'
           "P2,-20,Escala B,0\n"
           "P3,-20,Escala B,abc\n"
           "P4,-20,Escala B,nan\n"
           f"P5,-20,{'x' * 90},-1\n")
    with db.session() as s:
        proj = S.create_project(s, {"name": "Recusas", "code": "REC"})
        report = X.import_csv(s, proj, csv, "r.csv")
        rows = {r.polymer: r for r in s.query(ExperimentalValue).filter_by(project_id=proj.id)}
    assert report["scale_refused"] == ["P1", "P2", "P3", "P4"]
    assert rows["P1"].ref_vs_vacuum_eV is None and rows["P1"].scale_label == "Escala A"   # controle removido
    assert rows["P5"].ref_vs_vacuum_eV == -1.0 and rows["P5"].scale_label == "x" * 60      # rótulo com teto


@pytest.mark.parametrize("raw", [
    {"escala_referencia": "Alvo", "ref_vs_vacuo_eV": 1.0},
    {"escala_referencia": "Alvo", "ref_vs_vacuo_eV": 0},
    {"escala_referencia": "Alvo", "ref_vs_vacuo_eV": True},
    {"escala_referencia": "Alvo", "ref_vs_vacuo_eV": "-3"},
    {"escala_referencia": "Alvo", "ref_vs_vacuo_eV": float("nan")},
    {"escala_referencia": "Alvo", "ref_vs_vacuo_eV": float("-inf")},
    {"escala_referencia": "", "ref_vs_vacuo_eV": -3.0},
    {"escala_referencia": "x" * 61, "ref_vs_vacuo_eV": -3.0},
    {"escala_referencia": "Alvo"},
    {"escala_referencia": "Alvo", "ref_vs_vacuo_eV": -3.0, "outro": 1},
    ["Alvo", -3.0],
])
def test_presets_refuse_a_malformed_target_scale(raw):
    with pytest.raises(presets.PresetsError):
        presets.validate({"format": presets.FORMAT, "experimental_target_scale": raw})


def test_presets_carry_the_target_scale_and_neutral_has_none():
    presets.reset()
    assert presets.target_scale() is None                                 # padrão neutro: nenhuma conversão
    presets.apply({"format": presets.FORMAT, "experimental_target_scale": {"escala_referencia": "Alvo",
                                                                            "ref_vs_vacuo_eV": -3}})
    assert presets.target_scale() == {"label": "Alvo", "ref_eV": -3.0}
    presets.apply({"format": presets.FORMAT})
    assert presets.target_scale() is None                                 # pacote sem escala-alvo: volta ao neutro
    presets.apply({"format": presets.FORMAT, "experimental_target_scale": {"escala_referencia": "Alvo",
                                                                            "ref_vs_vacuo_eV": -3}})
    presets.reset()
    assert presets.target_scale() is None


def test_api_import_reports_refusals_and_summary_carries_target(client, monkeypatch):  # noqa: F811
    from .test_api import new_project

    project = new_project(client, "Escalas API")
    bad = CSV + "P5,-20,-17,3,Escala A,2\n"
    report = client.post(f"/api/projects/{project}/experimental/import-csv",
                         json={"content": bad, "filename": "exp.csv"}).json()
    assert report["scale_refused"] == ["P5"]
    data = client.get(f"/api/projects/{project}/experimental").json()
    assert data["target_scale"] is None and data["polymers"]["P1"]["HOMO_eV"]["mean"] == pytest.approx(-20.0)
    presets.apply({"format": presets.FORMAT,
                   "experimental_target_scale": {"escala_referencia": "Alvo", "ref_vs_vacuo_eV": -3.0}})
    data = client.get(f"/api/projects/{project}/experimental").json()
    assert data["target_scale"] == {"label": "Alvo", "ref_eV": -3.0}
    assert data["polymers"]["P1"]["HOMO_eV"]["mean"] == pytest.approx(-22.0)
    assert data["polymers"]["P1"]["Eg_eV"]["mean"] == pytest.approx(3.0)
    # As rotas de análise usam a mesma escala-alvo (registros calculados fictícios, sem passar pelo banco).
    monkeypatch.setattr(analysis, "collect", lambda s, project: [dict(r) for r in RECORDS])
    levels = client.get(f"/api/projects/{project}/analysis/levels", params={"n_units": 2}).json()
    assert "escala-alvo Alvo (−3 eV): 4 de 8 valores convertidos" in levels["scale_note"]
    cost = client.get(f"/api/projects/{project}/analysis/cost",
                      params={"quantity": "homo", "exp_key": "HOMO_eV", "n_units": 2}).json()
    assert "escala-alvo Alvo (−3 eV): 2 de 4" in cost["scale_note"] and "wavefunction_note" in cost
    gap = client.get(f"/api/projects/{project}/analysis/cost",
                     params={"quantity": "gap", "exp_key": "Eg_eV", "n_units": 2}).json()
    assert gap["scale_note"] is None
