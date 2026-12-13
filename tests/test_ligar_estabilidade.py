"""Veredito da análise de estabilidade ligado ao cálculo-alvo por chaves automáticas, não pelo nome da pasta.

Tudo aqui é inventado: saídas mínimas no formato do ORCA, com elementos fictícios (``X``, ``Y``), palavras-chave
fictícias (``OpcaoX``), versão fictícia e números arbitrários, sem método, base ou sistema real."""

from __future__ import annotations

import pytest

from polycalc import cli
from polycalc.pipeline import stability_link as SL

ATOMS = [("X", 0.0, 0.0, 0.0), ("Y", 1.234567, 0.0, 0.0), ("Y", -0.5, 0.987654, 0.0)]
RECIPE = """# receita fictícia da análise
! OpcaoX OpcaoY PAL4
%maxcore 1000
%scf
  STABPerform true
  MaxIter 77
end
* xyz 0 1
X 0.0 0.0 0.0
Y 1.2 0.0 0.0
*
"""
ECHO = ["! OpcaoX OpcaoY PAL4", "%maxcore 1000", "%scf", "  STABPerform true", "  MaxIter 77", "end", "* xyz 0 1",
        "X 0.0 0.0 0.0", "Y 1.2 0.0 0.0", "*"]


def out(*, echo=None, atoms=None, version="9.9.9", stability=True, verdict="stable", analyses=None, decimals=6):
    """Saída sintética do ORCA: cabeçalho com a versão, eco da entrada, geometria e (opcional) a análise."""
    lines = ["                                 * O   R   C   A *", ""]
    if version is not None:
        lines += [f"                 Program Version {version} -  RELEASE  -", ""]
    echo = ECHO if echo is None else echo
    # o ORCA ecoa a última linha com o mesmo prefixo das linhas da entrada
    lines += ["INPUT FILE", "=" * 40, *(f"|  {n:>2}> {t}" for n, t in enumerate(echo, 1)),
              f"|  {len(echo) + 1:>2}>                          ****END OF INPUT****", ""]
    if atoms is not False:
        lines += ["---------------------------------", "CARTESIAN COORDINATES (ANGSTROEM)",
                  "---------------------------------",
                  *(f"  {s:<2} {x:12.{decimals}f} {y:12.{decimals}f} {z:12.{decimals}f}"
                    for s, x, y, z in (atoms or ATOMS)), ""]
    for k, word in enumerate(analyses or ([verdict] if stability else [])):
        if k:
            lines += ["Restart requested: following the lowest eigenvector", ""]
        lines += ["WAVEFUNCTION STABILITY ANALYSIS", "  E(  0) =   0.0123 Eh"]
        if word:
            lines.append(f"Wavefunction is {word}")
        lines.append("")
    lines.append("                             ****ORCA TERMINATED NORMALLY****")
    return "\n".join(lines) + "\n"


@pytest.fixture
def files(tmp_path):
    def make(stab=None, target=None, recipe=RECIPE, stab_dir="cadeia", target_dir="cadeia"):
        (tmp_path / stab_dir).mkdir(exist_ok=True)
        (tmp_path / target_dir).mkdir(exist_ok=True)
        s, t, r = tmp_path / stab_dir / "estab.out", tmp_path / target_dir / "alvo.out", tmp_path / "receita.inp"
        s.write_text(out() if stab is None else stab)
        t.write_text(out(stability=False) if target is None else target)
        r.write_text(recipe)
        return s, t, r
    return make


def keys(result):
    return {k["chave"]: k for k in result["chaves"]}


# ---------------------------------------------------------------- tudo bate


def test_tudo_bate_liga_o_veredito(files):
    result = SL.link(*files())
    assert result["ligado"] is True and result["estado"] == SL.LINKED and result["motivo"] is None
    assert result["veredito"] == result["veredito_ligado"] == "estável"
    assert all(k["resultado"] == SL.MATCH for k in result["chaves"])
    geo = keys(result)[SL.KEY_GEOMETRY]
    assert geo["hash_estabilidade"] == geo["hash_alvo"] and len(geo["hash_alvo"]) == 64
    assert keys(result)[SL.KEY_VERSION]["versao_alvo"] == "9.9.9"
    assert result["analises"][0]["em"].endswith("estab.out:26")


