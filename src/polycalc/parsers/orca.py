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

Saída irrestrita (dois conjuntos de spin): os notebooks liam só o conjunto α. O PolyCalc lê os dois, dá HOMO/LUMO de
cada spin e os globais (maior ocupado e menor vazio entre os dois), com rótulo ``irrestrito`` e aviso.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple

from ..chem.valence import valence_report_for_file, valence_warnings
from . import execution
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
    m = execution.VERSION_PATTERNS["ORCA"].search(text)
    return execution.clean_text(m.group(1)) if m else None


_FINAL_ENERGY = re.compile(r"FINAL SINGLE POINT ENERGY\s+(-?\d+\.\d+)")
_SCF_BLOCK = re.compile(r"^[ \t]*TOTAL SCF ENERGY[ \t]*$", re.MULTILINE)
_SCF_TOTAL = re.compile(r"^[ \t]*Total Energy[ \t]*:[ \t]*(-?\d+\.\d+)[ \t]+Eh", re.MULTILINE)
_E_SCF = re.compile(r"^[ \t]*E\(SCF\)[ \t]*=[ \t]*(-?\d+\.\d+)[ \t]+Eh", re.MULTILINE)
# Linha "DE(CIS) = ... Eh (Root n)" do TD-DFT; o parêntese pode trazer mais texto depois do número da raiz.
_FOLLOWED_ROOT = re.compile(r"^[ \t]*DE\([A-Z-]+\)[ \t]*=[ \t]*-?\d+\.\d+[ \t]+Eh[ \t]*\(Root[ \t]+(\d+)[^)\n]*\)",
                            re.MULTILINE)


def extract_final_energy(text: str) -> float | None:
    """``FINAL SINGLE POINT ENERGY`` (a última). Num TD-DFT ela pode incluir a excitação da raiz seguida."""

    found = _FINAL_ENERGY.findall(text)
    return float(found[-1]) if found else None


def extract_scf_ground_energy(text: str) -> float | None:
    """Energia SCF do estado fundamental: ``Total Energy`` do último bloco ``TOTAL SCF ENERGY``; sem ele, o ``E(SCF)``
    do resumo do TD-DFT. Nunca a ``FINAL SINGLE POINT ENERGY``, que pode trazer a excitação ou outras correções."""

    blocks = list(_SCF_BLOCK.finditer(text))
    if blocks:
        m = _SCF_TOTAL.search(text, blocks[-1].end())
        if m:
            return float(m.group(1))
    found = _E_SCF.findall(text)
    return float(found[-1]) if found else None


def _add_energies(result: ParseResult, text: str, path: Path, *, always: bool) -> None:
    """As duas energias, cada uma com o seu nome. ``always``: grava a final mesmo sem valor (o DFT sempre gravou)."""

    final, scf = extract_final_energy(text), extract_scf_ground_energy(text)
    if final is not None or always:
        result.add("final_energy_Eh", final, "Eh", source_file=path.name)
    if scf is not None:
        result.add("scf_ground_energy_Eh", scf, "Eh", source_file=path.name)
    roots = _FOLLOWED_ROOT.findall(text)
    if roots and final is not None:
        result.metadata["final_energy_followed_root"] = int(roots[-1])
        result.metadata.setdefault("notes", []).append(
            f"A energia final inclui a excitação da raiz {int(roots[-1])} (a seguida pelo TD-DFT); a do estado "
            "fundamental é a energia SCF.")
    if final is not None and scf is not None and not normal_termination(text):
        result.metadata.setdefault("notes", []).append(
            "Saída sem terminação normal: a energia final e a SCF podem ser de geometrias diferentes.")


def extract_walltime_min(text: str) -> float | None:
    m = None
    # teto de dígitos: centenas de dígitos numa saída forjada passariam do limite do int() do Python
    for m in re.finditer(r"TOTAL RUN TIME:\s*(\d{1,9})\s+days\s+(\d{1,9})\s+hours\s+(\d{1,9})\s+minutes\s+(\d{1,9})\s+"
                         r"seconds(?:\s+(\d{1,9})\s+msec)?", text):
        pass
    if not m:
        return None
    d, h, mi, s = (int(m.group(i)) for i in range(1, 5))
    return d * 24 * 60 + h * 60 + mi + s / 60.0


class Orbital(NamedTuple):
    no: int
    occ: float
    e_eh: float
    e_ev: float


