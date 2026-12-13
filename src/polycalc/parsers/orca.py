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

import math
import re
from pathlib import Path
from typing import NamedTuple

from ..chem.valence import valence_report_for_file, valence_warnings
from ..constants import HARTREE_TO_KCAL_MOL
from . import execution, method_warnings
from .common import EditorLines, ParseResult, read_text_with_lines
from .spectra import DEFAULT_SETTINGS, SUMMARY_UNITS, SpectrumSettings, summarize_states



def normal_termination(text: str) -> bool:
    upper = text.upper()
    return "ORCA TERMINATED NORMALLY" in upper or "NORMAL TERMINATION" in upper


def extract_input_echo(text: str) -> list[str]:
    """Linhas do arquivo de entrada ecoadas no início da saída (``|  2> ! B3LYP ...``)."""

    lines = []
    for match in re.finditer(r"^\|\s*\d+>\s?(.*)$", text, flags=re.MULTILINE):
        lines.append(match.group(1).rstrip())
    return lines


_GEOMETRY_START = re.compile(r"^\s*\*\s*(?:xyz|int|gzmt|internal)\b", re.IGNORECASE)


def without_geometry(input_lines: list[str]) -> list[str]:
    """Entrada ecoada sem as linhas de átomos de ``* xyz ... *`` (ficam o cabeçalho e o ``*`` que fecha).

    Assim um bloco ``%...`` escrito depois de uma geometria grande continua no eco curto guardado nos metadados.
    """

    kept: list[str] = []
    in_coords = False
    for line in input_lines:
        stripped = line.strip()
        if in_coords:
            if stripped == "*":
                in_coords = False
                kept.append(line)
            continue
        if _GEOMETRY_START.match(line):
            in_coords = True
        kept.append(line)
    return kept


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


# Como o primeiro SCF da execução começou (pedido 1616, adendo 3): do zero, com o chute do programa, ou de orbitais
# lidos de outro arquivo (MORead, pedido na entrada ou escolhido sozinho pelo AutoStart, que lê um .gbw de mesmo nome).
SCF_FROM_SCRATCH, SCF_READ_ORBITALS = "do zero", "orbitais lidos"
_GUESS_HEADER = re.compile(r"^[ \t]*INITIAL GUESS:[ \t]*([A-Za-z][A-Za-z0-9 ()_-]{0,40}?)[ \t]*$", re.MULTILINE)
_GUESS_READ = re.compile(r"Guess MOs are being read|Guess is set to MORead", re.IGNORECASE)
_AUTOSTART_READ = re.compile(r"Guess is set to MORead", re.IGNORECASE)
# Início da tabela de iterações de um SCF: o título "SCF ITERATIONS" (até o ORCA 5) ou, no ORCA 6, que não tem esse
# título, o cabeçalho "Iteration    Energy (Eh) ..." de cada bloco (D-I-I-S, S-O-S-C-F).
_SCF_ITERATIONS = re.compile(r"^[ \t]*(?:SCF ITERATIONS[ \t]*$|Iteration[ \t]+Energy[ \t]+\(Eh\))", re.MULTILINE)
_INPUT_MOREAD = re.compile(r"(?i)(?:^|[\s!])moread\b|%moinp\b")


def scf_start(text: str, input_lines: list[str] | None = None) -> dict | None:
    """``{"origin", "guess", "autostart"}`` do primeiro SCF da saída; None quando a saída não diz.

    Lê só o trecho antes da primeira tabela de iterações (``SCF ITERATIONS`` ou, no ORCA 6, o cabeçalho
    ``Iteration    Energy (Eh)``; numa otimização, os ciclos seguintes sempre partem dos orbitais
    do ciclo anterior). ``origin``: ``orbitais lidos`` com ``INITIAL GUESS: MOREAD``, ``Guess MOs are being read`` ou
    ``Guess is set to MORead`` (o AutoStart, ``autostart`` True); ``do zero`` com outro ``INITIAL GUESS: …`` (o chute
    do programa, guardado literal em ``guess``). Sem nenhum desses textos, ``MORead`` ou ``%moinp`` no eco da entrada
    (``input_lines``) ainda conta como orbitais lidos; sem nada, None (nunca um palpite)."""

    first = _SCF_ITERATIONS.search(text)
    head = text[:first.start()] if first else text
    header = _GUESS_HEADER.search(head)
    guess = " ".join(header.group(1).split()) if header else None
    autostart = bool(_AUTOSTART_READ.search(head))
    if _GUESS_READ.search(head) or (guess is not None and guess.upper() == "MOREAD"):
        return {"origin": SCF_READ_ORBITALS, "guess": guess or "MORead", "autostart": autostart}
    if guess is not None:
        return {"origin": SCF_FROM_SCRATCH, "guess": guess, "autostart": False}
    if any(_INPUT_MOREAD.search(line.split("#", 1)[0]) for line in input_lines or []):   # "#" abre comentário
        return {"origin": SCF_READ_ORBITALS, "guess": "MORead (pedido na entrada)", "autostart": False}
    return None


