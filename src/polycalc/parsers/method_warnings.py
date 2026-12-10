"""Avisos do programa que mudam o método pedido (método efetivo ≠ pedido).

O ORCA às vezes troca ou desliga sozinho uma aproximação ou opção da entrada e só avisa num bloco ``WARNING`` da
saída. Quem compara cálculos pela entrada acharia que rodou o que pediu. ``extract_classified`` separa esses avisos
em dois grupos, como o programa escreveu (só a seta ``===> :`` vira um travessão):

- **mudança efetiva** (``method_warnings``, ``effective_method_differs = True``): avisos em que o programa de fato
  trocou ou desligou algo pedido na entrada;
- **informativos** (``method_warnings_info``): avisos **condicionais** ("parâmetros dados à mão são ignorados",
  "if given", e afins) cuja palavra-chave citada não aparece na entrada. Ficam no registro sem selo e sem entrar na
  proveniência como "≠ pedido".

Um bloco é a linha que começa com ``WARNING`` e as linhas seguintes até a primeira em branco (no máximo
``BLOCK_LINES``). Entra quando o texto diz que algo foi desligado, trocado, ignorado ou não está disponível
(``CHANGE``). Antes da busca saem as frases de rotina sem efeito no método (``ROUTINE``: desligar ``AutoStart`` ou
``AutoTRAH``, que são algoritmos de convergência, e "pode ser ignorado"); o bloco só conta como mudança se ainda
sobrar uma mudança efetiva. Leitura linha a linha, com teto de blocos, de linhas ecoadas e de tamanho: uma saída
hostil não faz a leitura crescer além do tamanho do arquivo.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from .common import ParseResult
from .execution import MAX_TEXT, clean_text

BLOCK_LINES = 4
MAX_WARNINGS = 20
MAX_INPUT_LINES = 500
WARNING_PREFIX = "Método efetivo ≠ pedido:"
_ADMISSION_PREFIX = "Admissão:"

_START = re.compile(r"^[ \t]*WARNING\b")
_ECHO = re.compile(r"^[ \t]*\|[ \t]*\d{1,6}>[ \t]?(.*)$")
CHANGE = re.compile(
    r"switch(?:ing|ed)?[ \t]+(?:off|to)\b|turn(?:ing|ed)?[ \t]+off|disabl(?:e|ed|ing)\b|ignor(?:e|ed|ing)\b|replac(?:e|ed|ing)\b"
    r"|instead\b|chang(?:e|ed|ing)[ \t]+to\b|reset[ \t]+to\b|not[ \t]+available|not[ \t]+supported|cannot[ \t]+be[ \t]+used"
    r"|will[ \t]+not[ \t]+be[ \t]+used|no[ \t]+longer",
    re.IGNORECASE,
)
ROUTINE = re.compile(
    r"switch(?:ing|ed)?[ \t]+off[ \t]+(?:AutoStart|AutoTRAH)\b"
    r"|switch(?:ing|ed)?[ \t]+(?:AutoStart|AutoTRAH)[ \t]+off\b"
    r"|can[ \t]+(?:safely[ \t]+)?be[ \t]+(?:safely[ \t]+)?ignored\b",
    re.IGNORECASE,
)
CONDITIONAL = re.compile(
    r"\b(?:manually|user)[ \t-]+(?:given|specified|set|provided|defined|supplied)\b"
    r"|\bif[ \t]+(?:manually[ \t]+)?(?:given|specified|set|requested|present|provided|supplied)\b"
    r"|\bwhenever[ \t]+(?:given|specified|set|requested)\b",
    re.IGNORECASE,
)
# Sem ``[ \t]*`` no começo: espaço antes de um literal obrigatório faz a busca voltar atrás em tempo quadrático numa
# sequência longa de espaços (saída hostil). O espaço que sobra antes do " — " some no ``clean_text``.
ARROW = re.compile(r"={1,16}>[ \t]*:?[ \t]*")   # o "===> :" do ORCA entre a causa e o efeito vira " — "
_CLAUSE_SPLIT = re.compile(r"—|;|\.[ \t]+")
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,40}")
_QUOTED = re.compile(r'"[^"\n]{0,400}"' + "|" + r"'[^'\n]{0,400}'")
_COORD_ONE_LINE = re.compile(r"^\*[ \t]*(?:xyzfile|gzmtfile|pdbfile)\b", re.IGNORECASE)
_COORD_BLOCK = re.compile(r"^\*[ \t]*(?:xyz|int|gzmt|internal)\b", re.IGNORECASE)

# Palavras comuns em frases de aviso em inglês que nunca são palavras-chave da entrada.
_STOPWORDS = frozenset({
    "warning", "note", "any", "all", "the", "an", "this", "that", "these", "those", "such",
    "custom", "explicit", "manual", "manually", "user", "given", "specified", "set", "requested",
    "present", "provided", "supplied", "defined", "scaling", "parameter", "parameters", "setting",
    "settings", "option", "options", "value", "values", "keyword", "keywords", "input", "line",
    "lines", "block", "blocks", "method", "functional", "variant", "is", "are", "was", "were",
    "be", "been", "being", "will", "would", "can", "could", "may", "might", "shall", "should",
    "must", "has", "have", "had", "do", "does", "did", "not", "no", "longer", "for", "of", "in",
    "on", "to", "from", "by", "with", "without", "as", "at", "and", "or", "but", "it", "its",
    "they", "them", "their", "your", "here", "now", "only", "also", "still", "then", "because",
    "since", "due", "extra", "additional", "further", "other", "certain", "following", "above",
    "below", "safely", "off", "if", "when", "whenever",
})


def extract_input_lines(text: str) -> list[str]:
    """Linhas da entrada ecoadas no início da saída do ORCA (``|  1> ...``), com teto fixo."""

    lines: list[str] = []
    for line in text.splitlines():
        if "|" not in line[:16]:
            continue
        m = _ECHO.match(line[:400])
        if not m:
            continue
        content = m.group(1).rstrip()
        if "END OF INPUT" in content.upper():
            break
        lines.append(content)
        if len(lines) >= MAX_INPUT_LINES:
            break
    return lines


def _input_tokens(input_lines: Sequence[str] | None) -> set[str]:
    """Identificadores ativos da entrada (sem comentários, literais entre aspas nem blocos de geometria)."""

    if not input_lines:
        return set()
    tokens: set[str] = set()
    in_coords = False
    for raw in input_lines[:MAX_INPUT_LINES]:
        if not isinstance(raw, str):
            continue
        line = raw[:400].split("#", 1)[0].strip()
        if not line:
            continue
        if "END OF INPUT" in line.upper():
            break
        if in_coords:
            if line == "*":
                in_coords = False
            continue
        if _COORD_ONE_LINE.match(line):
            continue
        if _COORD_BLOCK.match(line):
            in_coords = True
            continue
        cleaned = _QUOTED.sub(" ", line)
        for tok in _TOKEN.findall(cleaned):
            tokens.add(tok.lower())
    return tokens


def _cited_keywords(clause: str) -> set[str]:
    """Palavras-chave citadas numa cláusula condicional (ex.: ``DFX``, ``HFX``, ``RangeSep``)."""

    body = CHANGE.sub(" ", CONDITIONAL.sub(" ", clause))
    return {tok.lower() for tok in _TOKEN.findall(body) if tok.lower() not in _STOPWORDS}


def _matches_input(cited: set[str], input_tokens: set[str]) -> bool:
    """Confere se alguma palavra-chave citada aparece na entrada (exata, ou parte de diretiva com ≥ 3 letras)."""

    if not cited or not input_tokens:
        return False
    for kw in cited:
        if kw in input_tokens:
            return True
        if len(kw) >= 3 and any(kw in tok for tok in input_tokens):
            return True
    return False


def classify_warning(warning: str, input_tokens: set[str]) -> str:
    """Classifica um bloco de aviso em ``"change"`` (muda o pedido), ``"info"`` (condicional inativo) ou ``"ignore"``."""

    text = ARROW.sub(" — ", warning) if "=>" in warning else warning
    unmet_conditional = False
    for part in _CLAUSE_SPLIT.split(text):
        stripped = ROUTINE.sub(" ", part)
        if not CHANGE.search(stripped):
            continue
        if not CONDITIONAL.search(stripped):
            return "change"
        if _matches_input(_cited_keywords(stripped), input_tokens):
            return "change"
        unmet_conditional = True
    return "info" if unmet_conditional else "ignore"


def extract_classified(
    text: str,
    input_lines: Sequence[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Separa avisos em ``(changes, notes)``, cada um numa linha só (sem controle, até 200 caracteres)."""

    lines_in = extract_input_lines(text) if input_lines is None else input_lines
    input_tokens = _input_tokens(lines_in)
    changes: list[str] = []
    notes: list[str] = []
    block: list[str] | None = None

    def close() -> None:
        if not block:
            return
        joined = " ".join(line.strip() for line in block)
        normalized = ARROW.sub(" — ", joined) if "=>" in joined else joined
        kind = classify_warning(normalized, input_tokens)
        if kind == "change" and len(changes) < MAX_WARNINGS:
            clean = clean_text(normalized)
            if clean and clean not in changes:
                changes.append(clean)
        elif kind == "info" and len(notes) < MAX_WARNINGS:
            clean = clean_text(normalized)
            if clean and clean not in notes:
                notes.append(clean)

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
        if len(changes) >= MAX_WARNINGS and len(notes) >= MAX_WARNINGS:
            return changes, notes
    close()
    return changes[:MAX_WARNINGS], notes[:MAX_WARNINGS]


