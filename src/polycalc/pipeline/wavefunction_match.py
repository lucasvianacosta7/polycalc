"""Conferência "mesma função de onda" entre execuções do ORCA (pedido 1616, adendo 3; pedido 2026-12-13).

Um cálculo de estados excitados (TD-DFT, TDA, CIS) vale para o estado fundamental que o precede, e um teste de
estabilidade vale para a função de onda em que rodou. Para dizer que os dois falam da mesma função de onda, compara-se
o estado fundamental das duas execuções:

1. o **tipo** da função de onda (camada fechada, restrita de camada aberta, irrestrita, simetria quebrada) é o mesmo;
2. a **energia SCF** do estado fundamental (``extract_scf_ground_energy``) difere no máximo ``tol_E_Eh``. A energia
   reavaliada na grade final não é variacional na densidade convergida, e um reinício (orbitais lidos, outra grade no
   meio do caminho) a desloca um pouco sem mudar a solução: a tolerância acomoda isso e é sempre de quem pede, sem
   valor padrão;
3. a **energia da última iteração do SCF** (``last_scf_iteration``), quando pedida com ``tol_iter_Eh``, difere no
   máximo essa tolerância. Ela não traz a reintegração da troca depois do SCF ("Exchange energy change after final
   integration"), parcela que muda entre uma execução do zero e outra que leu orbitais mesmo com a mesma solução; essa
   parcela de cada saída sai à parte, com a linha de onde veio. Pelo menos uma das duas energias entra; sem padrão;
4. as **energias orbitais** da última tabela ``ORBITAL ENERGIES``, orbital a orbital (mesmo número de orbitais, mesma
   ocupação; cada spin em separado numa saída irrestrita), diferem no máximo ``tol_orb_eV``. Duas soluções diferentes
   podem ter energias totais próximas; as energias orbitais as separam.

Uma execução que leu orbitais (MORead, AutoStart) pode ter herdado a solução de outra execução, inclusive uma solução
errada. Por isso a **referência** preferida é uma execução da mesma cadeia que **partiu do zero**, mesmo interrompida
depois do SCF (basta o SCF ter convergido e a tabela de orbitais estar na saída). Entre as que partiram do zero, vem
primeiro a que tem teste de estabilidade. Antes de tudo, a referência é **compatível** com o alvo: o mesmo número de
orbitais por spin e, quando as duas saídas trazem a geometria, os mesmos átomos na mesma ordem. Uma saída de outra
molécula ou de outra base na mesma pasta aparece no relatório como ``sem decisão``, mas não decide (se só houver
dessas, não há decisão nem referência). Só sem nenhuma do zero a referência é uma que leu orbitais (ou cuja partida a
saída não diz), e o resultado avisa.

Quando a referência tem teste de estabilidade e o alvo tem a mesma função de onda, a marca de estabilidade fecha; o
resultado lista então as outras saídas com a **mesma geometria** (pelo conteúdo, ``geometry_match``) e o **mesmo
funcional** (o bloco que o ORCA imprime, literal), de qualquer tipo de cálculo, para conferir uma a uma.

Citações ``arquivo:linha`` contam as linhas como o editor (só ``\\n`` quebra linha; ``EditorLines``).

Só lê: nada é gravado, movido ou apagado na pasta procurada. Atalho (symlink), arquivo fora da pasta ou maior que o
teto não é lido e sai com o motivo.
"""

from __future__ import annotations

import csv
import io
import math
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..files import atomic_write_text, is_within, spreadsheet_rows, write_spreadsheet_header
from ..parsers.common import EditorLines, read_text_with_lines
from ..parsers.orca import (SCF_FROM_SCRATCH, SCF_READ_ORBITALS, STAB_TITLE, Orbital, charge_multiplicity,
                            dft_functional, excited_states, extract_input_echo, extract_orbital_sets,
                            extract_scf_ground_energy, final_integration_exchange_change, final_wavefunction,
                            last_scf_iteration, normal_termination, scf_start, scf_start_label)
