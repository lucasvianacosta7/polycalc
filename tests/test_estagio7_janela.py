"""Descritor de janela do estágio 7 (pedido 1616, item 2): máximo do espectro alargado dentro de uma faixa, a transição
dominante na mesma faixa e a distância ao S₁. Estados sintéticos, números inventados."""

from __future__ import annotations

import math

import numpy as np
import pytest

from polycalc.services import estagio7 as E7

# Três estados bem separados; com FWHM de 0,1 eV as gaussianas não se somam (0,4 eV ≈ 9σ).
STATES = [{"state": 1, "energy_eV": 2.0, "oscillator_strength": 0.3},
          {"state": 2, "energy_eV": 2.4, "oscillator_strength": 1.0},
          {"state": 3, "energy_eV": 3.5, "oscillator_strength": 0.8}]


def _window(window, states=STATES, fwhm=0.1, limit=None):
    energy, spec = E7.broaden_energy(states, fwhm)
    return E7.window_descriptors(energy, spec, states, window, E7.lowest_state(states)["s1_eV"], limit)


def test_maximo_e_transicao_dominante_na_janela():
    d = _window((2.2, 2.8))
    assert d["window_lo_eV"] == 2.2 and d["window_hi_eV"] == 2.8
    assert d["window_max_eV"] == pytest.approx(2.4, abs=1e-9)
    assert d["window_max_nm"] == pytest.approx(E7.HC_EV_NM / 2.4, rel=1e-9)
    assert d["window_max_at_edge"] is False
    assert (d["dominant_state"], d["dominant_eV"], d["dominant_f"]) == (2, 2.4, 1.0)
    assert d["dominant_nm"] == pytest.approx(E7.HC_EV_NM / 2.4)
    assert d["window_max_minus_s1_eV"] == pytest.approx(0.4, abs=1e-9)
    assert d["far_from_s1"] is None                       # sem limite, sem bandeira
    assert set(d) == set(E7.WINDOW_KEYS)


def test_dominante_e_da_janela_nao_de_todas_as_raizes():
    d = _window((1.8, 2.2))                              # o estado mais forte (2,4 eV) fica fora
    assert (d["dominant_state"], d["dominant_f"]) == (1, 0.3)
    assert d["window_max_eV"] == pytest.approx(2.0, abs=1e-9)
    assert d["window_max_minus_s1_eV"] == pytest.approx(0.0, abs=1e-9)


def test_limite_ao_s1_e_configuravel():
    assert _window((2.2, 2.8), limit=0.3)["far_from_s1"] is True
    assert _window((2.2, 2.8), limit=0.5)["far_from_s1"] is False
    assert _window((2.2, 2.8), limit=0.0)["far_from_s1"] is True


def test_maximo_na_borda_da_janela_e_janela_sem_estado():
    d = _window((2.5, 2.9), fwhm=0.4)                    # cauda descendo da banda de 2,4 eV
    assert d["window_max_at_edge"] is True
    assert d["window_max_eV"] == pytest.approx(2.5, abs=1e-9)
    assert d["dominant_state"] is None and d["dominant_eV"] is None and d["dominant_f"] is None


def test_empates_ficam_com_a_menor_energia():
    energy, spec = np.array([1.0, 2.0, 3.0, 4.0]), np.array([0.0, 1.0, 1.0, 0.0])
    states = [{"state": 7, "energy_eV": 3.0, "oscillator_strength": 0.5},
              {"state": 6, "energy_eV": 2.0, "oscillator_strength": 0.5},
              {"state": 5, "energy_eV": 2.5, "oscillator_strength": 0.0}]
    d = E7.window_descriptors(energy, spec, states, (1.0, 4.0), 2.0)
    assert d["window_max_eV"] == 2.0 and d["window_max_at_edge"] is False
    assert d["dominant_state"] == 6


