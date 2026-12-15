"""Pedido 1621, itens 2 e 3: lista de conteúdo da SI com checagem das referências e marcadores [vira X quando Y].

Tudo sintético: os manuscritos são poucas linhas inventadas aqui, e cada .docx é montado no próprio teste com
``zipfile`` (inclusive os hostis: DOCTYPE/ENTITY, bomba de compressão, caminho com ``..``, parte repetida).
"""

from __future__ import annotations

import datetime as dt
import os
import time
import zipfile
from pathlib import Path

import pytest

from polycalc.cli import main as cli_main
from polycalc.services import documento as D
from polycalc.services import lista_si as L
from polycalc.services import marcadores as MK

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
STYLES = (DECL + f'<w:styles xmlns:w="{W_NS}">'
          '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
          '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>'
          '<w:style w:type="paragraph" w:styleId="Legenda1"><w:name w:val="Caption"/></w:style>'
          '<w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
          "</w:styles>")
TODAY = dt.date(2026, 12, 14)


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _p(text: str, style: str | None = None, *, outline: int | None = None) -> str:
    ppr = ""
    if style or outline is not None:
        ppr = "<w:pPr>" + (f'<w:pStyle w:val="{style}"/>' if style else "") + (
            f'<w:outlineLvl w:val="{outline}"/>' if outline is not None else "") + "</w:pPr>"
    return f'<w:p>{ppr}<w:r><w:t xml:space="preserve">{_esc(text)}</w:t></w:r></w:p>'


def _document(body: str) -> str:
    return DECL + f'<w:document xmlns:w="{W_NS}" xmlns:mc="{MC_NS}"><w:body>{body}</w:body></w:document>'


def _comments(*texts: str) -> str:
    inner = "".join(f'<w:comment w:id="{i}">{_p(t)}</w:comment>' for i, t in enumerate(texts))
    return DECL + f'<w:comments xmlns:w="{W_NS}">{inner}</w:comments>'


def make_docx(path: Path, body: str | None = None, *, comments: str | None = None, styles: str | None = STYLES,
              extra: dict[str, bytes | str] | None = None, document: bytes | str | None = None,
              compression: int = zipfile.ZIP_DEFLATED) -> Path:
    """Um .docx mínimo (o Word abriria com [Content_Types].xml; o leitor não precisa dele)."""
    with zipfile.ZipFile(path, "w", compression) as zf:
        zf.writestr("[Content_Types].xml", DECL + "<Types/>")
        if document is not None or body is not None:
            zf.writestr("word/document.xml", document if document is not None else _document(body or ""))
        if styles is not None:
            zf.writestr("word/styles.xml", styles)
        if comments is not None:
            zf.writestr("word/comments.xml", comments)
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return path


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# documento: Markdown, LaTeX, .docx
# --------------------------------------------------------------------------- #

def test_markdown_titulos_legendas_e_codigo_cercado_fora(tmp_path):
    doc = D.read(write(tmp_path / "a.md", "# Um\n\nTable S1. Alfa\n```\n# não é título\nTable S9. nem legenda\n```\n"
                                          "## Dois\n**Figure S1:** Beta\nTable S2 mostra algo.\n"))
    got = [(b.kind, b.text, b.where) for b in doc.blocks]
    assert got == [("titulo", "Um", "linha 1"), ("legenda", "Table S1. Alfa", "linha 3"),
                   ("titulo", "Dois", "linha 8"), ("legenda", "**Figure S1:** Beta", "linha 9"),
                   ("texto", "Table S2 mostra algo.", "linha 10")]
    assert len(doc.raw_lines) == 10


@pytest.mark.parametrize("text, expected", [
    ("Table S1. Alfa", ("tabela", "S1", "Alfa")),
    ("**Tabela S2:** Beta", ("tabela", "S2", "Beta")),
    ("Figure s3 — Gama", ("figura", "S3", "Gama")),
    ("Fig. 4: Delta", ("figura", "4", "Delta")),
    ("Table S1", ("tabela", "S1", "")),
    ("Table S1 mostra algo", None),
    ("Tables S1 and S2 mostram", None),
    ("Uma Table S1. no meio", None),
])
def test_legenda_estrita(text, expected):
    assert D.caption_parts(text) == expected


def test_legenda_frouxa_so_com_estilo_de_legenda():
    assert D.caption_parts("Table S1 Alfa", loose=True) == ("tabela", "S1", "Alfa")
    assert D.caption_parts("Table S1 Alfa") is None


def test_latex_secoes_legendas_rotulos_e_comentarios(tmp_path):
    doc = D.read(write(tmp_path / "si.tex", "\\section{Métodos}\n% \\section{Comentada}\n\\begin{table}\n"
                                            "\\caption{Energias \\textbf{sintéticas}}\\label{tab:a}\n\\end{table}\n"
                                            "\\subsection*{Extra}\n\\begin{figure}\n\\caption[curta]{Curva}\n"
                                            "\\label{fig:b}\n\\end{figure}\n\\captionof{table}{Solta}\n"))
    heads = [(b.kind, b.text, b.level, b.env, b.label) for b in doc.blocks if b.kind != "texto"]
    assert heads == [("titulo", "Métodos", 1, None, None), ("legenda", "Energias sintéticas", 0, "tabela", "tab:a"),
                     ("titulo", "Extra", 2, None, None), ("legenda", "Curva", 0, "figura", "fig:b"),
                     ("legenda", "Solta", 0, "tabela", None)]
    assert not any("Comentada" in b.text for b in doc.blocks)
    assert any("Comentada" in b.text for b in doc.raw_lines)


