"""Leitura de manuscritos para as checagens de texto (``lista_si`` e ``marcadores``): Markdown, LaTeX e .docx.

Só lê; nunca grava nem altera o documento. Cada formato vira uma lista de blocos (``Block``) com o tipo (título,
legenda, texto, comentário), o texto e o lugar (``linha N``, ``parágrafo N``, ``comentário N``).

- Markdown (``.md``, ``.markdown``, ``.txt``): títulos ``#``; legenda = linha que começa com "Table S1", "Tabela 2",
  "Figure S3", "Figura S4" (com ou sem negrito); blocos de código cercados ficam de fora.
- LaTeX (``.tex``): ``\\section``/``\\subsection``/``\\subsubsection`` (com ou sem ``*``), ``\\caption`` dentro de
  ``table``/``figure`` (ou ``\\captionof{table}{...}``) com o ``\\label`` do mesmo ambiente; comentários ``%`` ficam
  de fora (menos em ``raw_lines``, onde moram os marcadores). ``\\input`` não é seguido.
- .docx: só ``word/document.xml`` (parágrafos, na ordem, inclusive os de tabelas), ``word/styles.xml`` (nome do estilo:
  título, legenda) e ``word/comments.xml`` (comentários), lidos da memória com ``zipfile`` e ``xml.etree``, sem extrair
  nada para o disco. Defesas: caminho estranho dentro do zip (absoluto, ``..``, barra invertida, controle), parte
  repetida ou cifrada, parte grande demais ou com razão de compressão de bomba, XML com ``DOCTYPE``/``ENTITY`` ou fora
  de UTF-8 → recusado antes de interpretar.
"""

from __future__ import annotations

import lzma
import re
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_TEXT_BYTES = 20 * 1024 * 1024        # .md/.tex: um manuscrito não chega perto disto
MAX_DOCX_BYTES = 200 * 1024 * 1024       # o arquivo .docx inteiro
MAX_PART_BYTES = 32 * 1024 * 1024        # cada parte XML lida, já descomprimida
MAX_RATIO = 100                          # descomprimido ÷ comprimido de uma parte; acima disso é bomba…
RATIO_FLOOR_BYTES = 1024 * 1024          # …só a partir deste tamanho descomprimido (tabela vazia comprime muito)
MAX_MEMBERS = 5000                       # entradas no zip
MAX_BLOCKS = 200_000                     # parágrafos/linhas de um documento
DOCX_PARTS = ("word/document.xml", "word/styles.xml", "word/comments.xml")

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"

KIND_OF = {"table": "tabela", "tabela": "tabela", "tab.": "tabela", "figure": "figura", "figura": "figura",
           "fig.": "figura"}
# Legenda: "Table S1. Título", "**Tabela 2:** título", "Figure S3 — título". O número pode ter o prefixo S (material
# suplementar). Sem separador depois do número ("Table S1 mostra...") é frase, não legenda; com o estilo Legenda do
# Word, o separador é opcional (``loose``).
_CAPTION_HEAD = (r"^[\s*_]*(?P<word>Table|Tabela|Tab\.|Figure|Figura|Fig\.)[\s\xa0]*(?P<num>S?\d{1,4})(?![\d\w])"
                 r"[*_]*[ \t\xa0]*")
# Título guloso e aparado depois: ``.*?`` seguido de ``[\s*_]*$`` é quadrático numa linha longa de espaços e ``_``.
CAPTION_RE = re.compile(_CAPTION_HEAD + r"(?:[.:|\u2014\u2013-]+|$)(?P<title>.*)", re.I | re.S)
CAPTION_LOOSE_RE = re.compile(_CAPTION_HEAD + r"[.:|\u2014\u2013-]*(?P<title>.*)", re.I | re.S)
_TRIM = " \t\r\n\xa0*_"
_SAFE_CHARS = re.compile(r"[\x00-\x1f\x7f\\]")
_HEADING_STYLE = re.compile(r"^(?:heading|t[ií]tulo|ttulo)\s*(\d)$", re.I)


