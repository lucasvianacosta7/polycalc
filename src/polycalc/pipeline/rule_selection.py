"""Seleção por regra: quais casos recebem o segundo cálculo, e por quê.

Quando uma medida com limiar escolhe os casos, a escolha precisa ficar registrada junto do cálculo. A regra é um
arquivo JSON de quem usa (fica fora do repositório) com:

- ``medida``: ``nome``, ``definicao`` e ``unidade``, os três em texto (``unidade`` diz "adimensional" quando for o caso);
- ``limiar``: um número. Obrigatório, sem padrão: o PolyCalc não sugere valor nenhum;
- ``comparacao``: ``abaixo``, ``abaixo_ou_igual``, ``acima`` ou ``acima_ou_igual``. Obrigatória: é ela que diz se o
  caso com valor exatamente igual ao limiar entra (``_ou_igual``) ou não;
- ``casos``: um por polímero, ``nome`` e ``valor``; quem não tem a medida declara ``sem_valor`` com o motivo e aparece
  assim na tabela, nunca como "não selecionado";
- ``manuais`` (opcional): inclusões fora da regra, com ``nome``, ``data`` (AAAA-MM-DD) e ``motivo``.

``evaluate`` aplica a regra e devolve o documento que vai para o manifesto: a regra inteira, o valor e a situação de
cada caso, os selecionados e o hash da regra. ``table_csv`` é a mesma coisa em tabela pronta. ``missing`` diz quais
selecionados faltam numa tabela de saída.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import operator
import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

from ..files import spreadsheet_rows, spreadsheet_text, write_spreadsheet_header

FORMAT = "polycalc-selecao"
VERSION = 1
MAX_BYTES = 1024 * 1024
MAX_CASES = 5000
MAX_NAME = 200
MAX_TEXT = 2000
MAX_TABLE_BYTES = 200 * 1024 * 1024

COMPARISONS = {"abaixo": (operator.lt, "<"), "abaixo_ou_igual": (operator.le, "≤"),
               "acima": (operator.gt, ">"), "acima_ou_igual": (operator.ge, "≥")}
BY_RULE, BY_HAND, NOT_SELECTED, NO_VALUE = ("selecionado pela regra", "incluído à mão", "não selecionado", "sem valor")
TABLE_COLUMNS = ("caso", "medida", "definicao", "valor", "unidade", "comparacao", "limiar", "igual_ao_limiar",
                 "situacao", "selecionado", "motivo_sem_valor", "data_inclusao", "motivo_inclusao")

_TOP_KEYS = {"medida", "limiar", "comparacao", "casos", "manuais"}
_MEASURE_KEYS = {"nome", "definicao", "unidade"}
_CASE_KEYS = {"nome", "valor", "sem_valor"}
_MANUAL_KEYS = {"nome", "data", "motivo"}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)


class SelectionError(ValueError):
    """Regra de seleção inválida, com mensagem para quem chamou."""

    def __init__(self, message: str) -> None:
        # O texto pode citar campos e colunas do arquivo: caractere de controle não chega ao terminal.
        super().__init__("".join(c if c.isprintable() else "\N{REPLACEMENT CHARACTER}" for c in message))


# --------------------------------------------------------------------------- #
# Leitura estrita
# --------------------------------------------------------------------------- #

def _text(value: Any, what: str, where: str, limit: int = MAX_TEXT) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or any(not c.isprintable() for c in value):
        raise SelectionError(f"{where}: «{what}» precisa ser um texto de 1 a {limit} caracteres, numa linha só.")
    return value.strip()


def _number(value: Any, what: str, where: str) -> int | float:
    """Número finito como veio (inteiro continua inteiro: a comparação com o limiar é exata)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SelectionError(f"{where}: «{what}» precisa ser um número (sem aspas).")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise SelectionError(f"{where}: «{what}» precisa ser um número finito.")
    return value


