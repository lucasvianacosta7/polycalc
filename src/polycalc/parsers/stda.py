"""Parser de espectros sTDA (``*_spectrum.dat`` / ``tda.dat``), mesma lógica do notebook de origem.

Na seção ``DATXY`` as três primeiras colunas são interpretadas como índice do
estado, energia (eV) e força de oscilador; o comprimento de onda é calculado
como ``HC_EV_NM / energia`` (``polycalc.constants``). Linhas com índice não inteiro, energia <= 0 ou
força negativa são descartadas, e estados duplicados mantêm a primeira ocorrência.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from . import execution
from ..constants import HC_EV_NM
from .common import FLOAT_PATTERN, ParseResult, read_text
from .spectra import DEFAULT_SETTINGS, SUMMARY_UNITS, SpectrumSettings, summarize_states


def parse_stda_dat(path: str | Path) -> list[dict]:
    rows: list[dict] = []
    seen: set[int] = set()
    in_datxy = False
    for line in read_text(path).splitlines():
        if "DATXY" in line.upper():
            in_datxy = True
            continue
        if not in_datxy:
            continue
        numbers = re.findall(FLOAT_PATTERN, line)
        if len(numbers) < 3:
            continue
        try:
            state_value, energy, f_osc = float(numbers[0]), float(numbers[1]), float(numbers[2])
        except (ValueError, OverflowError):
            continue
        if not math.isfinite(state_value) or abs(state_value - round(state_value)) > 1e-6:
            continue
        if not math.isfinite(energy) or not math.isfinite(f_osc) or energy <= 0 or f_osc < 0:
            continue
        state = int(round(state_value))
        if state in seen:
            continue
        seen.add(state)
        rows.append({"state": state, "energy_eV": energy, "oscillator_strength": f_osc,
                     "wavelength_nm": float(HC_EV_NM / energy)})
    return sorted(rows, key=lambda r: r["state"])


def parse_stda_run(spectrum_dat: str | Path, stda_out: str | Path | None = None,
                   settings: SpectrumSettings = DEFAULT_SETTINGS) -> ParseResult:
    result = ParseResult(module="stda")
    path = Path(spectrum_dat)
    if not path.is_file():
        result.errors.append(f"Arquivo não encontrado: {path}")
        return result
    try:
        states = parse_stda_dat(path)
    except Exception as exc:
        result.errors.append(f"Erro no parser: {type(exc).__name__}: {exc}")
        return result
    result.files.append(str(path))
    if not states:
        result.errors.append("Nenhuma linha válida encontrada após DATXY.")
        return result
    for s in states:
        s["source_file"] = path.name
    result.states = states
    summary = summarize_states(states, settings)
    for key, value in summary.items():
        result.add(key, value, SUMMARY_UNITS[key], source_file=path.name)
    result.metadata["summary_settings"] = settings.__dict__.copy()

    if stda_out and Path(stda_out).is_file():
        text = read_text(stda_out)
        result.files.append(str(stda_out))
        version = execution.VERSION_PATTERNS["stda"].search(text)
        if version:
            result.metadata["stda_version"] = execution.clean_text(version.group(1))
        rng = re.search(r"spectral range up to \(eV\)\s*:\s*(" + FLOAT_PATTERN + ")", text)
        if rng:
            result.metadata["spectral_range_eV"] = float(rng.group(1))
        ax = re.search(r"ax\(DF\)\s*:\s*(" + FLOAT_PATTERN + ")", text)
        if ax:
            result.metadata["ax_DF"] = float(ax.group(1))
    return result


def find_stda_files(folder: str | Path) -> dict:
    """Arquivo preferido ``*spectrum.dat``; alternativa ``tda.dat`` (mesma prioridade do notebook)."""

    folder = Path(folder)
    spectra = sorted(folder.glob("*spectrum.dat")) or sorted(folder.glob("tda.dat"))
    outs = sorted(folder.glob("*stda.out"))
    return {"spectrum_dat": spectra[0] if spectra else None, "stda_out": outs[0] if outs else None,
            "alternatives": [str(p) for p in spectra[1:]]}
