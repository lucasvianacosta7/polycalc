"""Estágio 7: espectro em energia, descritores, J da fonte, extrapolação em n e calibração."""
import math

import numpy as np
import pytest

from polycalc.services import estagio7 as E7


def test_band_descriptors_of_a_single_gaussian():
    e, a = E7.broaden_energy([{"energy_eV": 2.0, "oscillator_strength": 1.0}], 0.40)
    d = E7.band_descriptors(e, a)
    assert d["band_max_eV"] == pytest.approx(2.0, abs=0.003) and d["band_fwhm_eV"] == pytest.approx(0.40, abs=0.005)
    sigma = 0.40 / (2 * math.sqrt(2 * math.log(2)))
    assert d["onset_eV"] == pytest.approx(2.0 - sigma * math.sqrt(2 * math.log(10)), abs=0.005)
    assert d["band_max_nm"] == pytest.approx(619.9, abs=1.0) and d["area_vis_norm"] > 0


def test_lowest_band_is_not_the_strongest():
    e, a = E7.broaden_energy([{"energy_eV": 2.0, "oscillator_strength": 0.3}, {"energy_eV": 3.5, "oscillator_strength": 1.0}])
    assert E7.band_descriptors(e, a)["band_max_eV"] == pytest.approx(2.0, abs=0.01)


def test_overlap_J_is_a_fraction_and_tracks_the_source():
    e, a = E7.broaden_energy([{"energy_eV": 2.0, "oscillator_strength": 1.0}])
    lam = np.arange(380, 781, 5.0)
    red = np.exp(-0.5 * ((lam - 620) / 20) ** 2)
    blue = np.exp(-0.5 * ((lam - 420) / 20) ** 2)
    j_red, j_blue = E7.overlap_J(e, a, lam, red), E7.overlap_J(e, a, lam, blue)
    assert 0 < j_blue < j_red <= 1
    assert E7.overlap_J(e, a, lam, red * 1000) == pytest.approx(j_red)  # escala da irradiância cancela


def test_extrapolation_linear_and_saturating():
    ns = list(range(1, 11))
    ys = [2.0 + 2.0 / n for n in ns]
    e = E7.extrapolate(ns, ys, n_min_linear=5)
    assert e["linear_inf"] == pytest.approx(2.0, abs=1e-6) and e["linear_n"] == 6
    sat = E7.extrapolate(ns, [1.5 + math.exp(-(n - 1) / 2.0) for n in ns])
    assert sat["saturating_inf"] == pytest.approx(1.5, abs=0.01) and sat["saturating_n0"] == pytest.approx(2.0, rel=0.05)


def test_serie_que_nao_satura_da_nao_determinado_sem_numero():
    """Pedido 0320, item 11: n₀ no limite da grade não vira E∞; o motivo sai junto. Série sintética."""
    ns = list(range(1, 11))
    e = E7.extrapolate(ns, [1.0 + 0.1 * n for n in ns])                          # cresce sem saturar
    assert e["saturating_inf"] is None and e["saturating_inf_fit_error"] is None and e["difference"] is None
    assert e["saturating_n0"] == pytest.approx(float(E7.N0_GRID[-1]))
    assert e["saturating_note"] == "não determinado: n₀ acima de 30; a série não satura nesse intervalo"
    assert e["linear_inf"] is not None                                           # a reta continua relatada
    fast = E7.extrapolate(ns, [1.0 + 5.0 * (n == 1) for n in ns])                # salto só em n = 1: n₀ no limite de baixo
    assert fast["saturating_inf"] is None and fast["saturating_n0"] == pytest.approx(float(E7.N0_GRID[0]))
    assert fast["saturating_note"] == "não determinado: n₀ abaixo de 0,2; a série só muda no primeiro n (já satura)"


