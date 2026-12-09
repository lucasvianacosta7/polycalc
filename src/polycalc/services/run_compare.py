"""Comparador de execuções do mesmo cálculo (repetibilidade e plataforma).

Compara duas ou mais saídas do mesmo cálculo, sub-cálculo por sub-cálculo: estado de convergência e energias como
foram impressas (todas as casas, em aritmética decimal exata). A primeira saída é a referência. Os limites são
configuráveis; o padrão é estrito para as energias (diferença zero), e uma diferença no número de ciclos do SCF (ou do
SCC do xtb) só tira o "iguais". As entradas são comparadas depois de normalizar o fim de linha (CRLF, CR e LF, e a
quebra de linha no fim do arquivo) e de tirar a marca BOM do UTF-8.

No g-xTB o SCC sai como tabela (``cycle  total energy  energy error  density error``), sem frase de convergência: o
número de ciclos é lido da última linha da tabela e o estado fica "sem registro" (nunca "convergiu" por falta de
aviso).

Sub-cálculo: cada job de uma entrada com vários jobs do ORCA (``JOB NUMBER n``) e, dentro dele, cada ciclo de uma
otimização (``GEOMETRY OPTIMIZATION CYCLE n``). Sem essas marcas (ponto único, saída do xtb), a saída inteira é um
sub-cálculo.

Veredito: ``iguais`` (nada difere), ``dentro dos limites`` (só diferenças dentro dos limites) ou ``diferentes``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from typing import Sequence

IGUAIS = "iguais"
DENTRO = "dentro dos limites"
DIFERENTES = "diferentes"
_RANK = {IGUAIS: 0, DENTRO: 1, DIFERENTES: 2}

CONVERGED = "convergiu"
NOT_CONVERGED = "não convergiu"

# Contadores com no máximo 9 algarismos (Custos O19): número forjado gigante não vira marca nem derruba o int()
_JOB = re.compile(r"JOB NUMBER[ \t]+(\d{1,9})(?!\d)")
_CYCLE = re.compile(r"GEOMETRY OPTIMIZATION CYCLE[ \t]+(\d{1,9})(?!\d)")
_ENERGIES = (
    ("SCF (Total Energy)", re.compile(r"^[ \t]*Total Energy[ \t]*:[ \t]*(-?\d+\.\d+)[ \t]+Eh", re.MULTILINE)),
    ("E(tot) do TD-DFT", re.compile(r"^[ \t]*E\(tot\)[ \t]*=[ \t]*(-?\d+\.\d+)[ \t]+Eh", re.MULTILINE)),
    ("FINAL SINGLE POINT ENERGY", re.compile(r"FINAL SINGLE POINT ENERGY[ \t]+(-?\d+\.\d+)")),
    ("TOTAL ENERGY (xtb)", re.compile(r"\|[ \t]*TOTAL ENERGY[ \t]+(-?\d+\.\d+)[ \t]+Eh")),
    # g-xTB: "electronic energy … Eh" e "total energy … Eh" depois da tabela do SCC (um só bloco de espaços: linear)
    ("electronic energy (g-xTB)",
     re.compile(r"^[ \t]*electronic energy[ \t]*(?:[:=][ \t]*)?(-?\d+\.\d+)[ \t]+Eh", re.MULTILINE)),
    ("total energy (g-xTB)", re.compile(r"^[ \t]*total energy[ \t]*(?:[:=][ \t]*)?(-?\d+\.\d+)[ \t]+Eh", re.MULTILINE)),
)
# SCF do ORCA e SCC do xtb
_SCF_OK = re.compile(r"SCF CONVERGED AFTER[ \t]+(\d{1,9})[ \t]+CYCLES|convergence criteria satisfied after[ \t]+(\d{1,9})"
                     r"[ \t]+iterations")
_SCF_FAIL = re.compile(r"SCF NOT CONVERGED|convergence criteria cannot be satisfied|"
                       r"Self consistent charge iterator did not converge|SCC (?:is )?not converged")
# g-xTB: cabeçalho da tabela do SCC e cada linha "ciclo  energia  erro  erro"
_GXTB_TABLE = re.compile(r"^[ \t]*cycle[ \t]+total energy[ \t]+energy error[ \t]+density error[ \t]*$", re.MULTILINE)
_GXTB_ROW = re.compile(r"[ \t]*(\d{1,9})[ \t]+\S+[ \t]+\S+[ \t]+\S+[ \t]*")
_OPT_OK = re.compile(r"THE OPTIMIZATION HAS CONVERGED|GEOMETRY OPTIMIZATION CONVERGED")
_OPT_FAIL = re.compile(r"optimization did not converge|FAILED TO CONVERGE GEOMETRY OPTIMIZATION", re.IGNORECASE)


def normalize_newlines(text: str) -> str:
    """CRLF (Windows) e CR soltos viram LF."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