def scf_start_label(record: dict | None) -> str | None:
    """``do zero (MODEL POTENTIAL)``, ``orbitais lidos (MOREAD, AutoStart)``; None sem registro."""

    if not isinstance(record, dict) or record.get("origin") not in (SCF_FROM_SCRATCH, SCF_READ_ORBITALS):
        return None
    detail = [str(record["guess"])[:60]] if record.get("guess") else []
    if record.get("autostart"):
        detail.append("AutoStart")
    return f"{record['origin']} ({', '.join(detail)})" if detail else str(record["origin"])


class Located(NamedTuple):
    """Um número lido da saída e a posição (no texto) de onde ele saiu, para citar ``arquivo:linha``."""

    value: float
    pos: int


# Última iteração do SCF (pedido 2026-12-13, item 1). A energia total do SCF pode trazer, depois da convergência, a
# reintegração da troca numa grade final ("Exchange energy change after final integration", COSX). Ela varia entre uma
# execução do zero e outra que leu orbitais mesmo com a mesma solução; a energia da última iteração não a tem.
_SCF_ITER_ROW = re.compile(r"^[ \t]*\d{1,6}[ \t]+(-?\d{1,9}\.\d{1,20})(?=[ \t]|$)", re.MULTILINE)
# ORCA 5 com impressão detalhada: um quadro "ITERATION n" por iteração, com a linha "Total Energy : ... Eh"
_SCF_ITER_VERBOSE = re.compile(r"^[ \t]*Total Energy[ \t]*:[ \t]*(-?\d{1,9}\.\d{1,20})[ \t]*Eh", re.MULTILINE)
_SCF_ITER_END = re.compile(r"SCF CONVERGED AFTER|SCF NOT CONVERGED|^[ \t]*(?:TOTAL SCF ENERGY|WAVEFUNCTION STABILITY "
                           r"ANALYSIS|SCF STABILITY ANALYSIS RESULT)[ \t]*$", re.MULTILINE)
_EXCHANGE_CHANGE = re.compile(r"^[ \t]*Exchange energy change after final integration[ \t]*[:=][ \t]*"
                              r"(-?\d{1,9}\.\d{1,15}(?:[eE][-+]?\d{1,3})?)", re.MULTILINE)


def _final_scf_window(text: str) -> tuple[int, int] | None:
    """Do início da tabela de iterações do SCF que deu a energia lida (o último antes do último ``TOTAL SCF ENERGY``;
    sem esse bloco, o último da saída) até esse bloco (ou o fim). No ORCA 6 um SCF tem um cabeçalho por bloco
    (D-I-I-S, depois S-O-S-C-F): cabeçalhos sem fim de SCF entre eles são do mesmo SCF, e a janela começa no 1º."""
    blocks = list(_SCF_BLOCK.finditer(text))
    stop = blocks[-1].start() if blocks else len(text)
    starts = list(_SCF_ITERATIONS.finditer(text, blocks[-2].end() if len(blocks) > 1 else 0, stop))
    if not starts:
        return None
    first = len(starts) - 1
    while first > 0 and not _SCF_ITER_END.search(text, starts[first - 1].end(), starts[first].start()):
        first -= 1
    return starts[first].end(), stop


def last_scf_iteration(text: str) -> Located | None:
    """Energia (Eh) da última linha da tabela de iterações desse SCF: a 2ª coluna de uma linha que começa pelo número
    da iteração (ORCA 5 e 6), ou, sem essas linhas, o último ``Total Energy :`` dos quadros ``ITERATION n`` (ORCA 5
    detalhado); até ``SCF CONVERGED``/``NOT CONVERGED``, a análise de estabilidade ou o bloco da energia total."""
    window = _final_scf_window(text)
    if window is None:
        return None
    begin, stop = window
    end = _SCF_ITER_END.search(text, begin, stop)
    limit = end.start() if end else stop
    rows = list(_SCF_ITER_ROW.finditer(text, begin, limit)) or list(_SCF_ITER_VERBOSE.finditer(text, begin, limit))
    if not rows:
        return None
    value = float(rows[-1].group(1))
    return Located(value, rows[-1].start(1)) if math.isfinite(value) else None


def final_integration_exchange_change(text: str) -> Located | None:
    """``Exchange energy change after final integration`` (Eh) desse SCF, literal; None quando a saída não traz."""
    window = _final_scf_window(text)
    begin, stop = window if window else (0, len(text))
    found = list(_EXCHANGE_CHANGE.finditer(text, begin, stop))
    if not found:
        return None
    value = float(found[-1].group(1))
    return Located(value, found[-1].start(1)) if math.isfinite(value) else None


# Mesma geometria e mesmo funcional (pedido 2026-12-13, item 2): o funcional é o bloco que o ORCA imprime ao montar o
# SCF, de "Density Functional  Method  ...." até a linha em branco ou a da aproximação RI (que diz da base auxiliar,
# não do funcional), comparado literal (espaços normalizados); a carga e
# a multiplicidade vêm das linhas "Total Charge"/"Multiplicity" ou, sem elas, do "* xyz c m" da entrada.
_FUNCTIONAL_START = re.compile(r"^[ \t]*Density Functional[ \t]+Method[ \t]+\.{3,}", re.MULTILINE)
_CHARGE = re.compile(r"^[ \t]*Total Charge[ \t]+Charge[ \t]+\.{3,}[ \t]*(-?\d{1,4})[ \t]*$", re.MULTILINE)
_MULT = re.compile(r"^[ \t]*Multiplicity[ \t]+Mult[ \t]+\.{3,}[ \t]*(\d{1,4})[ \t]*$", re.MULTILINE)
_INPUT_CHARGE_MULT = re.compile(r"^\s*\*\s*(?:xyz|xyzfile|int|gzmt|internal|pdbfile)\s+(-?\d{1,4})\s+(\d{1,4})\b",
                                re.IGNORECASE)
