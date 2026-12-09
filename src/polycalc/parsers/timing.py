"""Tempo de parede e tamanho do sistema lidos de uma saída de cálculo (E09-S01).

Serve para calibrar a estimativa de tempo: programa, versão, método, base, tarefa (``sp``/``opt``/``tddft``),
número de átomos, funções de base, núcleos e tempo de parede. Só reconhece ORCA e xtb; qualquer outro arquivo
devolve ``None``. Execução sem terminação normal volta com ``normal_termination=False`` e não deve ser usada.
"""

from __future__ import annotations

import re
from pathlib import Path

from .common import read_text
from .orca import extract_input_echo, extract_keywords, extract_version, extract_walltime_min, normal_termination

# Bases reconhecidas na linha "!" do ORCA (o resto é método ou opção).
_BASIS = re.compile(
    r"^(?:(?:ma-|aug-|d-aug-)?(?:def2-[A-Za-z]+(?:P+)?(?:D)?|cc-pV[DTQ56]Z(?:-DK)?|cc-pCV[DTQ5]Z|pc(?:seg)?-\d)"
    r"|[346]-\d{1,2}\+{0,2}G(?:\*{1,2}|\([^)]*\))?|6-311\+{0,2}G(?:\*{1,2}|\([^)]*\))?|STO-3G|MINI[SX]?"
    r"|EPR-(?:II|III)|IGLO-(?:II|III)|ANO-[A-Za-z0-9-]+|def-[A-Za-z]+)$", re.I)
_AUX = re.compile(r"^(?:def2/J[K]?|def2-[A-Za-z]+/[A-Za-z]+|autoaux|sarc/j|cc-pV[DTQ5]Z/[A-Za-z]+|aug-cc-pV[DTQ5]Z/[A-Za-z]+)$", re.I)
_COMPOSITE = re.compile(r"^[A-Za-z0-9]+-3c$", re.I)
# Opções que não são o método (aproximações, grades, convergência, saída, dispersão, solvatação, tipo de cálculo).
_FLAGS = {
    "rijcosx", "rijk", "ri", "rijonx", "nori", "noiter", "cosx", "ri-jk", "split-ri-j",
    "tightscf", "verytightscf", "normalscf", "loosescf", "sloppyscf", "extremescf",
    "tightopt", "verytightopt", "normalopt", "looseopt",
    "keepdens", "hirshfeld", "noautostart", "autostart", "miniprint", "largeprint", "normalprint", "printbasis",
    "soscf", "nososcf", "kdiis", "diis", "trah", "notrah", "slowconv", "veryslowconv", "uks", "rks", "roks", "uhf", "rhf",
    "d2", "d3", "d3bj", "d3zero", "d4", "nl", "scnl", "nopop", "moread", "pmodel", "hueckel", "pal4", "pal8", "pal16",
    "usesym", "nousesym", "xyzfile", "pdbfile", "numgrad", "engrad", "bohrs", "angs", "conv", "direct", "semidirect",
}
_OPT = {"opt", "copt", "tightopt", "verytightopt", "looseopt", "normalopt", "optts", "neb", "neb-ts", "l-opt"}
_TDDFT_BLOCK = re.compile(r"^\s*%(tddft|cis|tda)\b", re.I | re.M)


def classify_keywords(keyword_lines: list[str], *, has_tddft_block: bool) -> tuple[str | None, str | None, str]:
    """(método, base, tarefa) a partir das linhas ``!`` do ORCA."""
    tokens = [t for line in keyword_lines for t in line.lstrip("!").split()]
    method = basis = None
    task = "tddft" if has_tddft_block else "sp"
    for token in tokens:
        low = token.lower()
        if low in _OPT:
            if not has_tddft_block:
                task = "opt"
            continue
        if low in _FLAGS or low.startswith(("defgrid", "grid", "cpcm", "smd", "alpb", "pal", "freq", "numfreq")) or _AUX.match(token):
            continue
        if _BASIS.match(token):
            basis = basis or token
            continue
        if method is None:
            method = token
    if method and _COMPOSITE.match(method):
        basis = None  # método composto traz a própria base
    return method, basis, task