@dataclass(frozen=True)
class Limits:
    """``energy_Eh``: maior diferença aceita entre energias (Eh). ``scf_cycles``: maior diferença aceita no número
    de ciclos do SCF; ``None`` = o número de ciclos não reprova, mas qualquer diferença tira o "iguais"."""

    energy_Eh: float = 0.0
    scf_cycles: int | None = None

    def __post_init__(self) -> None:
        if not math.isfinite(self.energy_Eh) or self.energy_Eh < 0:
            raise ValueError("O limite de energia precisa ser um número finito e não negativo (Eh).")
        if self.scf_cycles is not None and self.scf_cycles < 0:
            raise ValueError("O limite de ciclos do SCF não pode ser negativo.")


@dataclass
class SubCalc:
    label: str
    energies: dict[str, str] = field(default_factory=dict)  # como impressas
    scf: str | None = None
    scf_cycles: int | None = None
    optimization: str | None = None

    @property
    def empty(self) -> bool:
        return not self.energies and self.scf is None and self.scf_cycles is None and self.optimization is None


def _cut(text: str, mark: re.Pattern[str]) -> list[tuple[int | None, str]]:
    """Corta nas marcas; o que vem antes da primeira fica com ela."""
    found = list(mark.finditer(text))
    if not found:
        return [(None, text)]
    ends = [m.start() for m in found[1:]] + [len(text)]
    return [(int(m.group(1)), text[0 if i == 0 else m.start():end]) for i, (m, end) in enumerate(zip(found, ends))]


def _gxtb_cycles(text: str) -> int | None:
    """Ciclos do SCC do g-xTB: número da última linha da última tabela (linhas em branco ou de traços são puladas)."""
    last = None
    for last in _GXTB_TABLE.finditer(text):
        pass
    if last is None:
        return None
    cycles = None
    pos, size = last.end(), len(text)
    while pos < size:  # linha a linha, sem copiar o resto da saída (a tabela acaba na 1ª linha que não é ciclo)
        end = text.find("\n", pos)
        end = size if end < 0 else end
        line, pos = text[pos:end], end + 1
        bare = line.strip()
        if not bare or not bare.strip("-="):
            if cycles is None:
                continue
            break
        row = _GXTB_ROW.fullmatch(line)
        if row is None:
            break
        cycles = int(row.group(1))
    return cycles


def _read(label: str, text: str) -> SubCalc:
    sub = SubCalc(label)
    for name, pattern in _ENERGIES:
        values = pattern.findall(text)
        if values:
            sub.energies[name] = values[-1]
    ok, fail = list(_SCF_OK.finditer(text)), list(_SCF_FAIL.finditer(text))
    if ok or fail:
        last_ok = ok[-1] if ok else None
        if last_ok is not None and (not fail or last_ok.start() > fail[-1].start()):
            sub.scf, sub.scf_cycles = CONVERGED, int(last_ok.group(1) or last_ok.group(2))
        else:
            sub.scf = NOT_CONVERGED
    else:
        sub.scf_cycles = _gxtb_cycles(text)
    if _OPT_FAIL.search(text):
        sub.optimization = NOT_CONVERGED
    elif _OPT_OK.search(text):
        sub.optimization = CONVERGED
    return sub