_EXCITED = re.compile(r"^[ \t]*(?:TD-DFT|CIS)(?:/TDA)?[ \t-]+EXCITED STATES(?:[ \t]*\((SINGLETS|TRIPLETS)\))?",
                      re.MULTILINE)
_FUNCTIONAL_END = re.compile(r"^[ \t]*RI(?:-approximation|JCOSX|J-COSX|JK)\b|^[ \t]*$")
MAX_FUNCTIONAL_LINES = 40


def dft_functional(text: str) -> str | None:
    """O bloco do funcional do primeiro SCF, numa linha (``" | "`` entre as linhas), sem as linhas da aproximação RI;
    None sem o bloco."""
    m = _FUNCTIONAL_START.search(text)
    if not m:
        return None
    start = text.rfind("\n", 0, m.start()) + 1
    kept = []
    for line in text[start:start + 200 * MAX_FUNCTIONAL_LINES].split("\n")[:MAX_FUNCTIONAL_LINES]:
        if _FUNCTIONAL_END.match(line):
            break
        kept.append(" ".join(line.split()))
    return " | ".join(kept)


def charge_multiplicity(text: str, input_lines: list[str] | None = None) -> tuple[int | None, int | None]:
    """(carga, multiplicidade) do primeiro SCF; sem as linhas do SCF, as da geometria da entrada; None sem nada."""
    charge, mult = _CHARGE.search(text), _MULT.search(text)
    if charge and mult:
        return int(charge.group(1)), int(mult.group(1))
    for line in input_lines or []:
        m = _INPUT_CHARGE_MULT.match(line.split("#", 1)[0])
        if m:
            return int(m.group(1)), int(m.group(2))
    return (int(charge.group(1)) if charge else None), (int(mult.group(1)) if mult else None)


def excited_states(text: str) -> str | None:
    """``singletos``, ``tripletos``, ``singletos e tripletos`` ou ``sim`` (sem dizer o spin) quando a saída tem a
    tabela de estados excitados do TD-DFT/CIS; None sem ela."""
    found = {m.group(1) for m in _EXCITED.finditer(text)}
    if not found:
        return None
    spins = [name for key, name in (("SINGLETS", "singletos"), ("TRIPLETS", "tripletos")) if key in found]
    return " e ".join(spins) or "sim"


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


# Análise de estabilidade do SCF (STABPerform). Formato do ORCA 6: título "WAVEFUNCTION STABILITY ANALYSIS", raízes
# "E( 0) =  -0.05000000 Eh" e o veredito "The stability analysis indicates that the wavefunction is unstable" (ou
# "shows that the wavefunction is stable"); com o reinício, "Restart requested: ..." e um 2º bloco depois do novo SCF.
# Formato antigo: "SCF STABILITY ANALYSIS RESULT", linhas "0  -0.100000" e "Stability Analysis indicates an UNSTABLE".
STAB_TITLE = re.compile(r"^[ \t]*(?:WAVEFUNCTION STABILITY ANALYSIS|SCF STABILITY ANALYSIS RESULT)[ \t]*$", re.MULTILINE)
_STAB_ROOT = re.compile(r"^[ \t]*(?:E\([ \t]*\d{1,4}\)[ \t]*=|\d{1,4})[ \t]+([-+]?\d{1,6}\.\d{1,12})(?:[ \t]*Eh)?[ \t]*$",
                        re.MULTILINE)
_STAB_VERDICT = re.compile(r"(?i)wavefunction is (unstable|stable)\b|stability analysis indicates an? (unstable|stable)\b")
_STAB_RESTART = re.compile(r"Restart requested|The wavefunction in try")
_FINAL_INTEGRATION = re.compile(r"^[ \t]*Total energy after final integration[ \t]*:[ \t]*(-?\d{1,9}\.\d{1,15})[ \t]+Eh",
                                re.MULTILINE)
_GEOM_CYCLE = re.compile(r"GEOMETRY OPTIMIZATION CYCLE[ \t]+\d{1,9}(?!\d)")
_S2 = re.compile(r"Expectation value of <S\*\*2>[ \t]*:[ \t]*(-?\d{1,6}\.\d{1,12})")
_S2_IDEAL = re.compile(r"Ideal value S\*\(S\+1\) for S=[ \t]*\d{1,4}(?:\.\d{1,4})?[ \t]*:[ \t]*(\d{1,6}\.\d{1,12})")
CLOSED_SHELL, RESTRICTED_OPEN = "camada fechada", "restrita de camada aberta"
UNRESTRICTED, BROKEN_SYMMETRY = "irrestrita", "irrestrita com simetria quebrada"
WAVEFUNCTIONS = (CLOSED_SHELL, RESTRICTED_OPEN, UNRESTRICTED, BROKEN_SYMMETRY)