def test_estados_escuros_invalidos_e_espectro_vazio():
    states = [{"state": 1, "energy_eV": 2.0, "oscillator_strength": 0.0},
              {"state": 2, "energy_eV": float("nan"), "oscillator_strength": 1.0},
              {"state": 3, "energy_eV": 2.1, "oscillator_strength": None}]
    d = _window((1.5, 2.5), states=states, limit=0.1)
    assert d["window_max_eV"] is None and d["window_max_at_edge"] is None
    assert d["dominant_state"] is None
    assert d["window_max_minus_s1_eV"] is None and d["far_from_s1"] is None
    flag = [{"state": 4, "energy_eV": True, "oscillator_strength": 1.0}]           # booleano não é energia
    assert E7.window_descriptors(np.array([1.0, 2.0]), np.array([1.0, 0.0]), flag, (0.5, 1.5), None)[
        "dominant_state"] is None
    energy, spec = E7.broaden_energy(STATES, 0.1)
    assert E7.window_descriptors(energy, spec, STATES, (2.2, 2.8), None, 0.1)["window_max_minus_s1_eV"] is None
    assert E7.window_descriptors(energy, spec, STATES, (8.0, 9.0), 2.0)["window_max_eV"] is None   # fora da grade


@pytest.mark.parametrize(("window", "limit", "msg"), [
    ((2.0, 1.0), None, "janela"), ((0.0, 1.0), None, "janela"), ((1.0, math.nan), None, "janela"),
    ((1.0, 2.0, 3.0), None, "janela"), ((True, 2.0), None, "janela"), (None, 0.2, "só vale com uma janela"),
    ((1.0, 2.0), -0.1, "zero ou maior"), ((1.0, 2.0), math.inf, "zero ou maior")])
def test_janela_e_limite_invalidos_sao_recusados(window, limit, msg):
    with pytest.raises(ValueError, match=msg):
        E7.check_window(window, limit)


def test_janela_e_limite_sem_padrao():
    import inspect

    params = inspect.signature(E7.project_report).parameters
    assert params["window_eV"].default is None and params["s1_limit_eV"].default is None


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


def test_cli_escreve_o_descritor_de_janela(client, settings, tmp_path, capsys):
    from polycalc.cli import main as cli_main
    from polycalc.db import CalculationRun, ExcitedState, Oligomer

    from .test_api import new_project, seed

    uid = new_project(client)
    olig_uid = seed(client, uid, "PolSintetico", "truncated", {1: "C4H4S"})[1]
    with client.app.state.db.session() as s:
        run = CalculationRun(oligomer_id=s.query(Oligomer).filter_by(uid=olig_uid).one().id, module="stda",
                             mode="imported", status="completed", protocol_signature="stda teste")
        s.add(run)
        s.flush()
        for i, (en, f) in enumerate(((2.0, 1.0), (1.8, 0.0), (3.5, 1.0)), start=1):
            s.add(ExcitedState(run_id=run.id, state=i, energy_eV=en, wavelength_nm=1239.84198 / en, oscillator_strength=f))
    home, out = str(settings.home), tmp_path / "e7"

    assert cli_main(["estagio7", uid, "--saida", str(out), "--home", home]) == 0
    capsys.readouterr()
    assert "window_max_eV" not in _rows(out / "estagio7_espectros.csv")[0]        # sem janela, tabela igual

    assert cli_main(["estagio7", uid, "--saida", str(out), "--home", home, "--janela-eV", "1.9", "2.1",
                     "--limite-s1-eV", "0.1"]) == 0
    assert "1 espectro(s) com o máximo da janela longe do S₁ (far_from_s1)" in capsys.readouterr().out
    row = _rows(out / "estagio7_espectros.csv")[0]
    assert float(row["window_max_eV"]) == pytest.approx(2.0, abs=1e-9)
    assert (row["dominant_state"], row["dominant_f"], row["window_max_at_edge"], row["far_from_s1"]) == (
        "1", "1.0", "False", "True")
    assert float(row["window_max_minus_s1_eV"]) == pytest.approx(0.2, abs=1e-9)

    assert cli_main(["estagio7", uid, "--saida", str(out), "--home", home, "--janela-eV", "1.9", "2.1",
                     "--limite-s1-eV", "0.5"]) == 0
    assert "far_from_s1" not in capsys.readouterr().out
    assert _rows(out / "estagio7_espectros.csv")[0]["far_from_s1"] == "False"

    assert cli_main(["estagio7", uid, "--saida", str(out), "--home", home, "--janela-eV", "2.05", "2.5"]) == 0
    assert "máximo na borda da janela (window_max_at_edge)" in capsys.readouterr().out
    assert _rows(out / "estagio7_espectros.csv")[0]["far_from_s1"] == ""

    assert cli_main(["estagio7", uid, "--saida", str(out), "--home", home, "--limite-s1-eV", "0.1"]) == 1
    assert "só vale com uma janela" in capsys.readouterr().err