class DocumentError(ValueError):
    """Documento ilegível, de formato desconhecido ou recusado por segurança."""


@dataclass(frozen=True)
class Block:
    kind: str            # "titulo", "legenda", "texto" ou "comentario"
    text: str
    where: str           # "linha 12", "parágrafo 3", "comentário 2"
    level: int = 0       # nível do título (1 = seção)
    env: str | None = None     # LaTeX: tabela/figura do ambiente da legenda
    label: str | None = None   # LaTeX: \label do ambiente da legenda


@dataclass(frozen=True)
class Document:
    path: Path
    fmt: str                     # "md", "tex" ou "docx"
    blocks: tuple[Block, ...]
    raw_lines: tuple[Block, ...]  # texto como escrito (com comentários do LaTeX), onde moram os marcadores


def caption_parts(text: str, *, loose: bool = False) -> tuple[str, str, str] | None:
    """``(tipo, número, título)`` de uma legenda ("Table S1. X" → ``("tabela", "S1", "X")``) ou ``None``."""
    m = (CAPTION_LOOSE_RE if loose else CAPTION_RE).match(text)
    if not m:
        return None
    return KIND_OF[m.group("word").lower()], m.group("num").upper(), m.group("title").strip(_TRIM)


def fmt_of(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".md", ".markdown", ".txt"):
        return "md"
    if suffix == ".tex":
        return "tex"
    if suffix == ".docx":
        return "docx"
    raise DocumentError(f"{path.name}: formato não reconhecido (use .md, .tex ou .docx).")


def read(path: str | Path) -> Document:
    path = Path(path)
    fmt = fmt_of(path)
    if not path.is_file():
        raise DocumentError(f"{path.name}: não é um arquivo.")
    if fmt == "docx":
        blocks = _read_docx(path)
        return Document(path, fmt, tuple(blocks), tuple(blocks))
    text = _read_text(path)
    if fmt == "md":
        blocks = _read_markdown(text)
        return Document(path, fmt, tuple(blocks), tuple(_lines(text)))
    blocks = _read_latex(text)
    return Document(path, fmt, tuple(blocks), tuple(_lines(text)))


# --------------------------------------------------------------------------- #
# Markdown e LaTeX
# --------------------------------------------------------------------------- #

def _read_text(path: Path) -> str:
    if path.stat().st_size > MAX_TEXT_BYTES:
        raise DocumentError(f"{path.name}: grande demais para um manuscrito (limite de {MAX_TEXT_BYTES // 2**20} MB).")
    with open(path, "rb") as fh:
        data = fh.read(MAX_TEXT_BYTES + 1)
    if len(data) > MAX_TEXT_BYTES:
        raise DocumentError(f"{path.name}: grande demais para um manuscrito.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentError(f"{path.name}: não está em UTF-8.") from exc
    if text.count("\n") > MAX_BLOCKS:
        raise DocumentError(f"{path.name}: linhas demais.")
    return text


def _lines(text: str) -> list[Block]:
    return [Block("texto", line, f"linha {i}") for i, line in enumerate(text.splitlines(), start=1)]


_MD_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*))?$")


def _md_heading_text(raw: str) -> str:
    """Tira a sequência de ``#`` que fecha o título ("## A ##" → "A"), sem regex quadrática numa linha longa."""
    text = raw.rstrip(" \t")
    bare = text.rstrip("#")
    if bare != text and (not bare or bare[-1] in " \t"):
        text = bare.rstrip(" \t")
    return text.strip()
_MD_FENCE = re.compile(r"^ {0,3}(```|~~~)")