def test_docx_estilos_nivel_de_estrutura_tabela_comentarios_e_fallback(tmp_path):
    body = (_p("Resultados", "Heading1") + _p("Table S1 Alfa sem separador", "Legenda1")
            + _p("Sub com nível", outline=1) + _p("Texto com Table S1.")
            + "<w:tbl><w:tr><w:tc>" + _p("Célula") + "</w:tc></w:tr></w:tbl>"
            + '<w:p><w:r><w:t>Antes</w:t><w:tab/><w:t>depois</w:t></w:r></w:p>'
            + "<w:p><mc:AlternateContent><mc:Choice><w:r><w:t>Caixa</w:t></w:r></mc:Choice>"
              "<mc:Fallback><w:r><w:t>Caixa</w:t></w:r></mc:Fallback></mc:AlternateContent></w:p>"
            + _p("") + _p("Figure S1. Beta"))
    doc = D.read(make_docx(tmp_path / "si.docx", body, comments=_comments("Revisar Table S7")))
    got = [(b.kind, b.text, b.level) for b in doc.blocks]
    assert got == [("titulo", "Resultados", 1), ("legenda", "Table S1 Alfa sem separador", 0),
                   ("titulo", "Sub com nível", 2), ("texto", "Texto com Table S1.", 0), ("texto", "Célula", 0),
                   ("texto", "Antes depois", 0), ("texto", "Caixa", 0), ("legenda", "Figure S1. Beta", 0),
                   ("comentario", "Revisar Table S7", 0)]
    assert [b.where for b in doc.blocks][-2:] == ["parágrafo 9", "comentário 1"]


def test_docx_alternativa_fora_de_paragrafo_conta_uma_vez(tmp_path):
    body = (f"<mc:AlternateContent><mc:Choice>{_p('Bloco A')}</mc:Choice><mc:Fallback>{_p('Bloco A')}</mc:Fallback>"
            "</mc:AlternateContent>" + _p("Fim"))
    doc = D.read(make_docx(tmp_path / "a.docx", body))
    assert [b.text for b in doc.blocks] == ["Bloco A", "Fim"]


def test_docx_sem_styles_ainda_le_pelo_id_do_estilo(tmp_path):
    doc = D.read(make_docx(tmp_path / "a.docx", _p("Seção", "Heading2") + _p("Tabela S1. X", "Caption"), styles=None))
    assert [(b.kind, b.level) for b in doc.blocks] == [("titulo", 2), ("legenda", 0)]


def test_docx_partes_inesperadas_nem_sao_lidas(tmp_path):
    hostile = DECL + '<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'
    doc = D.read(make_docx(tmp_path / "a.docx", _p("ok"), extra={"word/media/x.xml": hostile,
                                                                 "customXml/item1.xml": hostile}))
    assert [b.text for b in doc.blocks] == ["ok"]


@pytest.mark.parametrize("part", ["word/document.xml", "word/styles.xml", "word/comments.xml"])
@pytest.mark.parametrize("payload", [
    '<!DOCTYPE w:document [<!ENTITY e "x">]>',
    '<!doctype w:document SYSTEM "file:///etc/hosts">',
    '<!ENTITY e SYSTEM "file:///etc/hosts">',
])
def test_docx_doctype_e_entity_recusados_antes_de_interpretar(tmp_path, part, payload):
    xml = DECL + payload + f'<w:document xmlns:w="{W_NS}"><w:body>{_p("x")}</w:body></w:document>'
    kwargs: dict = {"word/document.xml": {"document": xml}, "word/styles.xml": {"styles": xml},
                    "word/comments.xml": {"comments": xml}}[part]
    if part != "word/document.xml":
        kwargs["body"] = _p("x")
    with pytest.raises(D.DocumentError, match="DOCTYPE/ENTITY"):
        D.read(make_docx(tmp_path / "a.docx", **kwargs))


@pytest.mark.parametrize("name", ["../fora.xml", "/abs.xml", "word/../../fora.xml", "C:/x.xml", "word\\x.xml",
                                  "word/a\x01.xml"])
def test_docx_caminho_estranho_no_zip_recusado(tmp_path, name):
    with pytest.raises(D.DocumentError, match="caminho estranho"):
        D.read(make_docx(tmp_path / "a.docx", _p("x"), extra={name: "x"}))


def test_docx_bomba_de_compressao_recusada(tmp_path):
    body = _p("x" * 10) + "<!-- " + " " * 3_000_000 + " -->"
    with pytest.raises(D.DocumentError, match="bomba"):
        D.read(make_docx(tmp_path / "a.docx", body))


def test_docx_parte_grande_demais_recusada(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "MAX_PART_BYTES", 500)
    with pytest.raises(D.DocumentError, match="grande demais"):
        D.read(make_docx(tmp_path / "a.docx", "".join(_p(f"linha {i} " + "abcdefghij" * 3) for i in range(20))))