def test_serie_que_satura_tem_erro_padrao_e_sem_nota():
    ns = list(range(1, 11))
    rng = np.random.default_rng(3)
    ys = [1.5 + math.exp(-(n - 1) / 2.0) + rng.normal(0, 0.002) for n in ns]
    e = E7.extrapolate(ns, ys)
    assert e["saturating_note"] is None and e["saturating_inf"] == pytest.approx(1.5, abs=0.01)
    assert 0 < e["saturating_inf_fit_error"] < 0.01 and e["linear_inf_fit_error"] > 0
    assert abs(e["saturating_inf"] - 1.5) < 5 * e["saturating_inf_fit_error"]
    # o erro é o de E∞ (coluna 0), com o n₀ contado como parâmetro: s² = RSS/(m − 3)
    n = np.array(ns, dtype=float)
    _, _, se = E7._lstsq(np.column_stack([np.ones_like(n), np.exp(-(n - 1) / e["saturating_n0"])]), np.array(ys),
                         extra_dof=1)
    assert se is not None and e["saturating_inf_fit_error"] == pytest.approx(se[0], rel=1e-12)


def test_satura_com_3_pontos_relata_e_infinito_sem_erro():
    """3 pontos e 3 parâmetros (E∞, A e o n₀ da grade): o ajuste é quase exato e um "±" sairia sem sentido."""
    ns = [1, 2, 3]
    e = E7.extrapolate(ns, [1.5 + math.exp(-(n - 1) / 2.0) for n in ns])
    assert e["saturating_note"] is None and e["saturating_inf"] is not None
    assert e["saturating_inf_fit_error"] is None


