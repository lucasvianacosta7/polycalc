"""Lista de conteúdo do material suplementar (SI) gerada dos títulos e legendas, com checagem das referências cruzadas.

``build(si, principais)`` lê a SI e, se houver, o texto principal (``documento.read``: Markdown, LaTeX ou .docx) e
devolve a lista (títulos de seção na ordem, com as legendas de tabela e figura debaixo) e os problemas:

- **numeração** das legendas S de cada tipo: número repetido, fora de ordem ou faltando na sequência (S1, S2, S4);
- **referência sem alvo**: "Table S9", "Figuras S2–S4" ou ``\\ref{rótulo}`` (LaTeX) que não acha legenda na SI nem
  ``\\label`` em nenhum dos arquivos;
- **nunca citada** (só com o texto principal): legenda da SI que o texto principal não cita;
- **última citada = última legenda** (só com o texto principal): para tabelas e figuras, o maior número S citado no
  texto principal tem de ser o da última legenda da SI.

Citações aceitas: "Table S3", "Tables S2 and S5", "Tabelas S2–S4" (intervalo), "Fig. S1", "Figuras S1, S2 e S3" (cada
número da lista com o seu S, para "Table S1, 25 amostras" não virar citação da S25); no
LaTeX também ``\\ref``/``\\cref``/``\\autoref`` com o ``\\label`` da legenda (a legenda do LaTeX ganha o número S pela
ordem, por tipo). Só citações com o prefixo S contam; legenda sem número S entra na lista e fica fora das checagens.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import documento as D

KIND_LABEL = {"tabela": "Tabela", "figura": "Figura"}
TEX_WORD = {"tabela": "Table", "figura": "Figure"}
MAX_RANGE = 200      # "S1–S9999" não vira 9999 citações: acima disso, só as duas pontas

_CITE_WORD = r"(?P<word>Tables?|Tabelas?|Tabs?\.|Figures?|Figuras?|Figs?\.)"
_CITE_SEP = r"(?:,|;|&|\band\b|\be\b|\bto\b|\ba\b|\u2013|\u2014|-)"
_GAP = r"[\s\xa0~]*"      # "Table~S1" no LaTeX, espaço não separável do Word
_S = r"(?-i:S)\d{1,4}(?!\d)"  # o S maiúsculo: "Figures1" não é "Figure S1"
CITE_RE = re.compile(r"(?<!\w)" + _CITE_WORD + _GAP + r"(?P<list>" + _S + r"(?:" + _GAP + _CITE_SEP + _GAP + _S
                     + r")*)", re.I)
_LIST_TOKEN = re.compile(r"S?(\d{1,4})|(\u2013|\u2014|-|\bto\b|\ba\b)", re.I)
TEX_REF = re.compile(r"\\(?:ref|autoref|cref|Cref|vref|Vref)\*?\s*\{([^{}]{1,300})\}")
TEX_LABEL = re.compile(r"\\label\s*\{([^{}]{1,200})\}")
_TEX_COMMENT = re.compile(r"(?<!\\)%.*$")


@dataclass(frozen=True)
class Caption:
    kind: str | None       # "tabela" ou "figura"
    number: int | None     # o n de "S<n>"; None sem prefixo S
    text: str              # como vai para a lista
    where: str
    label: str | None = None


@dataclass(frozen=True)
class Citation:
    kind: str
    number: int
    source: str            # nome do arquivo
    where: str


def _kind(word: str) -> str:
    word = word.lower()
    return "figura" if word.startswith("fig") else "tabela"


def _numbers(text: str) -> list[int]:
    out: list[int] = []
    pending_range = False
    for m in _LIST_TOKEN.finditer(text):
        if m.group(2):
            pending_range = bool(out)
            continue
        n = int(m.group(1))
        if pending_range and out and 0 < n - out[-1] <= MAX_RANGE:
            out += list(range(out[-1] + 1, n + 1))
        else:
            out.append(n)
        pending_range = False
    return out


def _label(kind: str, number: int) -> str:
    return f"{KIND_LABEL[kind]} S{number}"


def captions(doc: D.Document) -> list[Caption]:
    out: list[Caption] = []
    count = {"tabela": 0, "figura": 0}
    for b in doc.blocks:
        if b.kind != "legenda":
            continue
        text = " ".join(b.text.split())
        if doc.fmt == "tex":
            if b.env in count:
                count[b.env] += 1
                out.append(Caption(b.env, count[b.env], f"{TEX_WORD[b.env]} S{count[b.env]}. {text}", b.where,
                                   b.label))
            else:
                out.append(Caption(None, None, text, b.where, b.label))
            continue
        parts = D.caption_parts(text, loose=True)
        if parts and parts[1].startswith("S"):
            out.append(Caption(parts[0], int(parts[1][1:]), text, b.where))
        else:
            out.append(Caption(parts[0] if parts else None, None, text, b.where))
    return out


def _cited_text(doc: D.Document, b: D.Block) -> str | None:
    """O que de um bloco conta como citação: texto e títulos; da legenda (fora do LaTeX), só o título, sem o rótulo
    dela mesma; comentários não contam."""
    if b.kind == "comentario":
        return None
    if b.kind == "legenda" and doc.fmt != "tex":
        parts = D.caption_parts(b.text, loose=True)
        return parts[2] if parts else b.text
    if doc.fmt == "tex" and b.kind != "texto":
        return None          # no LaTeX, título e legenda já estão nas linhas de texto
    return b.text


def citations(doc: D.Document, by_label: dict[str, Caption]) -> tuple[list[Citation], list[tuple[str, str]]]:
    """Citações S do documento e os ``\\ref`` cujo rótulo não é de legenda da SI (``(rótulo, lugar)``)."""
    found: list[Citation] = []
    other_refs: list[tuple[str, str]] = []
    for b in doc.blocks:
        text = _cited_text(doc, b)
        if not text:
            continue
        for m in CITE_RE.finditer(text):
            found += [Citation(_kind(m.group("word")), n, doc.path.name, b.where) for n in _numbers(m.group("list"))]
        if doc.fmt == "tex":
            for m in TEX_REF.finditer(text):
                for key in (k.strip() for k in m.group(1).split(",")):
                    cap = by_label.get(key)
                    if cap is not None and cap.kind and cap.number:
                        found.append(Citation(cap.kind, cap.number, doc.path.name, b.where))
                    elif key:
                        other_refs.append((key, f"{doc.path.name} {b.where}"))
    return found, other_refs


def _tex_labels(doc: D.Document) -> set[str]:
    if doc.fmt != "tex":
        return set()
    return {m.group(1).strip() for b in doc.raw_lines for m in TEX_LABEL.finditer(_TEX_COMMENT.sub("", b.text))}


def toc(doc: D.Document, caps: list[Caption]) -> list[tuple[int, str]]:
    """``(nível, texto)`` na ordem do documento: títulos no seu nível, legendas um nível abaixo do último título."""
    in_order = iter(caps)       # ``captions`` dá uma legenda por bloco "legenda", na ordem
    entries: list[tuple[int, str]] = []
    level = 0
    for b in doc.blocks:
        if b.kind == "titulo":
            level = max(1, b.level)
            entries.append((level, " ".join(b.text.split())))
        elif b.kind == "legenda":
            entries.append((level + 1, next(in_order).text))
    return entries


def _numbering(caps: list[Caption]) -> list[str]:
    problems: list[str] = []
    for kind in ("tabela", "figura"):
        seq = [c for c in caps if c.kind == kind and c.number is not None]
        seen: dict[int, Caption] = {}
        last = 0
        for c in seq:
            assert c.number is not None
            if c.number in seen:
                problems.append(f"Numeração: {_label(kind, c.number)} repetida ({seen[c.number].where} e {c.where}).")
                continue
            if c.number < last:
                problems.append(f"Numeração: {_label(kind, c.number)} ({c.where}) vem depois de "
                                f"{_label(kind, last)}.")
            seen[c.number] = c
            last = max(last, c.number)
        missing = [n for n in range(1, last + 1) if n not in seen]
        if missing:
            problems.append(f"Numeração: falta{'m' if len(missing) > 1 else ''} "
                            f"{', '.join(_label(kind, n) for n in missing[:20])}"
                            f"{' …' if len(missing) > 20 else ''} na sequência das legendas da SI.")
    return problems


def build(si: D.Document, main: list[D.Document] | None = None) -> dict[str, Any]:
    main = main or []
    caps = captions(si)
    by_label = {c.label: c for c in caps if c.label}
    targets = {(c.kind, c.number) for c in caps if c.kind and c.number is not None}
    problems = _numbering(caps)

    labels = set().union(*(_tex_labels(d) for d in [si, *main]))
    cites_si, refs_si = citations(si, by_label)
    cites_main: list[Citation] = []
    refs_main: list[tuple[str, str]] = []
    for doc in main:
        doc_cites, doc_refs = citations(doc, by_label)
        cites_main += doc_cites
        refs_main += doc_refs
    for cit in [*cites_si, *cites_main]:
        if (cit.kind, cit.number) not in targets:
            problems.append(f"Sem alvo: {cit.source} {cit.where} cita {_label(cit.kind, cit.number)}, que não tem "
                            "legenda na SI.")
    for key, where in [*refs_si, *refs_main]:
        if key not in labels:
            problems.append(f"Sem alvo: {where} usa \\ref{{{key}}}, sem \\label em nenhum dos arquivos.")

    last_cited: dict[str, int | None] = {}
    last_caption: dict[str, int | None] = {}
    if main:
        cited = {(c.kind, c.number) for c in cites_main}
        for cap in caps:
            if cap.kind and cap.number is not None and (cap.kind, cap.number) not in cited:
                problems.append(f"Nunca citada: {_label(cap.kind, cap.number)} ({cap.where} da SI) não aparece no texto "
                                "principal.")
        for kind in ("tabela", "figura"):
            numbered = [c.number for c in caps if c.kind == kind and c.number is not None]
            if not numbered:
                continue
            last_caption[kind] = numbered[-1]
            last_cited[kind] = max((c.number for c in cites_main if c.kind == kind), default=None)
            if last_cited[kind] != last_caption[kind]:
                cited_text = f"S{last_cited[kind]}" if last_cited[kind] is not None else "nenhuma"
                problems.append(f"Última {KIND_LABEL[kind].lower()} citada no texto principal: {cited_text}; última "
                                f"legenda de {KIND_LABEL[kind].lower()} da SI: S{last_caption[kind]}.")
    return {"toc": toc(si, caps), "captions": caps, "problems": problems,
            "n_citations": len(cites_si) + len(cites_main), "last_cited": last_cited, "last_caption": last_caption,
            "checked_main": bool(main)}


# --------------------------------------------------------------------------- #
# Saída: Markdown ou LaTeX (texto; nunca .docx)
# --------------------------------------------------------------------------- #

TITLE = "Conteúdo do material suplementar"
_TEX_SPECIAL = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&", "#": r"\#",
                "^": r"\^{}", "_": r"\_", "%": r"\%", "~": r"\~{}"}


def printable(text: str) -> str:
    """Uma linha, sem caractere de controle (nem o ESC das cores do terminal)."""
    return "".join(ch for ch in " ".join(text.split()) if ch.isprintable())


def _levels(entries: list[tuple[int, str]], top: int = 6) -> list[tuple[int, str]]:
    """Níveis da lista sem salto: depois do nível n, no máximo n + 1 (um título pulado não abre lista vazia)."""
    out: list[tuple[int, str]] = []
    prev = 0
    for level, text in entries:
        prev = min(max(level, 1), prev + 1, top)
        out.append((prev, text))
    return out


def render_markdown(entries: list[tuple[int, str]]) -> str:
    lines = [f"# {TITLE}", ""]
    lines += [f"{'  ' * (level - 1)}- {printable(text)}" for level, text in _levels(entries)]
    return "\n".join(lines) + "\n"


def tex_escape(text: str) -> str:
    return "".join(_TEX_SPECIAL.get(ch, ch) for ch in printable(text))


def render_latex(entries: list[tuple[int, str]]) -> str:
    lines = [f"\\section*{{{TITLE}}}"]
    depth = 0
    for level, text in _levels(entries, top=4):     # o itemize do LaTeX vai até 4 níveis
        while depth < level:
            lines.append("  " * depth + "\\begin{itemize}")
            depth += 1
        while depth > level:
            depth -= 1
            lines.append("  " * depth + "\\end{itemize}")
        lines.append("  " * depth + f"\\item {tex_escape(text)}")
    while depth > 0:
        depth -= 1
        lines.append("  " * depth + "\\end{itemize}")
    return "\n".join(lines) + "\n"


def output_path_ok(out: Path, inputs: list[Path]) -> str | None:
    """Motivo para recusar a saída (``None`` = pode gravar): nunca .docx nem por cima de um dos arquivos lidos."""
    if out.suffix.lower() == ".docx":
        return "a lista sai em Markdown ou LaTeX; o PolyCalc nunca grava .docx."
    try:
        resolved = out.resolve()
        if any(resolved == p.resolve() for p in inputs):
            return "a saída seria um dos arquivos lidos."
    except OSError:
        return "caminho de saída inválido."
    return None