from . import geometry_match as GM
from .diagnose import ORCA_SCF_FAILED

MAX_TOL_E_EH = 1.0
MAX_TOL_ORB_EV = 10.0
MAX_OUT_BYTES = 200 * 1024 * 1024
MAX_FILES = 20000

SAME, DIFFERENT, UNDECIDED, UNREAD, TARGET = "mesma", "diferente", "sem decisão", "não lida", "alvo"
REPORT_COLUMNS = ("arquivo", "referencia", "partida_scf", "teste_estabilidade", "terminou_normalmente", "resultado",
                  "dE_Eh", "dE_ultima_iteracao_Eh", "max_dOrb_eV", "motivo", "ultima_iteracao_em",
                  "reintegracao_pos_scf_Eh", "reintegracao_em", "calculo", "carga", "multiplicidade",
                  "mesma_geometria_e_funcional")

# as mesmas frases (e o mesmo ``re.I``) do diagnóstico "SCF do ORCA não convergiu"; teste de estabilidade = o título
# da análise na saída (``STABPerform`` no eco da entrada não prova que ela rodou)
_SCF_FAILED = re.compile(ORCA_SCF_FAILED, re.I)


class WavefunctionMatchError(ValueError):
    """Entrada inválida (tolerância fora da faixa, alvo ilegível, pasta inexistente)."""


@dataclass(frozen=True)
class Run:
    """O estado fundamental de uma execução: o que a comparação usa, de onde ele partiu e o que identifica o cálculo."""

    file: str
    energy_Eh: float | None
    orbitals: dict[str, list[Orbital]] | None
    wavefunction: str | None
    start: dict | None
    stability: bool
    scf_failed: bool
    terminated: bool
    last_iter_Eh: float | None = None
    last_iter_line: int | None = None
    exchange_change_Eh: float | None = None
    exchange_change_line: int | None = None
    geometry: GM.Geometry | None = None
    functional: str | None = None
    charge: int | None = None
    multiplicity: int | None = None
    excited: str | None = None

    def missing(self, total: bool = True, last_iteration: bool = False) -> str | None:
        """Por que a execução fica fora da comparação; None quando entra. ``total`` e ``last_iteration``: as
        energias que a comparação usa."""
        if self.scf_failed:
            return "o SCF não convergiu"
        if total and self.energy_Eh is None:
            return "sem energia SCF do estado fundamental"
        if last_iteration and self.last_iter_Eh is None:
            return "sem a tabela de iterações do SCF"
        if not self.orbitals:
            return "sem tabela ORBITAL ENERGIES"
        return None

    @property
    def usable(self) -> bool:
        return self.missing() is None

    @property
    def why_unusable(self) -> str | None:
        return self.missing()

    def cite(self, line: int | None) -> str | None:
        return None if line is None else f"{self.file}:{line}"

    @property
    def kind(self) -> str:
        parts = ["teste de estabilidade"] if self.stability else []
        if self.excited:
            parts.append("estados excitados" + ("" if self.excited == "sim" else f" ({self.excited})"))
        return ", ".join(parts) or "SCF"


# --------------------------------------------------------------------------- leitura


