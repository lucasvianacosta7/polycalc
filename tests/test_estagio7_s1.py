"""Distância ao S₁ e bandeira em todo máximo da curva alargada (pedido 1621, item 1): máximo da banda de menor energia,
máximo global e máximo da janela, em toda linha de toda série; limite vindo da opção ou do pacote de padrões local, sem
padrão. Estados sintéticos, números inventados (nenhum limite real)."""

from __future__ import annotations

import json
import math

import pytest

from polycalc import presets
from polycalc.services import estagio7 as E7

# S₁ escuro em 1,7 eV; banda de menor energia em 2,0 eV; máximo global em 2,4 eV. FWHM de 0,1 eV: gaussianas separadas.
STATES = [{"state": 1, "energy_eV": 1.7, "oscillator_strength": 0.0},
          {"state": 2, "energy_eV": 2.0, "oscillator_strength": 0.3},
          {"state": 3, "energy_eV": 2.4, "oscillator_strength": 1.0}]


@pytest.fixture(autouse=True)
def _sem_pacote_de_padroes(monkeypatch):
    """Nenhum pacote do computador de quem roda os testes entra: só o que cada teste escrever."""
    monkeypatch.delenv("POLYCALC_PRESETS_FILE", raising=False)
    monkeypatch.setattr("polycalc.services.updates.source_root", lambda: None)


def _row(states=STATES, limit=None):
    energy, spec = E7.broaden_energy(states, 0.1)
    row = {**E7.lowest_state(states), **E7.band_descriptors(energy, spec)}
    row.update(E7.s1_distances(row, limit))
    return row


def test_distancia_sai_sem_limite_e_a_bandeira_fica_vazia():
    r = _row()
    assert r["s1_eV"] == pytest.approx(1.7)
    assert r["band_max_minus_s1_eV"] == pytest.approx(0.3, abs=1e-9)
    assert r["global_max_minus_s1_eV"] == pytest.approx(0.7, abs=1e-9)
    assert r["s1_limit_eV"] is None
    assert r["band_max_far_from_s1"] is None and r["global_max_far_from_s1"] is None


@pytest.mark.parametrize(("limit", "band", "glob"), [(0.0, True, True), (0.17, True, True), (0.53, False, True),
                                                     (0.91, False, False)])
def test_bandeira_de_cada_maximo_com_o_limite(limit, band, glob):
    r = _row(limit=limit)
    assert (r["band_max_far_from_s1"], r["global_max_far_from_s1"]) == (band, glob)
    assert r["s1_limit_eV"] == limit


def test_distancia_e_assinada_e_a_bandeira_usa_o_modulo():
    d = E7.s1_distances({"s1_eV": 2.5, "band_max_eV": 2.0, "global_max_eV": 2.6}, 0.3)
    assert d["band_max_minus_s1_eV"] == pytest.approx(-0.5) and d["band_max_far_from_s1"] is True
    assert d["global_max_minus_s1_eV"] == pytest.approx(0.1) and d["global_max_far_from_s1"] is False


def test_igual_ao_limite_nao_marca():
    d = E7.s1_distances({"s1_eV": 2.0, "band_max_eV": 2.25, "global_max_eV": 2.25}, 0.25)
    assert d["band_max_far_from_s1"] is False


@pytest.mark.parametrize("row", [{}, {"s1_eV": None, "band_max_eV": 2.0, "global_max_eV": 2.0},
                                 {"s1_eV": math.nan, "band_max_eV": 2.0, "global_max_eV": 2.0},
                                 {"s1_eV": 2.0, "band_max_eV": None, "global_max_eV": math.inf},
                                 {"s1_eV": True, "band_max_eV": 2.0, "global_max_eV": 2.0}])
def test_sem_s1_ou_sem_maximo_fica_vazio(row):
    d = E7.s1_distances(row, 0.1)
    assert [d[k] for k in E7.S1_KEYS if k != "s1_limit_eV"] == [None] * 4


def test_espectro_sem_maximo_fica_vazio():
    r = _row([{"state": 1, "energy_eV": 2.0, "oscillator_strength": 0.0}], limit=0.1)
    assert r["band_max_eV"] is None and r["band_max_minus_s1_eV"] is None and r["band_max_far_from_s1"] is None


@pytest.mark.parametrize("limit", [-0.01, math.nan, math.inf, True, "0.2"])
def test_limite_invalido_e_recusado(limit):
    with pytest.raises(ValueError, match="zero ou maior"):
        E7.s1_distances({}, limit)
    with pytest.raises(ValueError, match="zero ou maior"):
        E7.check_window(None, limit)


def test_limite_vale_sem_janela_e_o_da_troca_continua_pedindo_janela():
    E7.check_window(None, 0.2)
    with pytest.raises(ValueError, match="só vale com uma janela"):
        E7.check_window(None, None, 0.2)


