"""Portões de validação do pipeline de produção, lidos dos arquivos de cada etapa na importação.

Cada portão devolve ``{"gate": letra, "passed": bool, "failures": [...], "checks": {...}}``. Uma falha vira erro do
cálculo importado (status ``failed``): ele fica no histórico, mas fora dos datasets e das análises. Os critérios são
os da diretriz de 30/11/2026 e ficam fixos aqui, antes de ver os dados.

- C (xTB): mensagem de convergência na última tentativa e nenhum NOT_CONVERGED; gap HOMO–LUMO positivo; fórmula e
  conectividade de ``xtbopt.xyz`` iguais às da geometria de entrada; onde o --ohess rodou, o portão de frequências;
  onde houve reotimização deslocada, o RMSD partida × fim, com aviso quando ela praticamente não andou.
- D (DFT): otimização convergida, terminação normal, conectividade preservada; com Freq, o portão de frequências.

Portão de frequências: o ``freq_gate`` do run.sh conta os modos imaginários além da tolerância e reprova a geometria
acima do número aceito (os dois vêm do pacote de padrões; sem ele, o critério do programa). Reprovada, a etapa falha e
a geometria não semeia as seguintes. Aqui ele só é lido de volta, com o caráter de cada modo (``chem.vibmode``).
Uma geometria reprovada só segue liberada à mão no PolyCalc, por oligômero e etapa, com motivo escrito
(``.polycalc_freq_release``): o cálculo sai com aviso e o motivo nos metadados, no manifesto e na exportação.
- E (SCF): carga e multiplicidade lidas do output iguais às pedidas; SCF estável (quando a análise de estabilidade
  rodou); gap de Kohn–Sham positivo e diferente de 0,1 Eh exato.
- F (espectro): terminação normal; raiz mais alta acima de 3,4 eV (365 nm).
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from ..parsers.common import read_text_with_lines
from ..parsers.orca import (closure_label, closure_residuals, extract_input_echo, extract_orbital_sets, extract_stability,
                            final_wavefunction, frontier_from_sets, implicit_solvation, optimization_closure, scf_start,
                            scf_start_label, solvation_label)
from .inputs import SENS_DIR
from .swap_guard import DISPLACED_FILE, DISPLACED_RMSD_MAX_A, DISPLACED_RMSD_MIN_A, OLD_DIR, REJECTED_DIR, SWAP_FILE

HIGHEST_ROOT_MIN_EV = 3.4
SUSPECT_GAP_EH = 0.1


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


# Saída forjada não trava nem derruba a leitura: cada quebra de linha entre "total:" e "* wall-time" é um passo só
# (linear), e os números têm teto de dígitos (sem "1.2.3" nem centenas de dígitos virando inf)
_XTB_WALL = re.compile(r"total:(?:[ \t\r]*\n)+[ \t]*\*\s*wall-time:\s+(\d{1,9}) d,\s+(\d{1,9}) h,\s+(\d{1,9}) min,\s+"
                       r"(\d{1,9}(?:\.\d{1,9})?) sec")
_ORCA_WALL = re.compile(r"TOTAL RUN TIME:\s+(\d{1,9}) days\s+(\d{1,9}) hours\s+(\d{1,9}) minutes\s+(\d{1,9}) seconds\s+"
                        r"(\d{1,9}) msec")


def xtb_walltime_s(text: str) -> float | None:
    """Tempo de parede total de uma saída do xtb (bloco ``total:``)."""
    m = _XTB_WALL.search(text)
    if not m:
        return None
    d, h, mi, sec = (float(x) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + sec


# Custos O17: o número do gradiente e o contador de tentativas são conferidos antes do float()/int(); texto malformado
# ("1.2.3", "-", dígitos de outros alfabetos, centenas de algarismos) vira "não lido", sem derrubar o portão
_XTB_GRADIENT = re.compile(r"GRADIENT NORM[ \t]+(\S+)[ \t]+Eh")
_NUMBER = re.compile(r"\d{1,9}(?:\.\d{1,12})?(?:[Ee][-+]?\d{1,3})?", re.ASCII)  # norma: nunca negativa
_COUNT = re.compile(r"\d{1,9}", re.ASCII)
_XTB_CYCLES = re.compile(r"GEOMETRY OPTIMIZATION CONVERGED AFTER[ \t]+(\d{1,9})[ \t]+(?:ITERATIONS|CYCLES)", re.ASCII)


def xtb_final_gradient(text: str) -> float | None:
    """Norma do gradiente da última linha ``GRADIENT NORM … Eh``; ``None`` se faltar ou se o número for malformado
    (nunca cai para uma linha anterior)."""
    found = _XTB_GRADIENT.findall(text)
    if not found or not _NUMBER.fullmatch(found[-1]):
        return None
    value = float(found[-1])
    return value if math.isfinite(value) else None


def read_count(text: str) -> int | None:
    """Contador gravado pelo run.sh (ex.: ``.polycalc_attempts``): só algarismos ASCII, no máximo 9."""
    text = text.strip()
    return int(text) if _COUNT.fullmatch(text) else None


def gate_xtb(folder: Path, parsed_metadata: dict, features: dict) -> dict:
    from ..chem.connectivity import same_connectivity_xyz
    from ..chem.valence import check_valence

    failures: list[str] = []
    warnings: list[str] = []
    checks: dict = {}
    main = _read(folder / "xtb.out")
    checks["converged"] = "GEOMETRY OPTIMIZATION CONVERGED" in main and not (folder / "NOT_CONVERGED").exists()
    if not checks["converged"]:
        failures.append("otimização xTB sem a mensagem de convergência (ou com NOT_CONVERGED)")
    checks["attempts"] = read_count(_read(folder / ".polycalc_attempts"))
    checks["final_gradient_Eh_bohr"] = xtb_final_gradient(main)
    cyc = _XTB_CYCLES.search(main)
    checks["cycles"] = int(cyc.group(1)) if cyc else None
    wall = [xtb_walltime_s(_read(p)) for p in sorted(folder.rglob("*.out"))
            if OLD_DIR not in p.relative_to(folder).parts  # cópias da geometria anterior: o tempo já contou
            and p.relative_to(folder).parts[0] != SENS_DIR]  # teste de sensibilidade: extra, fora da base de tempos
    checks["walltime_s"] = round(sum(w for w in wall if w), 3) if any(wall) else None
    gap = features.get("hl_gap_eV")
    checks["hl_gap_eV"] = gap
    if gap is not None and gap <= 0:
        failures.append(f"gap HOMO–LUMO não positivo ({gap} eV)")
    checks["xtb_suspect"] = bool(parsed_metadata.get("xtb_suspect"))
    checks["fractional_occupation"] = parsed_metadata.get("fractional_occupation")
    checks["near_zero_gap"] = parsed_metadata.get("near_zero_gap")
    start, opt = folder / "input.xyz", folder / "xtbopt.xyz"
    first = folder.parent / "00_ff" / "geom.xyz"
    ref = first if first.is_file() else start
    if opt.is_file() and ref.is_file():
        same = same_connectivity_xyz(_read(ref), _read(opt))
        checks["connectivity_preserved"] = same
        if same is False:
            failures.append("a conectividade de xtbopt.xyz difere da geometria de entrada (ligação formada ou rompida)")
        f_ref, f_opt = check_valence(_read(ref)).formula, check_valence(_read(opt)).formula
        checks["formula_preserved"] = f_ref == f_opt
        if f_ref != f_opt:
            failures.append(f"fórmula mudou na otimização ({f_ref} → {f_opt})")
    hess = _read(folder / ".polycalc_hessian").strip()
    checks["hessian"] = hess or None
    if not freq_gate(folder, checks, failures, warnings) and hess == "imaginary":
        failures.append("frequência imaginária depois da reotimização a partir da geometria distorcida")
    geometry_swap(folder, checks, failures, warnings)
    displaced_reopt(folder, checks, warnings)
    return {"gate": "C", "passed": not failures, "failures": failures, "warnings": warnings, "checks": checks}


FREQ_SOURCES = frozenset({"hess/g98.out", "hess2/g98.out", "dft.out"})  # as saídas que o freq_gate do run.sh lê


def read_freq_gate(folder: Path) -> dict | None:
    """``.polycalc_freq_gate`` que o ``freq_gate`` do run.sh grava (pacotes anteriores não têm)."""
    text = _read(folder / ".polycalc_freq_gate")
    if "verdict=" not in text:
        return None
    raw = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    def finite(token: str) -> float | None:
        try:
            value = float(token)
        except ValueError:
            return None
        return value if math.isfinite(value) else None

    def number(key: str) -> float | None:
        return finite(raw.get(key, ""))

    values = [v for v in (finite(t) for t in raw.get("imaginary_cm", "").split()) if v is not None]
    count = number("count")
    max_count = number("max_count")
    return {"verdict": raw.get("verdict", "").strip(), "source": raw.get("source", "").strip(), "tol_cm": number("tol_cm"),
            "max_count": None if max_count is None else int(max_count), "count": None if count is None else int(count),
            "imaginary_cm": values}


RELEASE_FILE = ".polycalc_freq_release"


def read_freq_release(folder: Path) -> dict | None:
    """Liberação à mão de uma geometria reprovada (grava ``pipeline.service.release_geometry``)."""
    text = _read(folder / RELEASE_FILE)
    if not text:
        return None
    raw = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    values = []
    for token in raw.get("imaginary_cm", "").split():
        try:
            values.append(float(token))
        except ValueError:
            pass
    return {"reason": raw.get("reason", "").strip(), "at": raw.get("at", "").strip() or None,
            "imaginary_cm": values}


def freq_gate(folder: Path, checks: dict, failures: list[str], warnings: list[str] | None = None) -> bool:
    """Portão de frequências que liberou (ou não) a geometria: número, valores e caráter dos modos imaginários.

    Devolve False quando a etapa não tem o registro do portão (pacote anterior ou sem análise vibracional)."""
    from ..chem import vibmode

    gate = read_freq_gate(folder)
    if gate is None:
        return False
    # o registro vem de um pacote importado: só as saídas que o próprio run.sh aponta, dentro da etapa e sem atalho
    source = folder / gate["source"] if gate["source"] in FREQ_SOURCES else None
    modes: list[dict] = []
    unreadable = False
    if (source is not None and not source.is_symlink() and not source.parent.is_symlink() and source.is_file()
            and gate["tol_cm"] is not None):
        try:
            text = _read(source)
            found = vibmode.parse_g98(text) if source.name == "g98.out" else vibmode.parse_orca(text)
            modes = vibmode.describe(found, -gate["tol_cm"])
        except (ValueError, IndexError, OverflowError, ZeroDivisionError):
            modes, unreadable = [], True
    checks["freq_gate"] = {**gate, "modes": modes}
    if unreadable:
        checks["freq_gate"]["note"] = "não consegui ler os modos"
    checks["imaginary_count"] = gate["count"]
    checks["imaginary_character"] = "; ".join(vibmode.summary(m) for m in modes) or None
    if gate["verdict"] == "pass":
        return True
    if gate["verdict"] == "missing":
        failures.append(f"a análise vibracional foi pedida, mas {gate['source'] or 'a saída'} não tem as frequências; "
                        "a geometria não seguiu para as etapas seguintes")
        return True
    tol = vibmode.num(gate["tol_cm"] or 0.0)
    detail = "; ".join(vibmode.summary(m) for m in modes) or ", ".join(vibmode.num(v) for v in gate["imaginary_cm"])
    if gate["verdict"] == "released":
        release = read_freq_release(folder)
        if release is None or not release["reason"] or release["imaginary_cm"] != gate["imaginary_cm"]:
            failures.append("o run.sh liberou a geometria, mas a liberação à mão não tem motivo escrito ou valia para "
                            "outros valores; sem ela, a geometria fica reprovada")
            return True
        checks["freq_release"] = release
        if warnings is not None:
            warnings.append(f"Geometria liberada à mão com {gate['count']} modo(s) imaginário(s) além de {tol} cm⁻¹ "
                            f"({detail}). Motivo: {release['reason']}")
        return True
    failures.append(f"{gate['count']} modo(s) imaginário(s) além de {tol} cm⁻¹ ({detail}); esta etapa aceita até "
                    f"{gate['max_count']}. A geometria não seguiu para as etapas seguintes")
    return True


def read_geometry_swap(folder: Path) -> dict | None:
    """``.polycalc_swap``: as três guardas da troca de geometria depois da reotimização (``swap_guard``).

    Pacotes anteriores e etapas sem reotimização não têm o arquivo."""
    text = _read(folder / SWAP_FILE)
    if "verdict=" not in text:
        return None
    return {k.strip(): v.strip() for k, v in (line.split("=", 1) for line in text.splitlines() if "=" in line)}


def rejected_swap(folder: Path) -> str | None:
    """Por que a troca de geometria desta etapa foi recusada (None quando não houve recusa)."""
    swap = read_geometry_swap(folder)
    if swap is None or swap.get("verdict") == "accept":
        return None
    return swap.get("failed") or "conferência sem detalhe"


def geometry_swap(folder: Path, checks: dict, failures: list[str], warnings: list[str]) -> None:
    """Troca recusada: a etapa ficou na geometria anterior. Sem liberação à mão, reprova; com ela, segue com aviso, e
    o que rodou nessa geometria fica provisório até ser refeito na nova (a nova está em ``troca_recusada/``)."""
    swap = read_geometry_swap(folder)
    if swap is None:
        return
    checks["geometry_swap"] = swap
    if swap.get("dihedrals_undefined"):
        band = swap.get("dihedral_band_deg", "?").replace(".", ",")
        detail = re.sub(r"(\d)\.(\d)", r"\1,\2", swap["dihedrals_undefined"].replace(" -> ", " → "))
        warnings.append(f"Torção entre anéis a menos de {band}° de 90° antes ou depois da reotimização: lado "
                        f"indefinido, não contou como troca. Ligação (átomos) e ângulos: {detail}.")
    why = rejected_swap(folder)
    if why is None:
        return
    release = read_freq_release(folder)
    if release is None or not release["reason"]:
        failures.append(f"troca de geometria recusada ({why}); ficou a geometria anterior, à espera da decisão do "
                        "pesquisador")
        return
    if "freq_release" not in checks:
        checks["freq_release"] = release
        warnings.append(f"Geometria anterior liberada à mão. Motivo: {release['reason']}")
    warnings.append(f"Troca de geometria recusada ({why}). Os resultados na geometria anterior são provisórios até "
                    f"serem refeitos na nova (em {REJECTED_DIR}/).")


# Reotimização deslocada: o xtb grava a partida deslocada no hess/; o hess2 reotimiza a partir dela
DISPLACED_PATHS = {"before": "hess/xtbopt.xyz", "start": "hess/xtbhess.xyz", "end": "hess2/xtbopt.xyz"}
DISPLACED_MAX_BYTES = 5_000_000


def _package_xyz(folder: Path, rel: str) -> str | None:
    """XYZ de um pacote importado: arquivo comum dentro da etapa, sem atalho e de tamanho razoável."""
    path = folder / rel
    try:
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file() or path.stat().st_size > DISPLACED_MAX_BYTES:
            return None
    except OSError:
        return None
    return _read(path)


def read_displaced_min(folder: Path) -> float:
    """Limiar do aviso (Å) que o run.sh grava ao reotimizar; pacotes anteriores não têm, e vale o padrão."""
    text = _read(folder / DISPLACED_FILE).strip()
    try:
        value = float(text.removeprefix("rmsd_min_A="))
    except ValueError:
        return DISPLACED_RMSD_MIN_A
    return min(max(0.0, value), DISPLACED_RMSD_MAX_A) if math.isfinite(value) else DISPLACED_RMSD_MIN_A


def displaced_reopt(folder: Path, checks: dict, warnings: list[str]) -> None:
    """RMSD (Å, depois do melhor alinhamento) entre a partida deslocada e o fim da reotimização, e de cada uma com a
    geometria de antes do deslocamento. Avisa quando a otimização praticamente não andou ou voltou para a de antes."""
    from .geometry_store import rmsd

    texts = {key: _package_xyz(folder, rel) for key, rel in DISPLACED_PATHS.items()}
    if texts["start"] is None or texts["end"] is None:
        return

    def between(a: str, b: str) -> float | None:
        first, second = texts[a], texts[b]
        if first is None or second is None:
            return None
        try:
            value = rmsd(first, second)
        except ValueError:  # XYZ ilegível (inclui o SVD do numpy que não converge)
            return None
        return value if value is not None and math.isfinite(value) else None

    start_end, before_start, before_end = between("start", "end"), between("before", "start"), between("before", "end")
    limit = read_displaced_min(folder)
    checks["displaced_reopt"] = {"rmsd_start_end_A": None if start_end is None else round(start_end, 4),
                                 "rmsd_before_start_A": None if before_start is None else round(before_start, 4),
                                 "rmsd_before_end_A": None if before_end is None else round(before_end, 4),
                                 "rmsd_min_A": limit}

    def fmt(value: float) -> str:
        return f"{value:.4f}".replace(".", ",")

    if start_end is not None and start_end < limit:
        warnings.append(f"A reotimização deslocada praticamente não andou: RMSD partida × fim {fmt(start_end)} Å, abaixo "
                        f"de {fmt(limit)} Å. Provavelmente a superfície é plana no nível do critério do otimizador; confira "
                        "a saída do hess2.")
    elif before_end is not None and before_end < limit:
        warnings.append(f"A reotimização deslocada voltou para a geometria de antes do deslocamento: RMSD {fmt(before_end)} "
                        f"Å, abaixo de {fmt(limit)} Å.")


def orca_walltime_s(text: str) -> float | None:
    m = _ORCA_WALL.search(text)
    if not m:
        return None
    d, h, mi, sec, ms = (float(x) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + sec + ms / 1000


_ORCA_CHARGE = re.compile(r"Total Charge\s+Charge\s+\.+\s+(\S+)")
_ORCA_MULT = re.compile(r"Multiplicity\s+Mult\s+\.+\s+(\S+)")
_INT = re.compile(r"-?\d{1,9}", re.ASCII)
_UNREAD = "?"  # a linha existe, mas o número não é legível


def _last_int(pattern: re.Pattern[str], text: str, *, signed: bool) -> int | str | None:
    """Número da última linha do padrão: ``None`` sem linha nenhuma, ``_UNREAD`` se o último for malformado,
    gigante (mais de 9 algarismos) ou de outro alfabeto. Nunca volta a uma linha anterior."""
    found = pattern.findall(text)
    if not found:
        return None
    token = found[-1]
    if not _INT.fullmatch(token) or (not signed and token.startswith("-")):
        return _UNREAD
    return int(token)


def _orca_charge_mult(text: str) -> tuple[int | str | None, int | str | None]:
    return _last_int(_ORCA_CHARGE, text, signed=True), _last_int(_ORCA_MULT, text, signed=False)


def _orca_imaginary(text: str) -> int | None:
    if "VIBRATIONAL FREQUENCIES" not in text:
        return None
    return len(re.findall(r"\*+\s*imaginary mode\s*\*+", text))


def _orca_ks_gaps_eh(sets: list) -> dict | None:
    """Gap de Kohn–Sham da última tabela ORBITAL ENERGIES (primeiro orbital vazio − último ocupado), em Eh.

    Saída irrestrita: o gap global (menor vazio − maior ocupado entre os dois spins) e o de cada spin. Antes só o
    conjunto α era lido, e o gap saía o do spin α como se fosse o da molécula. ``sets``: ``extract_orbital_sets``."""
    if not sets:
        return None
    frontier = frontier_from_sets(sets[-1], unit="Eh")

    def gap(f: dict) -> float | None:
        return None if f["HOMO"] is None or f["LUMO"] is None else f["LUMO"] - f["HOMO"]

    out = {"spin": frontier["spin"], "gap": gap(frontier)}
    if frontier["spin"] == "irrestrito":
        out.update(alfa=gap(frontier["alfa"]), beta=gap(frontier["beta"]), beta_lido=frontier["beta_lido"],
                   lumo_beta_abaixo=frontier["beta"]["LUMO"] is not None and frontier["alfa"]["HOMO"] is not None
                   and frontier["beta"]["LUMO"] < frontier["alfa"]["HOMO"])
    return out


def _gap_check(value: float | None) -> float | None:
    """Gap para ``checks``: arredondado; ``nan``/``inf`` viram None (não são JSON válido para o navegador)."""
    return None if value is None or not math.isfinite(value) else round(value, 6)


def gate_scf(text: str, want_charge: int = 0, want_mult: int = 1) -> tuple[list[str], dict]:
    failures: list[str] = []
    checks: dict = {}
    charge, mult = _orca_charge_mult(text)
    # Linha presente e número ilegível reprova (Censor, #80 r1): o portão não pode ficar mais frouxo que a leitura
    checks["charge"] = None if charge == _UNREAD else charge
    checks["multiplicity"] = None if mult == _UNREAD else mult
    if charge == _UNREAD:
        failures.append(f"carga não lida no output (pedido: {want_charge})")
    elif charge is not None and charge != want_charge:
        failures.append(f"carga {charge} no output (pedido: {want_charge})")
    if mult == _UNREAD:
        failures.append(f"multiplicidade não lida no output (pedido: {want_mult})")
    elif mult is not None and mult != want_mult:
        failures.append(f"multiplicidade {mult} no output (pedido: {want_mult})")
    sets = extract_orbital_sets(text)  # lida uma vez: estabilidade, tipo da função de onda e gap
    if re.search(r"(?i)stabperform|stability analysis", text):
        stability = extract_stability(text, sets)
        if stability is not None:
            checks["scf_stability"] = stability
        if re.search(r"(?i)\bunstable\b|instability (?:was )?found", text):
            checks["scf_stable"] = False
            restarted = "" if not (stability and stability["restarted"]) else (
                f"; o ORCA reiniciou o SCF e a função de onda final é {stability['final_wavefunction'] or 'não lida'}"
                ". O cálculo fica fora das análises e dos datasets; o autovalor, as energias e ⟨S²⟩ estão no "
                "gate_*.json e nos avisos do cálculo")
            failures.append(f"análise de estabilidade do SCF indica solução instável{restarted}")
        elif re.search(r"(?i)\bstable\b", text):
            checks["scf_stable"] = True
        else:
            checks["scf_stable"] = None  # pedida, mas sem conclusão legível no output
    kind = final_wavefunction(text, sets)
    if kind is not None:
        checks["wavefunction"] = kind
    if start := scf_start_label(scf_start(text, extract_input_echo(text))):   # do zero ou orbitais lidos
        checks["scf_start"] = start
    gaps = _orca_ks_gaps_eh(sets) or {}
    gap = gaps.get("gap")
    unrestricted = gaps.get("spin") == "irrestrito"
    checks["ks_gap_Eh"] = _gap_check(gap)
    if unrestricted:  # rótulo e gap de cada spin: o global sozinho não diz de que spin veio
        checks["orbitais"] = "irrestrito"
        for spin in ("alfa", "beta"):
            checks[f"ks_gap_{spin}_Eh"] = _gap_check(gaps[spin])
    per_spin = [gaps.get("alfa"), gaps.get("beta")] if unrestricted else []
    if unrestricted and not gaps["beta_lido"]:
        failures.append("saída irrestrita sem o conjunto β (SPIN DOWN ORBITALS): a tabela de orbitais parece "
                        "cortada; o gap não pode vir só do spin α")
    elif any(v is not None and not math.isfinite(v) for v in [gap, *per_spin]):
        failures.append("gap de Kohn–Sham não finito: confira a tabela ORBITAL ENERGIES")
    elif gap is not None and gap < 0 and per_spin and all(v is not None and v > 0 for v in per_spin):
        lower, upper = ("β", "α") if gaps["lumo_beta_abaixo"] else ("α", "β")
        failures.append(f"gap entre spins negativo ({gap:.4f} Eh): LUMO {lower} abaixo do HOMO {upper} "
                        f"(gap α {per_spin[0]:.4f} Eh, gap β {per_spin[1]:.4f} Eh); confira a multiplicidade")
    elif gap is not None and gap <= 0:
        failures.append(f"gap de Kohn–Sham não positivo ({gap:.4f} Eh)")
    elif gap is not None and abs(gap - SUSPECT_GAP_EH) < 1e-6:
        failures.append("gap de Kohn–Sham de exatamente 0,1 Eh: investigar o output antes de usar")
    return failures, checks


def _solvation(path: Path) -> str | None:
    """Solvente implícito usado de fato, numa linha com ``arquivo:linha`` (pedido 2026-12-13 18:45); só registra."""
    try:
        text, lines = read_text_with_lines(path)
    except OSError:
        return None
    return solvation_label(implicit_solvation(text, path.name, lines))


def gate_dft(folder: Path, want_charge: int = 0, want_mult: int = 1) -> dict:
    from ..chem.connectivity import same_connectivity_xyz

    text = _read(folder / "dft.out")
    failures, checks = gate_scf(text, want_charge, want_mult)
    checks["normal_termination"] = "ORCA TERMINATED NORMALLY" in text
    if not checks["normal_termination"]:
        failures.append("o ORCA não terminou normalmente")
    is_opt = bool(re.search(r"(?im)^\|\s*\d+>\s*!.*\b(opt|tightopt|looseopt|verytightopt|copt|zopt)\b", text))
    checks["optimization"] = is_opt
    if is_opt:
        checks["opt_converged"] = "THE OPTIMIZATION HAS CONVERGED" in text
        if not checks["opt_converged"]:
            failures.append("otimização DFT sem 'THE OPTIMIZATION HAS CONVERGED'")
        closure = optimization_closure(text)   # pedido 1616: só registra como fechou; o portão segue o mesmo
        checks["opt_closure"] = closure_label(closure)
        checks["opt_residuals"] = closure_residuals(closure)
        ref, opt = folder / "geom.xyz", folder / "dft.xyz"
        if ref.is_file() and opt.is_file():
            same = same_connectivity_xyz(_read(ref), _read(opt))
            checks["connectivity_preserved"] = same
            if same is False:
                failures.append("a conectividade da geometria DFT difere da de entrada")
    imag = _orca_imaginary(text)
    checks["imaginary_modes"] = imag
    warnings: list[str] = []
    if not freq_gate(folder, checks, failures, warnings) and imag:
        failures.append(f"{imag} frequência(s) imaginária(s)")
    checks["walltime_s"] = orca_walltime_s(text)
    if solvation := _solvation(folder / "dft.out"):
        checks["solvation"] = solvation
    return {"gate": "D", "passed": not failures, "failures": failures, "warnings": warnings, "checks": checks}


def gate_tddft(folder: Path, states: list[dict], want_charge: int = 0, want_mult: int = 1) -> dict:
    text = _read(folder / "tddft.out")
    failures, checks = gate_scf(text, want_charge, want_mult)
    checks["normal_termination"] = "ORCA TERMINATED NORMALLY" in text
    if not checks["normal_termination"]:
        failures.append("o ORCA não terminou normalmente")
    top = max((s["energy_eV"] for s in states), default=None)
    checks["n_roots"] = len(states)
    checks["highest_root_eV"] = None if top is None else round(float(top), 4)
    if top is not None and top < HIGHEST_ROOT_MIN_EV:
        failures.append(f"raiz mais alta em {top:.2f} eV, abaixo de {HIGHEST_ROOT_MIN_EV} eV: repetir com mais raízes")
    checks["walltime_s"] = orca_walltime_s(text)
    if solvation := _solvation(folder / "tddft.out"):
        checks["solvation"] = solvation
    return {"gate": "E/F", "passed": not failures, "failures": failures, "checks": checks}