def test_docx_parte_que_descomprime_alem_do_declarado_recusada(tmp_path):
    path = make_docx(tmp_path / "a.docx", _p("x" * 40))
    data = bytearray(path.read_bytes())
    # diretório central: o nome do arquivo começa 46 bytes depois da assinatura; o tamanho descomprimido fica em +24
    header = bytes(data).find(b"word/document.xml", bytes(data).find(b"PK\x01\x02")) - 46
    assert data[header:header + 4] == b"PK\x01\x02"
    data[header + 24:header + 28] = (5).to_bytes(4, "little")
    path.write_bytes(bytes(data))
    with pytest.raises(D.DocumentError, match="ilegível"):
        D.read(path)


def test_docx_parte_repetida_recusada(tmp_path):
    path = make_docx(tmp_path / "a.docx", _p("um"))
    with pytest.warns(UserWarning), zipfile.ZipFile(path, "a") as zf:
        zf.writestr("word/document.xml", _document(_p("outro")))
    with pytest.raises(D.DocumentError, match="mais de uma vez"):
        D.read(path)


def test_docx_parte_cifrada_recusada(tmp_path):
    path = make_docx(tmp_path / "a.docx", _p("x"))
    data = bytearray(path.read_bytes())
    header = bytes(data).find(b"word/document.xml", bytes(data).find(b"PK\x01\x02")) - 46
    data[header + 8] |= 0x1          # bit 0 das flags do diretório central: parte cifrada
    path.write_bytes(bytes(data))
    with pytest.raises(D.DocumentError, match="cifrada"):
        D.read(path)


def test_docx_entradas_demais_recusado(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "MAX_MEMBERS", 3)
    with pytest.raises(D.DocumentError, match="entradas demais"):
        D.read(make_docx(tmp_path / "a.docx", _p("x"), extra={"a.xml": "x", "b.xml": "x"}))


def test_docx_sem_document_xml_fora_de_utf8_ou_quebrado(tmp_path):
    with pytest.raises(D.DocumentError, match="sem word/document.xml"):
        D.read(make_docx(tmp_path / "a.docx", None))
    with pytest.raises(D.DocumentError, match="UTF-8"):
        D.read(make_docx(tmp_path / "b.docx", document=_document(_p("x")).encode("utf-16")))
    with pytest.raises(D.DocumentError, match="XML válido"):
        D.read(make_docx(tmp_path / "c.docx", document="<w:document><unclosed>"))
    (tmp_path / "d.docx").write_bytes(b"isto nao e zip")
    with pytest.raises(D.DocumentError, match="zip"):
        D.read(tmp_path / "d.docx")


def test_formato_desconhecido_texto_grande_e_fora_de_utf8(tmp_path, monkeypatch):
    with pytest.raises(D.DocumentError, match="formato"):
        D.read(write(tmp_path / "a.odt", "x"))
    (tmp_path / "b.md").write_bytes("Título\n".encode("latin-1") + b"\xe9\xff")
    with pytest.raises(D.DocumentError, match="UTF-8"):
        D.read(tmp_path / "b.md")
    monkeypatch.setattr(D, "MAX_TEXT_BYTES", 10)
    with pytest.raises(D.DocumentError, match="grande demais"):
        D.read(write(tmp_path / "c.md", "x" * 50))


def test_titulo_markdown_fecha_com_cerquilhas():
    blocks = D._read_markdown("## A ##\n# C# \n#\n###### F ####### \n#sem espaço\n")
    assert [(b.kind, b.text, b.level) for b in blocks] == [("titulo", "A", 2), ("titulo", "C#", 1),
                                                          ("titulo", "F", 6), ("texto", "#sem espaço", 0)]


def test_linhas_longas_hostis_nao_travam(tmp_path):
    n = 200_000
    text = "\n".join(["Table S1. " + " _" * n, "# " + "# " * n + "x", "Ver Tables S1" + ", S1" * 20_000 + " e",
                      "[vira " + " " * n + "]", "**Figure S2" + "*" * n, "\\caption{" + "{" * n])
    start = time.perf_counter()
    for name in ("a.md", "a.tex"):
        doc = D.read(write(tmp_path / name, text))
        L.build(doc, [doc])
        MK.check(doc, tmp_path, TODAY)
    assert time.perf_counter() - start < 5


def test_leitura_nao_altera_nem_extrai_nada(tmp_path):
    path = make_docx(tmp_path / "a.docx", _p("x"), comments=_comments("c"))
    before = (path.read_bytes(), sorted(p.name for p in tmp_path.iterdir()))
    D.read(path)
    assert (path.read_bytes(), sorted(p.name for p in tmp_path.iterdir())) == before


# --------------------------------------------------------------------------- #
# lista_si: lista e checagens
# --------------------------------------------------------------------------- #

SI_MD = ("# Métodos\nTable S1. Primeira\n## Detalhe\nFigure S1: Curva\nTable S2 — Segunda\n# Extra\n"
         "Figure S2. Outra\nComo na Table S1.\n")


def _si(tmp_path, text=SI_MD, name="si.md"):
    return D.read(write(tmp_path / name, text))


