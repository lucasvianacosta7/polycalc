"""Parser de saídas ORCA (DFT e TD-DFT).

Fontes de referência:

- notebook de origem do parser de TD-DFT: tabela ``ABSORPTION SPECTRUM VIA
  TRANSITION ELECTRIC DIPOLE MOMENTS`` com ``fosc(D2)`` (gauge de comprimento),
  lida até o início da tabela de velocidade. Terminação normal:
  ``ORCA TERMINATED NORMALLY`` ou ``NORMAL TERMINATION``.
- notebook de origem do parser de ORCA: ``FINAL SINGLE POINT ENERGY``,
  tabela ``ORBITAL ENERGIES`` (HOMO = último orbital ocupado, LUMO = primeiro
  desocupado), ``TOTAL RUN TIME`` e terminação normal.

Divergência em relação aos notebooks (item Q-ORCA-1): as versões do notebook
leem a **primeira** tabela ``ORBITAL ENERGIES`` do arquivo; para cálculos de
otimização a tabela relevante é a da geometria final. O PolyCalc expõe as
duas opções (``orbital_table="first" | "last"``) e usa ``"last"`` como padrão,
registrando a escolha nos parâmetros da execução. Pelo mesmo motivo, a tabela de
absorção lida é a **última** do arquivo (a do resultado final).
"""

from __future__ import annotations

import re
from pathlib import Path

from ..chem.valence import valence_report_for_file, valence_warnings
from .common import ParseResult, read_text
from .spectra import DEFAULT_SETTINGS, SUMMARY_UNITS, SpectrumSettings, summarize_states

HARTREE_TO_EV = 27.211386  # mesmo valor usado nos notebooks


def normal_termination(text: str) -> bool:
    upper = text.upper()
    return "ORCA TERMINATED NORMALLY" in upper or "NORMAL TERMINATION" in upper


def extract_input_echo(text: str) -> list[str]:
    """Linhas do arquivo de entrada ecoadas no início da saída (``|  2> ! B3LYP ...``)."""

    lines = []
    for match in re.finditer(r"^\|\s*\d+>\s?(.*)$", text, flags=re.MULTILINE):
        lines.append(match.group(1).rstrip())
    return lines


def extract_keywords(input_lines: list[str]) -> list[str]:
    return [line.strip() for line in input_lines if line.strip().startswith("!")]


def extract_version(text: str) -> str | None:
    m = re.search(r"Program Version\s+([\d.]+)", text)
    return m.group(1) if m else None


def extract_walltime_min(text: str) -> float | None:
    m = None
    for m in re.finditer(r"TOTAL RUN TIME:\s*(\d+)\s+days\s+(\d+)\s+hours\s+(\d+)\s+minutes\s+(\d+)\s+seconds(?:\s+(\d+)\s+msec)?", text):
        pass
    if not m:
        return None
    d, h, mi, s = (int(m.group(i)) for i in range(1, 5))
    return d * 24 * 60 + h * 60 + mi + s / 60.0


def extract_orbital_tables(text: str) -> list[list[tuple[int, float, float]]]:
    """Todas as tabelas ``ORBITAL ENERGIES`` como listas de (NO, OCC, E(eV))."""

    tables = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].strip() == "ORBITAL ENERGIES":
            rows = []
            j = i + 1
            started = False
            while j < len(lines):
                parts = lines[j].split()
                if len(parts) >= 4 and parts[0].isdigit():
                    try:
                        rows.append((int(parts[0]), float(parts[1]), float(parts[3])))
                        started = True
                    except ValueError:
                        break
                elif started:
                    break
                j += 1
            if rows:
                tables.append(rows)
            i = j
        else:
            i += 1
    return tables


def frontier_from_table(rows: list[tuple[int, float, float]]) -> dict:
    homo = lumo = None
    for _, occ, energy in rows:
        if occ > 0.0:
            homo = energy
        elif occ == 0.0 and lumo is None:
            lumo = energy
            break
    return {"HOMO_eV": homo, "LUMO_eV": lumo}


def parse_orca_dft(path: str | Path, orbital_table: str = "last",
                   geometry_xyz: str | Path | None = None) -> ParseResult:
    """Cálculo DFT (single point ou otimização): energia, HOMO/LUMO/gap, custo e terminação.

    ``geometry_xyz``: geometria do cálculo (``dft.xyz``), conferida pela guarda de valência. Só avisa, nunca bloqueia.
    """

    result = ParseResult(module="dft")
    path = Path(path)
    if not path.is_file():
        result.errors.append(f"Arquivo não encontrado: {path}")
        return result
    text = read_text(path)
    result.files.append(str(path))
    input_lines = extract_input_echo(text)
    result.metadata.update(
        program="ORCA",
        orca_version=extract_version(text),
        keywords=extract_keywords(input_lines),
        input_echo=input_lines[:60],
        normal_termination=normal_termination(text),
        orbital_table=orbital_table,
    )

    energies = re.findall(r"FINAL SINGLE POINT ENERGY\s+(-?\d+\.\d+)", text)
    result.add("final_energy_Eh", float(energies[-1]) if energies else None, "Eh", source_file=path.name)

    tables = extract_orbital_tables(text)
    result.metadata["n_orbital_tables"] = len(tables)
    frontier = {"HOMO_eV": None, "LUMO_eV": None}
    if tables:
        frontier = frontier_from_table(tables[-1] if orbital_table == "last" else tables[0])
    result.add("HOMO_eV", frontier["HOMO_eV"], "eV", source_file=path.name)
    result.add("LUMO_eV", frontier["LUMO_eV"], "eV", source_file=path.name)
    gap = None
    if frontier["HOMO_eV"] is not None and frontier["LUMO_eV"] is not None:
        gap = frontier["LUMO_eV"] - frontier["HOMO_eV"]
    result.add("gap_eV", gap, "eV", derived_from="LUMO - HOMO")
    result.add("walltime_min", extract_walltime_min(text), "min", source_file=path.name)

    if not result.metadata["normal_termination"]:
        result.warnings.append("Marcador de terminação normal do ORCA não encontrado.")
    if "geometry optimization" in text.lower() or any(" OPT" in k.upper() for k in result.metadata["keywords"]):
        result.metadata["optimization_converged"] = "HURRAY" in text or "THE OPTIMIZATION HAS CONVERGED" in text
        if not result.metadata["optimization_converged"]:
            result.warnings.append("Não foi encontrada a indicação de convergência da otimização.")
    if frontier["HOMO_eV"] is None:
        result.errors.append("Tabela ORBITAL ENERGIES não encontrada ou incompleta.")
    if geometry_xyz:
        report = valence_report_for_file(geometry_xyz)
        if report is not None:
            result.metadata["valence"] = report.as_dict()
            result.warnings.extend(valence_warnings(geometry_xyz))
    return result


