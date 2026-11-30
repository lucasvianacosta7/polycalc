"""Biblioteca de manuais dos programas do pipeline: download da fonte oficial, extração, índice e busca.

Os arquivos ficam na pasta de dados (``$POLYCALC_HOME/manuais``), nunca no repositório: cada fonte tem a sua licença,
e algumas não permitem redistribuição. O índice é um SQLite FTS5 (``manuais/indice.sqlite``) com um trecho por seção
(textos) ou por página (PDF), e serve à busca da tela, ao diagnóstico de falhas e ao contexto da consulta à IA.
"""

from .library import (  # noqa: F401
    STAGE_PROGRAMS,
    catalog,
    download,
    excerpts_for,
    import_file,
    rebuild_index,
    search,
    status,
)