def _last_float(pattern: re.Pattern, text: str, start: int = 0, end: int | None = None) -> float | None:
    found = pattern.findall(text, start, len(text) if end is None else end)
    if not found:
        return None
    value = float(found[-1])
    return value if math.isfinite(value) else None


def _same_spin_sets(alpha: list[Orbital], beta: list[Orbital]) -> bool:
    """α = β na precisão impressa (6 casas em Eh): qualquer dígito impresso diferente conta como diferente. A margem de
    meia unidade só absorve o arredondamento do float, nunca uma unidade inteira."""
    return len(alpha) == len(beta) and all(a.occ == b.occ and abs(a.e_eh - b.e_eh) < 5e-7 for a, b in zip(alpha, beta))


def final_wavefunction(text: str, sets: list[dict[str, list[Orbital]]] | None = None) -> str | None:
    """Tipo da função de onda da última tabela de orbitais: camada fechada, restrita de camada aberta, irrestrita ou
    irrestrita com simetria quebrada. Irrestrita com α = β é camada fechada; com o mesmo número de elétrons α e β e
    orbitais diferentes é simetria quebrada (um singleto que deixou de ser camada fechada). Sem limiar numérico: o ⟨S²⟩
    medido fica no registro para quem quiser julgar a contaminação de spin. ``sets``: as tabelas já lidas de ``text``."""

    sets = extract_orbital_sets(text) if sets is None else sets
    if not sets:
        return None
    last = sets[-1]
    if "restrito" in last:
        return CLOSED_SHELL if all(o.occ in (0.0, 2.0) for o in last["restrito"]) else RESTRICTED_OPEN
    if _same_spin_sets(last["alfa"], last["beta"]):
        return CLOSED_SHELL
    occupied = [sum(1 for o in last[spin] if o.occ > 0.5) for spin in ("alfa", "beta")]
    return BROKEN_SYMMETRY if occupied[0] == occupied[1] else UNRESTRICTED


def extract_stability(text: str, sets: list[dict[str, list[Orbital]]] | None = None) -> dict | None:
    """Registro da análise de estabilidade do SCF, ou ``None`` sem análise na saída.

    Sempre: o menor autovalor de cada análise (com sinal, Eh) e o veredito. Com o reinício do SCF (instável e o ORCA
    seguiu o autovetor): ``restarted``, o menor autovalor da 1ª análise, a energia SCF antes e depois do reinício, ⟨S²⟩
    e o tipo final da função de onda. Valor que a saída não traz fica ``None`` (nunca um palpite).

    Numa otimização, o reinício e a energia depois dele ficam presos ao ciclo de geometria da 1ª análise (até o
    próximo ``GEOMETRY OPTIMIZATION CYCLE``): a energia de uma geometria posterior não é a do SCF reiniciado, e outra
    análise num passo seguinte não prova reinício."""

    titles = list(STAB_TITLE.finditer(text))
    if not titles:
        return None
    analyses = []
    for k, title in enumerate(titles):
        end = titles[k + 1].start() if k + 1 < len(titles) else len(text)
        verdict = _STAB_VERDICT.search(text, title.end(), end)
        roots = [float(v) for v in _STAB_ROOT.findall(text, title.end(), verdict.start() if verdict else end)]
        roots = [v for v in roots if math.isfinite(v)]
        word = (verdict.group(1) or verdict.group(2)).lower() if verdict else None
        analyses.append({"lowest_eigenvalue_Eh": min(roots) if roots else None,
                         "verdict": {"unstable": "instável", "stable": "estável"}.get(word or "")})
    first = titles[0].start()
    next_cycle = _GEOM_CYCLE.search(text, first)
    stop = next_cycle.start() if next_cycle else len(text)  # fim do ciclo de geometria da 1ª análise
    restarted = bool(_STAB_RESTART.search(text, first, stop)) or (
        len(titles) > 1 and titles[1].start() < stop and analyses[0]["verdict"] == "instável")
    s2, s2_ideal = _last_float(_S2, text), _last_float(_S2_IDEAL, text)
    record: dict = {"analyses": analyses, "restarted": restarted,
                    "first_lowest_eigenvalue_Eh": analyses[0]["lowest_eigenvalue_Eh"], "s2": s2, "s2_ideal": s2_ideal,
                    "final_wavefunction": final_wavefunction(text, sets)}
    if restarted:
        before = _last_float(_FINAL_INTEGRATION, text, 0, first)
        record["energy_before_restart_Eh"] = before if before is not None else _last_float(_SCF_TOTAL, text, 0, first)
        record["energy_after_restart_Eh"] = _last_float(_SCF_TOTAL, text, first, stop)
    return record


def _fmt_eh(value: float | None, digits: int = 6) -> str:
    return "—" if value is None else f"{value:.{digits}f}".replace(".", ",").replace("-", "−")