def subcalculations(text: str) -> list[SubCalc]:
    """Sub-cálculos de uma saída, na ordem em que aparecem."""
    text = normalize_newlines(text)
    jobs = _cut(text, _JOB)
    out = []
    for job, job_text in jobs:
        for cycle, part in _cut(job_text, _CYCLE):
            label = " · ".join(x for x in (f"job {job}" if job is not None else "",
                                           f"ciclo {cycle}" if cycle is not None else "") if x)
            out.append(_read(label or "saída inteira", part))
    return out


def _decimals(value: str) -> int:
    return len(value.partition(".")[2])


def _worst(*verdicts: str) -> str:
    return max(verdicts, key=_RANK.__getitem__, default=IGUAIS)


def _cycles_text(cycles: int | None) -> str:
    return "não lido" if cycles is None else str(cycles)


def compare_subcalc(ref: SubCalc, other: SubCalc, limits: Limits) -> tuple[str, list[str]]:
    verdict, notes = IGUAIS, []
    if ref.label != other.label:
        verdict = DIFERENTES
        notes.append(f"sub-cálculos diferentes: {ref.label} × {other.label}")
    for what, a, b in (("SCF", ref.scf, other.scf), ("otimização", ref.optimization, other.optimization)):
        if a != b:
            verdict = DIFERENTES
            notes.append(f"{what}: {a or 'sem registro'} × {b or 'sem registro'}")
    if ref.scf == other.scf and (ref.scf_cycles is None) != (other.scf_cycles is None):  # g-xTB com × sem tabela
        verdict = _worst(verdict, DENTRO)
        notes.append(f"ciclos do SCF: {_cycles_text(ref.scf_cycles)} × {_cycles_text(other.scf_cycles)}")
    elif ref.scf_cycles is not None and other.scf_cycles is not None and ref.scf_cycles != other.scf_cycles:
        gap = abs(ref.scf_cycles - other.scf_cycles)
        over = limits.scf_cycles is not None and gap > limits.scf_cycles
        verdict = _worst(verdict, DIFERENTES if over else DENTRO)
        notes.append(f"ciclos do SCF: {ref.scf_cycles} × {other.scf_cycles}"
                     + (f" (limite {limits.scf_cycles})" if limits.scf_cycles is not None else ""))
    for name in [k for k, _p in _ENERGIES if k in ref.energies or k in other.energies]:
        a, b = ref.energies.get(name), other.energies.get(name)
        if a is None or b is None:
            verdict = DIFERENTES
            notes.append(f"{name}: {a or 'ausente'} × {b or 'ausente'}")
            continue
        if a == b:
            continue
        with localcontext() as ctx:
            ctx.prec = len(a) + len(b)  # cabe a diferença exata, mesmo com mais de 28 algarismos impressos
            gap_e = abs(Decimal(a) - Decimal(b))
        within = gap_e <= Decimal(repr(limits.energy_Eh))
        verdict = _worst(verdict, DENTRO if within else DIFERENTES)
        note = f"{name}: {a} × {b} (diferença {format(gap_e.normalize(), 'f')} Eh"
        if _decimals(a) != _decimals(b):
            note += f"; casas impressas {_decimals(a)} × {_decimals(b)}"
        notes.append(note + ")")
    return verdict, notes


def compare_runs(outputs: Sequence[tuple[str, str]], limits: Limits | None = None) -> dict:
    """Compara cada saída com a primeira (a referência). ``outputs``: pares (nome, texto)."""
    if len(outputs) < 2:
        raise ValueError("Informe pelo menos duas saídas para comparar.")
    limits = limits or Limits()
    parsed = [(name, subcalculations(text)) for name, text in outputs]
    ref_name, ref = parsed[0]
    comparisons = []
    for name, subs in parsed[1:]:
        notes: list[str] = []
        verdict = IGUAIS
        for side, items in ((ref_name, ref), (name, subs)):
            if all(s.empty for s in items):
                verdict = DIFERENTES
                notes.append(f"{side}: nenhuma energia nem estado de convergência reconhecidos")
        if len(ref) != len(subs):
            verdict = DIFERENTES
            notes.append(f"número de sub-cálculos: {len(ref)} × {len(subs)}")
        rows = []
        for a, b in zip(ref, subs):
            v, sub_notes = compare_subcalc(a, b, limits)
            verdict = _worst(verdict, v)
            rows.append({"subcalculo": a.label, "veredito": v, "notas": sub_notes})
        comparisons.append({"execucao": name, "veredito": verdict, "notas": notes, "subcalculos": rows})
    return {"referencia": ref_name, "limites": {"energia_Eh": limits.energy_Eh, "ciclos_scf": limits.scf_cycles},
            "veredito": _worst(*(str(c["veredito"]) for c in comparisons)), "comparacoes": comparisons}