def parse_run(text: str, file: str = "", lines: EditorLines | None = None) -> Run:
    """``lines``: a contagem do editor do arquivo lido (``read_text_with_lines``); sem ela, conta ``\\n`` em ``text``."""
    sets = extract_orbital_sets(text)
    energy = extract_scf_ground_energy(text)
    echo = extract_input_echo(text)
    last, change = last_scf_iteration(text), final_integration_exchange_change(text)
    charge, mult = charge_multiplicity(text, echo)

    def line(pos: int) -> int:
        return lines.line(text, pos) if lines is not None else text.count("\n", 0, pos) + 1

    return Run(file=file, energy_Eh=energy if energy is not None and math.isfinite(energy) else None,
               orbitals=sets[-1] if sets else None, wavefunction=final_wavefunction(text, sets),
               start=scf_start(text, echo), stability=bool(STAB_TITLE.search(text)),
               scf_failed=bool(_SCF_FAILED.search(text)), terminated=normal_termination(text),
               last_iter_Eh=last.value if last else None, last_iter_line=line(last.pos) if last else None,
               exchange_change_Eh=change.value if change else None,
               exchange_change_line=line(change.pos) if change else None,
               geometry=GM.parse_orca(text), functional=dft_functional(text), charge=charge, multiplicity=mult,
               excited=excited_states(text))


def _readable(root: Path | None, path: Path) -> str | None:
    if path.is_symlink():
        return "arquivo é um atalho (symlink): não lido"
    if root is not None and not is_within(root, path):
        return "arquivo fora da pasta: não lido"
    try:
        size = path.stat().st_size
    except OSError as exc:
        return f"arquivo ilegível ({exc.strerror or exc})"
    if size > MAX_OUT_BYTES:
        return f"arquivo maior que {MAX_OUT_BYTES // (1024 * 1024)} MB: não lido"
    return None


def read_run(path: str | Path, root: str | Path | None = None) -> tuple[Run | None, str | None]:
    """(execução, motivo quando não leu) de uma saída do ORCA. Lida em binário: as linhas citadas são as do editor."""
    p = Path(path)
    why = _readable(Path(root) if root is not None else None, p)
    if why:
        return None, why
    try:
        text, lines = read_text_with_lines(p)
    except OSError as exc:
        return None, f"arquivo ilegível ({exc.strerror or exc})"
    return parse_run(text, p.name, lines), None


# --------------------------------------------------------------------------- comparação