def test_lista_em_markdown_aninhada_pelos_titulos(tmp_path):
    res = L.build(_si(tmp_path))
    assert res["toc"] == [(1, "Métodos"), (2, "Table S1. Primeira"), (2, "Detalhe"), (3, "Figure S1: Curva"),
                          (3, "Table S2 — Segunda"), (1, "Extra"), (2, "Figure S2. Outra")]
    assert L.render_markdown(res["toc"]) == (
        "# Conteúdo do material suplementar\n\n- Métodos\n  - Table S1. Primeira\n  - Detalhe\n"
        "    - Figure S1: Curva\n    - Table S2 — Segunda\n- Extra\n  - Figure S2. Outra\n")
    assert res["problems"] == [] and res["checked_main"] is False


def test_lista_em_latex_escapa_e_fecha_os_niveis():
    out = L.render_latex([(1, "A & B_1 50% {x} $y$ #2 ~ ^ \\"), (2, "Table S1. C"), (4, "D"), (1, "E")])
    assert "\\item A \\& B\\_1 50\\% \\{x\\} \\$y\\$ \\#2 \\~{} \\^{} \\textbackslash{}" in out
    # nível pulado (2 → 4) desce um só: itemize sem \item antes do aninhado não compila
    assert out.count("\\begin{itemize}") == out.count("\\end{itemize}") == 3
    assert "      \\item D" in out
    assert L.render_markdown([(2, "x"), (5, "y")]) == "# Conteúdo do material suplementar\n\n- x\n  - y\n"
    assert out.startswith("\\section*{Conteúdo do material suplementar}\n")


def test_lista_sem_caractere_de_controle(tmp_path):
    out = L.render_markdown(L.build(_si(tmp_path, "# T\x1b[31mvermelho\x07\nTable S1. a\n"))["toc"])
    assert "\x1b" not in out and "\x07" not in out


def test_numeracao_repetida_fora_de_ordem_e_falhando(tmp_path):
    res = L.build(_si(tmp_path, "Table S1. a\nTable S3. b\nTable S3. c\nTable S2. d\nFigure S2. e\n"))
    assert res["problems"] == [
        "Numeração: Tabela S3 repetida (linha 2 e linha 3).",
        "Numeração: Tabela S2 (linha 4) vem depois de Tabela S3.",
        "Numeração: falta Figura S1 na sequência das legendas da SI.",
    ]


@pytest.mark.parametrize("sentence, cited", [
    ("Ver Table S1.", {("tabela", 1)}),
    ("Ver Tables S1 and S3.", {("tabela", 1), ("tabela", 3)}),
    ("Ver Tabelas S1–S3.", {("tabela", 1), ("tabela", 2), ("tabela", 3)}),
    ("Ver Tabelas S1 a S3 e Figs. S1, S2.", {("tabela", 1), ("tabela", 2), ("tabela", 3), ("figura", 1),
                                              ("figura", 2)}),
    ("Ver Figuras S2-S3; Tab. S1", {("figura", 2), ("figura", 3), ("tabela", 1)}),
    ("Na Table S1, 25 amostras.", {("tabela", 1)}),
    ("Table S12a e Table 3 e FigureS4", {("tabela", 12), ("figura", 4)}),
    ("Tablet S1 e Figures1 e Table s2", set()),
    ("Table~S3 e Figura\xa0S2", {("tabela", 3), ("figura", 2)}),
    ("Tables S1–S900", {("tabela", 1), ("tabela", 900)}),
])
def test_citacoes_listas_intervalos_e_falsos_positivos(tmp_path, sentence, cited):
    doc = D.read(write(tmp_path / "m.md", sentence + "\n"))
    found, _ = L.citations(doc, {})
    assert {(c.kind, c.number) for c in found} == cited


def test_sem_alvo_nunca_citada_e_ultima_citada(tmp_path):
    main = D.read(write(tmp_path / "main.md", "Ver Table S1 e Figures S1–S2 e Table S9.\n"))
    res = L.build(_si(tmp_path), [main])
    assert res["problems"] == [
        "Sem alvo: main.md linha 1 cita Tabela S9, que não tem legenda na SI.",
        "Nunca citada: Tabela S2 (linha 5 da SI) não aparece no texto principal.",
        "Última tabela citada no texto principal: S9; última legenda de tabela da SI: S2.",
    ]
    assert res["last_cited"] == {"tabela": 9, "figura": 2} and res["last_caption"] == {"tabela": 2, "figura": 2}


def test_ultima_tabela_citada_igual_a_ultima_legenda_sem_problema(tmp_path):
    main = D.read(write(tmp_path / "main.md", "Tables S1 and S2; Figures S1 e S2.\n"))
    assert L.build(_si(tmp_path), [main])["problems"] == []


def test_ultima_citada_antes_da_ultima_legenda_e_nenhuma_citada(tmp_path):
    main = D.read(write(tmp_path / "main.md", "Table S1 e Figure S1.\n"))
    problems = L.build(_si(tmp_path, "Table S1. a\nTable S2. b\nFigure S1. c\nFigure S2. d\n"), [main])["problems"]
    assert "Última tabela citada no texto principal: S1; última legenda de tabela da SI: S2." in problems
    main2 = D.read(write(tmp_path / "main2.md", "Só Figures S1–S2.\n"))
    problems = L.build(_si(tmp_path, "Table S1. a\nFigure S1. c\nFigure S2. d\n"), [main2])["problems"]
    assert "Última tabela citada no texto principal: nenhuma; última legenda de tabela da SI: S1." in problems