def test_instavel_ligado_sai_instavel(files):
    result = SL.link(*files(stab=out(verdict="unstable")))
    assert result["ligado"] and result["veredito_ligado"] == "instável"


def test_forma_da_entrada_nao_importa(files):
    """Ordem das palavras-chave, maiúsculas, bloco numa linha só, ``=``, comentários, recursos e o arquivo da
    geometria no lugar das coordenadas: a mesma receita."""
    echo = ["!opcaoy   OPCAOX  # comentário", "! PAL16", "%pal nprocs 16 end", "%maxcore 9000",
            "%scf stabperform true maxiter = 77 end", "* xyzfile 0 1 outra.xyz"]
    assert SL.link(*files(stab=out(echo=echo)))["ligado"]


def test_ignorar_acrescenta_palavras_e_blocos(files):
    echo = [*ECHO[:1], "! OpcaoZ", "%extra", "  Nada 1", "end", *ECHO[1:]]
    assert not SL.link(*files(stab=out(echo=echo)))["ligado"]
    assert SL.link(*files(stab=out(echo=echo)), ignore=("opcaoz", "%EXTRA"))["ligado"]


def test_bloco_coords_ignora_as_coordenadas_mas_nao_a_carga():
    def recipe(charge, x):
        lines = ["! OpcaoX", "%coords", "  CTyp xyz", f"  Charge {charge}", "  Mult 1", "  Coords",
                 f"    X {x} 0.0 0.0", "  end", "end", "%scf MaxIter 5 end"]
        return SL.parse_input([(t, n) for n, t in enumerate(lines, 1)])
    a, b, c = recipe(0, 0.0), recipe(0, 9.9), recipe(1, 0.0)
    assert a == b and a.words != c.words
    assert [w for w, _ in a.words] == ["%coords", "charge", "0", "mult", "1", "%scf", "maxiter", "5", "end"]


def test_fim_do_eco_com_prefixo_nao_entra_na_entrada():
    """O ORCA ecoa ``|  nn>  ****END OF INPUT****``; ela não é da entrada e não pode virar diferença."""
    echo = SL.echo_lines(out())
    assert [t for t, _ in echo] == ECHO
    words = [w for w, _ in SL.parse_input(echo).words]
    assert not any("end of input" in w or "****" in w for w in words)


def test_linha_so_com_igual_nao_derruba(files):
    recipe = RECIPE.replace("  MaxIter 77\n", "  MaxIter 77\n  =\n")
    echo = [*ECHO[:5], "  = =", *ECHO[5:]]
    assert SL.link(*files(stab=out(echo=echo), recipe=recipe))["ligado"]
    assert SL.parse_input([("=", 1), ("! OpcaoX", 2)]).keywords == {"OPCAOX": 2}


def test_entrada_grande_compara_em_tempo_linear(files):
    """Palavras repetidas não deixam a comparação quadrática (o eco e a receita diferem só no fim)."""
    import time
    many = ["%extra"] + ["  Valor 1"] * 60000 + ["end"]
    recipe = RECIPE + "\n".join(many) + "\n"
    echo = [*ECHO, *many[:-2], "  Valor 2", "end"]
    start = time.perf_counter()
    key = keys(SL.link(*files(stab=out(echo=echo), recipe=recipe)))[SL.KEY_INPUT]
    assert time.perf_counter() - start < 5.0
    assert key["resultado"] == SL.MISMATCH and "«2» na saída, «1» na receita" in key["motivo"]
    out_cite, recipe_cite = key["em"].split(", ")
    assert out_cite.endswith("estab.out:60017") and recipe_cite.endswith("receita.inp:60012")


# ---------------------------------------------------------------- reinício do SCF e análise interrompida