def _read_markdown(text: str) -> list[Block]:
    blocks: list[Block] = []
    fence: str | None = None
    for i, line in enumerate(text.splitlines(), start=1):
        m = _MD_FENCE.match(line)
        if m:
            fence = None if fence == m.group(1) else (fence or m.group(1))
            continue
        if fence:
            continue
        where = f"linha {i}"
        h = _MD_HEADING.match(line)
        if h:
            title = _md_heading_text(h.group(2) or "")
            if title:
                blocks.append(Block("titulo", title, where, level=len(h.group(1))))
        elif caption_parts(line):
            blocks.append(Block("legenda", line.strip(), where))
        elif line.strip():
            blocks.append(Block("texto", line, where))
    return blocks


_TEX_COMMENT = re.compile(r"(?<!\\)%.*$")
# Argumento opcional com teto (pode quebrar linha) e um só "\s*" solto antes dele: sem o teto, muitos "\section["
# sem "]" deixam a busca quadrática; com dois "\s*" seguidos, também uma sequência longa de espaços sem "{".
_TEX_SECTION = re.compile(r"\\(section|subsection|subsubsection)\*?\s*(?:\[[^\]]{0,300}\]\s*)?\{")
_TEX_CAPTION = re.compile(r"\\caption(?:of\s*\{\s*(table|figure)\s*\})?\s*(?:\[[^\]]{0,300}\]\s*)?\{")
_TEX_BEGIN = re.compile(r"\\(begin|end)\s*\{\s*(table|figure|longtable)\*?\s*\}")
_TEX_LABEL = re.compile(r"\\label\s*\{([^{}]{1,200})\}")
_TEX_LEVEL = {"section": 1, "subsection": 2, "subsubsection": 3}
MAX_BRACED = 4000


def _braced(text: str, start: int) -> tuple[str, int] | None:
    """Conteúdo entre a chave aberta em ``start - 1`` e a que fecha, contando aninhamento; ``None`` se não fecha."""
    depth, i = 1, start
    end = min(len(text), start + MAX_BRACED)
    while i < end:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    return None


def tex_plain(text: str) -> str:
    """Texto de um título/legenda do LaTeX para a lista: tira comandos de formatação simples e chaves."""
    text = re.sub(r"\\(?:textbf|textit|emph|mathrm|text|textsc|underline)\s*\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\(?:label|cite[pt]?)\s*\{[^{}]*\}", "", text)
    text = text.replace("~", " ").replace("\\%", "%").replace("\\&", "&").replace("\\_", "_")
    return " ".join(text.replace("{", "").replace("}", "").split())


def _read_latex(text: str) -> list[Block]:
    lines = text.splitlines()
    stripped = [_TEX_COMMENT.sub("", line) for line in lines]
    offsets, pos = [], 0
    for line in stripped:
        offsets.append(pos)
        pos += len(line) + 1
    body = "\n".join(stripped)

    def line_of(index: int) -> int:
        lo, hi = 0, len(offsets) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if offsets[mid] <= index:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    events: list[tuple[int, str, re.Match[str]]] = []
    for pattern, tag in ((_TEX_SECTION, "secao"), (_TEX_CAPTION, "legenda"), (_TEX_BEGIN, "ambiente"),
                         (_TEX_LABEL, "label")):
        events += [(m.start(), tag, m) for m in pattern.finditer(body)]
    events.sort(key=lambda e: e[0])
    blocks: list[Block] = []
    env_stack: list[str] = []
    open_caption: int | None = None     # índice em blocks da última legenda do ambiente aberto, à espera do \label
    for _, tag, m in events:
        if tag == "ambiente":
            if m.group(1) == "begin":
                env_stack.append("figura" if m.group(2) == "figure" else "tabela")
                open_caption = None
            elif env_stack:
                env_stack.pop()
                open_caption = None
            continue
        if tag == "label":
            if open_caption is not None and blocks[open_caption].label is None:
                b = blocks[open_caption]
                blocks[open_caption] = Block(b.kind, b.text, b.where, b.level, b.env, m.group(1).strip())
            continue
        got = _braced(body, m.end())
        if got is None:
            continue
        content = tex_plain(got[0])
        where = f"linha {line_of(m.start())}"
        if tag == "secao":
            blocks.append(Block("titulo", content, where, level=_TEX_LEVEL[m.group(1)]))
            continue
        env = {"table": "tabela", "figure": "figura"}.get(m.group(1) or "") or (env_stack[-1] if env_stack else None)
        blocks.append(Block("legenda", content, where, env=env))
        open_caption = len(blocks) - 1 if env_stack else None
        inner = _TEX_LABEL.search(got[0])
        if inner:
            b = blocks[-1]
            blocks[-1] = Block(b.kind, b.text, b.where, b.level, b.env, inner.group(1).strip())
    blocks += [Block("texto", line, f"linha {i}") for i, line in enumerate(stripped, start=1) if line.strip()]
    order = {"titulo": 0, "legenda": 0, "texto": 1}
    blocks.sort(key=lambda b: (int(b.where.split()[1]), order[b.kind]))
    return blocks