def add_stability(result: ParseResult, text: str, sets: list[dict[str, list[Orbital]]]) -> None:
    """Grava o tipo da função de onda e o registro da análise de estabilidade nos metadados; avisa quando o SCF foi
    reiniciado."""

    kind = final_wavefunction(text, sets)
    if kind is not None:
        result.metadata["wavefunction"] = kind
    record = extract_stability(text, sets)
    if record is None:
        return
    result.metadata["scf_stability"] = record
    if not record["restarted"]:
        return
    before, after = record.get("energy_before_restart_Eh"), record.get("energy_after_restart_Eh")
    delta = ""
    if before is not None and after is not None:
        side = ": o reinício achou uma solução mais baixa" if after < before else ""
        delta = f" (Δ {_fmt_eh((after - before) * HARTREE_TO_KCAL_MOL, 2)} kcal/mol{side})"
    result.warnings.append(
        "A análise de estabilidade achou o SCF instável e o ORCA reiniciou o SCF: menor autovalor da 1ª análise "
        f"{_fmt_eh(record['first_lowest_eigenvalue_Eh'])} Eh; energia antes {_fmt_eh(before)} Eh, depois "
        f"{_fmt_eh(after)} Eh{delta}; ⟨S²⟩ final {_fmt_eh(record['s2'], 4)}; função de onda final: "
        f"{record['final_wavefunction'] or 'não lida'}. Não compare com resultado de camada fechada sem conferir esses números.")


# --------------------------------------------------------------------------- #
# Classe de fechamento da otimização (pedido 1616, item 1)
# --------------------------------------------------------------------------- #

OPT_CONVERGED_MARKERS = ("HURRAY", "THE OPTIMIZATION HAS CONVERGED")
_CONV_TABLE = "|Geometry convergence|"
# Linha da tabela: rótulo, valor, tolerância, YES/NO. Só espaços e tabulações entre os campos; números com teto de dígitos.
_CONV_ROW = re.compile(r"^[ \t]*([A-Za-z][A-Za-z()]{0,20}(?:[ ][A-Za-z()]{1,20}){0,3})[ \t]+"
                       r"([-+]?\d{1,6}\.\d{1,16}(?:[eEdD][-+]?\d{1,3})?)[ \t]+"
                       r"(\d{1,6}\.\d{1,16}(?:[eEdD][-+]?\d{1,3})?)[ \t]+(YES|NO)[ \t]*$")
_CONV_TABLE_LINES = 20      # a tabela tem 5 linhas de critério; o resto da busca para aí
_CLOSURE_MESSAGE_CHARS = 400
CLOSURE_ALL, CLOSURE_OVERACHIEVED, CLOSURE_ENERGY = "todos os critérios", "overachieved", "tudo menos a energia"
CLOSURE_UNIDENTIFIED, CLOSURE_NOT_CONVERGED = "convergiu, classe não identificada", "não convergiu"
CLOSURE_CLASSES = (CLOSURE_ALL, CLOSURE_OVERACHIEVED, CLOSURE_ENERGY, CLOSURE_UNIDENTIFIED, CLOSURE_NOT_CONVERGED)


def _number(text: str) -> float | None:
    value = float(text.replace("D", "E").replace("d", "e"))
    return value if math.isfinite(value) else None


def _convergence_rows(lines: list[str]) -> tuple[list[dict], int]:
    """Critérios de uma tabela "Geometry convergence" (linhas logo depois do título) e o índice da última linha lida."""
    rows: list[dict] = []
    last = 0
    for i, line in enumerate(lines[:_CONV_TABLE_LINES]):
        m = _CONV_ROW.match(line)
        if not m:
            if rows and not line.strip(" \t-."):   # traço ou pontilhado depois das linhas: a tabela acabou
                break
            continue
        value, tolerance = _number(m.group(2)), _number(m.group(3))
        ratio = abs(value) / tolerance if value is not None and tolerance else None
        rows.append({"item": m.group(1), "value": value, "tolerance": tolerance,
                     "ratio": ratio if ratio is None or math.isfinite(ratio) else None,
                     "converged": m.group(4) == "YES"})
        last = i
    return rows, last


def _paragraph(lines: list[str], i: int) -> str:
    """O parágrafo (linhas seguidas não vazias) que contém a linha ``i``, numa linha só e com teto de tamanho."""
    lo = i
    while lo > 0 and lines[lo - 1].strip():
        lo -= 1
    hi = i
    while hi + 1 < len(lines) and lines[hi + 1].strip():
        hi += 1
    return " ".join(" ".join(lines[lo:hi + 1]).split())[:_CLOSURE_MESSAGE_CHARS]


