"""Colunas de bandeira (convergiu, ajustável, marcado...): valor vazio é erro, não "sem bandeira".

Uma célula vazia numa coluna de bandeira não diz "não": diz que ninguém conferiu. Ler vazio como falso esconde a falta,
e a contagem que vier depois ("N de M convergiram") sai errada sem aviso. Aqui uma bandeira só vale com um valor do
vocabulário fechado (``TRUE``/``FALSE``); vazio ou outro texto falha a validação com a linha do arquivo.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

from ..parsers.execution import clean_text

TRUE = frozenset({"true", "1", "sim", "s", "yes", "y", "verdadeiro", "v"})
FALSE = frozenset({"false", "0", "não", "nao", "n", "no", "falso", "f"})
MAX_FILE_BYTES = 50 * 1024 * 1024   # uma tabela de bandeiras não chega perto disto; acima, recusa sem ler


class FlagError(ValueError):
    """Bandeira vazia ou com valor fora do vocabulário."""


def parse_flag(value: Any, *, column: str, where: str) -> bool:
    """Valor de uma bandeira como ``bool``. Vazio (``None``, texto em branco, NaN) ou fora de ``TRUE``/``FALSE``:
    ``FlagError`` com o lugar (``where``) e a coluna."""

    if isinstance(value, bool):
        return value
    if value is None or (isinstance(value, float) and math.isnan(value)) or not str(value).strip():
        raise FlagError(f"{where}: a bandeira '{column}' está vazia. Bandeira vazia é erro, não 'sem bandeira': "
                        "preencha com sim ou não.")
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    text = str(value).strip().lower()
    if text in TRUE:
        return True
    if text in FALSE:
        return False
    raise FlagError(f"{where}: a bandeira '{column}' tem o valor «{clean_text(value)}», que não é sim nem não.")


def check_csv(path: str | Path, columns: list[str]) -> list[str]:
    """Erros das colunas de bandeira ``columns`` num CSV (lista vazia: todas preenchidas com sim ou não).

    A linha citada é a do arquivo, como o editor conta (a do cabeçalho é a 1)."""

    path = Path(path)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise FlagError(f"{path.name}: arquivo maior que {MAX_FILE_BYTES // (1024 * 1024)} MB; não é uma tabela "
                        "de bandeiras.")
    errors: list[str] = []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        try:
            header = reader.fieldnames or []
            repeated = sorted({c for c in columns if header.count(c) > 1})
            if repeated:   # o DictReader guardaria só a última coluna com o nome, e uma vazia antes dela sumiria
                return [f"{path.name}: a coluna de bandeira {', '.join(repr(c) for c in repeated)} aparece mais de "
                        "uma vez no cabeçalho."]
            missing = [c for c in columns if c not in header]
            if missing:
                return [f"{path.name}: falta a coluna de bandeira {', '.join(repr(c) for c in missing)}."]
            for row in reader:
                for column in columns:
                    try:
                        parse_flag(row.get(column), column=column, where=f"{path.name}:{reader.line_num}")
                    except FlagError as exc:
                        errors.append(str(exc))
        except csv.Error as exc:   # campo maior que o limite do módulo csv, aspas sem par...
            raise FlagError(f"{path.name}:{reader.line_num}: não é um CSV legível ({clean_text(exc)}).") from exc
    return errors