def test_reinicio_vale_o_veredito_da_ultima_analise(files):
    result = SL.link(*files(stab=out(analyses=["unstable", "stable"])))
    assert result["ligado"] and result["reiniciou"] is True
    assert [a["veredito"] for a in result["analises"]] == ["instável", "estável"]
    assert result["analises"][0]["em"].endswith("estab.out:26") and result["analises"][1]["em"].endswith("estab.out:32")
    assert result["veredito"] == result["veredito_ligado"] == "estável"


def test_segunda_analise_interrompida_nao_liga(files):
    result = SL.link(*files(stab=out(analyses=["unstable", None])))
    assert not result["ligado"] and result["veredito_ligado"] is None and "não traz o veredito" in result["motivo"]
    assert [a["veredito"] for a in result["analises"]] == ["instável", None]   # um registro por título


# ---------------------------------------------------------------- eco diferente


def test_palavra_chave_diferente_nao_liga_e_cita_arquivo_e_linha(files):
    echo = ["! OpcaoX OpcaoW", *ECHO[1:]]
    result = SL.link(*files(stab=out(echo=echo)))
    key = keys(result)[SL.KEY_INPUT]
    assert not result["ligado"] and result["veredito_ligado"] is None and key["resultado"] == SL.MISMATCH
    assert "só na saída: OPCAOW" in key["motivo"] and "só na receita: OPCAOY" in key["motivo"]
    out_cite, recipe_cite = key["em"].split(", ")
    assert out_cite.endswith("estab.out:7") and recipe_cite.endswith("receita.inp:2")
    assert result["veredito"] == "estável"   # a análise diz o que diz; só não vale para o alvo


def test_bloco_diferente_nao_liga(files):
    echo = [e.replace("77", "78") for e in ECHO]
    key = keys(SL.link(*files(stab=out(echo=echo))))[SL.KEY_INPUT]
    assert key["resultado"] == SL.MISMATCH and "«78» na saída, «77» na receita" in key["motivo"]
    out_cite, recipe_cite = key["em"].split(", ")
    assert out_cite.endswith("estab.out:11") and recipe_cite.endswith("receita.inp:6")


def test_carga_diferente_nao_liga(files):
    echo = [e.replace("* xyz 0 1", "* xyz 1 2") for e in ECHO]
    assert keys(SL.link(*files(stab=out(echo=echo))))[SL.KEY_INPUT]["resultado"] == SL.MISMATCH


def test_sem_eco_falta(files):
    result = SL.link(*files(stab=out(echo=[])))
    assert keys(result)[SL.KEY_INPUT]["resultado"] == SL.MISSING and not result["ligado"]
    assert not result["nao_bate"]


# ---------------------------------------------------------------- geometria diferente


def test_geometria_deslocada_nao_liga(files):
    moved = [ATOMS[0], ("Y", 1.244567, 0.0, 0.0), ATOMS[2]]
    key = keys(SL.link(*files(target=out(stability=False, atoms=moved))))[SL.KEY_GEOMETRY]
    assert key["resultado"] == SL.MISMATCH and "desvio máximo 1.00e-02 Å" in key["motivo"]
    assert key["hash_estabilidade"] != key["hash_alvo"]


def test_tolerancia_da_geometria_e_configuravel(files):
    moved = [ATOMS[0], ("Y", 1.244567, 0.0, 0.0), ATOMS[2]]
    assert SL.link(*files(target=out(stability=False, atoms=moved)), tol_A=0.02)["ligado"]
    with pytest.raises(SL.StabilityLinkError):
        SL.link(*files(), tol_A=-1.0)


def test_outros_atomos_e_geometria_ausente(files):
    other = [("Y", 0.0, 0.0, 0.0), *ATOMS[1:]]
    key = keys(SL.link(*files(target=out(stability=False, atoms=other))))[SL.KEY_GEOMETRY]
    assert key["resultado"] == SL.MISMATCH and "outra molécula" in key["motivo"]
    key = keys(SL.link(*files(stab=out(atoms=False))))[SL.KEY_GEOMETRY]
    assert key["resultado"] == SL.MISSING and "estab.out" in key["motivo"]