def optimization_closure(text: str) -> dict | None:
    """Como a otimização do ORCA fechou, lido da saída, sem regra própria de convergência.

    Usa a **última** tabela "Geometry convergence" antes do aviso de convergência (``HURRAY`` / ``THE OPTIMIZATION HAS
    CONVERGED``) ou, sem aviso, a última do arquivo, e a mensagem que o ORCA imprime entre as duas:

    - ``overachieved``: a mensagem diz que um critério foi superado ("The gradient convergence is overachieved…" ou
      "The step convergence is overachieved…"); ``overachieved`` guarda qual (``gradient`` ou ``step``);
    - ``tudo menos a energia``: "Everything but the energy has converged…";
    - ``todos os critérios``: sem uma dessas mensagens e todas as linhas da tabela em YES;
    - ``convergiu, classe não identificada``: aviso de convergência sem mensagem conhecida e com alguma linha em NO;
    - ``não convergiu``: sem aviso de convergência.

    ``criteria``: cada linha da tabela, com valor, tolerância, ``ratio`` = |valor| / tolerância e YES/NO.
    ``message``: o texto literal da mensagem (inglês, como na saída). None quando não há tabela nem aviso.
    """
    lines = text.splitlines()
    converged_at = next((i for i in range(len(lines) - 1, -1, -1)
                         if any(m in lines[i] for m in OPT_CONVERGED_MARKERS)), None)
    if converged_at is not None:   # o bloco do HURRAY tem 3 linhas: a mensagem fica antes da primeira delas
        while converged_at > 0 and any(m in lines[converged_at - 1] for m in OPT_CONVERGED_MARKERS):
            converged_at -= 1
    end = len(lines) if converged_at is None else converged_at
    starts = [i for i in range(end) if _CONV_TABLE in lines[i]]
    if not starts and converged_at is None:
        return None
    rows: list[dict] = []
    after = end
    if starts:
        rows, last = _convergence_rows(lines[starts[-1] + 1:end])
        after = starts[-1] + 1 + last + 1
    message, overachieved, closure = None, None, None
    if converged_at is not None:
        for i in range(after, end):
            low = lines[i].lower()
            if "overachieved" in low or "everything but the energy" in low:
                message = _paragraph(lines, i)
                break
        low_msg = (message or "").lower()
        if "everything but the energy" in low_msg:
            closure = CLOSURE_ENERGY
        elif "overachieved" in low_msg:
            closure = CLOSURE_OVERACHIEVED
            overachieved = ("gradient" if "gradient convergence is overachieved" in low_msg
                            else "step" if "step convergence is overachieved" in low_msg else None)
        elif rows and all(r["converged"] for r in rows):
            closure = CLOSURE_ALL
        else:
            closure = CLOSURE_UNIDENTIFIED
    return {"converged": converged_at is not None, "closure": closure or CLOSURE_NOT_CONVERGED,
            "overachieved": overachieved, "message": message, "criteria": rows, "n_convergence_tables": len(starts)}


def _fmt_residual(value: object) -> str:
    return f"{value:.3g}" if isinstance(value, (int, float)) and math.isfinite(value) else "—"


def closure_label(record: dict | None) -> str | None:
    """Classe numa frase curta: "overachieved (gradiente)" diz qual critério o ORCA declarou superado."""
    if not isinstance(record, dict) or record.get("closure") not in CLOSURE_CLASSES:
        return None
    which = {"gradient": "gradiente", "step": "passo"}.get(record.get("overachieved") or "")
    return f"{record['closure']} ({which})" if record["closure"] == CLOSURE_OVERACHIEVED and which else record["closure"]


def closure_residuals(record: dict | None) -> str | None:
    """Resíduos do último ciclo numa linha: ``Energy change -1.2e-06 / 5e-06 = 0.24× YES; …``."""
    rows = record.get("criteria") if isinstance(record, dict) else None
    if not isinstance(rows, list) or not rows:
        return None
    parts = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        ratio = r.get("ratio")
        times = "—" if not isinstance(ratio, (int, float)) else f"{ratio:.2f}×"
        parts.append(f"{r.get('item')} {_fmt_residual(r.get('value'))} / {_fmt_residual(r.get('tolerance'))} = "
                     f"{times} {'YES' if r.get('converged') else 'NO'}")
    return "; ".join(parts) or None


# --------------------------------------------------------------------------- #
# Solvente implícito usado de fato (pedido 2026-12-13 18:45, item 2)
# --------------------------------------------------------------------------- #

# A entrada pode trazer só o nome (``CPCM(<solvente>)``); os números usados aparecem só no bloco "CPCM SOLVATION
# MODEL" da saída (ORCA 5 e 6), e o regime do TD-DFT no cabeçalho "LR-CPCM (equilibrium)" / "(non-equilibrium)".
_SOLV_TITLE = re.compile(r"^[ \t]*CPCM SOLVATION MODEL[ \t]*$", re.MULTILINE)
_SOLV_END = re.compile(r"^[ \t]*Overall time for CPCM initialization\b", re.MULTILINE)
_SOLV_BLOCK_LINES = 80          # o bloco tem umas 25 linhas; sem a linha que o fecha, a busca para aí
# Linha "rótulo ... valor": o valor é o 1º campo depois dos três pontos (sem âncora no fim: a busca é linear numa linha
# longa); o número é conferido à parte, para "linha com valor não numérico" não virar "linha ausente".
_SOLV_NUMBERS = (("epsilon", re.compile(r"^[ \t]*Epsilon[ \t]+\.{3}[ \t]*(\S{1,40})", re.MULTILINE), "Epsilon"),
                 ("refractive_index", re.compile(r"^[ \t]*Refrac[ \t]+\.{3}[ \t]*(\S{1,40})", re.MULTILINE), "Refrac"),
                 ("rsolv", re.compile(r"^[ \t]*Rsolv[ \t]+\.{3}[ \t]*(\S{1,40})", re.MULTILINE), "Rsolv"))
_SOLV_FLOAT = re.compile(r"[-+]?\d{1,9}(?:\.\d{1,12})?(?:[eEdD][-+]?\d{1,3})?")
_SOLV_WORDS = (("epsilon_function", re.compile(r"^[ \t]*Epsilon function type[ \t]+\.{3}[ \t]*(\S[^\n]{0,200})",
                                               re.MULTILINE), "Epsilon function type"),
               ("solvent", re.compile(r"^[ \t]*Solvent:[ \t]+\.{3}[ \t]*(\S[^\n]{0,200})", re.MULTILINE), "Solvent:"))
