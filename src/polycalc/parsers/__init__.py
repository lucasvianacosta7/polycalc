"""Parsers das saídas de xTB, sTDA, ORCA (DFT) e ORCA (TD-DFT).

Não dependem do RDKit. Cada parser devolve um :class:`ParseResult` com
propriedades (valor + unidade + arquivo de origem), estados excitados quando
aplicável, metadados do programa e avisos/erros explícitos.
"""

from .common import ParseResult, Property  # noqa: F401