def check_tolerances(tol_E_Eh: Any, tol_orb_eV: Any, tol_iter_Eh: Any = None) -> tuple[float | None, float, float | None]:
    """As tolerâncias, sem padrão: a orbital sempre; das duas de energia (total e última iteração do SCF), pelo menos
    uma. Números finitos de 0 a ``MAX_TOL_E_EH`` Eh e de 0 a ``MAX_TOL_ORB_EV`` eV."""
    if tol_E_Eh is None and tol_iter_Eh is None:
        raise WavefunctionMatchError("Informe a tolerância da energia total (--tol-E-Eh), a da última iteração do SCF "
                                     "(--tol-E-iter-Eh) ou as duas: não há valor padrão.")

    def one(value: Any, top: float, unit: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or not 0.0 <= float(value) <= top:
            raise WavefunctionMatchError(f"Tolerância inválida: {value!r} (use um número de 0 a {top:g} {unit}).")
        return float(value)

    return (None if tol_E_Eh is None else one(tol_E_Eh, MAX_TOL_E_EH, "Eh"), one(tol_orb_eV, MAX_TOL_ORB_EV, "eV"),
            None if tol_iter_Eh is None else one(tol_iter_Eh, MAX_TOL_E_EH, "Eh"))


def _same_atoms(a: Run, b: Run) -> bool:
    """Mesmos átomos na mesma ordem quando as duas saídas trazem a geometria; sem uma delas, não dá para dizer."""
    return a.geometry is None or b.geometry is None or a.geometry.symbols == b.geometry.symbols


def compare(ref: Run, other: Run, tol_E_Eh: float | None, tol_orb_eV: float,
            tol_iter_Eh: float | None = None) -> dict[str, Any]:
    """``same`` (True, False ou None sem decisão), ``dE_Eh``, ``dE_iter_Eh``, ``max_dOrb_eV`` e ``reason``.

    Outra molécula (átomos diferentes) ou outra base (outro número de orbitais) não tem comparação: ``same`` None."""
    tol_e, tol_o, tol_i = check_tolerances(tol_E_Eh, tol_orb_eV, tol_iter_Eh)
    out: dict[str, Any] = {"same": None, "dE_Eh": None, "dE_iter_Eh": None, "max_dOrb_eV": None, "reason": None}
    for run in (ref, other):
        why = run.missing(tol_e is not None, tol_i is not None)
        if why:
            out["reason"] = f"{run.file or 'execução'}: {why}"
            return out
    if not ref.orbitals or not other.orbitals:
        return out   # inalcançável: ``missing`` já garante os dois (aqui só para o mypy)
    if ref.energy_Eh is not None and other.energy_Eh is not None:
        out["dE_Eh"] = abs(ref.energy_Eh - other.energy_Eh)
    if ref.last_iter_Eh is not None and other.last_iter_Eh is not None:
        out["dE_iter_Eh"] = abs(ref.last_iter_Eh - other.last_iter_Eh)
    if not _same_atoms(ref, other):
        return {**out, "reason": "átomos diferentes ou em outra ordem (outra molécula): sem decisão"}
    if set(ref.orbitals) == set(other.orbitals):
        for spin, rows in ref.orbitals.items():
            if len(rows) != len(other.orbitals[spin]):
                return {**out, "reason": f"número de orbitais diferente ({len(rows)} × {len(other.orbitals[spin])}): "
                                         "outra base ou outra molécula, sem decisão"}
    if ref.wavefunction != other.wavefunction:
        return {**out, "same": False, "reason": f"tipo da função de onda diferente ({ref.wavefunction} × "
                                                f"{other.wavefunction})"}
    if set(ref.orbitals) != set(other.orbitals):
        return {**out, "same": False, "reason": "uma saída é restrita e a outra irrestrita"}
    deltas: list[float] = []
    for spin, rows in ref.orbitals.items():
        theirs = other.orbitals[spin]
        if any(a.occ != b.occ for a, b in zip(rows, theirs)):
            return {**out, "same": False, "reason": "ocupação dos orbitais diferente"}
        deltas.extend(abs(a.e_ev - b.e_ev) for a, b in zip(rows, theirs))
    out["max_dOrb_eV"] = max(deltas) if deltas else 0.0
    reasons = []
    if tol_e is not None and out["dE_Eh"] > tol_e:
        reasons.append(f"energia SCF difere {out['dE_Eh']:.2e} Eh > {tol_e:g} Eh")
    if tol_i is not None and out["dE_iter_Eh"] > tol_i:
        reasons.append(f"energia da última iteração do SCF difere {out['dE_iter_Eh']:.2e} Eh > {tol_i:g} Eh")
    if out["max_dOrb_eV"] > tol_o:
        reasons.append(f"energia orbital difere até {out['max_dOrb_eV']:.2e} eV > {tol_o:g} eV")
    return {**out, "same": not reasons, "reason": "; ".join(reasons) or None}


def _shape(run: Run) -> dict[str, int]:
    """Número de orbitais por spin: o mesmo sistema na mesma base, qualquer que seja a solução do SCF."""
    return {spin: len(rows) for spin, rows in (run.orbitals or {}).items()}


def _compatible(run: Run, target: Run) -> bool:
    """Pode servir de referência: mesmo número de orbitais por spin e os mesmos átomos (quando as duas os trazem)."""
    return _shape(run) == _shape(target) and _same_atoms(run, target)


def _rank(run: Run) -> tuple[int, int, str]:
    """Ordem de preferência da referência entre as compatíveis: do zero, partida não registrada e por último orbitais
    lidos; em cada grupo, primeiro quem tem teste de estabilidade; empate pelo caminho."""
    origin = (run.start or {}).get("origin")
    group = 0 if origin == SCF_FROM_SCRATCH else 2 if origin == SCF_READ_ORBITALS else 1
    return group, 0 if run.stability else 1, run.file


def same_geometry_and_functional(a: Run, b: Run, tol_A: float = GM.DEFAULT_TOLERANCE_A) -> bool | None:
    """Mesma geometria (pelo conteúdo, tolerância efetiva do ``geometry_match``) e mesmo bloco do funcional. None
    quando uma das saídas não traz a geometria ou o funcional, ou a geometria foi impressa com poucas casas."""
    if a.geometry is None or b.geometry is None or a.functional is None or b.functional is None:
        return None
    if a.functional != b.functional:
        return False
    cmp = GM.compare(a.geometry, b.geometry, tol_A)
    return True if cmp["match"] else None if cmp["coarse"] else False


# --------------------------------------------------------------------------- busca na cadeia


def _files(root: Path, cut: list[bool]) -> Iterator[Path]:
    """``.out`` dentro de ``root``, em ordem; não entra em pasta que é atalho. Para em ``MAX_FILES`` e marca ``cut``."""
    count = 0
    for base, dirs, names in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(names):
            if not name.lower().endswith(".out"):
                continue
            count += 1
            if count > MAX_FILES:
                cut[0] = True
                return
            yield Path(base) / name


def _identity(run: Run) -> dict[str, Any]:
    """Colunas que descrevem a execução, iguais para o alvo e para as outras saídas."""
    return {"partida_scf": scf_start_label(run.start) or "não registrada", "teste_estabilidade": run.stability,
            "terminou_normalmente": run.terminated, "ultima_iteracao_em": run.cite(run.last_iter_line),
            "reintegracao_pos_scf_Eh": run.exchange_change_Eh, "reintegracao_em": run.cite(run.exchange_change_line),
            "calculo": run.kind, "carga": run.charge, "multiplicidade": run.multiplicity}


def scan_chain(target: str | Path, folder: str | Path, tol_E_Eh: float | None, tol_orb_eV: float,
               tol_iter_Eh: float | None = None, tol_A: float | None = None) -> dict[str, Any]:
    """Compara o estado fundamental de ``target`` com o das saídas do ORCA em ``folder`` (a mesma cadeia), só lendo.

    ``mesma`` é o resultado contra a referência (a primeira compatível pela ordem de ``_rank`` entre as utilizáveis);
    as outras comparações vão em ``rows`` para conferência. ``tol_A``: tolerância da geometria na lista da marca de
    estabilidade (padrão a do ``casar-geometria``)."""
    tol_e, tol_o, tol_i = check_tolerances(tol_E_Eh, tol_orb_eV, tol_iter_Eh)
    try:
        tol_a = GM.check_tolerance(GM.DEFAULT_TOLERANCE_A if tol_A is None else tol_A)
    except GM.GeometryMatchError as exc:
        raise WavefunctionMatchError(str(exc)) from None
    need = (tol_e is not None, tol_i is not None)
    target_path = Path(target).expanduser()
    root = Path(folder).expanduser()
    if root.is_symlink():
        raise WavefunctionMatchError(f"A pasta é um atalho (symlink): {root}. Aponte para a pasta de verdade.")
    if not root.is_dir():
        raise WavefunctionMatchError(f"Pasta não encontrada: {root}")
    root = root.resolve()
    if not target_path.is_file():
        raise WavefunctionMatchError(f"Arquivo não encontrado: {target_path}")
    alvo, why = read_run(target_path)
    why = why or (alvo.missing(*need) if alvo else None)
    if alvo is None or why:
        raise WavefunctionMatchError(f"Não consegui ler o estado fundamental de {target_path.name}: {why}.")
    alvo = replace(alvo, file=str(target_path))
    cut = [False]
    runs: list[Run] = []
    rows: list[dict[str, Any]] = []
    for path in _files(root, cut):
        if path.resolve() == target_path.resolve():
            continue
        run, why = read_run(path, root)
        rel = str(path.relative_to(root))
        if run is None:
            rows.append({"arquivo": rel, "resultado": UNREAD, "motivo": why})
            continue
        runs.append(replace(run, file=rel))
    usable = [r for r in runs if r.missing(*need) is None]
    compatible = sorted((r for r in usable if _compatible(r, alvo)), key=_rank)
    reference = compatible[0] if compatible else None
    by_file: dict[str, dict[str, Any]] = {}
    for run in runs:
        cmp = compare(run, alvo, tol_e, tol_o, tol_i)
        row = {"arquivo": run.file, "referencia": run is reference, **_identity(run),
               "resultado": UNDECIDED if cmp["same"] is None else SAME if cmp["same"] else DIFFERENT,
               "dE_Eh": cmp["dE_Eh"], "dE_ultima_iteracao_Eh": cmp["dE_iter_Eh"], "max_dOrb_eV": cmp["max_dOrb_eV"],
               "motivo": cmp["reason"]}
        rows.append(row)
        by_file[run.file] = row
    verdict = None
    note = None
    if not usable:
        note = "nenhuma outra saída da pasta tem o SCF convergido com a tabela de orbitais: nada para comparar"
    elif reference is None:
        # sem comparação possível: "diferente" afirmaria que a função de onda mudou
        note = ("nenhuma saída da pasta tem o mesmo número de orbitais por spin e os mesmos átomos que o alvo (outra "
                "molécula ou outra base): sem decisão")
    else:
        verdict = by_file[reference.file]["resultado"] == SAME
        if (reference.start or {}).get("origin") != SCF_FROM_SCRATCH:
            note = ("nenhuma execução da pasta compatível com o alvo partiu do zero: a referência também pode ter "
                    "herdado a solução de outra execução")
    # a marca de estabilidade fecha: a referência tem o teste e o alvo tem a mesma função de onda
    mark = reference if verdict and reference is not None and reference.stability else None
    family: list[str] = []
    if mark is not None:
        for run in runs:
            if run is mark:
                continue
            same = same_geometry_and_functional(mark, run, tol_a)
            by_file[run.file]["mesma_geometria_e_funcional"] = same
            if same:
                family.append(run.file)
    rows.sort(key=lambda r: (not r.get("referencia"), r["resultado"] == UNREAD, r["arquivo"]))
    return {"alvo": str(target_path), "alvo_partida_scf": scf_start_label(alvo.start) or "não registrada",
            "alvo_linha": {"arquivo": str(target_path), "resultado": TARGET, **_identity(alvo)},
            "pasta": str(root), "tol_E_Eh": tol_e, "tol_orb_eV": tol_o, "tol_iter_Eh": tol_i, "tol_A": tol_a,
            "referencia": reference.file if reference else None,
            "referencia_do_zero": bool(reference and (reference.start or {}).get("origin") == SCF_FROM_SCRATCH),
            "mesma": verdict, "nota": note, "marca_estabilidade": mark.file if mark else None,
            "mesma_geometria_e_funcional": sorted(family), "truncado": cut[0], "rows": rows}


def write_report(result: dict[str, Any], path: str | Path) -> Path:
    """Relatório de ``scan_chain`` em CSV, fora da pasta procurada (a busca não muda nada ali). A 1ª linha é o alvo."""
    out = Path(path).expanduser()
    if out.is_symlink():
        raise WavefunctionMatchError(f"O relatório não pode ser um atalho (symlink): {out}")
    if is_within(result["pasta"], out):
        raise WavefunctionMatchError(f"Grave o relatório fora da pasta procurada ({result['pasta']}): a busca só lê "
                                     "essa pasta.")
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(REPORT_COLUMNS), lineterminator="\n")
    write_spreadsheet_header(writer)
    lines = [result["alvo_linha"], *result["rows"]] if result.get("alvo_linha") else result["rows"]
    writer.writerows(spreadsheet_rows({k: ("" if row.get(k) is None else row[k]) for k in REPORT_COLUMNS}
                                      for row in lines))
    atomic_write_text(out, buffer.getvalue())
    return out
