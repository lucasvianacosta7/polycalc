"""Estruturas comuns aos parsers de saídas computacionais."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

FLOAT_PATTERN = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?"
FLOAT_RE = re.compile(FLOAT_PATTERN)

HC_EV_NM = 1239.841984  # E(eV) * lambda(nm), mesmo valor do notebook parsing_tddft


def to_float(value: str) -> float:
    """Converte string numérica, incluindo expoentes Fortran (D)."""
    return float(value.replace("D", "E").replace("d", "e"))


def extract_numbers(text: str) -> list[float]:
    return [to_float(v) for v in FLOAT_RE.findall(text)]


def read_text(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class Property:
    key: str
    value: float | None
    unit: str | None = None
    source_file: str | None = None
    derived_from: str | None = None  # fórmula/origem quando é um valor derivado
    note: str | None = None


@dataclass
class ParseResult:
    """Resultado de um parser.

    ``status``: ``completed`` | ``completed_with_warnings`` | ``failed``.
    """

    module: str
    properties: list[Property] = field(default_factory=list)
    states: list[dict] = field(default_factory=list)  # estados excitados (sTDA / TD-DFT)
    metadata: dict = field(default_factory=dict)  # programa, versão, linha de comando, entrada
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.errors or not (self.properties or self.states):
            return "failed"
        return "completed_with_warnings" if self.warnings else "completed"

    def get(self, key: str) -> float | None:
        for prop in self.properties:
            if prop.key == key:
                return prop.value
        return None

    def add(self, key: str, value: float | None, unit: str | None = None, **kwargs) -> None:
        self.properties.append(Property(key, value, unit, **kwargs))