def test_geometria_com_poucas_casas_falta(files):
    result = SL.link(*files(target=out(stability=False, decimals=1)))
    key = keys(result)[SL.KEY_GEOMETRY]
    assert key["resultado"] == SL.MISSING and "poucas casas" in key["motivo"] and not result["nao_bate"]


# ---------------------------------------------------------------- versão diferente


def test_versao_diferente_nao_liga(files):
    result = SL.link(*files(target=out(stability=False, version="9.9.8")))
    key = keys(result)[SL.KEY_VERSION]
    assert key["resultado"] == SL.MISMATCH and "9.9.9 × 9.9.8" in key["motivo"] and result["nao_bate"]
    assert key["em"].endswith("alvo.out:3") and "estab.out:3" in key["em"]


def test_versao_ausente_falta(files):
    key = keys(SL.link(*files(stab=out(version=None))))[SL.KEY_VERSION]
    assert key["resultado"] == SL.MISSING


# ---------------------------------------------------------------- o nome da pasta não importa


def test_pasta_com_nome_do_alvo_mas_conteudo_de_outro_nao_liga(files):
    moved = [ATOMS[0], ("Y", 2.0, 0.0, 0.0), ATOMS[2]]
    result = SL.link(*files(stab=out(atoms=moved), stab_dir="alvo", target_dir="alvo"))
    assert not result["ligado"]


def test_pasta_com_outro_nome_e_mesmo_conteudo_liga(files):
    assert SL.link(*files(stab_dir="outro_calculo_qualquer", target_dir="alvo"))["ligado"]


# ---------------------------------------------------------------- análise ausente ou incompleta


def test_stabperform_so_na_entrada_nao_liga(files):
    result = SL.link(*files(stab=out(stability=False)))
    assert not result["ligado"] and result["veredito"] is None and "não traz a análise" in result["motivo"]


def test_analise_sem_veredito_nao_liga(files):
    result = SL.link(*files(stab=out(verdict=None)))
    assert not result["ligado"] and result["veredito"] is None and "não traz o veredito" in result["motivo"]


def test_entradas_invalidas(files, tmp_path):
    with pytest.raises(SL.StabilityLinkError, match="não tem palavras-chave"):
        SL.link(*files(recipe="# só comentário\n* xyz 0 1\nX 0 0 0\n*\n"))
    s, t, r = files()
    link = tmp_path / "atalho.out"
    link.symlink_to(s)
    with pytest.raises(SL.StabilityLinkError, match="atalho"):
        SL.link(link, t, r)
    with pytest.raises(SL.StabilityLinkError, match="não encontrad"):
        SL.link(tmp_path / "nao_existe.out", t, r)


def test_linha_citada_conta_como_o_editor(files):
    """Um ``\\r`` solto na saída não desloca a linha citada (leitura binária, como no ``mesma-funcao-de-onda``)."""
    s, t, r = files()
    s.write_bytes(s.read_bytes().replace(b"* O   R   C   A *", b"* O \r R C A *", 1).replace(b"OpcaoY PAL4", b"OpcaoW",
                                                                                              1))
    assert keys(SL.link(s, t, r))[SL.KEY_INPUT]["em"].startswith(f"{s}:7")


# ---------------------------------------------------------------- linha de comando


def test_cli_codigos_de_saida(files, capsys):
    s, t, r = files()
    assert cli.main(["ligar-estabilidade", str(s), str(t), "--receita", str(r)]) == 0
    assert "LIGADO: o veredito (estável)" in capsys.readouterr().out
    t.write_text(out(stability=False, version="9.9.8"))
    assert cli.main(["ligar-estabilidade", str(s), str(t), "--receita", str(r)]) == 1
    assert "NÃO LIGADO (sem decisão)" in capsys.readouterr().out
    t.write_text(out(stability=False, atoms=False))
    assert cli.main(["ligar-estabilidade", str(s), str(t), "--receita", str(r)]) == 2
    assert cli.main(["ligar-estabilidade", str(s), str(t), "--receita", str(r), "--tol-A", "5"]) == 2
    assert "Tolerância inválida" in capsys.readouterr().err