def _orca(text: str, path: Path) -> dict:
    echo = extract_input_echo(text)
    keywords = extract_keywords(echo)
    method, basis, task = classify_keywords(keywords, has_tddft_block=bool(_TDDFT_BLOCK.search("\n".join(echo))))
    n_atoms = re.search(r"Number of atoms\s+\.{3}\s+(\d+)", text)
    n_basis = re.search(r"Number of basis functions\s+\.{3}\s+(\d+)", text) or re.search(r"Basis Dimension\s+Dim\s+\.{3,}\s+(\d+)", text)
    nprocs = re.search(r"Program running with (\d+) parallel MPI-processes", text)
    minutes = extract_walltime_min(text)
    return {
        "program": "ORCA", "version": extract_version(text), "method": method, "basis": basis, "task": task,
        "n_atoms": int(n_atoms.group(1)) if n_atoms else None, "n_basis": int(n_basis.group(1)) if n_basis else None,
        "nprocs": int(nprocs.group(1)) if nprocs else 1,
        "walltime_s": minutes * 60.0 if minutes is not None else None,
        "normal_termination": normal_termination(text), "label": path.stem,
    }


# Linear (sem "\s*" que atravesse linhas antes do "*") e com no máximo 9 algarismos: saída forjada não trava nem
# derruba a importação (mesma forma de pipeline/gates.py).
_XTB_WALL = re.compile(r"^[ \t]*total:(?:[ \t\r]*\n)+[ \t]*\*\s*wall-time:\s*(\d{1,9})\s*d,\s*(\d{1,9})\s*h,"
                       r"\s*(\d{1,9})\s*min,\s*(\d{1,9}(?:\.\d{1,9})?)\s*sec", re.M)


def _xtb(text: str, path: Path) -> dict:
    version = re.search(r"xtb version (\S+)", text)
    hamiltonian = re.search(r":\s+Hamiltonian\s+(\S+)\s+:", text)
    call = re.search(r"program call\s+:\s+(.*)", text)
    flags = call.group(1) if call else ""
    method = hamiltonian.group(1) if hamiltonian else ("GFN-FF" if "--gfnff" in flags else None)
    threads = re.search(r"omp threads\s+:\s+(\d+)", text)
    n_atoms = None
    table = re.search(r"ID\s+Z\s+sym\.\s+atoms\n(.*?)\n\s*\n", text, re.S)
    if table:
        numbers = [int(n) for line in table.group(1).splitlines()
                   for n in re.findall(r"\d+", re.sub(r"^\s*\d+\s+\d+\s+[A-Za-z]+", "", line))]
        n_atoms = max(numbers) if numbers else None
    wall = None
    for wall in _XTB_WALL.finditer(text):
        pass
    seconds = None
    if wall:
        d, h, m, sec = int(wall.group(1)), int(wall.group(2)), int(wall.group(3)), float(wall.group(4))
        seconds = ((d * 24 + h) * 60 + m) * 60 + sec
    solv = re.search(r"--(alpb|gbsa|cosmo|cpcmx)\b", flags)
    return {
        "program": "xtb", "version": version.group(1) if version else None,
        "method": method + (f" ({solv.group(1).upper()})" if method and solv else "") if method else None,
        "basis": None, "task": "opt" if re.search(r"--opt\b|--ohess\b", flags) else "sp",
        "n_atoms": n_atoms, "n_basis": None, "nprocs": int(threads.group(1)) if threads else None,
        "walltime_s": seconds, "normal_termination": "finished run" in text and "abnormal termination" not in text.lower(),
        "label": path.stem,
    }


def extract_timing(path: str | Path) -> dict | None:
    """Campos de tempo de uma saída ORCA ou xtb; ``None`` se o arquivo não for de um desses programas."""
    path = Path(path)
    try:
        text = read_text(path)
    except OSError:
        return None
    head = text[:20000]
    if "* O   R   C   A *" in head or "Program Version" in head and "ORCA" in head.upper():
        return _orca(text, path)
    if "xtb version" in head:
        return _xtb(text, path)
    return None