# --------------------------------------------------------------------------- #
# .docx
# --------------------------------------------------------------------------- #

def _strange(name: str) -> bool:
    parts = name.split("/")
    return (not name or name.startswith("/") or bool(re.match(r"^[A-Za-z]:", name)) or bool(_SAFE_CHARS.search(name))
            or ".." in parts)


def _part(zf: zipfile.ZipFile, name: str, docx: str) -> bytes | None:
    infos = [i for i in zf.infolist() if i.filename == name]
    if not infos:
        return None
    if len(infos) > 1:
        raise DocumentError(f"{docx}: a parte {name} aparece mais de uma vez no .docx.")
    info = infos[0]
    if info.flag_bits & 0x1:
        raise DocumentError(f"{docx}: a parte {name} está cifrada.")
    if info.file_size > MAX_PART_BYTES:
        raise DocumentError(f"{docx}: a parte {name} é grande demais ({info.file_size} bytes descomprimidos).")
    if info.file_size > RATIO_FLOOR_BYTES and (info.compress_size == 0
                                              or info.file_size / info.compress_size > MAX_RATIO):
        raise DocumentError(f"{docx}: a parte {name} tem razão de compressão de bomba (acima de {MAX_RATIO}×).")
    # O zipfile para no tamanho declarado e confere o CRC: parte que descomprime além dele dá BadZipFile (vira
    # "ilegível" em _read_docx); o teto no read é só mais uma trava.
    with zf.open(info) as fh:
        return fh.read(MAX_PART_BYTES + 1)


def _xml(data: bytes, name: str, docx: str) -> ET.Element:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentError(f"{docx}: a parte {name} não está em UTF-8.") from exc
    low = text.lower()
    if "<!doctype" in low or "<!entity" in low:
        raise DocumentError(f"{docx}: a parte {name} traz DOCTYPE/ENTITY; recusado sem interpretar.")
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text, count=1)    # a declaração de codificação já foi conferida
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise DocumentError(f"{docx}: a parte {name} não é um XML válido.") from exc


def _walk(root: ET.Element, tag: str) -> list[ET.Element]:
    """Elementos ``tag`` em ordem de documento, sem descer neles nem em ``mc:Fallback`` (cópia de caixa de texto)."""
    found: list[ET.Element] = []
    stack = [root]
    while stack:
        el = stack.pop()
        if el.tag == tag:
            found.append(el)
            if len(found) > MAX_BLOCKS:
                raise DocumentError("parágrafos demais no .docx.")
            continue
        if el.tag == MC_FALLBACK:
            continue
        stack.extend(reversed(list(el)))
    return found


def _paragraph_text(p: ET.Element) -> str:
    out: list[str] = []
    stack = [p]
    while stack:
        el = stack.pop()
        if el.tag == W + "t" and el.text:
            out.append(el.text)
        elif el.tag in (W + "tab", W + "br", W + "cr"):
            out.append(" ")
        if el.tag == MC_FALLBACK:
            continue
        stack.extend(reversed(list(el)))
    return "".join(out)


