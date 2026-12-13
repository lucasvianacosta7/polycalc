"""Ligar o veredito de uma análise de estabilidade do SCF ao cálculo-alvo por chaves automáticas, não pelo nome.

O nome da pasta ou do arquivo não prova que um teste de estabilidade (``STABPerform``) rodou para o mesmo cálculo
que o alvo (o cálculo de estados excitados, por exemplo): uma pasta renomeada, uma cópia ou um recomeço trocam o
nome sem trocar o conteúdo, e o contrário também acontece. Aqui o veredito da análise só se **liga** ao alvo quando
as três chaves batem, todas lidas do conteúdo dos arquivos:

1. **entrada**: o eco da entrada na saída da análise (``|  n> ...``) é a receita esperada (o ``.inp`` de quem pede),
   sem a geometria. Palavras-chave das linhas ``!`` como conjunto (a ordem não importa, maiúsculas e minúsculas
   também não); o resto da entrada (blocos ``%...``, a linha ``* xyz carga multiplicidade``) como sequência de
   palavras, sem diferença entre uma linha e várias, com ``=`` igual a um espaço. Comentários (``#`` até o fim da
   linha) não contam. Não contam também as coordenadas (``* xyz`` em linha, ``* xyzfile``: o nome do arquivo; o bloco
   ``%coords``, menos carga e multiplicidade) e os recursos da máquina, que não mudam a função de onda:
   ``PALn``, ``%pal`` e ``%maxcore`` (``IGNORED_KEYWORDS`` e ``IGNORED_BLOCKS``). Quem pede acrescenta outras
   palavras-chave ou blocos a ignorar (``ignore``);
2. **geometria**: a última geometria da saída da análise e a do alvo, pelo conteúdo (``geometry_match.compare``:
   mesmos átomos na mesma ordem e desvio máximo dentro de ``tol_A``, nunca abaixo do arredondamento impresso), com
   o hash das duas para rastrear;
3. **versão**: a versão do ORCA que cada saída imprime (``execution.program_version``) é a mesma.

Chave que falta (saída sem eco, sem geometria, sem versão, geometria impressa com poucas casas) ou que não bate
deixa o veredito **não ligado**, com o motivo e onde está, como ``arquivo:linha`` (linhas contadas como o editor).
Só lê: nada é gravado, movido ou apagado.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..parsers import execution
from ..parsers.common import EditorLines, read_text_with_lines
from ..parsers.orca import STAB_TITLE, extract_stability
from . import geometry_match as GM

MAX_OUT_BYTES = GM.MAX_OUT_BYTES
MAX_INPUT_BYTES = 5 * 1024 * 1024
MAX_SHOWN = 5   # palavras listadas numa diferença; o resto vira "e mais N"

LINKED, NOT_LINKED = "ligado", "não ligado"
MATCH, MISMATCH, MISSING = "bate", "não bate", "falta"
KEY_INPUT, KEY_GEOMETRY, KEY_VERSION = "entrada", "geometria", "versão"

# recursos da máquina: não mudam a função de onda
IGNORED_KEYWORDS = re.compile(r"PAL\d{0,4}", re.IGNORECASE)
IGNORED_BLOCKS = ("pal", "maxcore")
_SINGLE_LINE_BLOCKS = ("maxcore",)    # ``%maxcore N`` não tem ``end``

_ECHO = re.compile(r"^\|[ \t]*\d+>[ \t]?(.*)$", re.MULTILINE)   # a mesma linha de ``orca.extract_input_echo``
_GEOMETRY_HEADER = re.compile(r"^\*\s*(xyz|int|gzmt|internal|xyzfile|gzmtfile|pdbfile)\s+(-?\d{1,4})\s+(\d{1,4})\b",
                              re.IGNORECASE)
_INLINE_GEOMETRY = ("xyz", "int", "gzmt", "internal")
_END_OF_INPUT = re.compile(r"\*{2,}[ \t]*END OF INPUT[ \t]*\*{2,}", re.IGNORECASE)
_ORCA_GEOMETRY_TITLE = re.compile(r"^[ \t]*CARTESIAN COORDINATES \((?:ANGSTROEM|A\.U\.)\)[ \t]*$", re.MULTILINE)


class StabilityLinkError(ValueError):
    """Entrada inválida (arquivo ilegível ou grande demais, receita vazia, tolerância fora da faixa)."""


@dataclass(frozen=True)
class Recipe:
    """Uma entrada do ORCA reduzida ao que a comparação usa: palavras-chave (com a linha da 1ª vez) e as palavras do
    resto da entrada, cada uma com a sua linha."""

    keywords: dict[str, int]
    words: tuple[tuple[str, int], ...]
    geometry_words: int = 0     # quantas de ``words`` vêm da linha ``* xyz carga multiplicidade`` ou do ``%coords``

    @property
    def empty(self) -> bool:
        """Sem palavra-chave nem bloco: só geometria (ou nada)."""
        return not self.keywords and len(self.words) == self.geometry_words


def _ignored(ignore: tuple[str, ...]) -> tuple[set[str], set[str]]:
    """(palavras-chave, blocos) a ignorar além dos recursos da máquina; ``%nome`` é bloco, o resto palavra-chave."""
    words = {w.strip().upper() for w in ignore if w.strip() and not w.strip().startswith("%")}
    blocks = {w.strip()[1:].lower() for w in ignore if w.strip().startswith("%") and len(w.strip()) > 1}
    return words, blocks | set(IGNORED_BLOCKS)


def parse_input(lines: list[tuple[str, int]], ignore: tuple[str, ...] = ()) -> Recipe:
    """``lines``: (texto, linha) de uma entrada do ORCA ou do eco dela. Tira comentários, geometria e o que se ignora."""
    extra_words, blocks = _ignored(ignore)
    keywords: dict[str, int] = {}
    words: list[tuple[str, int]] = []
    geometry_words = 0
    skip: str | None = None        # "coords": linhas de átomos até o ``*``; "bloco": até ``end``; "%coords": aninhado
    depth = 0
    for raw, line in lines:
        text = raw.split("#", 1)[0].strip()
        if not text:
            continue
        tokens = text.replace("=", " ").split()
        if not tokens:          # linha só com ``=``
            continue
        low = [t.lower() for t in tokens]
        if skip == "coords":
            if text == "*":
                skip = None
            continue
        if skip == "bloco":
            if low[-1] == "end":
                skip = None
            continue
        if skip == "%coords":
            if low[0] in ("charge", "mult"):          # carga e multiplicidade contam; as coordenadas não
                words.extend((t, line) for t in low[:2])
                geometry_words += len(low[:2])
            elif low[0] in ("coords", "pardef") and low[-1] != "end":
                depth += 1
            elif low == ["end"]:
                depth -= 1
                skip = None if depth == 0 else skip
            continue
        if text.startswith("!"):
            for token in text[1:].split():
                up = token.upper()
                if not IGNORED_KEYWORDS.fullmatch(up) and up not in extra_words:
                    keywords.setdefault(up, line)
            continue
        geometry = _GEOMETRY_HEADER.match(text)
        if geometry:
            words.extend((w, line) for w in ("*", geometry.group(2), geometry.group(3)))
            geometry_words += 3
            if geometry.group(1).lower() in _INLINE_GEOMETRY:
                skip = "coords"
            continue
        if low[0].startswith("%"):
            name = low[0][1:]
            if name == "coords":
                words.append(("%coords", line))
                geometry_words += 1
                skip, depth = "%coords", 1
                continue
            if name in blocks:
                if name not in _SINGLE_LINE_BLOCKS and low[-1] != "end":
                    skip = "bloco"
                continue
        words.extend((t, line) for t in low)
    return Recipe(keywords, tuple(words), geometry_words)


def echo_lines(text: str, lines: EditorLines | None = None) -> list[tuple[str, int]]:
    """(linha da entrada, linha do editor na saída) de cada linha do eco da entrada, até a ``****END OF INPUT****``
    que o ORCA ecoa com o mesmo prefixo ``| nn>`` (ela não é da entrada)."""
    found: list[tuple[str, int]] = []
    breaks, last = 0, 0
    for m in _ECHO.finditer(text):
        if _END_OF_INPUT.fullmatch(m.group(1).strip()):
            break
        breaks += text.count("\n", last, m.start())   # conta aos poucos: o eco pode ser longo
        last = m.start()
        found.append((m.group(1), lines.line_after(breaks) if lines is not None else breaks + 1))
    return found


def file_lines(text: str, lines: EditorLines | None = None) -> list[tuple[str, int]]:
    """(texto, linha do editor) de cada linha de ``text`` (a receita)."""
    return [(raw, lines.line_after(n) if lines is not None else n + 1) for n, raw in enumerate(text.split("\n"))]


def _rest_of_line(words: tuple[tuple[str, int], ...], k: int) -> tuple[str, int | None]:
    """As palavras de ``words`` a partir da ``k``-ésima que ficam na mesma linha, e a linha; ("nada", última linha)
    quando a lista acabou antes."""
    if k >= len(words):
        return "nada", words[-1][1] if words else None
    line = words[k][1]
    return " ".join(w for w, n in words[k:k + MAX_SHOWN * 4] if n == line), line


def _listed(items: list[str]) -> str:
    shown = ", ".join(items[:MAX_SHOWN])
    return shown + (f" e mais {len(items) - MAX_SHOWN}" if len(items) > MAX_SHOWN else "")


def compare_input(out: Recipe, out_file: str, expected: Recipe, expected_file: str) -> dict[str, Any]:
    """Linha da chave ``entrada``: o eco (``out``) contra a receita (``expected``)."""
    row: dict[str, Any] = {"chave": KEY_INPUT, "resultado": MATCH, "motivo": None, "em": None}
    if out.empty:
        return {**row, "resultado": MISSING, "motivo": "a saída da análise não traz o eco da entrada",
                "em": out_file}
    reasons: list[str] = []
    where: list[str] = []
    only_out = sorted(set(out.keywords) - set(expected.keywords))
    only_exp = sorted(set(expected.keywords) - set(out.keywords))
    if only_out:
        reasons.append(f"palavras-chave só na saída: {_listed(only_out)}")
        where.append(f"{out_file}:{out.keywords[only_out[0]]}")
    if only_exp:
        reasons.append(f"palavras-chave só na receita: {_listed(only_exp)}")
        where.append(f"{expected_file}:{expected.keywords[only_exp[0]]}")
    a, b = [w for w, _ in out.words], [w for w, _ in expected.words]
    if a != b:   # a 1ª diferença basta (as seguintes costumam ser consequência dela); busca linear, sem teto
        k = next((n for n, (u, v) in enumerate(zip(a, b)) if u != v), min(len(a), len(b)))
        saida, out_line = _rest_of_line(out.words, k)
        receita, exp_line = _rest_of_line(expected.words, k)
        reasons.append(f"blocos diferentes: «{saida[:80]}» na saída, «{receita[:80]}» na receita")
        where += [f"{out_file}:{out_line}" if out_line else out_file,
                  f"{expected_file}:{exp_line}" if exp_line else expected_file]
    if reasons:
        return {**row, "resultado": MISMATCH, "motivo": "; ".join(reasons), "em": ", ".join(where)}
    return row


def _title_line(text: str, pattern: re.Pattern, lines: EditorLines | None, last: bool = True) -> int | None:
    found = list(pattern.finditer(text))
    if not found:
        return None
    pos = found[-1 if last else 0].start()
    return lines.line(text, pos) if lines is not None else text.count("\n", 0, pos) + 1


@dataclass(frozen=True)
class _Output:
    file: str
    text: str
    lines: EditorLines | None

    def cite(self, line: int | None) -> str:
        return self.file if line is None else f"{self.file}:{line}"


def compare_geometry(stab: _Output, target: _Output, tol_A: float) -> dict[str, Any]:
    """Linha da chave ``geometria``: última geometria de cada saída, pelo conteúdo."""
    row: dict[str, Any] = {"chave": KEY_GEOMETRY, "resultado": MATCH, "motivo": None, "em": None,
                           "hash_estabilidade": None, "hash_alvo": None}
    ga, gb = GM.parse_orca(stab.text), GM.parse_orca(target.text)
    la, lb = (_title_line(o.text, _ORCA_GEOMETRY_TITLE, o.lines) for o in (stab, target))
    if ga is None or gb is None:
        o, line = (stab, la) if ga is None else (target, lb)
        return {**row, "resultado": MISSING, "motivo": f"{o.file}: sem CARTESIAN COORDINATES legíveis",
                "em": o.cite(line)}
    cmp = GM.compare(ga, gb, tol_A)
    row.update(hash_estabilidade=ga.sha256, hash_alvo=gb.sha256, em=f"{stab.cite(la)}, {target.cite(lb)}")
    if cmp["match"]:
        return row
    if cmp["coarse"]:
        return {**row, "resultado": MISSING, "motivo": f"geometria impressa com poucas casas (arredondamento "
                                                       f"{cmp['rounding_A']:.1e} Å): não dá para decidir"}
    if not cmp["same_atoms"]:
        return {**row, "resultado": MISMATCH, "motivo": "átomos diferentes ou em outra ordem (outra molécula)"}
    return {**row, "resultado": MISMATCH, "motivo": f"desvio máximo {cmp['max_deviation_A']:.2e} Å > "
                                                    f"{cmp['tolerance_A']:.1e} Å"}


_VERSION = execution.VERSION_PATTERNS["ORCA"]


def compare_version(stab: _Output, target: _Output) -> dict[str, Any]:
    """Linha da chave ``versão``: a versão do ORCA impressa em cada saída."""
    row: dict[str, Any] = {"chave": KEY_VERSION, "resultado": MATCH, "motivo": None, "em": None,
                           "versao_estabilidade": None, "versao_alvo": None}
    found = []
    for o in (stab, target):
        version = execution.program_version("ORCA", o.text)
        line = _title_line(o.text, _VERSION, o.lines, last=False)
        if version is None:
            return {**row, "resultado": MISSING, "motivo": f"{o.file}: a saída não imprime a versão do ORCA",
                    "em": o.file}
        found.append((version, o.cite(line)))
    (va, ca), (vb, cb) = found
    row.update(versao_estabilidade=va, versao_alvo=vb, em=f"{ca}, {cb}")
    if va != vb:
        return {**row, "resultado": MISMATCH, "motivo": f"versão do ORCA diferente ({va} × {vb})"}
    return row


def _read(path: Path, limit: int, what: str) -> tuple[str, EditorLines]:
    if path.is_symlink():
        raise StabilityLinkError(f"{what} é um atalho (symlink): {path.name}. Aponte para o arquivo de verdade.")
    if not path.is_file():
        raise StabilityLinkError(f"{what} não encontrado: {path}")
    if path.stat().st_size > limit:
        raise StabilityLinkError(f"{what} maior que {limit // (1024 * 1024)} MB: {path.name}")
    try:
        return read_text_with_lines(path)
    except OSError as exc:
        raise StabilityLinkError(f"{what} ilegível: {path.name} ({exc.strerror or exc})") from None


def link(stability: str | Path, target: str | Path, recipe: str | Path, tol_A: float | None = None,
         ignore: tuple[str, ...] = ()) -> dict[str, Any]:
    """Liga (ou não) o veredito da análise de estabilidade em ``stability`` ao cálculo ``target``, com a receita
    ``recipe`` (a entrada esperada da análise). ``tol_A``: tolerância da geometria (padrão a do
    ``casar-geometria``). ``ligado`` True só com as três chaves em ``bate`` e um veredito lido."""
    try:
        tol = GM.check_tolerance(GM.DEFAULT_TOLERANCE_A if tol_A is None else tol_A)
    except GM.GeometryMatchError as exc:
        raise StabilityLinkError(str(exc)) from None
    paths = [Path(p).expanduser() for p in (stability, target, recipe)]
    stab_text, stab_lines = _read(paths[0], MAX_OUT_BYTES, "Saída da análise de estabilidade")
    target_text, target_lines = _read(paths[1], MAX_OUT_BYTES, "Saída do alvo")
    recipe_text, recipe_lines = _read(paths[2], MAX_INPUT_BYTES, "Receita")
    expected = parse_input(file_lines(recipe_text, recipe_lines), ignore)
    if expected.empty:
        raise StabilityLinkError(f"A receita {paths[2].name} não tem palavras-chave nem blocos (só geometria ou "
                                 "comentários): não há o que comparar.")
    stab = _Output(str(paths[0]), stab_text, stab_lines)
    alvo = _Output(str(paths[1]), target_text, target_lines)
    titles = [stab_lines.line(stab_text, m.start()) for m in STAB_TITLE.finditer(stab_text)]
    record = extract_stability(stab_text)
    verdicts = [a["verdict"] for a in (record or {}).get("analyses", [])]
    keys = [compare_input(parse_input(echo_lines(stab_text, stab_lines), ignore), stab.file, expected,
                          str(paths[2])),
            compare_geometry(stab, alvo, tol), compare_version(stab, alvo)]
    reasons = [f"{k['chave']} {k['resultado']}: {k['motivo']}" for k in keys if k["resultado"] != MATCH]
    if not titles:
        reasons.insert(0, "a saída não traz a análise de estabilidade (STABPerform só na entrada não conta)")
    elif not verdicts or verdicts[-1] is None:
        reasons.insert(0, "a análise de estabilidade não traz o veredito (interrompida?)")
    linked = not reasons
    return {"estabilidade": stab.file, "alvo": alvo.file, "receita": str(paths[2]), "tol_A": tol,
            "ignorar": sorted(set(ignore)),
            "analises": [{"veredito": v, "em": stab.cite(line)} for v, line in zip(verdicts, titles)],
            "reiniciou": bool(record and record.get("restarted")),
            "veredito": verdicts[-1] if verdicts else None,
            "veredito_ligado": verdicts[-1] if linked else None, "chaves": keys, "ligado": linked,
            "estado": LINKED if linked else NOT_LINKED, "motivo": "; ".join(reasons) or None,
            "nao_bate": any(k["resultado"] == MISMATCH for k in keys)}