def test_entrada_degenerada_nao_lanca_excecao():
    """n muito negativo estoura o exp na grade; sai "não determinado", sem exceção nem aviso do numpy."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        e = E7.extrapolate([-200, 1, 2, 3], [1.0, 2.0, 3.0, 4.0])
    assert e["saturating_inf"] is None and e["saturating_note"].startswith("não determinado")


def test_matriz_mal_condicionada_nao_da_erro_padrao():
    """Colunas quase iguais: o erro-padrão sairia minúsculo e sem sentido; sai None."""
    basis = np.column_stack([np.ones(4), 1.0 + np.array([0.0, 1e-12, 2e-12, 3e-12])])
    _, _, se = E7._lstsq(basis, np.array([1.0, 2.0, 3.0, 4.0]))
    assert se is None
    _, _, se = E7._lstsq(np.column_stack([np.ones(2), [1.0, 2.0]]), np.array([1.0, 2.0]))   # sem grau de liberdade
    assert se is None
    coef, _, se = E7._lstsq(np.column_stack([np.ones(4), [1.0, 2.0, 3.0, 4.0]]), np.array([1.0, 2.1, 2.9, 4.0]))
    # reta à mão: Sxx = 5, Sxy = 4,9 → b = 0,98; resíduos ±0,03 e ±0,09 → s² = 0,018/2; se(b) = √(s²/Sxx)
    assert coef[1] == pytest.approx(0.98, abs=1e-12)
    assert se is not None and se[1] == pytest.approx(math.sqrt(0.009 / 5), rel=1e-9)
    assert se[0] == pytest.approx(math.sqrt(0.009 * (1 / 4 + 2.5 ** 2 / 5)), rel=1e-9)


def test_calibration_loo_and_bootstrap():
    rng = np.random.default_rng(0)
    x = np.linspace(2.0, 3.2, 12)
    y = 0.3 + 0.8 * x + rng.normal(0, 0.02, x.size)
    c = E7.calibrate(list(x), list(y))
    assert c["b"] == pytest.approx(0.8, abs=0.05) and c["a_ci95"][0] < 0.3 < c["a_ci95"][1]
    assert c["loo_rmse"] < 0.05 and c["spearman"] > 0.95
    assert E7.calibrate([1, 2, 3], [1, 2, 3]) is None


def test_read_source_csv_formats(tmp_path):
    for name, text in (("a.csv", "lambda;E\n400;0,5\n450;1,0\n500;0,7\n"), ("b.csv", "# LED\n400,0.5\n450,1.0\n500,0.7\n"),
                       ("c.txt", "400\t0.5\n450\t1.0\n500\t0.7\n")):
        (tmp_path / name).write_text(text)
        lam, val = E7.read_spectrum_csv(tmp_path / name)
        assert list(lam) == [400, 450, 500] and list(val) == [0.5, 1.0, 0.7]


# --------------------------------------------------------------------------- pedido 0830, item 2
# Espectros de brinquedo (gaussianas em energias redondas, forças inventadas): nenhum valor vem de cálculo.


def _bands(*pairs, fwhm=0.40):
    e, a = E7.broaden_energy([{"energy_eV": en, "oscillator_strength": f} for en, f in pairs], fwhm)
    return E7.band_descriptors(e, a)


def test_duas_bandas_de_mesma_altura_levantam_a_bandeira():
    d = _bands((2.0, 1.0), (3.5, 1.0))
    assert d["tied_bands"] is True and d["n_local_maxima"] == 2
    assert d["local_maxima"] == "2.000 eV (1.00); 3.500 eV (1.00)"   # do vermelho para o azul, altura relativa à maior
    assert d["band_max_eV"] == pytest.approx(2.0, abs=0.003)


def test_banda_dominante_nao_levanta_a_bandeira_e_o_maximo_global_fica_ao_lado():
    d = _bands((2.0, 0.3), (3.5, 1.0))
    assert d["tied_bands"] is False and d["n_local_maxima"] == 2
    assert d["band_max_eV"] == pytest.approx(2.0, abs=0.01) and d["global_max_eV"] == pytest.approx(3.5, abs=0.003)
    assert d["local_maxima"] == "2.000 eV (0.30); 3.500 eV (1.00)"


def test_limiar_de_empate_e_configuravel_e_a_borda_conta():
    e, a = E7.broaden_energy([{"energy_eV": 2.0, "oscillator_strength": 0.85}, {"energy_eV": 3.5, "oscillator_strength": 1.0}])
    assert E7.band_descriptors(e, a)["tied_bands"] is False                     # padrão 0,90
    assert E7.band_descriptors(e, a, tie_ratio=0.80)["tied_bands"] is True
    flat = np.array([0.0, 1.0, 0.0, 0.5, 0.0])                                  # 0,5 / 1,0 = exatamente o limiar
    assert E7.band_descriptors(np.arange(5.0), flat, tie_ratio=0.5)["tied_bands"] is True
    for bad in (0, -0.1, 1.5, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="limiar de bandas empatadas"):
            E7.band_descriptors(e, a, tie_ratio=bad)


def test_banda_unica_e_espectro_vazio():
    one = _bands((2.5, 1.0))
    assert one["tied_bands"] is False and one["n_local_maxima"] == 1 and one["local_maxima"] == "2.500 eV (1.00)"
    dark = _bands((2.5, 0.0))
    assert all(dark[k] is None for k in ("tied_bands", "n_local_maxima", "local_maxima", "global_max_eV", "band_max_eV"))


def test_ombro_abaixo_de_10_por_cento_nao_entra_na_lista():
    d = _bands((2.0, 0.05), (3.5, 1.0))
    assert d["n_local_maxima"] == 1 and d["local_maxima"] == "3.500 eV (1.00)" and d["tied_bands"] is False


def test_estado_acima_da_grade_nao_vira_maximo_global():
    """Um estado em 7,1 eV deixa o espectro subindo na borda da grade (7,0 eV): ali não há máximo."""
    d = _bands((2.0, 0.5), (7.1, 3.0))
    assert d["global_max_eV"] == pytest.approx(2.0, abs=0.003) and d["band_max_eV"] == pytest.approx(2.0, abs=0.003)
    assert d["n_local_maxima"] == 1 and d["local_maxima"] == "2.000 eV (1.00)" and d["tied_bands"] is False
    only_edge = _bands((7.1, 1.0))
    assert only_edge["n_local_maxima"] == 0 and only_edge["global_max_eV"] is None and only_edge["band_max_eV"] is None
    assert only_edge["tied_bands"] is False


def test_altura_relativa_com_forca_acima_de_1_e_limiar_1():
    d = _bands((2.0, 1.0), (3.5, 2.0))
    assert d["local_maxima"] == "2.000 eV (0.50); 3.500 eV (1.00)" and d["global_max_eV"] == pytest.approx(3.5, abs=0.003)
    e, a = E7.broaden_energy([{"energy_eV": 2.0, "oscillator_strength": 0.95}, {"energy_eV": 3.5, "oscillator_strength": 1.0}])
    assert E7.band_descriptors(e, a, tie_ratio=1.0)["tied_bands"] is False       # 1,0 é aceito: só empate exato
    for bad in (True, False):
        with pytest.raises(ValueError, match="limiar de bandas empatadas"):
            E7.band_descriptors(e, a, tie_ratio=bad)


def test_s1_e_o_estado_de_menor_energia_mesmo_escuro():
    states = [{"energy_eV": 2.6, "oscillator_strength": 1.2}, {"energy_eV": 2.1, "oscillator_strength": 0.0},
              {"energy_eV": None, "oscillator_strength": 0.4}, {"energy_eV": float("nan"), "oscillator_strength": 0.4},
              {"energy_eV": -1.0, "oscillator_strength": 0.4}]
    s1 = E7.lowest_state(states)
    assert s1["s1_eV"] == 2.1 and s1["s1_f"] == 0.0 and s1["s1_nm"] == pytest.approx(1239.84198 / 2.1)
    assert E7.lowest_state([{"energy_eV": 2.0, "oscillator_strength": None}])["s1_f"] is None
    assert E7.lowest_state([]) == {"s1_eV": None, "s1_nm": None, "s1_f": None}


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


def test_tabela_de_espectros_traz_s1_maximos_e_bandeira(client, settings, tmp_path, capsys):
    """Projeto sintético com um cálculo de estados empatados: a CLI escreve as colunas novas e avisa a bandeira."""
    import csv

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
        run_id = run.id
        for i, (en, f) in enumerate(((2.0, 1.0), (1.8, 0.0), (3.5, 1.0)), start=1):
            s.add(ExcitedState(run_id=run.id, state=i, energy_eV=en, wavelength_nm=1239.84198 / en, oscillator_strength=f))
    home = str(settings.home)
    out = tmp_path / "e7"
    assert cli_main(["estagio7", uid, "--saida", str(out), "--home", home]) == 0
    assert "1 espectro(s) com bandas empatadas (tied_bands)" in capsys.readouterr().out
    text = (out / "estagio7_espectros.csv").read_text(encoding="utf-8-sig")
    row = next(r for r in csv.DictReader(line for line in text.splitlines() if not line.startswith("#")))
    assert (row["s1_eV"], row["s1_f"], row["n_local_maxima"], row["tied_bands"]) == ("1.8", "0.0", "2", "True")
    assert row["local_maxima"].startswith("2.000 eV (1.00); 3.500 eV")
    with client.app.state.db.session() as s:
        s.query(ExcitedState).filter_by(run_id=run_id, state=3).update({"oscillator_strength": 0.95})   # par 1,0 / 0,95
    assert cli_main(["estagio7", uid, "--saida", str(out), "--home", home, "--limiar-empate", "1.0"]) == 0
    assert "bandas empatadas" not in capsys.readouterr().out
    row = next(r for r in csv.DictReader(line for line in (out / "estagio7_espectros.csv").read_text(
        encoding="utf-8-sig").splitlines() if not line.startswith("#")))
    assert row["tied_bands"] == "False"
    assert cli_main(["estagio7", uid, "--saida", str(out), "--home", home, "--limiar-empate", "0"]) == 1
    assert "limiar de bandas empatadas" in capsys.readouterr().err
