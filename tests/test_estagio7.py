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
