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