def extract(text: str, input_lines: Sequence[str] | None = None) -> list[str]:
    """Avisos que mudam o pedido, cada um numa linha só (sem controle, até 200 caracteres), na ordem da saída."""

    return extract_classified(text, input_lines)[0]


def format_warning(warnings: Sequence[str]) -> str:
    """Frase de aviso da corrida para mudanças efetivas do método."""

    return (
        f"{WARNING_PREFIX} o programa avisou que trocou ou desligou algo da entrada (texto do ORCA, em inglês: "
        + "; ".join(warnings) + "). Confira antes de comparar com outro cálculo do mesmo protocolo."
    )


def add(result: ParseResult, text: str, input_lines: Sequence[str] | None = None) -> None:
    """Grava ``method_warnings``/``effective_method_differs`` para mudanças efetivas e ``method_warnings_info`` para
    avisos condicionais sem a palavra-chave na entrada."""

    changes, notes = extract_classified(text, input_lines)
    if notes:
        result.metadata["method_warnings_info"] = notes
    if not changes:
        return
    result.metadata["method_warnings"] = changes
    result.metadata["effective_method_differs"] = True
    result.warnings.append(format_warning(changes))


def _input_lines_from_metadata(metadata: Mapping[str, Any] | None) -> list[str]:
    if not isinstance(metadata, Mapping):
        return []
    lines: list[str] = []
    for key in ("input_echo", "keywords"):
        raw = metadata.get(key)
        if isinstance(raw, list):
            lines.extend(item for item in raw if isinstance(item, str))
    return lines