_SOLV_WORD_CHARS = 60
_SOLV_SMD = re.compile(r"^[ \t]*SMD-CDS solvent descriptors\b", re.MULTILINE)
_LR_CPCM = re.compile(r"^[ \t]*LR-CPCM[ \t]*\((equilibrium|non-equilibrium)\)[ \t]*$", re.MULTILINE)
_EXCITED_INIT = re.compile(r"\*\*\*[ \t]*(?:TD-DFT|CIS)[ \t]+CALCULATION INITIALIZED")
_INPUT_SOLVATION = re.compile(r"(?i)(?:^|[\s!])(?:cpcmc?|smd|cosmo)\b|%cpcm\b")
SOLV_EQUILIBRIUM, SOLV_NONEQUILIBRIUM = "equilíbrio", "não equilíbrio"
SOLVATION_FIELDS = ("model", "solvent", "epsilon", "refractive_index", "rsolv", "epsilon_function", "tddft_regime")
WHY_NO_BLOCK = "a saída não traz o bloco CPCM SOLVATION MODEL"
WHY_NO_EXCITED = "a saída não tem TD-DFT/CIS"
WHY_NO_LR_HEADER = "TD-DFT/CIS sem o cabeçalho LR-CPCM (equilibrium/non-equilibrium) na saída"
SOLVATION_LABEL_MAX = 1200      # teto do rótulo: arquivo (80) + 7 campos de até ~145 caracteres cada


def _found(value: object, raw: str, line: int) -> dict:
    return {"value": value, "raw": raw, "line": line, "why": None}


def _missing(why: str) -> dict:
    return {"value": None, "raw": None, "line": None, "why": why}


def implicit_solvation(text: str, file: str = "", lines: EditorLines | None = None) -> dict | None:
    """Parâmetros do solvente implícito que o ORCA usou, copiados da saída, cada um com a linha de onde saiu.

    Lê o **último** bloco ``CPCM SOLVATION MODEL`` (numa otimização ele se repete a cada ciclo), do título até a linha
    ``Overall time for CPCM initialization`` (ou, sem ela, no máximo ``_SOLV_BLOCK_LINES`` linhas): modelo (``SMD`` com
    a linha ``SMD-CDS solvent descriptors``, senão ``CPCM``), ``Solvent:`` (o ORCA 5 só imprime com SMD), ``Epsilon``
    (constante dielétrica), ``Refrac`` (índice de refração), ``Rsolv`` e ``Epsilon function type``; e o regime do
    TD-DFT/CIS no último cabeçalho ``LR-CPCM (equilibrium)`` ou ``LR-CPCM (non-equilibrium)``.

    Cada campo de ``SOLVATION_FIELDS`` é ``{"value", "raw", "line", "why"}``: ``raw`` é o texto literal da saída,
    ``line`` a linha como o editor conta (``lines``, de ``read_text_with_lines``; sem ela, conta ``\\n`` em ``text``).
    Ausente ou ilegível: ``value`` None e ``why`` com o motivo; nunca um valor padrão do programa. Sem bloco, sem
    cabeçalho e sem pedido de solvente na entrada ecoada: None (cálculo em fase gasosa)."""

    def line(pos: int) -> int:
        return lines.line(text, pos) if lines is not None else text.count("\n", 0, pos) + 1

    titles = list(_SOLV_TITLE.finditer(text))
    regimes = list(_LR_CPCM.finditer(text))
    asked = any(_INPUT_SOLVATION.search(echo.split("#", 1)[0]) for echo in extract_input_echo(text))
    if not titles and not regimes and not asked:
        return None
    fields: dict[str, dict] = {}
    if titles:
        title = titles[-1]
        end = _SOLV_END.search(text, title.end())
        stop = end.end() if end else len(text)
        cap = title.end()
        for _ in range(_SOLV_BLOCK_LINES):   # teto de linhas: sem a linha que fecha, o bloco não vaza para o resto
            cap = text.find("\n", cap + 1)
            if cap < 0:
                cap = len(text)
                break
        stop = min(stop, cap)
        smd = _SOLV_SMD.search(text, title.end(), stop)
        mark = smd or title
        fields["model"] = _found("SMD" if smd else "CPCM", mark.group(0).strip(), line(mark.start()))
        for key, pattern, label in _SOLV_NUMBERS:
            m = pattern.search(text, title.end(), stop)
            if not m:
                fields[key] = _missing(f"o bloco CPCM SOLVATION MODEL não traz a linha {label}")
                continue
            value = _number(m.group(1)) if _SOLV_FLOAT.fullmatch(m.group(1)) else None
            fields[key] = (_found(value, m.group(1), line(m.start(1))) if value is not None
                           else _missing(f"a linha {label} traz um valor não numérico"))
        for key, pattern, label in _SOLV_WORDS:
            m = pattern.search(text, title.end(), stop)
            if not m:
                fields[key] = _missing(f"o bloco CPCM SOLVATION MODEL não traz a linha {label}"
                                       + (" (o ORCA 5 só a imprime com SMD)" if key == "solvent" else ""))
                continue
            raw = m.group(1).strip()
            fields[key] = (_found(raw, raw, line(m.start(1))) if len(raw) <= _SOLV_WORD_CHARS and raw.isprintable()
                           else _missing(f"a linha {label} traz texto com caractere de controle ou longo demais"))
    else:
        for key in SOLVATION_FIELDS[:-1]:
            fields[key] = _missing(WHY_NO_BLOCK)
    if regimes:
        m = regimes[-1]
        regime = SOLV_EQUILIBRIUM if m.group(1) == "equilibrium" else SOLV_NONEQUILIBRIUM
        fields["tddft_regime"] = _found(regime, m.group(0).strip(), line(m.start()))
    elif _EXCITED_INIT.search(text) or excited_states(text):
        fields["tddft_regime"] = _missing(WHY_NO_LR_HEADER)
    else:
        fields["tddft_regime"] = _missing(WHY_NO_EXCITED)
    return {"file": file, "n_blocks": len(titles), **fields}


