"""Marcadores vencidos num manuscrito: ``[vira X quando <condição>]``.

O marcador lembra que um trecho provisório tem de virar ``X`` quando algo acontecer. A condição é lida por máquina, de
uma lista fechada (sem ``eval``, sem expressão livre):

- ``contagem("<glob>") <op> N``: quantos arquivos casam com o padrão, dentro da raiz (ex.: ``contagem("saidas/*.out")
  != 12``);
- ``existe("<caminho>")``: o arquivo ou a pasta existe, dentro da raiz;
- ``data <op> AAAA-MM-DD``: a data de hoje comparada com a data dada.

``<op>`` é ``==``, ``!=``, ``>=``, ``<=``, ``>`` ou ``<`` (``≥``, ``≤`` e ``≠`` também valem; ``data`` não aceita
``!=``). Caminho e padrão são relativos à raiz (padrão: a pasta do documento); absoluto, ``~``, ``..``, letra de
unidade e barra invertida são recusados, e arquivo que, seguido o link, cai fora da raiz não conta.

Estado de cada marcador: **vencido** (a condição já vale: o trecho devia ter virado ``X``), **pendente** (ainda não
vale) ou **ilegível** (fora da sintaxe). Só lê; nada no documento é alterado.
"""

from __future__ import annotations

import datetime as dt
import operator
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import documento as D

MAX_MATCHES = 100_000          # contagem acima disso para de andar (e conta como MAX_MATCHES + 1)
MARKER_RE = re.compile(r"\[\s*vira\b([^\[\]\n]{0,400})\]", re.I)
_BODY_RE = re.compile(r"^\s+(?P<x>\S.*?)\s+quando\s+(?P<cond>\S.*?)\s*$", re.I | re.S)
_OP = r"(?P<op>==|!=|>=|<=|>|<)"
_COUNT_RE = re.compile(r'contagem\s*\(\s*"(?P<arg>[^"]{1,300})"\s*\)\s*' + _OP + r"\s*(?P<n>\d{1,9})", re.I)
_EXISTS_RE = re.compile(r'existe\s*\(\s*"(?P<arg>[^"]{1,300})"\s*\)', re.I)
_DATE_RE = re.compile(r"data\s*" + _OP + r"\s*(?P<d>\d{4}-\d{2}-\d{2})", re.I)
_QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"', "\u00a0": " "})
_SYMBOLS = (("\u2265", ">="), ("\u2264", "<="), ("\u2260", "!="))
OPS: dict[str, Callable[[Any, Any], bool]] = {
    "==": operator.eq, "!=": operator.ne, ">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt}


class MarkerError(ValueError):
    """Condição recusada (caminho inseguro, data inválida, raiz inexistente)."""


@dataclass(frozen=True)
class Marker:
    source: str          # nome do arquivo
    where: str           # "linha 4", "parágrafo 2", "comentário 1"
    text: str            # o marcador como escrito
    target: str | None   # o X
    condition: str | None
    status: str          # "vencido", "pendente" ou "ilegivel"
    detail: str


def normalize(text: str) -> str:
    text = text.translate(_QUOTES)
    for symbol, op in _SYMBOLS:
        text = text.replace(symbol, op)
    return text


def safe_relative(arg: str) -> str:
    """O caminho/padrão relativo à raiz, ou ``MarkerError`` se ele tenta sair dela."""
    if (not arg.strip() or arg.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", arg)
            or re.search(r"[\x00-\x1f\x7f\\]", arg) or ".." in arg.split("/")):
        raise MarkerError(f"caminho recusado ({arg!r}): use um caminho relativo à raiz, sem '..', '~' nem barra "
                          "invertida.")
    return arg


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root)
    except (ValueError, OSError, RuntimeError):
        return False
    return True


def count(root: Path, pattern: str) -> int:
    """Arquivos e pastas que casam com ``pattern`` debaixo de ``root`` e que, seguidos os links, ficam nela."""
    pattern = safe_relative(pattern)
    root = root.resolve()
    n = 0
    try:
        for match in root.glob(pattern):
            if _inside(match, root):
                n += 1
                if n > MAX_MATCHES:
                    break
    except (ValueError, NotImplementedError) as exc:
        raise MarkerError(f"padrão recusado ({pattern!r}).") from exc
    except OSError as exc:
        raise MarkerError(f"não consegui percorrer a raiz para {pattern!r}.") from exc
    return n


def exists(root: Path, relative: str) -> bool:
    relative = safe_relative(relative)
    root = root.resolve()
    target = root / relative
    return target.exists() and _inside(target, root)


def evaluate(condition: str, root: Path, today: dt.date) -> tuple[bool, str]:
    """``(vale, explicação)`` de uma condição da lista fechada; ``MarkerError`` se ela não é da lista."""
    cond = normalize(condition).strip()
    m = _COUNT_RE.fullmatch(cond)
    if m:
        n = count(root, m.group("arg"))
        shown = f"mais de {MAX_MATCHES}" if n > MAX_MATCHES else str(n)
        return OPS[m.group("op")](n, int(m.group("n"))), f"contagem = {shown}"
    m = _EXISTS_RE.fullmatch(cond)
    if m:
        found = exists(root, m.group("arg"))
        return found, "existe" if found else "não existe"
    m = _DATE_RE.fullmatch(cond)
    if m:
        if m.group("op") == "!=":
            raise MarkerError("data não aceita '!='.")
        try:
            when = dt.date.fromisoformat(m.group("d"))
        except ValueError as exc:
            raise MarkerError(f"data inválida ({m.group('d')}).") from exc
        return OPS[m.group("op")](today, when), f"hoje = {today.isoformat()}"
    raise MarkerError('condição fora da lista: use contagem("padrão") <op> N, existe("caminho") ou '
                      "data <op> AAAA-MM-DD.")


def markers_in(text: str) -> list[tuple[str, str | None, str | None]]:
    """``(marcador como escrito, X, condição)`` de cada marcador do texto; X e condição ``None`` se fora da sintaxe."""
    out: list[tuple[str, str | None, str | None]] = []
    for m in MARKER_RE.finditer(text):
        body = _BODY_RE.match(normalize(m.group(1)))
        out.append((m.group(0), body.group("x") if body else None, body.group("cond") if body else None))
    return out


def check(doc: D.Document, root: Path, today: dt.date) -> list[Marker]:
    found: list[Marker] = []
    for block in doc.raw_lines:
        for raw, target, condition in markers_in(block.text):
            if condition is None:
                found.append(Marker(doc.path.name, block.where, raw, None, None, "ilegivel",
                                    "fora da sintaxe [vira X quando <condição>]."))
                continue
            try:
                met, detail = evaluate(condition, root, today)
            except MarkerError as exc:
                found.append(Marker(doc.path.name, block.where, raw, target, condition, "ilegivel", str(exc)))
                continue
            found.append(Marker(doc.path.name, block.where, raw, target, condition,
                                "vencido" if met else "pendente", detail))
    return found


def check_root(root: Path) -> Path:
    if not root.is_dir():
        raise MarkerError(f"a raiz {root.name or root} não é uma pasta.")
    return root.resolve()
