"""Avisos do programa que mudam o método pedido (método efetivo ≠ pedido).

O ORCA às vezes troca ou desliga sozinho uma aproximação ou opção da entrada e só avisa num bloco ``WARNING`` da
saída. Quem compara cálculos pela entrada acharia que rodou o que pediu. ``extract`` guarda esses avisos, como o
programa escreveu, para o registro da corrida; ``add`` grava nos metadados e avisa.

Um bloco é a linha que começa com ``WARNING`` e as linhas seguintes até a primeira em branco (no máximo
``BLOCK_LINES``). Entra quando o texto diz que algo foi desligado, trocado, ignorado ou não está disponível
(``CHANGE``), e não entra quando é só aviso de rotina sem efeito no método (``ROUTINE``: o ``AutoStart``, que só decide
de onde parte o SCF). Leitura linha a linha, com teto de blocos e de tamanho: uma saída hostil não faz a leitura
crescer além do tamanho do arquivo.
"""

from __future__ import annotations

import re

from .common import ParseResult
from .execution import clean_text

BLOCK_LINES = 4
MAX_WARNINGS = 20
_START = re.compile(r"^[ \t]*WARNING\b")
CHANGE = re.compile(
    r"switch(?:ing|ed)?[ \t]+(?:off|to)\b|turn(?:ing|ed)?[ \t]+off|disabl(?:e|ed|ing)\b|ignor(?:e|ed|ing)\b|replac(?:e|ed|ing)\b"
    r"|instead\b|chang(?:e|ed|ing)[ \t]+to\b|reset[ \t]+to\b|not[ \t]+available|not[ \t]+supported|cannot[ \t]+be[ \t]+used"
    r"|will[ \t]+not[ \t]+be[ \t]+used|no[ \t]+longer",
    re.IGNORECASE)
ROUTINE = re.compile(r"AutoStart", re.IGNORECASE)


def extract(text: str) -> list[str]:
    """Avisos que mudam o pedido, cada um numa linha só (sem controle, até 200 caracteres), na ordem da saída."""

    found: list[str] = []
    block: list[str] | None = None

    def close() -> None:
        if block:
            joined = " ".join(line.strip() for line in block)
            if CHANGE.search(joined) and not ROUTINE.search(joined):
                clean = clean_text(joined)
                if clean and clean not in found:
                    found.append(clean)

    for line in text.splitlines():
        if _START.match(line):
            close()
            block = [line[:400]]
        elif block is not None:
            if not line.strip() or len(block) >= BLOCK_LINES:
                close()
                block = None
            else:
                block.append(line[:400])
        if len(found) >= MAX_WARNINGS:
            return found
    close()
    return found[:MAX_WARNINGS]


def add(result: ParseResult, text: str) -> None:
    """Grava ``method_warnings`` e ``effective_method_differs`` nos metadados e avisa, quando há aviso que muda o
    pedido."""

    warnings = extract(text)
    if not warnings:
        return
    result.metadata["method_warnings"] = warnings
    result.metadata["effective_method_differs"] = True
    result.warnings.append(
        "Método efetivo ≠ pedido: o programa avisou que trocou ou desligou algo da entrada ("
        + "; ".join(warnings) + "). Confira antes de comparar com outro cálculo do mesmo protocolo.")