def _styles(root: ET.Element | None) -> dict[str, str]:
    if root is None:
        return {}
    names: dict[str, str] = {}
    for st in root.iter(W + "style"):
        sid, name = st.get(W + "styleId"), st.find(W + "name")
        if sid and name is not None and name.get(W + "val"):
            names[sid] = str(name.get(W + "val")).strip().lower()
    return names


def _paragraph_kind(p: ET.Element, styles: dict[str, str], text: str) -> tuple[str, int]:
    ppr = p.find(W + "pPr")
    style = ppr.find(W + "pStyle") if ppr is not None else None
    sid = str(style.get(W + "val") or "") if style is not None else ""
    name = styles.get(sid, sid.lower())
    h = _HEADING_STYLE.match(name) or _HEADING_STYLE.match(sid)
    if h and 1 <= int(h.group(1)) <= 9:
        return "titulo", int(h.group(1))
    if name in ("title", "título", "titulo"):
        return "titulo", 1
    outline = ppr.find(W + "outlineLvl") if ppr is not None else None
    if outline is not None and str(outline.get(W + "val") or "").isdigit() and int(str(outline.get(W + "val"))) < 9:
        return "titulo", int(str(outline.get(W + "val"))) + 1
    if name in ("caption", "legenda") or sid.lower() in ("caption", "legenda") or caption_parts(text):
        return "legenda", 0
    return "texto", 0


# Um .docx só estragado (não hostil) também tem de virar DocumentError. A abertura pode falhar com versão de zip
# desconhecida (NotImplementedError) ou nome de entrada inválido (UnicodeDecodeError); a leitura de uma parte, com
# fluxo deflate/lzma/bzip2 corrompido (zlib.error, LZMAError, EOFError, OSError).
_ZIP_OPEN_ERRORS = (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, UnicodeDecodeError, ValueError,
                    EOFError, OSError, RuntimeError)
_ZIP_READ_ERRORS = (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, lzma.LZMAError, EOFError, ValueError,
                    OSError, NotImplementedError, RuntimeError)


def _read_docx(path: Path) -> list[Block]:
    name = path.name
    if path.stat().st_size > MAX_DOCX_BYTES:
        raise DocumentError(f"{name}: grande demais (limite de {MAX_DOCX_BYTES // 2**20} MB).")
    try:
        zf = zipfile.ZipFile(path)
    except _ZIP_OPEN_ERRORS as exc:
        raise DocumentError(f"{name}: não é um .docx (zip) válido.") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_MEMBERS:
            raise DocumentError(f"{name}: entradas demais no zip ({len(infos)}).")
        bad = [i.filename for i in infos if _strange(i.filename)]
        if bad:
            raise DocumentError(f"{name}: caminho estranho dentro do .docx ({ascii(bad[0])[:80]}); recusado.")
        try:
            parts = {part: _part(zf, part, name) for part in DOCX_PARTS}
        except DocumentError:
            raise                              # recusas próprias de _part (bomba, cifrada…) mantêm a mensagem
        except _ZIP_READ_ERRORS as exc:
            raise DocumentError(f"{name}: parte do .docx ilegível.") from exc
    if parts["word/document.xml"] is None:
        raise DocumentError(f"{name}: sem word/document.xml; não é um documento do Word.")
    trees = {part: _xml(data, part, name) for part, data in parts.items() if data is not None}
    styles = _styles(trees.get("word/styles.xml"))
    blocks: list[Block] = []
    for i, p in enumerate(_walk(trees["word/document.xml"], W + "p"), start=1):
        text = _paragraph_text(p)
        if not text.strip():
            continue
        kind, level = _paragraph_kind(p, styles, text)
        blocks.append(Block(kind, text.strip(), f"parágrafo {i}", level=level))
    comments = trees.get("word/comments.xml")
    if comments is not None:
        for i, c in enumerate(_walk(comments, W + "comment"), start=1):
            text = " ".join(t for t in (_paragraph_text(p) for p in _walk(c, W + "p")) if t.strip())
            if text.strip():
                blocks.append(Block("comentario", text.strip(), f"comentário {i}"))
    return blocks