def test_citacao_vale_somada_em_varios_textos_principais(tmp_path):
    a = D.read(write(tmp_path / "a.md", "Table S1 e Figure S1.\n"))
    b = D.read(write(tmp_path / "b.md", "Table S2 e Figure S2.\n"))
    assert L.build(_si(tmp_path), [a, b])["problems"] == []


def test_legenda_nao_cita_a_si_mesma_e_comentario_nao_conta(tmp_path):
    si = D.read(make_docx(tmp_path / "si.docx", _p("Table S1. Alfa") + _p("Table S2 Beta, ver Table S1", "Legenda1"),
                          comments=_comments("trocar por Table S8")))
    found, _ = L.citations(si, {})
    assert [(c.kind, c.number) for c in found] == [("tabela", 1)]
    main = D.read(make_docx(tmp_path / "main.docx", _p("Ver Tables S1 and S2."), comments=_comments("Table S5?")))
    res = L.build(si, [main])
    assert res["problems"] == []
    assert res["toc"] == [(1, "Table S1. Alfa"), (1, "Table S2 Beta, ver Table S1")]


def test_latex_numera_pela_ordem_e_resolve_ref_pelo_label(tmp_path):
    si = D.read(write(tmp_path / "si.tex", "\\section{A}\n\\begin{table}\\caption{Um}\\label{tab:um}\\end{table}\n"
                                           "\\begin{figure}\\caption{Curva}\\label{fig:c}\\end{figure}\n"
                                           "\\begin{table}\\caption{Dois \\label{tab:dois}}\\end{table}\n"
                                           "Ver \\ref{tab:dois} e \\ref{tab:fantasma}. % \\ref{tab:comentado}\n"))
    caps = L.captions(si)
    assert [(c.kind, c.number, c.label) for c in caps] == [("tabela", 1, "tab:um"), ("figura", 1, "fig:c"),
                                                           ("tabela", 2, "tab:dois")]
    assert L.build(si)["toc"] == [(1, "A"), (2, "Table S1. Um"), (2, "Figure S1. Curva"), (2, "Table S2. Dois")]
    main = D.read(write(tmp_path / "main.tex", "\\section{Intro}\\label{sec:i}\n"
                                               "Ver \\cref{tab:um,fig:c} e Table~S2 e \\ref{sec:i}.\n"))
    res = L.build(si, [main])
    assert res["problems"] == ["Sem alvo: si.tex linha 5 usa \\ref{tab:fantasma}, sem \\label em nenhum dos arquivos."]


def test_latex_ultima_tabela_citada_por_ref(tmp_path):
    si = D.read(write(tmp_path / "si.tex", "\\begin{table}\\caption{Um}\\label{t1}\\end{table}\n"
                                           "\\begin{table}\\caption{Dois}\\label{t2}\\end{table}\n"))
    main = D.read(write(tmp_path / "main.tex", "Ver \\ref{t1}.\n"))
    assert L.build(si, [main])["problems"] == [
        "Nunca citada: Tabela S2 (linha 2 da SI) não aparece no texto principal.",
        "Última tabela citada no texto principal: S1; última legenda de tabela da SI: S2."]


def test_saida_nunca_docx_nem_por_cima_da_entrada(tmp_path):
    si = write(tmp_path / "si.md", SI_MD)
    assert "nunca grava .docx" in (L.output_path_ok(tmp_path / "x.DOCX", [si]) or "")
    assert "um dos arquivos lidos" in (L.output_path_ok(tmp_path / "." / "si.md", [si]) or "")
    assert L.output_path_ok(tmp_path / "lista.md", [si]) is None


# --------------------------------------------------------------------------- #
# lista-si na linha de comando
# --------------------------------------------------------------------------- #

def test_cli_lista_si_ok_problema_e_erro(tmp_path, capsys):
    si = write(tmp_path / "si.md", SI_MD)
    main = write(tmp_path / "main.md", "Tables S1–S2 e Figures S1 and S2.\n")
    assert cli_main(["lista-si", str(si), "--principal", str(main)]) == 0
    out = capsys.readouterr().out
    assert "- Métodos\n  - Table S1. Primeira" in out and "Referências da SI sem problemas." in out
    write(tmp_path / "main.md", "Table S1.\n")
    assert cli_main(["lista-si", str(si), "--principal", str(main)]) == 1
    assert "PROBLEMA  Última tabela citada" in capsys.readouterr().out
    assert cli_main(["lista-si", str(si)]) == 0
    assert "Sem --principal" in capsys.readouterr().out
    assert cli_main(["lista-si", str(tmp_path / "nada.md")]) == 2
    assert cli_main(["lista-si", str(make_docx(tmp_path / "mau.docx", _p("x"), extra={"../x": "y"}))]) == 2
    assert "caminho estranho" in capsys.readouterr().err


def test_cli_lista_si_grava_md_ou_tex_e_recusa_docx_ou_a_entrada(tmp_path, capsys):
    si = make_docx(tmp_path / "si.docx", _p("Seção", "Heading1") + _p("Table S1. Alfa & beta"))
    assert cli_main(["lista-si", str(si), "--formato", "tex", "--saida", str(tmp_path / "lista.tex")]) == 0
    assert "\\item Table S1. Alfa \\& beta" in (tmp_path / "lista.tex").read_text(encoding="utf-8")
    before = si.read_bytes()
    assert cli_main(["lista-si", str(si), "--saida", str(tmp_path / "out.docx")]) == 2
    assert cli_main(["lista-si", str(si), "--saida", str(si)]) == 2
    assert "Saída recusada" in capsys.readouterr().err
    assert si.read_bytes() == before and not (tmp_path / "out.docx").exists()