def parse_absorption_table(text: str) -> list[dict]:
    """Estados da **última** tabela de absorção (dipolo elétrico) do arquivo.

    Uma saída pode trazer várias tabelas (TD-DFT a cada passo de uma otimização, por exemplo); a que vale é a do
    resultado final. Só conta o título no começo da linha, para não confundir com tabelas de outro tipo cujo título
    contém o mesmo texto (como a corrigida por spin-órbita). A seção termina no título seguinte de qualquer espectro
    (velocidade, spin-órbita, CD...), e não só no de velocidade: sem ele, a tabela seguinte vazava para esta.
    """
    start_marker = "ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS"
    titles = list(re.finditer(rf"^[ \t]*{re.escape(start_marker)}", text, flags=re.MULTILINE))
    if not titles:
        return []
    start = titles[-1].end()
    next_title = re.compile(r"^[^\n]*\bSPECTRUM\b", re.MULTILINE).search(text, start)
    section = text[start: next_title.start() if next_title else None]
    rows: list[dict] = []
    for line in section.splitlines():
        if "->" not in line:
            continue
        parts = line.split()
        try:
            arrow = parts.index("->")
        except ValueError:
            continue
        if arrow < 1 or len(parts) < arrow + 6:
            continue
        transition = f"{parts[arrow - 1]} -> {parts[arrow + 1]}"
        k = arrow + 2
        try:
            energy_eV, wavenumber, wavelength, f_osc = (float(parts[k + i]) for i in range(4))
        except (ValueError, IndexError):
            continue
        values = [energy_eV, wavenumber, wavelength, f_osc]
        if not all(v == v and abs(v) != float("inf") for v in values):
            continue
        if energy_eV <= 0 or wavelength <= 0 or f_osc < 0:
            continue
        rows.append({"state": len(rows) + 1, "transition": transition, "energy_eV": energy_eV,
                     "wavelength_nm": wavelength, "oscillator_strength": f_osc, "wavenumber_cm-1": wavenumber})
    return rows


def parse_orca_tddft(path: str | Path, settings: SpectrumSettings = DEFAULT_SETTINGS) -> ParseResult:
    result = ParseResult(module="tddft")
    path = Path(path)
    if not path.is_file():
        result.errors.append(f"Arquivo não encontrado: {path}")
        return result
    text = read_text(path)
    result.files.append(str(path))
    input_lines = extract_input_echo(text)
    terminated = normal_termination(text)
    result.metadata.update(
        program="ORCA",
        orca_version=extract_version(text),
        keywords=extract_keywords(input_lines),
        input_echo=[l for l in input_lines if not re.match(r"^\s*[A-Z][a-z]?\s+-?\d", l)][:40],
        normal_termination=terminated,
        oscillator_gauge="fosc(D2) — electric dipole (length gauge)",
        summary_settings=settings.__dict__.copy(),
    )
    try:
        states = parse_absorption_table(text)
    except Exception as exc:
        result.errors.append(f"Erro no parser: {type(exc).__name__}: {exc}")
        return result
    if not states:
        error_line = next((l.strip() for l in text.splitlines() if l.strip().startswith("ERROR")), None)
        result.errors.append("Tabela de absorção (dipolo elétrico) não encontrada."
                             + (f" Saída do ORCA: {error_line}" if error_line else ""))
        return result
    for s in states:
        s["source_file"] = path.name
    result.states = states
    for key, value in summarize_states(states, settings).items():
        result.add(key, value, SUMMARY_UNITS[key], source_file=path.name)
    # Orbitais de fronteira do estado fundamental (o SCF que precede o TD-DFT), para comparar com outros métodos (E14).
    tables = extract_orbital_tables(text)
    if tables:
        frontier = frontier_from_table(tables[-1])
        result.add("HOMO_eV", frontier["HOMO_eV"], "eV", source_file=path.name)
        result.add("LUMO_eV", frontier["LUMO_eV"], "eV", source_file=path.name)
        if frontier["HOMO_eV"] is not None and frontier["LUMO_eV"] is not None:
            result.add("gap_eV", frontier["LUMO_eV"] - frontier["HOMO_eV"], "eV", derived_from="LUMO - HOMO")
    if not terminated:
        result.warnings.append("Tabela de absorção lida, mas o marcador de terminação normal não foi encontrado.")
    return result


def find_tddft_output(folder: str | Path) -> Path | None:
    folder = Path(folder)
    preferred = sorted(folder.glob("*tddft.out"))
    if preferred:
        return preferred[0]
    others = sorted(folder.glob("*.out"))
    return others[0] if others else None
