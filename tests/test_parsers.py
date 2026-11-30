"""Parsers comparados com saídas reais de cálculo (fora do repositório; sem elas, os testes são pulados)."""

from __future__ import annotations


from polycalc.parsers import xtb
from polycalc.parsers.spectra import summarize_states

from .conftest import FIXTURES

XTB_OUT = FIXTURES / "xtb" / "PTQ10_4.out"
XTB_PROPS = FIXTURES / "xtb" / "PTQ10_4_props.out"
STDA_DAT = FIXTURES / "stda" / "xtbopt_PTQ10_1_spectrum.dat"
TDDFT_OUT = FIXTURES / "tddft" / "dftopt_PTQ10_1_tddft.out"
TDDFT_FAILED = FIXTURES / "tddft" / "xtbopt_PTQ10_1_tddft_failed.out"


def test_xtb_missing_files_fail_cleanly(tmp_path):
    result = xtb.parse_xtb_run(tmp_path / "nao_existe.out")
    assert result.status == "failed"


def test_summary_threshold_is_configurable():
    from polycalc.parsers.spectra import SpectrumSettings

    states = [
        {"state": 1, "energy_eV": 1.0, "wavelength_nm": 1239.84, "oscillator_strength": 0.005},
        {"state": 2, "energy_eV": 2.0, "wavelength_nm": 619.92, "oscillator_strength": 0.5},
    ]
    assert summarize_states(states)["first_allowed_state"] == 2
    assert summarize_states(states, SpectrumSettings(oscillator_threshold=0.001))["first_allowed_state"] == 1