def test_cli_lista_si_sem_sequencia_de_controle_na_tela(tmp_path, capsys):
    si = write(tmp_path / "si.md", "# \x1b]0;titulo\x07Seção\nTable S1. a\nVer Table S4\x1b[2J.\n")
    assert cli_main(["lista-si", str(si)]) == 1
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out and "Tabela S4" in out


# --------------------------------------------------------------------------- #
# marcadores
# --------------------------------------------------------------------------- #

@pytest.fixture
def root(tmp_path):
    base = tmp_path / "raiz"
    (base / "saidas" / "sub").mkdir(parents=True)
    for name in ("a.out", "b.out", "sub/c.out"):
        (base / "saidas" / name).write_text("x")
    return base


def _one(text: str, root: Path, today: dt.date = TODAY) -> MK.Marker:
    doc = D.Document(Path("m.md"), "md", (), (D.Block("texto", text, "linha 1"),))
    found = MK.check(doc, root, today)
    assert len(found) == 1
    return found[0]


@pytest.mark.parametrize("cond, status", [
    ('contagem("saidas/*.out") != 3', "vencido"),
    ('contagem("saidas/*.out") == 2', "vencido"),
    ('contagem("saidas/*.out") != 2', "pendente"),
    ('contagem("saidas/**/*.out") >= 3', "vencido"),
    ('contagem("saidas/**/*.out") > 3', "pendente"),
    ('contagem("saidas/*.out")<3', "vencido"),
    ('contagem("saidas/*.log") <= 0', "vencido"),
    ('existe("saidas/sub/c.out")', "vencido"),
    ('existe("saidas/nada.out")', "pendente"),
    ("data >= 2026-12-14", "vencido"),
    ("data > 2026-12-14", "pendente"),
    ("data < 2027-01-01", "vencido"),
    ("data == 2026-12-14", "vencido"),
])
def test_condicoes_da_lista_fechada(root, cond, status):
    m = _one(f"Trecho [vira 3 sistemas quando {cond}] fim.", root)
    assert (m.status, m.target, m.condition) == (status, "3 sistemas", cond)


@pytest.mark.parametrize("cond", [
    "__import__('os').system('x')",
    "1 == 1",
    'contagem("saidas/*.out") != 3 or True',
    'contagem("saidas/*.out")',
    "contagem(saidas/*.out) != 3",
    'existe("x") and existe("y")',
    "data != 2026-12-14",
    "data >= 2026-02-30",
    "data >= 14/12/2026",
    'contagem("../*") != 0',
    'contagem("/etc/*") != 0',
    'existe("~/.ssh")',
    'existe("C:/x")',
    'existe("saidas\\\\a.out")',
    'existe("saidas/../../fora")',
])
def test_condicao_fora_da_lista_ou_insegura_fica_ilegivel(root, cond):
    assert _one(f"[vira X quando {cond}]", root).status == "ilegivel"


@pytest.mark.parametrize("text", ["[vira X]", "[vira quando data >= 2026-01-01]", "[vira X quando]",
                                  "[virar X quando data >= 2026-01-01]"])
def test_marcador_fora_da_sintaxe(root, text):
    doc = D.Document(Path("m.md"), "md", (), (D.Block("texto", text, "linha 1"),))
    found = MK.check(doc, root, TODAY)
    assert [m.status for m in found] == ([] if text.startswith("[virar") else ["ilegivel"])


def test_aspas_curvas_e_simbolos_do_word(root):
    m = _one("[vira X quando contagem(\u201csaidas/*.out\u201d) \u2265 2]", root)
    assert m.status == "vencido"
    assert _one("[vira X quando data \u2264 2026-12-13]", root).status == "pendente"
    assert _one("[vira X quando contagem(\u201csaidas/*.out\u201d) \u2260 2]", root).status == "pendente"


def test_glob_preso_a_raiz_nao_conta_link_para_fora(root, tmp_path):
    outside = tmp_path / "fora"
    outside.mkdir()
    for i in range(5):
        (outside / f"x{i}.out").write_text("x")
    os.symlink(outside / "x0.out", root / "saidas" / "link.out")
    os.symlink(outside, root / "saidas" / "pasta_fora")
    assert MK.count(root, "saidas/*.out") == 2
    assert MK.count(root, "saidas/**/*.out") == 3
    assert MK.count(root, "saidas/pasta_fora/*.out") == 0
    assert MK.exists(root, "saidas/link.out") is False
    assert MK.exists(root, "saidas/pasta_fora") is False


def test_contagem_para_no_teto(root, monkeypatch):
    monkeypatch.setattr(MK, "MAX_MATCHES", 1)
    m = _one('[vira X quando contagem("saidas/**/*.out") > 1]', root)
    assert m.status == "vencido" and "mais de 1" in m.detail
    assert MK.count(root, "saidas/**/*.out") == 2      # parou no teto + 1, sem andar o resto