_SOLV_LABELS = (("epsilon", "ε"), ("refractive_index", "n"), ("rsolv", "Rsolv"), ("epsilon_function", "função ε"))


def solvation_label(record: dict | None) -> str | None:
    """Uma linha, o arquivo citado uma vez e o regime do TD-DFT logo depois do modelo:
    ``saida.out: CPCM (l. 13) · solvente SOLVENTE-X (l. 21) · TD-DFT não equilíbrio (l. 30) · ε 7.1234 (l. 16) · …``.
    Campo ausente vira ``ε não lido (motivo)``; o regime só some quando a saída não tem TD-DFT/CIS. No máximo
    ``SOLVATION_LABEL_MAX`` caracteres. None sem registro."""
    if not isinstance(record, dict) or not isinstance(record.get("model"), dict):
        return None
    name = " ".join(str(record.get("file") or "").split())[:80]

    def part(label: str, field: object, shown: str | None = None) -> str:
        if not isinstance(field, dict) or field.get("value") is None or not isinstance(field.get("line"), int):
            why = field.get("why") if isinstance(field, dict) else None
            return f"{label} não lido ({str(why)[:120]})" if why else f"{label} não lido"
        text = shown if shown is not None else str(field.get("raw") or field["value"])
        return f"{label} {text[:_SOLV_WORD_CHARS]} (l. {field['line']})".lstrip()

    model, solvent = record["model"], record.get("solvent")
    parts = [part("", model, str(model.get("value"))[:10]) if model.get("value") is not None
             and isinstance(model.get("line"), int) else part("modelo", model)]
    if isinstance(solvent, dict) and parts[0][:6] != "modelo":
        parts.append(part("solvente", solvent))
    regime = record.get("tddft_regime")
    if isinstance(regime, dict) and (regime.get("value") is not None or regime.get("why") != WHY_NO_EXCITED):
        parts.append(part("TD-DFT", regime, str(regime.get("value"))))
    parts += [part(label, record.get(key)) for key, label in _SOLV_LABELS]
    return ((f"{name}: " if name else "") + " · ".join(parts))[:SOLVATION_LABEL_MAX]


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
    text, editor_lines = read_text_with_lines(path)
    result.files.append(str(path))
    input_lines = extract_input_echo(text)
    result.metadata.update(
        program="ORCA",
        orca_version=extract_version(text),
        keywords=extract_keywords(input_lines),
        input_echo=without_geometry(input_lines)[:60],
        normal_termination=normal_termination(text),
        orbital_table=orbital_table,
    )
    if record := execution.from_output(text):
        result.metadata["execution"] = record
    if start := scf_start(text, input_lines):   # pedido 1616, adendo 3: SCF do zero ou de orbitais lidos
        result.metadata["scf_start"] = start
    if solvation := implicit_solvation(text, path.name, editor_lines):   # pedido 2026-12-13 18:45, item 2
        result.metadata["implicit_solvation"] = solvation
    _add_energies(result, text, path, always=True)

    tables = extract_orbital_sets(text)
    result.metadata["n_orbital_tables"] = len(tables)
    complete = add_frontier(result, (tables[-1] if orbital_table == "last" else tables[0]) if tables
                            else {"restrito": []}, path, always=True)
    add_stability(result, text, tables)
    method_warnings.add(result, text, input_lines)
    result.add("walltime_min", extract_walltime_min(text), "min", source_file=path.name)

    if not result.metadata["normal_termination"]:
        result.warnings.append("Marcador de terminação normal do ORCA não encontrado.")
    if "geometry optimization" in text.lower() or any(" OPT" in k.upper() for k in result.metadata["keywords"]):
        # A classe só é registrada e mostrada (pedido 1616): não vira aviso nem muda o estado do cálculo.
        closure = optimization_closure(text)
        result.metadata["optimization_converged"] = bool(closure and closure["converged"])
        if closure is not None:
            result.metadata["optimization_closure"] = closure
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
    text, editor_lines = read_text_with_lines(path)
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
    if start := scf_start(text, input_lines):   # pedido 1616, adendo 3: SCF do zero ou de orbitais lidos
        result.metadata["scf_start"] = start
    if solvation := implicit_solvation(text, path.name, editor_lines):   # pedido 2026-12-13 18:45, item 2
        result.metadata["implicit_solvation"] = solvation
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
    add_stability(result, text, tables)
    method_warnings.add(result, text, input_lines)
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