SPIN_UP, SPIN_DOWN = "SPIN UP ORBITALS", "SPIN DOWN ORBITALS"


def _orbital_rows(lines: list[str], j: int) -> tuple[list[Orbital], int]:
    """Linhas ``NO OCC E(Eh) E(eV)`` a partir de ``j``, até a primeira linha que não é do bloco depois de começar."""

    rows: list[Orbital] = []
    while j < len(lines):
        parts = lines[j].split()
        if len(parts) >= 4 and parts[0].isdigit():
            try:
                rows.append(Orbital(int(parts[0]), float(parts[1]), float(parts[2]), float(parts[3])))
            except ValueError:
                break
        elif rows:
            break
        j += 1
    return rows, j


def _table_line(line: str) -> bool:
    first = line.split()[:1]
    return bool(first) and (first[0] == "NO" or first[0].isdigit())


def extract_orbital_sets(text: str) -> list[dict[str, list[Orbital]]]:
    """Cada tabela ``ORBITAL ENERGIES`` do arquivo, como conjuntos de orbitais.

    Camada fechada (RKS/RHF, e também ROKS): ``{"restrito": linhas}``. Irrestrita (UKS/UHF): ``{"alfa": linhas,
    "beta": linhas}``, um conjunto por spin (``SPIN UP ORBITALS`` e ``SPIN DOWN ORBITALS``). Ler só o primeiro
    conjunto de uma saída irrestrita tomaria o spin α como se fosse a molécula toda."""

    sets: list[dict[str, list[Orbital]]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].strip() != "ORBITAL ENERGIES":
            i += 1
            continue
        j = i + 1  # até o título do spin α ou até a primeira linha da tabela (cabeçalho "NO" ou orbital)
        while j < len(lines) and lines[j].strip() != SPIN_UP and not _table_line(lines[j]):
            j += 1
        if j < len(lines) and lines[j].strip() == SPIN_UP:
            alpha, j = _orbital_rows(lines, j + 1)
            k = j
            while k < len(lines) and k <= j + 3 and lines[k].strip() != SPIN_DOWN:
                k += 1
            beta, j = _orbital_rows(lines, k + 1) if k < len(lines) and lines[k].strip() == SPIN_DOWN else ([], j)
            if alpha:
                sets.append({"alfa": alpha, "beta": beta})
        else:
            rows, j = _orbital_rows(lines, i + 1)
            if rows:
                sets.append({"restrito": rows})
        i = max(j, i + 1)
    return sets


def frontier_from_table(rows: list[Orbital], unit: str = "eV") -> dict:
    """HOMO = último ocupado antes do primeiro vazio; LUMO = primeiro vazio (``unit``: ``"eV"`` ou ``"Eh"``)."""

    homo = lumo = None
    for orbital in rows:
        energy = orbital.e_ev if unit == "eV" else orbital.e_eh
        if orbital.occ > 0.0:
            homo = energy
        elif orbital.occ == 0.0 and lumo is None:
            lumo = energy
            break
    return {"HOMO": homo, "LUMO": lumo}


def frontier_from_sets(orbital_set: dict[str, list[Orbital]], unit: str = "eV") -> dict:
    """Fronteira de um conjunto de orbitais, restrito ou irrestrito.

    Irrestrito: HOMO e LUMO de cada spin, e os globais: HOMO = o maior ocupado e LUMO = o menor vazio entre os dois
    spins (o gap global pode ser bem menor que o de cada spin). ``spin``: ``"restrito"`` ou ``"irrestrito"``.
    Sem o conjunto β (tabela cortada antes do ``SPIN DOWN ORBITALS``), os globais ficam vazios: vindos só do α,
    seriam o valor de um spin com cara de molécula toda."""

    if "restrito" in orbital_set:
        return {"spin": "restrito", **frontier_from_table(orbital_set["restrito"], unit)}
    alpha = frontier_from_table(orbital_set["alfa"], unit)
    beta = frontier_from_table(orbital_set["beta"], unit)
    out = {"spin": "irrestrito", "HOMO": None, "LUMO": None, "alfa": alpha, "beta": beta,
           "beta_lido": bool(orbital_set["beta"])}
    if out["beta_lido"]:
        homos = [v for v in (alpha["HOMO"], beta["HOMO"]) if v is not None]
        lumos = [v for v in (alpha["LUMO"], beta["LUMO"]) if v is not None]
        out.update(HOMO=max(homos) if homos else None, LUMO=min(lumos) if lumos else None)
    return out


