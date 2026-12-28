"""Metadados de execução de um cálculo: onde e como rodou.

Campos (``FIELDS``): máquina (nó), sistema operacional, biblioteca numérica, processos simultâneos e threads por
processo. A fonte preferida é o cabeçalho da saída do próprio programa (``from_output``). O que a saída não imprime
pode vir do registro que o run.sh grava no início da etapa ou dos parâmetros da etapa (``complete``). ``sources``
diz de onde veio cada campo. Campo sem fonte fica de fora: nada é inventado.
"""

from __future__ import annotations

import re

FIELDS = ("host", "os", "numeric_library", "processes", "threads_per_process")
FROM_OUTPUT = "saída do programa"
FROM_JOB = "registro do job"
FROM_PARAMS = "parâmetros da etapa"
FROM_LAUNCH = "modo de lançamento do run.sh"

HEADER_LINES = 400  # o cabeçalho fica no começo; abaixo disso uma linha "host: ..." seria de outra coisa
MAX_TEXT = 200

_M = re.IGNORECASE | re.MULTILINE
# Texto livre: "(\S.*)$" e não "(\S.*?)[ \t]*$", que fica quadrático numa linha cheia de espaços (_text tira o fim).
# "OS" só em maiúsculas: "Os" seria o ósmio.
_HEADER = (
    ("host", re.compile(r"^[ \t]*(?:hostname|host name|host)[ \t]*[:=][ \t]*(\S+)[ \t]*$", _M)),
    ("os", re.compile(r"^[ \t]*(?:[Oo]perating [Ss]ystem|OS)[ \t]*[:=][ \t]*(\S.*)$", re.MULTILINE)),
    ("numeric_library", re.compile(r"^[ \t]*(?:BLAS/LAPACK|BLAS|LAPACK|math library)[ \t]*[:=][ \t]*(\S.*)$", _M)),
    ("processes", re.compile(r"^[ \t]*(?:MPI[ -]processes|number of processes)[ \t]*[:=][ \t]*(\d{1,9})[ \t]*$", _M)),
    ("threads_per_process",
     re.compile(r"^[ \t]*(?:omp threads|OpenMP threads|number of threads)[ \t]*[:=][ \t]*(\d{1,9})[ \t]*$", _M)),
)
# ORCA imprime o número de processos numa moldura, às vezes depois do eco da entrada.
_RUNNING_WITH = re.compile(r"running with\s+(\d{1,9})\s+parallel MPI-processes", re.IGNORECASE)
_INTS = ("processes", "threads_per_process")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


# Programa de cada etapa (o sTDA pós-processa a função de onda do xTB) e a versão como o parser da etapa a lê: os
# parsers xtb.py, stda.py, dftb.py e orca.py usam estas mesmas expressões, para o manifesto e o cálculo importado
# dizerem a mesma versão.
STAGE_PROGRAM = {"xtb": "xtb", "md": "xtb", "scan": "xtb", "stda": "stda", "dftb": "DFTB+", "dft": "ORCA",
                 "tddft": "ORCA"}
VERSION_PATTERNS = {
    "xtb": re.compile(r"\*\s*xtb version\s+(\S+)"),
    "stda": re.compile(r"Version\s+([\d.]+)"),
    "DFTB+": re.compile(r"DFTB\+\s+(?:release\s+)?(\d+\.\d+(?:\.\d+)?)"),
    "ORCA": re.compile(r"Program Version\s+([\d.]+)"),
}


def program_version(program: str, text: str) -> str | None:
    """Versão que a saída do ``program`` imprime; ``None`` se não imprime (nada é inventado)."""

    pattern = VERSION_PATTERNS.get(program)
    m = pattern.search(text) if pattern else None
    return _text(m.group(1)) if m else None


def clean_text(value: object) -> str | None:
    """Texto lido de uma saída, pronto para tela, terminal e banco: sem sequências de controle, com teto de tamanho."""

    return _text(str(value)) if value is not None else None


def _text(value: str) -> str | None:
    clean = "".join(ch for ch in " ".join(_ANSI.sub("", value).split()) if ch.isprintable()).strip()[:MAX_TEXT]
    return clean or None


def _count(value: str) -> int | None:
    n = int(value)
    return n if n >= 1 else None


def from_output(text: str) -> dict:
    """Campos que o cabeçalho da saída imprime, com ``sources`` marcando todos como da saída do programa."""

    head = "\n".join(text.splitlines()[:HEADER_LINES])
    found: dict = {}
    for key, pattern in _HEADER:
        m = pattern.search(head)
        if m:
            value = _count(m.group(1)) if key in _INTS else _text(m.group(1))
            if value is not None:
                found[key] = value
    if "processes" not in found:
        m = _RUNNING_WITH.search(text)
        if m and _count(m.group(1)) is not None:
            found["processes"] = int(m.group(1))
    return {**found, "sources": {key: FROM_OUTPUT for key in found}} if found else {}


def complete(record: dict | None, *, host: str | None = None, os_name: str | None = None,
             processes: int | None = None, threads: int | None = None, processes_source: str = FROM_PARAMS) -> dict:
    """Completa ``record`` (de ``from_output``) só nos campos vazios: máquina e sistema do registro do job,
    processos e threads dos parâmetros da etapa (ou, para os processos, do modo como o run.sh lança o programa:
    ``processes_source``). O que veio da saída do programa nunca é trocado."""

    out = {k: v for k, v in (record or {}).items() if k in FIELDS}
    sources = {k: v for k, v in ((record or {}).get("sources") or {}).items() if k in out}
    fallback = (("host", host and _text(host), FROM_JOB), ("os", os_name and _text(os_name), FROM_JOB),
                ("processes", processes, processes_source), ("threads_per_process", threads, FROM_PARAMS))
    for key, value, source in fallback:
        if key not in out and value:
            out[key] = value
            sources[key] = source
    return {**out, "sources": sources} if out else {}