def test_varios_marcadores_na_linha_e_no_comentario_do_latex(tmp_path, root):
    tex = write(tmp_path / "a.tex", "Texto [vira A quando data >= 2026-01-01] e [vira B quando data >= 2099-01-01].\n"
                                    "% [vira C quando existe(\"saidas\")]\n")
    found = MK.check(D.read(tex), root, TODAY)
    assert [(m.target, m.status, m.where) for m in found] == [("A", "vencido", "linha 1"), ("B", "pendente", "linha 1"),
                                                              ("C", "vencido", "linha 2")]


def test_marcadores_no_docx_paragrafo_e_comentario(tmp_path, root):
    path = make_docx(tmp_path / "a.docx", _p("Temos [vira dez quando contagem(\u201csaidas/*.out\u201d) == 2] casos"),
                     comments=_comments("[vira Y quando data >= 2030-01-01]"))
    found = MK.check(D.read(path), root, TODAY)
    assert [(m.target, m.status, m.where) for m in found] == [("dez", "vencido", "parágrafo 1"),
                                                              ("Y", "pendente", "comentário 1")]


def test_cli_marcadores_codigos_de_saida(tmp_path, root, capsys):
    doc = write(root / "texto.md", "[vira X quando data >= 2030-01-01]\n")
    assert cli_main(["marcadores", str(doc), "--hoje", "2026-12-14"]) == 0
    assert "0 vencido(s)" in capsys.readouterr().out
    assert cli_main(["marcadores", str(doc), "--hoje", "2030-01-01"]) == 1
    assert "VENCIDO" in capsys.readouterr().out
    write(root / "dois.md", '[vira Y quando contagem("saidas/*.out") == 2]\n')
    assert cli_main(["marcadores", str(doc), str(root / "dois.md"), "--hoje", "2026-12-14"]) == 1
    other = tmp_path / "outro"
    other.mkdir()
    assert cli_main(["marcadores", str(root / "dois.md"), "--raiz", str(other), "--hoje", "2026-12-14"]) == 0
    assert cli_main(["marcadores", str(doc), "--hoje", "14/12/2026"]) == 2
    assert cli_main(["marcadores", str(doc), "--raiz", str(tmp_path / "nao_existe")]) == 2
    assert cli_main(["marcadores", str(tmp_path / "nada.md")]) == 2
    write(root / "mau.md", "[vira X quando 1 == 1]\n")
    assert cli_main(["marcadores", str(root / "mau.md")]) == 1
    assert "ILEGÍVEL" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# rodada 2: .docx estragado (não hostil), regex do LaTeX em tempo linear, defesas
# --------------------------------------------------------------------------- #

def _plain_docx(tmp_path: Path, name: str = "estragado.docx") -> Path:
    return make_docx(tmp_path / name, _p("Table S1. Alfa"), styles=None)


def _deflate_broken(path: Path) -> Path:
    """Primeiro byte do fluxo deflate de word/document.xml = 0xFF (bloco de tipo reservado → zlib.error)."""
    data = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as zf:
        info = zf.getinfo("word/document.xml")
    off = info.header_offset
    start = off + 30 + int.from_bytes(data[off + 26:off + 28], "little") + int.from_bytes(data[off + 28:off + 30],
                                                                                         "little")
    data[start] = 0xFF
    path.write_bytes(bytes(data))
    return path


def _central_patch(path: Path, field: int, value: bytes) -> Path:
    """Troca um campo de todos os cabeçalhos do diretório central (assinatura PK\\x01\\x02)."""
    data = bytearray(path.read_bytes())
    i = data.find(b"PK\x01\x02")
    while i != -1:
        data[i + field:i + field + len(value)] = value
        i = data.find(b"PK\x01\x02", i + 4)
    path.write_bytes(bytes(data))
    return path


def _bad_utf8_name(tmp_path: Path) -> Path:
    path = make_docx(tmp_path / "nome.docx", _p("x"), styles=None, extra={"word/xZ.xml": "x"})
    data = path.read_bytes().replace(b"word/xZ.xml", b"word/x\xff.xml")
    path.write_bytes(data)
    return _central_patch(path, 8, (0x800).to_bytes(2, "little"))    # bit 11: nome em UTF-8


@pytest.mark.parametrize("damage, match", [
    (lambda tp: _deflate_broken(_plain_docx(tp)), "ilegível"),
    (lambda tp: _central_patch(_plain_docx(tp), 6, (99).to_bytes(2, "little")), "não é um .docx"),  # versão 9.9
    (_bad_utf8_name, "não é um .docx"),
])
def test_docx_estragado_vira_erro_de_documento(tmp_path, damage, match):
    with pytest.raises(D.DocumentError, match=match):
        D.read(damage(tmp_path))


@pytest.mark.parametrize("compression", [zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA,
                                         zipfile.ZIP_STORED])
def test_docx_fuzz_de_bytes_trocados_so_da_erro_de_documento(tmp_path, compression):
    import random

    rng = random.Random(1621)
    base = make_docx(tmp_path / "base.docx", _p("Seção", "Heading1") + _p("Table S1. Alfa") + _p("Ver Table S1."),
                     comments=_comments("[vira X quando data >= 2030-01-01]"), compression=compression).read_bytes()
    target = tmp_path / "f.docx"
    for _ in range(200):
        data = bytearray(base)
        for _ in range(rng.randint(1, 8)):
            data[rng.randrange(len(data))] = rng.randrange(256)
        target.write_bytes(bytes(data))
        try:
            D.read(target)
        except D.DocumentError:
            pass


