"""Resumo de estados excitados e alargamento gaussiano (mesma lógica do notebook de origem).

Parâmetros padrão idênticos aos da célula "00 — Configuração" do notebook:
janela 250–1200 nm, passo 1 nm, FWHM 25 nm e limiar operacional ``f >= 0.01``
para a "primeira transição permitida". O limiar é configurável e **não** é uma
classificação universal de transição permitida/proibida; o alargamento é só
para visualização, não é uma previsão experimental calibrada.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..constants import HC_EV_NM


@dataclass(frozen=True)
class SpectrumSettings:
    wavelength_min_nm: float = 250.0
    wavelength_max_nm: float = 1200.0
    wavelength_step_nm: float = 1.0
    gaussian_fwhm_nm: float = 25.0
    oscillator_threshold: float = 0.01


DEFAULT_SETTINGS = SpectrumSettings()


def wavelength_from_energy(energy_eV):
    energy = np.asarray(energy_eV, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return HC_EV_NM / energy


def gaussian_broaden(wavelengths_nm, oscillator_strengths, grid_nm, fwhm_nm: float = DEFAULT_SETTINGS.gaussian_fwhm_nm):
    if fwhm_nm <= 0:
        raise ValueError("Gaussian FWHM must be positive.")
    wl = np.asarray(wavelengths_nm, dtype=float)
    f = np.asarray(oscillator_strengths, dtype=float)
    grid = np.asarray(grid_nm, dtype=float)
    valid = np.isfinite(wl) & np.isfinite(f) & (wl > 0) & (f >= 0)
    wl, f = wl[valid], f[valid]
    sigma = fwhm_nm / (2 * np.sqrt(2 * np.log(2)))
    spectrum = np.zeros_like(grid, dtype=float)
    for wavelength, strength in zip(wl, f):
        spectrum += strength * np.exp(-0.5 * ((grid - wavelength) / sigma) ** 2)
    return spectrum


SUMMARY_UNITS = {
    "n_states": None,
    "lowest_excitation_eV": "eV",
    "lowest_excitation_nm": "nm",
    "first_allowed_state": None,
    "first_allowed_energy_eV": "eV",
    "first_allowed_wavelength_nm": "nm",
    "first_allowed_f": None,
    "n_states_in_window": None,
    "strongest_state_in_window": None,
    "strongest_energy_eV_in_window": "eV",
    "strongest_wavelength_nm_in_window": "nm",
    "strongest_f_in_window": None,
}


def summarize_states(states: list[dict], settings: SpectrumSettings = DEFAULT_SETTINGS) -> dict:
    """Equivalente por cálculo da função ``make_summary`` do notebook."""

    out: dict[str, int | float | None] = {k: None for k in SUMMARY_UNITS}
    if not states:
        out["n_states"] = 0
        return out
    ordered = sorted(states, key=lambda s: s["energy_eV"])
    lowest = ordered[0]
    allowed = [s for s in ordered if s["oscillator_strength"] >= settings.oscillator_threshold]
    first = allowed[0] if allowed else None
    window = [s for s in ordered if settings.wavelength_min_nm <= s["wavelength_nm"] <= settings.wavelength_max_nm]
    strongest = None
    if window:
        # Como no notebook (idxmax sobre o grupo ordenado por energia): em caso de empate,
        # vale o estado de menor energia. max() do Python também devolve a primeira ocorrência.
        strongest = max(window, key=lambda s: s["oscillator_strength"])

    out.update(
        n_states=len(ordered),
        lowest_excitation_eV=float(lowest["energy_eV"]),
        lowest_excitation_nm=float(lowest["wavelength_nm"]),
        n_states_in_window=len(window),
    )
    if first:
        out.update(
            first_allowed_state=int(first["state"]),
            first_allowed_energy_eV=float(first["energy_eV"]),
            first_allowed_wavelength_nm=float(first["wavelength_nm"]),
            first_allowed_f=float(first["oscillator_strength"]),
        )
    if strongest:
        out.update(
            strongest_state_in_window=int(strongest["state"]),
            strongest_energy_eV_in_window=float(strongest["energy_eV"]),
            strongest_wavelength_nm_in_window=float(strongest["wavelength_nm"]),
            strongest_f_in_window=float(strongest["oscillator_strength"]),
        )
    return out


def broadened_spectrum(states: list[dict], settings: SpectrumSettings = DEFAULT_SETTINGS) -> dict:
    grid = np.arange(settings.wavelength_min_nm, settings.wavelength_max_nm + settings.wavelength_step_nm,
                     settings.wavelength_step_nm)
    intensity = gaussian_broaden([s["wavelength_nm"] for s in states],
                                 [s["oscillator_strength"] for s in states], grid, settings.gaussian_fwhm_nm)
    return {"wavelength_nm": grid.round(3).tolist(), "intensity": intensity.round(6).tolist(),
            "fwhm_nm": settings.gaussian_fwhm_nm}
