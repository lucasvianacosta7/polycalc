"""Estruturas comuns aos parsers de saídas computacionais."""

from __future__ import annotations

import hashlib
import re
from bisect import bisect_left
from dataclasses import dataclass, field
from pathlib import Path

FLOAT_PATTERN = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?"
FLOAT_RE = re.compile(FLOAT_PATTERN)



def to_float(value: str) -> float:
    """Converte string numérica, incluindo expoentes Fortran (D)."""
    return float(value.replace("D", "E").replace("d", "e"))


def extract_numbers(text: str) -> list[float]:
    return [to_float(v) for v in FLOAT_RE.findall(text)]


def read_text(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


_LONE_CR = re.compile(rb"\r(?!\n)")


class EditorLines:
    """Número da linha de uma posição como o editor e o ``grep -n`` contam: só ``\\n`` quebra linha.

    O texto que os parsers leem passa pelas quebras universais do Python (``\\r\\n`` e ``\\r`` solto viram ``\\n``),
    então contar ``\\n`` nele erra a linha de uma saída com ``\\r`` solto. Aqui o arquivo é lido em binário uma vez, e
    cada ``\\r`` solto vira uma quebra que não conta. ``line(text, pos)``: linha (a partir de 1) da posição ``pos`` do
    texto traduzido."""

    def __init__(self, data: bytes):
        self._fake: list[int] = []   # índice, entre as quebras do texto traduzido, de cada ``\r`` solto
        newlines, last = 0, 0
        for j, m in enumerate(_LONE_CR.finditer(data)):
            newlines += data.count(b"\n", last, m.start())
            last = m.start()
            self._fake.append(newlines + j)

    def line(self, text: str, pos: int) -> int:
        return self.line_after(text.count("\n", 0, pos))

    def line_after(self, breaks: int) -> int:
        """Linha do editor depois de ``breaks`` quebras ``\\n`` do texto traduzido (para contar aos poucos)."""
        return breaks - bisect_left(self._fake, breaks) + 1


def read_text_with_lines(path: str | Path) -> tuple[str, EditorLines]:
    """O mesmo texto de ``read_text`` e a contagem de linhas do editor para citar ``arquivo:linha``."""
    data = Path(path).read_bytes()
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return text, EditorLines(data)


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