def _gap(frontier: dict) -> float | None:
    if frontier["HOMO"] is None or frontier["LUMO"] is None:
        return None
    return float(frontier["LUMO"] - frontier["HOMO"])


def _fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}".replace(".", ",")


def add_frontier(result: ParseResult, orbital_set: dict[str, list[Orbital]], path: Path, *, always: bool) -> bool:
    """HOMO, LUMO e gap no resultado (``always``: grava o gap mesmo sem valor, como o DFT sempre fez). Saída irrestrita: também os valores de cada spin, o rótulo ``irrestrito`` nos
    metadados e um aviso dizendo de onde vêm os valores globais (nenhum número único sem aviso). Devolve False
    quando a saída é irrestrita e o conjunto β não foi lido (o erro já fica no resultado)."""

    frontier = frontier_from_sets(orbital_set)
    result.metadata["orbital_spin"] = frontier["spin"]
    both = frontier["spin"] == "irrestrito"  # globais vindos dos dois spins: a origem vai junto
    result.add("HOMO_eV", frontier["HOMO"], "eV", source_file=path.name,
               derived_from="max(HOMO α, HOMO β)" if both else None)
    result.add("LUMO_eV", frontier["LUMO"], "eV", source_file=path.name,
               derived_from="min(LUMO α, LUMO β)" if both else None)
    if frontier["spin"] == "restrito":
        if always or _gap(frontier) is not None:
            result.add("gap_eV", _gap(frontier), "eV", derived_from="LUMO - HOMO")
        return True
    result.add("gap_eV", _gap(frontier), "eV", derived_from="min(LUMO α, LUMO β) - max(HOMO α, HOMO β)")
    for spin, tag in (("alfa", "alpha"), ("beta", "beta")):
        result.add(f"HOMO_{tag}_eV", frontier[spin]["HOMO"], "eV", source_file=path.name)
        result.add(f"LUMO_{tag}_eV", frontier[spin]["LUMO"], "eV", source_file=path.name)
        result.add(f"gap_{tag}_eV", _gap(frontier[spin]), "eV", derived_from=f"LUMO {tag} - HOMO {tag}")
    if not frontier["beta_lido"]:
        result.errors.append("Saída irrestrita sem o conjunto β (SPIN DOWN ORBITALS) lido: a tabela de orbitais "
                             "parece cortada. HOMO, LUMO e gap globais ficam vazios.")
        return False
    result.warnings.append(
        "Saída irrestrita (dois conjuntos de spin, α e β): HOMO é o maior orbital ocupado e LUMO o menor vazio "
        f"entre os dois spins; gap global {_fmt(_gap(frontier))} eV, gap α {_fmt(_gap(frontier['alfa']))} eV, "
        f"gap β {_fmt(_gap(frontier['beta']))} eV. Não compare com gap de camada fechada sem olhar os dois spins.")
    return True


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
    if record := execution.from_output(text):
        result.metadata["execution"] = record
    _add_energies(result, text, path, always=True)

    tables = extract_orbital_sets(text)
    result.metadata["n_orbital_tables"] = len(tables)
    complete = add_frontier(result, (tables[-1] if orbital_table == "last" else tables[0]) if tables
                            else {"restrito": []}, path, always=True)
    result.add("walltime_min", extract_walltime_min(text), "min", source_file=path.name)

    if not result.metadata["normal_termination"]:
        result.warnings.append("Marcador de terminação normal do ORCA não encontrado.")
    if "geometry optimization" in text.lower() or any(" OPT" in k.upper() for k in result.metadata["keywords"]):
        result.metadata["optimization_converged"] = "HURRAY" in text or "THE OPTIMIZATION HAS CONVERGED" in text
        if not result.metadata["optimization_converged"]:
            result.warnings.append("Não foi encontrada a indicação de convergência da otimização.")
    if complete and result.get("HOMO_eV") is None:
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
    if record := execution.from_output(text):
        result.metadata["execution"] = record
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
    _add_energies(result, text, path, always=False)
    # Orbitais de fronteira do estado fundamental (o SCF que precede o TD-DFT), para comparar com outros métodos (E14).
    tables = extract_orbital_sets(text)
    if tables:
        add_frontier(result, tables[-1], path, always=False)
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