def test_o_limite_marca_tambem_o_maximo_da_janela():
    energy, spec = E7.broaden_energy(STATES, 0.1)
    d = E7.window_descriptors(energy, spec, STATES, (2.2, 2.6), 1.7, 0.53)
    assert d["window_max_minus_s1_eV"] == pytest.approx(0.7, abs=1e-9) and d["far_from_s1"] is True


# --------------------------------------------------------------------------- #
# Pacote de padrões: spectral_flags.s1_distance_limit_eV
# --------------------------------------------------------------------------- #

def _pack(**extra):
    return {"format": presets.FORMAT, "name": "teste", "version": "0", **extra}


def test_pacote_aceita_o_limite():
    presets.validate(_pack(spectral_flags={"s1_distance_limit_eV": 0.37}))
    presets.validate(_pack(spectral_flags={"s1_distance_limit_eV": 0}))
    presets.validate(_pack(spectral_flags={}))


@pytest.mark.parametrize("sf", [{"s1_distance_limit_eV": -0.1}, {"s1_distance_limit_eV": True},
                                {"s1_distance_limit_eV": "0.3"}, {"s1_distance_limit_eV": None},
                                {"s1_distance_limit_eV": 10 ** 400}, {"outro": 0.3}, [0.3], 0.3])
def test_pacote_recusa_limite_malformado(sf):
    with pytest.raises(presets.PresetsError, match="spectral_flags"):
        presets.validate(_pack(spectral_flags=sf))


def test_limite_do_pacote_local(tmp_path, monkeypatch):
    home, before = tmp_path / "home", presets.status()
    assert presets.spectral_s1_limit(home) == (None, "nenhum", None)
    pack = tmp_path / "presets.json"
    monkeypatch.setenv("POLYCALC_PRESETS_FILE", str(pack))
    pack.write_text(json.dumps(_pack(spectral_flags={"s1_distance_limit_eV": 0.37})), encoding="utf-8")
    assert presets.spectral_s1_limit(home) == (0.37, "pacote", None)
    pack.write_text(json.dumps(_pack()), encoding="utf-8")
    assert presets.spectral_s1_limit(home) == (None, "nenhum", None)
    pack.write_text(json.dumps(_pack(spectral_flags={"s1_distance_limit_eV": -1})), encoding="utf-8")
    limit, origin, note = presets.spectral_s1_limit(home)
    assert (limit, origin) == (None, "nenhum") and "recusado" in note and "Sem limite" in note
    installed = home / "presets"
    installed.mkdir(parents=True)
    (installed / presets.FILENAME).write_text(json.dumps(_pack(spectral_flags={"s1_distance_limit_eV": 0.11})),
                                              encoding="utf-8")
    assert presets.spectral_s1_limit(home) == (0.11, "pacote", None)      # o instalado na home vale primeiro
    assert presets.status() == before                                       # ler o limite não aplica o pacote


# --------------------------------------------------------------------------- #
# CLI: toda linha de toda série
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(settings):
    from starlette.testclient import TestClient

    from polycalc.api import create_app
    from polycalc.db import Database
    from polycalc.runners import InlineRunner

    from .conftest import login

    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        yield c


def _rows(path):
    import csv

    text = path.read_text(encoding="utf-8-sig")
    return list(csv.DictReader(line for line in text.splitlines() if not line.startswith("#")))


def _seed(client):
    from polycalc.db import CalculationRun, ExcitedState, Oligomer

    from .test_api import new_project, seed

    uid = new_project(client)
    oligs = seed(client, uid, "PolSintetico", "truncated", {1: "C4H4S", 2: "C8H6S2"})
    # Duas séries de protocolo/geometria em dois tamanhos. S₁ escuro; banda e global separados do S₁.
    spectra = {(1, None): ((1.7, 0.0), (2.0, 0.3), (2.4, 1.0)), (2, None): ((1.6, 0.0), (1.9, 0.3), (2.3, 1.0)),
               (1, "geo-b"): ((1.8, 0.0), (1.9, 1.0)), (2, "geo-b"): ((1.75, 0.0), (1.85, 1.0))}
    with client.app.state.db.session() as s:
        for (n, geometry), states in spectra.items():
            run = CalculationRun(oligomer_id=s.query(Oligomer).filter_by(uid=oligs[n]).one().id, module="stda",
                                 mode="imported", status="completed", protocol_signature="stda teste",
                                 parameters={"geometry": geometry} if geometry else {})
            s.add(run)
            s.flush()
            for i, (en, f) in enumerate(states, start=1):
                s.add(ExcitedState(run_id=run.id, state=i, energy_eV=en, wavelength_nm=1239.84198 / en,
                                   oscillator_strength=f))
    return uid


EXPECTED = {("sTDA", 1): (0.3, 0.7), ("sTDA", 2): (0.3, 0.7), ("sTDA · geo-b", 1): (0.1, 0.1),
            ("sTDA · geo-b", 2): (0.1, 0.1)}