_BOM = "\ufeff"


def _input_lines(text: str) -> list[str]:
    """Linhas da entrada sem a marca BOM e sem a diferença entre terminar ou não com quebra de linha."""
    return normalize_newlines(text.removeprefix(_BOM)).removesuffix("\n").split("\n")


def _platform_note(a: str, b: str) -> str:
    parts = ["a marca BOM"] if a.startswith(_BOM) != b.startswith(_BOM) else []
    if a.removeprefix(_BOM) != b.removeprefix(_BOM):
        parts.append("o fim de linha")
    return "só " + " e ".join(parts) + (" diferem" if len(parts) > 1 else " difere")


def compare_inputs(inputs: Sequence[tuple[str, str]]) -> dict:
    """Compara cada entrada com a primeira depois de normalizar o fim de linha. Diz a primeira linha diferente."""
    if len(inputs) < 2:
        raise ValueError("Informe pelo menos duas entradas para comparar.")
    ref_name, ref_text = inputs[0]
    ref_lines = _input_lines(ref_text)
    comparisons = []
    for name, text in inputs[1:]:
        lines = _input_lines(text)
        row: dict = {"entrada": name, "veredito": IGUAIS}
        if lines != ref_lines:
            n = next((i for i, (a, b) in enumerate(zip(ref_lines, lines)) if a != b), min(len(ref_lines), len(lines)))
            row.update(veredito=DIFERENTES, linha=n + 1,
                       referencia=ref_lines[n] if n < len(ref_lines) else None,
                       outra=lines[n] if n < len(lines) else None)
        elif text != ref_text:
            row["nota"] = _platform_note(ref_text, text)
        comparisons.append(row)
    return {"referencia": ref_name, "veredito": _worst(*(str(c["veredito"]) for c in comparisons)),
            "comparacoes": comparisons}


def _clip(value: str | None, size: int = 80) -> str:
    if value is None:
        return "(fim do arquivo)"
    return repr(value if len(value) <= size else value[:size] + "…")  # repr escapa caracteres de controle


def report_lines(outputs: dict | None, inputs: dict | None) -> list[str]:
    out: list[str] = []
    if inputs is not None:
        out.append(f"Entradas (referência {inputs['referencia']}; fim de linha, quebra final e marca BOM normalizados):")
        for c in inputs["comparacoes"]:
            line = f"  {c['entrada']}: {c['veredito']}"
            if c["veredito"] == DIFERENTES:
                line += (f" a partir da linha {c['linha']}: {_clip(c['referencia'])} × {_clip(c['outra'])}")
            elif c.get("nota"):
                line += f" ({c['nota']})"
            out.append(line)
    if outputs is not None:
        lim = outputs["limites"]
        cycles = "não reprova" if lim["ciclos_scf"] is None else str(lim["ciclos_scf"])
        energy = format(Decimal(repr(lim["energia_Eh"])).normalize(), "f")
        out.append(f"Execuções (referência {outputs['referencia']}; limites: energia {energy} Eh, "
                   f"ciclos do SCF {cycles}):")
        for c in outputs["comparacoes"]:
            out.append(f"  {c['execucao']}: {c['veredito']}")
            out += [f"    {n}" for n in c["notas"]]
            for row in c["subcalculos"]:
                if row["veredito"] != IGUAIS:
                    out.append(f"    {row['subcalculo']}: {row['veredito']}")
                    out += [f"      {n}" for n in row["notas"]]
    return out