def reclassify(
    warnings: Sequence[Any] | None,
    input_lines: Sequence[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Reclassifica avisos já gravados em ``(effective, info)`` sem descartar nenhum aviso.

    Só sai de ``effective`` o que se prova inofensivo: o condicional cuja palavra-chave não está na entrada (``info``)
    ou a frase de rotina gravada por versões antigas (``ROUTINE``, se o texto não foi cortado). O aviso gravado tem no
    máximo ``MAX_TEXT`` caracteres; se o verbo da mudança ficou depois do corte, a classificação dá ``ignore`` e o
    aviso fica como efetivo, porque na leitura da saída completa ele já tinha sido contado como mudança.
    """

    input_tokens = _input_tokens(input_lines)
    effective: list[str] = []
    info: list[str] = []
    for item in warnings or []:
        if not isinstance(item, str) or not item.strip():
            continue
        kind = classify_warning(item, input_tokens)
        harmless = kind == "info" or (kind == "ignore" and len(item) < MAX_TEXT and ROUTINE.search(item) is not None)
        if harmless:
            if item not in info and len(info) < MAX_WARNINGS:
                info.append(item)
        elif item not in effective and len(effective) < MAX_WARNINGS:
            effective.append(item)
    return effective, info


def effective_warnings(metadata: Mapping[str, Any] | None) -> list[str]:
    """Avisos efetivos de uma corrida (recontados contra a entrada guardada nos metadados)."""

    if not isinstance(metadata, Mapping):
        return []
    raw = metadata.get("method_warnings")
    if not isinstance(raw, list) or not raw:
        return []
    return reclassify(raw, _input_lines_from_metadata(metadata))[0]


def info_warnings(metadata: Mapping[str, Any] | None) -> list[str]:
    """Avisos informativos de uma corrida (os já separados + condicionais reclassificados na leitura)."""

    if not isinstance(metadata, Mapping):
        return []
    merged: list[str] = []
    existing = metadata.get("method_warnings_info")
    if isinstance(existing, list):
        for item in existing:
            if isinstance(item, str) and item.strip() and item not in merged and len(merged) < MAX_WARNINGS:
                merged.append(item)
    raw = metadata.get("method_warnings")
    if isinstance(raw, list) and raw:
        _, moved = reclassify(raw, _input_lines_from_metadata(metadata))
        for item in moved:
            if item not in merged and len(merged) < MAX_WARNINGS:
                merged.append(item)
    return merged


def reclassify_record(
    metadata: Mapping[str, Any] | None,
    warnings: Sequence[Any] | None,
    status: str,
) -> tuple[bool, dict[str, Any], list[Any], str]:
    """Limpa selos falsos de uma corrida já gravada sem apagar o aviso (move para ``method_warnings_info``).

    Retorna ``(mudou, new_metadata, new_warnings, new_status)``. Idempotente.
    """

    meta = dict(metadata) if isinstance(metadata, Mapping) else {}
    warn_list = list(warnings) if isinstance(warnings, list) else []
    raw = meta.get("method_warnings")
    if not isinstance(raw, list) or not raw:
        return False, meta, warn_list, status

    effective, moved = reclassify(raw, _input_lines_from_metadata(meta))
    if not moved:
        return False, meta, warn_list, status

    merged_info: list[str] = []
    existing_info = meta.get("method_warnings_info")
    if isinstance(existing_info, list):
        for item in existing_info:
            if isinstance(item, str) and item.strip() and item not in merged_info and len(merged_info) < MAX_WARNINGS:
                merged_info.append(item)
    for item in moved:
        if item not in merged_info and len(merged_info) < MAX_WARNINGS:
            merged_info.append(item)
    meta["method_warnings_info"] = merged_info

    if effective:
        meta["method_warnings"] = effective
        meta["effective_method_differs"] = True
    else:
        meta.pop("method_warnings", None)
        meta["effective_method_differs"] = False

    new_warnings: list[Any] = []
    replaced = False
    for w in warn_list:
        if isinstance(w, str) and w.startswith(WARNING_PREFIX):
            if effective and not replaced:
                new_warnings.append(format_warning(effective))
                replaced = True
            continue
        new_warnings.append(w)

    new_status = status
    if status == "completed_with_warnings" and not any(
        isinstance(w, str) and not w.startswith(_ADMISSION_PREFIX) for w in new_warnings
    ):
        new_status = "completed"
    return True, meta, new_warnings, new_status