@pytest.mark.parametrize("command", ["lista-si", "marcadores"])
def test_cli_docx_estragado_sai_com_2_sem_traceback(tmp_path, capsys, command):
    path = _deflate_broken(_plain_docx(tmp_path))
    assert cli_main([command, str(path)]) == 2
    assert "ilegível" in capsys.readouterr().err
    path = _central_patch(_plain_docx(tmp_path, "versao.docx"), 6, (99).to_bytes(2, "little"))
    assert cli_main([command, str(path)]) == 2
    assert "não é um .docx" in capsys.readouterr().err


@pytest.mark.parametrize("opener", ["\\section[", "\\captionof{table}[", "\\caption["])
def test_latex_argumento_opcional_sem_fecho_nao_trava(tmp_path, opener):
    text = opener * (1_000_000 // len(opener)) + "\n\\section{Fim}\n"
    t0 = time.perf_counter()
    doc = D.read(write(tmp_path / "grande.tex", text))
    assert time.perf_counter() - t0 < 2.0
    assert [b.text for b in doc.blocks if b.kind == "titulo"] == ["Fim"]


def test_latex_argumento_opcional_curto_continua_lido(tmp_path):
    doc = D.read(write(tmp_path / "a.tex", "\\section[curto]{Longo}\n\\begin{table}\n"
                                           "\\caption[" + "c" * 300 + "]{Legenda}\n\\end{table}\n"))
    assert [(b.kind, b.text) for b in doc.blocks if b.kind != "texto"] == [("titulo", "Longo"),
                                                                           ("legenda", "Legenda")]


def test_legenda_citada_so_dentro_da_si_e_nunca_citada(tmp_path):
    si = _si(tmp_path, "Table S1. a\nTable S2. b\nComo na Table S2.\n")
    main = D.read(write(tmp_path / "main.md", "Table S1.\n"))
    problems = L.build(si, [main])["problems"]
    assert "Nunca citada: Tabela S2 (linha 2 da SI) não aparece no texto principal." in problems


def test_existe_com_caminho_absoluto_fica_ilegivel(root):
    assert _one('[vira X quando existe("/etc")]', root).status == "ilegivel"


def test_cli_lista_si_ref_com_sequencia_de_controle_limpa_na_tela(tmp_path, capsys):
    si = write(tmp_path / "si.tex", "\\begin{table}\n\\caption{Alfa}\\label{tab:a}\n\\end{table}\n"
                                    "Ver \\ref{tab:\x1b[2Jx}.\n")
    assert cli_main(["lista-si", str(si)]) == 1
    out = capsys.readouterr().out
    assert "PROBLEMA  Sem alvo" in out and "\\ref{tab:" in out and "\x1b" not in out


# --------------------------------------------------------------------------- #
# rodada 3: argumento opcional em duas linhas, espaços sem "{", razão só acima de 1 MB
# --------------------------------------------------------------------------- #

def test_latex_argumento_opcional_em_duas_linhas_e_com_espacos(tmp_path):
    doc = D.read(write(tmp_path / "a.tex", "\\section[curto\nem duas]{Longo}\n\\section [x] {T}\n\\begin{table}\n"
                                           "\\caption[resumo\nda tabela]{Legenda}\\label{tab:a}\n\\end{table}\n"))
    assert [(b.kind, b.text) for b in doc.blocks if b.kind != "texto"] == [("titulo", "Longo"), ("titulo", "T"),
                                                                           ("legenda", "Legenda")]


@pytest.mark.parametrize("opener", ["\\section", "\\caption", "\\captionof{table}"])
def test_latex_espacos_sem_chave_nao_travam(tmp_path, opener):
    text = opener + " " * 1_000_000 + "x\n\\section{Fim}\n"
    t0 = time.perf_counter()
    doc = D.read(write(tmp_path / "espacos.tex", text))
    assert time.perf_counter() - t0 < 2.0
    assert [b.text for b in doc.blocks if b.kind == "titulo"] == ["Fim"]


def test_docx_razao_alta_abaixo_de_1_mb_e_aceita(tmp_path):
    body = _p("Table S1. Alfa") + "<!-- " + " " * 500_000 + " -->"       # ~500 KB que comprime > 100×
    path = make_docx(tmp_path / "a.docx", body)
    with zipfile.ZipFile(path) as zf:
        info = zf.getinfo("word/document.xml")
    assert info.file_size / info.compress_size > D.MAX_RATIO
    assert [b.text for b in D.read(path).blocks] == ["Table S1. Alfa"]


def test_docx_nome_invalido_so_no_cabecalho_local_vira_ilegivel(tmp_path):
    """Diretório central íntegro; o cabeçalho local da parte diz UTF-8 e traz byte inválido (UnicodeDecodeError)."""
    path = _plain_docx(tmp_path)
    data = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as zf:
        off = zf.getinfo("word/document.xml").header_offset
    assert data[off:off + 4] == b"PK\x03\x04"
    data[off + 6:off + 8] = (int.from_bytes(data[off + 6:off + 8], "little") | 0x800).to_bytes(2, "little")
    data[off + 30 + len("word/")] = 0xFF                      # "word/document.xml" → "word/\xffocument.xml"
    path.write_bytes(bytes(data))
    with pytest.raises(D.DocumentError, match="ilegível"):
        D.read(path)