def _object(value: Any, allowed: set[str], required: set[str], where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SelectionError(f"{where}: precisa ser um objeto com {', '.join(sorted(required))}.")
    extra = sorted(str(k) for k in set(value) - allowed)
    if extra:
        raise SelectionError(f"{where}: campo(s) desconhecido(s) {', '.join(extra)[:200]} (aceitos: "
                             f"{', '.join(sorted(allowed))}).")
    lacking = sorted(required - set(value))
    if lacking:
        raise SelectionError(f"{where}: falta {', '.join(lacking)}.")
    return value


def _list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise SelectionError(f"«{what}» precisa ser uma lista.")
    if len(value) > MAX_CASES:
        raise SelectionError(f"«{what}» tem {len(value)} itens; o limite é {MAX_CASES}.")
    return value


def validate(doc: Any) -> dict[str, Any]:
    """A regra conferida e na forma canônica (conferir de novo o resultado dá o mesmo documento)."""
    if isinstance(doc, dict) and doc.get("formato") == FORMAT:
        raise SelectionError("Este arquivo é o resultado de 'selecionar'; informe o arquivo da regra.")
    top = _object(doc, _TOP_KEYS, _TOP_KEYS - {"manuais"}, "regra")
    raw = _object(top["medida"], _MEASURE_KEYS, _MEASURE_KEYS, "medida")
    measure = {"nome": _text(raw["nome"], "nome", "medida", MAX_NAME),
               "definicao": _text(raw["definicao"], "definicao", "medida"),
               "unidade": _text(raw["unidade"], "unidade", "medida", MAX_NAME)}
    threshold = _number(top["limiar"], "limiar", "regra")
    comparison = top["comparacao"]
    if not isinstance(comparison, str) or comparison not in COMPARISONS:
        raise SelectionError(f"regra: «comparacao» precisa ser uma destas: {', '.join(COMPARISONS)}. Ela também diz se o "
                             "valor igual ao limiar entra (as que terminam em _ou_igual) ou não.")

    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for k, item in enumerate(_list(top["casos"], "casos"), start=1):
        entry = _object(item, _CASE_KEYS, {"nome"}, f"caso nº {k}")
        name = _text(entry["nome"], "nome", f"caso nº {k}", MAX_NAME)
        where = f"caso «{name}»"
        if name in seen:
            raise SelectionError(f"{where}: aparece mais de uma vez em «casos».")
        seen.add(name)
        if ("valor" in entry) == ("sem_valor" in entry):
            raise SelectionError(f"{where}: informe «valor» (número) ou «sem_valor» (o motivo), um dos dois.")
        cases.append({"nome": name, "valor": _number(entry["valor"], "valor", where)} if "valor" in entry else
                     {"nome": name, "sem_valor": _text(entry["sem_valor"], "sem_valor", where)})
    if not cases:
        raise SelectionError("«casos» está vazio: liste todos os casos avaliados, com o valor de cada um.")

    ruled = {c["nome"] for c in cases if "valor" in c and COMPARISONS[comparison][0](c["valor"], threshold)}
    manual: list[dict[str, Any]] = []
    by_hand: set[str] = set()
    for k, item in enumerate(_list(top.get("manuais", []), "manuais"), start=1):
        entry = _object(item, _MANUAL_KEYS, _MANUAL_KEYS, f"inclusão manual nº {k}")
        name = _text(entry["nome"], "nome", f"inclusão manual nº {k}", MAX_NAME)
        where = f"inclusão manual «{name}»"
        if name not in seen:
            raise SelectionError(f"{where}: não está em «casos». Acrescente o caso lá, com «valor» ou com «sem_valor» e "
                                 "o motivo.")
        if name in ruled:
            raise SelectionError(f"{where}: a regra já seleciona este caso; tire-o de «manuais».")
        if name in by_hand:
            raise SelectionError(f"{where}: aparece mais de uma vez em «manuais».")
        by_hand.add(name)
        manual.append({"nome": name, "data": _day(entry["data"], where), "motivo": _text(entry["motivo"], "motivo", where)})
    return {"medida": measure, "limiar": threshold, "comparacao": comparison, "casos": cases, "manuais": manual}


def _day(value: Any, where: str) -> str:
    try:
        if not isinstance(value, str) or not _DATE.fullmatch(value):
            raise ValueError
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise SelectionError(f"{where}: «data» precisa ser uma data que existe, no formato AAAA-MM-DD.") from None


def _no_repeated_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise SelectionError(f"Regra com a chave «{key[:100]}» repetida no mesmo objeto: declare uma vez só.")
        obj[key] = value
    return obj


def _refuse_constant(text: str) -> Any:
    raise SelectionError(f"Regra com {text}: os números precisam ser finitos. Caso sem a medida usa «sem_valor» com o "
                         "motivo.")


def _path(path: str | Path) -> Path:
    try:
        return Path(path).expanduser()
    except RuntimeError:  # «~nome» de usuário que não existe
        raise SelectionError(f"Pasta pessoal não encontrada no caminho {path}") from None


def load_rule(path: str | Path) -> dict[str, Any]:
    """Regra lida do arquivo e conferida (``validate``)."""
    p = _path(path)
    if p.is_symlink():
        raise SelectionError(f"A regra não pode ser um atalho (symlink): {p}")
    if not p.is_file():
        raise SelectionError(f"Regra não encontrada: {p}")
    if p.stat().st_size > MAX_BYTES:
        raise SelectionError(f"Regra maior que {MAX_BYTES // (1024 * 1024)} MB.")
    try:
        doc = json.loads(p.read_text(encoding="utf-8-sig"), object_pairs_hook=_no_repeated_keys,
                         parse_constant=_refuse_constant)
    except SelectionError:
        raise
    except (ValueError, RecursionError) as exc:  # JSON malformado, número gigante, aninhamento sem fim
        raise SelectionError(f"A regra não é um JSON legível ({type(exc).__name__}: {str(exc)[:200]}).") from None
    return validate(doc)


# --------------------------------------------------------------------------- #
# Aplicação da regra
# --------------------------------------------------------------------------- #

def rule_sha256(rule: dict[str, Any]) -> str:
    canonical = json.dumps(rule, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def evaluate(rule: dict[str, Any]) -> dict[str, Any]:
    """Documento da seleção para o manifesto. ``rule``: já conferida por ``validate`` ou ``load_rule``."""
    test, sign = COMPARISONS[rule["comparacao"]]
    threshold = rule["limiar"]
    manual = {m["nome"]: m for m in rule["manuais"]}
    rows: list[dict[str, Any]] = []
    for case in rule["casos"]:
        value = case.get("valor")
        by_hand = manual.get(case["nome"])
        if by_hand is not None:
            state = BY_HAND
        elif value is None:
            state = NO_VALUE
        else:
            state = BY_RULE if test(value, threshold) else NOT_SELECTED
        rows.append({"nome": case["nome"], "valor": value, "igual_ao_limiar": None if value is None else value == threshold,
                     "situacao": state, "selecionado": state in (BY_RULE, BY_HAND),
                     "motivo_sem_valor": case.get("sem_valor"),
                     "data_inclusao": by_hand["data"] if by_hand else None,
                     "motivo_inclusao": by_hand["motivo"] if by_hand else None})
    ties_enter = rule["comparacao"].endswith("_ou_igual")
    return {
        "formato": FORMAT, "versao": VERSION, "medida": dict(rule["medida"]), "limiar": threshold,
        "comparacao": rule["comparacao"],
        "regra": f"{rule['medida']['nome']} {sign} {threshold} {rule['medida']['unidade']}",
        "valor_igual_ao_limiar": "selecionado" if ties_enter else "não selecionado",
        "regra_sha256": rule_sha256(rule),
        "contagem": {"casos": len(rows), **{state: sum(r["situacao"] == state for r in rows)
                                            for state in (BY_RULE, BY_HAND, NOT_SELECTED, NO_VALUE)}},
        "selecionados": [r["nome"] for r in rows if r["selecionado"]],
        "casos": rows, "manuais": [dict(m) for m in rule["manuais"]],
    }


def table_csv(selection: dict[str, Any]) -> str:
    """A tabela pronta: uma linha por caso, na ordem da regra, com a medida, o limiar e a situação."""
    def yes_no(value: bool | None) -> str:
        return "" if value is None else "sim" if value else "não"

    measure = selection["medida"]
    rows = [{"caso": r["nome"], "medida": measure["nome"], "definicao": measure["definicao"], "valor": r["valor"],
             "unidade": measure["unidade"], "comparacao": selection["comparacao"], "limiar": selection["limiar"],
             "igual_ao_limiar": yes_no(r["igual_ao_limiar"]), "situacao": r["situacao"],
             "selecionado": yes_no(r["selecionado"]), "motivo_sem_valor": r["motivo_sem_valor"],
             "data_inclusao": r["data_inclusao"], "motivo_inclusao": r["motivo_inclusao"]} for r in selection["casos"]]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(TABLE_COLUMNS), lineterminator="\n")
    write_spreadsheet_header(writer)
    writer.writerows(spreadsheet_rows(rows))
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# Conferência: todo selecionado aparece na tabela de saída
# --------------------------------------------------------------------------- #

def missing(selected: Iterable[str], present: Iterable[Any]) -> list[str]:
    """Selecionados que não estão entre os nomes da tabela, na ordem da regra. O nome tem de ser o mesmo; só o prefixo
    ``'`` que o PolyCalc põe em texto com cara de fórmula é aceito."""
    names = {str(v).strip() for v in present if v is not None}
    return [name for name in selected if name not in names and str(spreadsheet_text(name)) not in names]


def table_names(path: str | Path, column: str) -> list[str]:
    """Valores da coluna ``column`` de uma tabela CSV (separador vírgula ou ponto e vírgula)."""
    p = _path(path)
    if not p.is_file():
        raise SelectionError(f"Tabela não encontrada: {p}")
    if p.stat().st_size > MAX_TABLE_BYTES:
        raise SelectionError(f"Tabela maior que {MAX_TABLE_BYTES // (1024 * 1024)} MB: {p}")
    try:
        with p.open(encoding="utf-8-sig", newline="") as fh:
            header: list[str] = []
            for delimiter in (",", ";"):
                fh.seek(0)
                reader = csv.reader(fh, delimiter=delimiter)
                header = [h.strip() for h in next(reader, [])]
                if column in header:
                    break
            if header.count(column) != 1:
                found = "aparece mais de uma vez" if column in header else "não existe"
                raise SelectionError(f"A coluna «{column}» {found} em {p.name} (colunas: {', '.join(header)[:300]}).")
            at = header.index(column)
            return [row[at] for row in reader if len(row) > at]
    except (UnicodeDecodeError, csv.Error) as exc:
        raise SelectionError(f"Tabela CSV ilegível ({p.name}): {exc}") from None