def _by_series(out):
    return {(r["label"], int(r["n_units"])): r for r in _rows(out / "estagio7_espectros.csv")}


def test_cli_toda_serie_sai_com_a_distancia_e_sem_limite_a_bandeira_vazia(client, settings, tmp_path, capsys):
    from polycalc.cli import main as cli_main

    uid, out = _seed(client), tmp_path / "e7"
    assert cli_main(["estagio7", uid, "--saida", str(out), "--home", str(settings.home), "--fwhm", "0.1"]) == 0
    text = capsys.readouterr().out
    assert "Distância ao S₁: sem limite (bandeiras vazias)" in text and "far_from_s1" not in text
    rows = _by_series(out)
    assert set(rows) == set(EXPECTED)
    for key, (band, glob) in EXPECTED.items():
        assert float(rows[key]["band_max_minus_s1_eV"]) == pytest.approx(band, abs=1e-9), key
        assert float(rows[key]["global_max_minus_s1_eV"]) == pytest.approx(glob, abs=1e-9), key
        assert [rows[key][k] for k in ("s1_limit_eV", "band_max_far_from_s1", "global_max_far_from_s1")] == [""] * 3


def test_cli_limite_do_pacote_local_e_a_opcao_por_cima(client, settings, tmp_path, capsys, monkeypatch):
    from polycalc.cli import main as cli_main

    uid, out = _seed(client), tmp_path / "e7"
    pack = tmp_path / "presets.json"
    pack.write_text(json.dumps(_pack(spectral_flags={"s1_distance_limit_eV": 0.53})), encoding="utf-8")
    monkeypatch.setenv("POLYCALC_PRESETS_FILE", str(pack))
    args = ["estagio7", uid, "--saida", str(out), "--home", str(settings.home), "--fwhm", "0.1"]

    assert cli_main(args) == 0
    text = capsys.readouterr().out
    assert "Limite de distância ao S₁: 0.53 eV (pacote de padrões)." in text
    assert "2 espectro(s) com o máximo global longe do S₁ (global_max_far_from_s1)" in text
    assert "band_max_far_from_s1" not in text
    rows = _by_series(out)
    assert {k: (r["band_max_far_from_s1"], r["global_max_far_from_s1"]) for k, r in rows.items()} == {
        ("sTDA", 1): ("False", "True"), ("sTDA", 2): ("False", "True"),
        ("sTDA · geo-b", 1): ("False", "False"), ("sTDA · geo-b", 2): ("False", "False")}
    assert {r["s1_limit_eV"] for r in rows.values()} == {"0.53"}

    assert cli_main([*args, "--limite-s1-eV", "0.05"]) == 0                 # a opção vale por cima do pacote
    text = capsys.readouterr().out
    assert "Limite de distância ao S₁: 0.05 eV (opção --limite-s1-eV)." in text
    assert "4 espectro(s) com o máximo da banda de menor energia longe do S₁ (band_max_far_from_s1)" in text
    assert {r["band_max_far_from_s1"] for r in _by_series(out).values()} == {"True"}

    assert cli_main([*args, "--janela-eV", "2.2", "2.5"]) == 0                # o da janela usa o mesmo limite
    capsys.readouterr()
    rows = _by_series(out)
    assert rows[("sTDA", 1)]["far_from_s1"] == "True"


def test_cli_pacote_recusado_avisa_e_segue_sem_limite(client, settings, tmp_path, capsys, monkeypatch):
    from polycalc.cli import main as cli_main

    uid, out = _seed(client), tmp_path / "e7"
    pack = tmp_path / "presets.json"
    pack.write_text(json.dumps({**_pack(spectral_flags={"s1_distance_limit_eV": 0.53}), "x\x1b]0;y": 1}),
                    encoding="utf-8")                                       # campo desconhecido com escape: recusado
    monkeypatch.setenv("POLYCALC_PRESETS_FILE", str(pack))
    assert cli_main(["estagio7", uid, "--saida", str(out), "--home", str(settings.home), "--fwhm", "0.1"]) == 0
    captured = capsys.readouterr()
    assert "Pacote de padrões recusado" in captured.err and "\x1b" not in captured.err
    assert "sem limite (bandeiras vazias)" in captured.out
    assert {r["band_max_far_from_s1"] for r in _by_series(out).values()} == {""}


def test_cli_limite_negativo_e_recusado(client, settings, tmp_path, capsys):
    from polycalc.cli import main as cli_main

    uid = _seed(client)
    assert cli_main(["estagio7", uid, "--saida", str(tmp_path / "e7"), "--home", str(settings.home), "--fwhm", "0.1",
                     "--limite-s1-eV", "-0.1"]) == 1
    assert "zero ou maior" in capsys.readouterr().err
