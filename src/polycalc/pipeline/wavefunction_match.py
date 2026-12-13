"""Conferência "mesma função de onda" entre execuções do ORCA (pedido 1616, adendo 3).

Um cálculo de estados excitados (TD-DFT, TDA, CIS) vale para o estado fundamental que o precede, e um teste de
estabilidade vale para a função de onda em que rodou. Para dizer que os dois falam da mesma função de onda, compara-se
o estado fundamental das duas execuções:

1. o **tipo** da função de onda (camada fechada, restrita de camada aberta, irrestrita, simetria quebrada) é o mesmo;
2. a **energia SCF** do estado fundamental (``extract_scf_ground_energy``) difere no máximo ``tol_E_Eh``. A energia
   reavaliada na grade final não é variacional na densidade convergida, e um reinício (orbitais lidos, outra grade no
   meio do caminho) a desloca um pouco sem mudar a solução: a tolerância acomoda isso e é sempre de quem pede, sem
   valor padrão;
3. as **energias orbitais** da última tabela ``ORBITAL ENERGIES``, orbital a orbital (mesmo número de orbitais, mesma
   ocupação; cada spin em separado numa saída irrestrita), diferem no máximo ``tol_orb_eV``. Duas soluções diferentes
   podem ter energias totais próximas; as energias orbitais as separam.

Uma execução que leu orbitais (MORead, AutoStart) pode ter herdado a solução de outra execução, inclusive uma solução
errada. Por isso a **referência** preferida é uma execução da mesma cadeia que **partiu do zero**, mesmo interrompida
depois do SCF (basta o SCF ter convergido e a tabela de orbitais estar na saída). Entre as que partiram do zero, vem
primeiro a que tem teste de estabilidade. Antes de tudo, a referência tem o mesmo número de orbitais por spin que o
alvo: uma saída de outra molécula ou de outra base na mesma pasta aparece no relatório, mas não decide (se só houver
dessas, não há decisão). Só sem nenhuma do zero a referência é uma que leu orbitais (ou cuja partida
a saída não diz), e o resultado avisa.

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
from ..parsers.orca import _STAB_TITLE as _STABILITY
from ..parsers.orca import (SCF_FROM_SCRATCH, SCF_READ_ORBITALS, Orbital, extract_input_echo, extract_orbital_sets,
                            extract_scf_ground_energy, final_wavefunction, normal_termination, scf_start,
                            scf_start_label)
from .diagnose import RULES

MAX_TOL_E_EH = 1.0
MAX_TOL_ORB_EV = 10.0
MAX_OUT_BYTES = 200 * 1024 * 1024
MAX_FILES = 20000

SAME, DIFFERENT, UNDECIDED, UNREAD = "mesma", "diferente", "sem decisão", "não lida"
REPORT_COLUMNS = ("arquivo", "referencia", "partida_scf", "teste_estabilidade", "terminou_normalmente", "resultado",
                  "dE_Eh", "max_dOrb_eV", "motivo")

# as mesmas frases que o diagnóstico usa para "SCF do ORCA não convergiu"; teste de estabilidade = o título da análise
# na saída (``STABPerform`` no eco da entrada não prova que ela rodou)
_SCF_FAILED = re.compile(next(rule.pattern for rule in RULES if rule.id == "orca_scf"))


class WavefunctionMatchError(ValueError):
    """Entrada inválida (tolerância fora da faixa, alvo ilegível, pasta inexistente)."""


@dataclass(frozen=True)
class Run:
    """O estado fundamental de uma execução: o que a comparação usa e de onde ele partiu."""

    file: str
    energy_Eh: float | None
    orbitals: dict[str, list[Orbital]] | None
    wavefunction: str | None
    start: dict | None
    stability: bool
    scf_failed: bool
    terminated: bool

    @property
    def usable(self) -> bool:
        return not self.scf_failed and self.energy_Eh is not None and bool(self.orbitals)

    @property
    def why_unusable(self) -> str | None:
        if self.scf_failed:
            return "o SCF não convergiu"
        if self.energy_Eh is None:
            return "sem energia SCF do estado fundamental"
        if not self.orbitals:
            return "sem tabela ORBITAL ENERGIES"
        return None


# --------------------------------------------------------------------------- leitura


def parse_run(text: str, file: str = "") -> Run:
    sets = extract_orbital_sets(text)
    energy = extract_scf_ground_energy(text)
    return Run(file=file, energy_Eh=energy if energy is not None and math.isfinite(energy) else None,
               orbitals=sets[-1] if sets else None, wavefunction=final_wavefunction(text, sets),
               start=scf_start(text, extract_input_echo(text)), stability=bool(_STABILITY.search(text)),
               scf_failed=bool(_SCF_FAILED.search(text)), terminated=normal_termination(text))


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
    """(execução, motivo quando não leu) de uma saída do ORCA."""
    p = Path(path)
    why = _readable(Path(root) if root is not None else None, p)
    if why:
        return None, why
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, f"arquivo ilegível ({exc.strerror or exc})"
    return parse_run(text, p.name), None


# --------------------------------------------------------------------------- comparação


def check_tolerances(tol_E_Eh: Any, tol_orb_eV: Any) -> tuple[float, float]:
    """As duas tolerâncias, obrigatórias: números finitos de 0 a ``MAX_TOL_E_EH`` Eh e de 0 a ``MAX_TOL_ORB_EV`` eV."""
    out = []
    for value, top, unit in ((tol_E_Eh, MAX_TOL_E_EH, "Eh"), (tol_orb_eV, MAX_TOL_ORB_EV, "eV")):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or not 0.0 <= float(value) <= top:
            raise WavefunctionMatchError(f"Tolerância inválida: {value!r} (use um número de 0 a {top:g} {unit}).")
        out.append(float(value))
    return out[0], out[1]


def compare(ref: Run, other: Run, tol_E_Eh: float, tol_orb_eV: float) -> dict[str, Any]:
    """``same`` (True, False ou None sem decisão), ``dE_Eh``, ``max_dOrb_eV`` e ``reason``."""
    tol_e, tol_o = check_tolerances(tol_E_Eh, tol_orb_eV)
    out: dict[str, Any] = {"same": None, "dE_Eh": None, "max_dOrb_eV": None, "reason": None}
    for run in (ref, other):
        if not run.usable:
            out["reason"] = f"{run.file or 'execução'}: {run.why_unusable}"
            return out
    if ref.energy_Eh is None or other.energy_Eh is None or not ref.orbitals or not other.orbitals:
        return out   # inalcançável: ``usable`` já garante os dois (aqui só para o mypy)
    out["dE_Eh"] = abs(ref.energy_Eh - other.energy_Eh)
    if ref.wavefunction != other.wavefunction:
        return {**out, "same": False, "reason": f"tipo da função de onda diferente ({ref.wavefunction} × "
                                                f"{other.wavefunction})"}
    if set(ref.orbitals) != set(other.orbitals):
        return {**out, "same": False, "reason": "uma saída é restrita e a outra irrestrita"}
    deltas: list[float] = []
    for spin, rows in ref.orbitals.items():
        theirs = other.orbitals[spin]
        if len(rows) != len(theirs):
            return {**out, "same": False, "reason": f"número de orbitais diferente ({len(rows)} × {len(theirs)}): "
                                                    "outra base ou outra molécula"}
        if any(a.occ != b.occ for a, b in zip(rows, theirs)):
            return {**out, "same": False, "reason": "ocupação dos orbitais diferente"}
        deltas.extend(abs(a.e_ev - b.e_ev) for a, b in zip(rows, theirs))
    out["max_dOrb_eV"] = max(deltas) if deltas else 0.0
    reasons = []
    if out["dE_Eh"] > tol_e:
        reasons.append(f"energia SCF difere {out['dE_Eh']:.2e} Eh > {tol_e:g} Eh")
    if out["max_dOrb_eV"] > tol_o:
        reasons.append(f"energia orbital difere até {out['max_dOrb_eV']:.2e} eV > {tol_o:g} eV")
    return {**out, "same": not reasons, "reason": "; ".join(reasons) or None}


def _shape(run: Run) -> dict[str, int]:
    """Número de orbitais por spin: o mesmo sistema na mesma base, qualquer que seja a solução do SCF."""
    return {spin: len(rows) for spin, rows in (run.orbitals or {}).items()}


def _rank(run: Run, target: Run) -> tuple[int, int, int, str]:
    """Ordem de preferência da referência: antes, quem tem o mesmo número de orbitais por spin que o alvo (uma saída
    de outra molécula ou outra base na pasta não vira referência); depois do zero, partida não registrada e por último
    orbitais lidos; em cada grupo, primeiro quem tem teste de estabilidade; empate pelo caminho."""
    origin = (run.start or {}).get("origin")
    group = 0 if origin == SCF_FROM_SCRATCH else 2 if origin == SCF_READ_ORBITALS else 1
    return 0 if _shape(run) == _shape(target) else 1, group, 0 if run.stability else 1, run.file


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


def scan_chain(target: str | Path, folder: str | Path, tol_E_Eh: float, tol_orb_eV: float) -> dict[str, Any]:
    """Compara o estado fundamental de ``target`` com o das saídas do ORCA em ``folder`` (a mesma cadeia), só lendo.

    ``mesma`` é o resultado contra a referência (a primeira pela ordem de ``_rank`` entre as utilizáveis); as outras
    comparações vão em ``rows`` para conferência."""
    tol_e, tol_o = check_tolerances(tol_E_Eh, tol_orb_eV)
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
    if alvo is None or not alvo.usable:
        raise WavefunctionMatchError(f"Não consegui ler o estado fundamental de {target_path.name}: "
                                     f"{why or (alvo.why_unusable if alvo else '')}.")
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
    usable = sorted((r for r in runs if r.usable), key=lambda r: _rank(r, alvo))
    reference = usable[0] if usable else None
    for run in runs:
        cmp = compare(run, alvo, tol_e, tol_o)
        rows.append({"arquivo": run.file, "referencia": run is reference,
                     "partida_scf": scf_start_label(run.start) or "não registrada",
                     "teste_estabilidade": run.stability, "terminou_normalmente": run.terminated,
                     "resultado": UNDECIDED if cmp["same"] is None else SAME if cmp["same"] else DIFFERENT,
                     "dE_Eh": cmp["dE_Eh"], "max_dOrb_eV": cmp["max_dOrb_eV"],
                     "motivo": cmp["reason"]})
    rows.sort(key=lambda r: (not r.get("referencia"), r["resultado"] == UNREAD, r["arquivo"]))
    verdict = None
    note = None
    if reference is None:
        note = "nenhuma outra saída da pasta tem o SCF convergido com a tabela de orbitais: nada para comparar"
    elif _shape(reference) != _shape(alvo):
        # sem comparação possível: "diferente" afirmaria que a função de onda mudou
        note = ("nenhuma saída da pasta tem o mesmo número de orbitais por spin que o alvo (outra molécula ou outra "
                "base): sem decisão")
    else:
        verdict = next(r for r in rows if r.get("referencia"))["resultado"] == SAME
        if (reference.start or {}).get("origin") != SCF_FROM_SCRATCH:
            note = ("nenhuma execução da pasta compatível com o alvo partiu do zero: a referência também pode ter "
                    "herdado a solução de outra execução")
    return {"alvo": str(target_path), "alvo_partida_scf": scf_start_label(alvo.start) or "não registrada",
            "pasta": str(root), "tol_E_Eh": tol_e, "tol_orb_eV": tol_o,
            "referencia": reference.file if reference else None,
            "referencia_do_zero": bool(reference and (reference.start or {}).get("origin") == SCF_FROM_SCRATCH),
            "mesma": verdict, "nota": note,
            "truncado": cut[0], "rows": rows}


def write_report(result: dict[str, Any], path: str | Path) -> Path:
    """Relatório de ``scan_chain`` em CSV, fora da pasta procurada (a busca não muda nada ali)."""
    out = Path(path).expanduser()
    if out.is_symlink():
        raise WavefunctionMatchError(f"O relatório não pode ser um atalho (symlink): {out}")
    if is_within(result["pasta"], out):
        raise WavefunctionMatchError(f"Grave o relatório fora da pasta procurada ({result['pasta']}): a busca só lê "
                                     "essa pasta.")
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(REPORT_COLUMNS), lineterminator="\n")
    write_spreadsheet_header(writer)
    writer.writerows(spreadsheet_rows({k: ("" if row.get(k) is None else row[k]) for k in REPORT_COLUMNS}
                                      for row in result["rows"]))
    atomic_write_text(out, buffer.getvalue())
    return out
