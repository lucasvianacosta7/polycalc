"""Seleção por regra (medida com limiar) no manifesto e a segunda conformação que só gira o diedro.

Moléculas genéricas (tiofeno e furano) e números claramente inventados: nenhum valor, limiar ou medida vem de pesquisa.
"""

from __future__ import annotations

import csv
import io
import itertools
import json
import math
import shutil
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from polycalc.chem import torsions as T
from polycalc.chem.oligomer import build_oligomer
from polycalc.cli import main
from polycalc.config import load_settings
from polycalc.db import Database
from polycalc.db.migrate import ensure_schema
from polycalc.pipeline import geometry as GEOM
from polycalc.pipeline import geometry_store as G
from polycalc.pipeline import patterns as CP
from polycalc.pipeline import rule_selection as RS
from polycalc.pipeline import service as P
from polycalc.pipeline.schema import STAGES, validate_config
from polycalc.runners import InlineRunner
from polycalc.services import datasets
from polycalc.services import structures as S

pytest.importorskip("rdkit")

THIOPHENE = "[*:1]c1ccc([*:2])s1"
CSV = f"mol_name,smiles_F*\nTH,{THIOPHENE}\nFUR,[*:1]c1ccc([*:2])o1\n"


def rule(**change) -> dict:
    doc = {"medida": {"nome": "nota inventada", "definicao": "número de exemplo, sem sentido físico", "unidade": "pontos"},
           "limiar": 1000, "comparacao": "abaixo",
           "casos": [{"nome": "TH", "valor": 1}, {"nome": "FUR", "valor": 2000}]}
    doc.update(change)
    return {k: v for k, v in doc.items() if v is not None}


# --------------------------------------------------------------------------- a regra


@pytest.mark.parametrize(("comparison", "chosen", "tie"), [
    ("abaixo", ["menor"], "não selecionado"), ("abaixo_ou_igual", ["menor", "igual"], "selecionado"),
    ("acima", ["maior"], "não selecionado"), ("acima_ou_igual", ["igual", "maior"], "selecionado")])
def test_comparacao_e_valor_igual_ao_limiar(comparison, chosen, tie):
    cases = [{"nome": "menor", "valor": 999.5}, {"nome": "igual", "valor": 1000.0}, {"nome": "maior", "valor": 1000.5}]
    out = RS.evaluate(RS.validate(rule(comparacao=comparison, casos=cases)))
    assert out["selecionados"] == chosen and out["valor_igual_ao_limiar"] == tie
    assert [c["igual_ao_limiar"] for c in out["casos"]] == [False, True, False]


def test_caso_sem_valor_aparece_com_o_motivo_e_nao_como_nao_selecionado():
    cases = [{"nome": "TH", "valor": 1}, {"nome": "FUR", "sem_valor": "medida não feita"}, {"nome": "PIR", "valor": 5000}]
    out = RS.evaluate(RS.validate(rule(casos=cases)))
    fur = out["casos"][1]
    assert (fur["situacao"], fur["motivo_sem_valor"], fur["valor"], fur["selecionado"]) == (
        "sem valor", "medida não feita", None, False)
    assert out["contagem"] == {"casos": 3, "selecionado pela regra": 1, "incluído à mão": 0, "não selecionado": 1,
                               "sem valor": 1}
    row = list(csv.DictReader(io.StringIO(RS.table_csv(out))))[1]
    assert (row["situacao"], row["motivo_sem_valor"], row["valor"], row["igual_ao_limiar"]) == (
        "sem valor", "medida não feita", "", "")


def test_inclusao_manual_tem_campo_proprio_com_data_e_motivo():
    cases = [*rule()["casos"], {"nome": "PIR", "sem_valor": "medida não feita"}]
    hand = [{"nome": "FUR", "data": "2020-02-29", "motivo": "controle"}, {"nome": "PIR", "data": "2020-03-01", "motivo": "x"}]
    out = RS.evaluate(RS.validate(rule(casos=cases, manuais=hand)))
    assert out["selecionados"] == ["TH", "FUR", "PIR"] and out["manuais"] == hand
    th, fur, pir = out["casos"]
    assert (th["situacao"], th["data_inclusao"], th["motivo_inclusao"]) == ("selecionado pela regra", None, None)
    assert (fur["situacao"], fur["data_inclusao"], fur["motivo_inclusao"], fur["valor"]) == (
        "incluído à mão", "2020-02-29", "controle", 2000)
    assert (pir["situacao"], pir["motivo_sem_valor"]) == ("incluído à mão", "medida não feita")


def test_tabela_pronta_traz_medida_limiar_e_neutraliza_formula():
    cases = [{"nome": "=A1", "valor": -5}, {"nome": "TH", "valor": 2000}]
    out = RS.evaluate(RS.validate(rule(casos=cases)))
    rows = list(csv.DictReader(io.StringIO(RS.table_csv(out))))
    assert list(rows[0]) == list(RS.TABLE_COLUMNS)
    assert [(r["caso"], r["valor"], r["selecionado"]) for r in rows] == [("'=A1", "-5", "sim"), ("TH", "2000", "não")]
    assert {(r["medida"], r["definicao"], r["unidade"], r["comparacao"], r["limiar"]) for r in rows} == {
        ("nota inventada", "número de exemplo, sem sentido físico", "pontos", "abaixo", "1000")}
    assert RS.missing(out["selecionados"], [r["caso"] for r in rows]) == []


def test_conferir_de_novo_da_o_mesmo_documento_e_o_hash_muda_com_a_regra():
    clean = RS.validate(rule(manuais=[{"nome": "FUR", "data": "2020-01-01", "motivo": " x "}]))
    assert RS.validate(clean) == clean and clean["manuais"][0]["motivo"] == "x"
    assert RS.rule_sha256(clean) == RS.evaluate(clean)["regra_sha256"]
    assert RS.rule_sha256(RS.validate(rule(limiar=1001))) != RS.rule_sha256(RS.validate(rule()))


MANUAL = {"nome": "FUR", "data": "2020-01-01", "motivo": "x"}


@pytest.mark.parametrize(("change", "message"), [
    ({"limiar": None}, "falta limiar"),
    ({"comparacao": None}, "falta comparacao"),
    ({"medida": None}, "falta medida"),
    ({"comparacao": "menor"}, "comparacao"),
    ({"comparacao": ["abaixo"]}, "comparacao"),
    ({"limiar": "1000"}, "sem aspas"),
    ({"limiar": True}, "número"),
    ({"limiar": 10**400}, "finito"),
    ({"extra": 1}, "desconhecido"),
    ({"medida": {"nome": "x", "definicao": "y"}}, "falta unidade"),
    ({"medida": {"nome": "x", "definicao": " ", "unidade": "u"}}, "definicao"),
    ({"casos": []}, "vazio"),
    ({"casos": {}}, "lista"),
    ({"casos": [{"nome": "TH"}]}, "um dos dois"),
    ({"casos": [{"nome": "TH", "valor": 1, "sem_valor": "x"}]}, "um dos dois"),
    ({"casos": [{"nome": "TH", "valor": None}]}, "número"),
    ({"casos": [{"nome": "TH", "sem_valor": ""}]}, "sem_valor"),
    ({"casos": [{"nome": "TH", "valor": 1}, {"nome": " TH", "valor": 2}]}, "mais de uma vez"),
    ({"manuais": [{**MANUAL, "nome": "TH"}]}, "já seleciona"),
    ({"manuais": [{**MANUAL, "nome": "OUTRO"}]}, "não está em «casos»"),
    ({"manuais": [MANUAL, MANUAL]}, "mais de uma vez"),
    ({"manuais": [{**MANUAL, "data": "2021-02-29"}]}, "data"),
    ({"manuais": [{**MANUAL, "data": "01/02/2020"}]}, "data"),
    ({"manuais": [{**MANUAL, "motivo": ""}]}, "motivo"),
    ({"manuais": [{"nome": "FUR", "motivo": "x"}]}, "falta data"),
])
def test_regra_incompleta_ou_ambigua_e_recusada(change, message):
    with pytest.raises(RS.SelectionError, match=message):
        RS.validate(rule(**change))


def test_arquivo_da_regra_e_lido_com_rigor(tmp_path):
    path = tmp_path / "regra.json"
    text = json.dumps(rule())
    path.write_text(text, encoding="utf-8")
    assert RS.load_rule(path) == RS.validate(rule())
    for bad, message in [(text.replace("2000", "NaN"), "NaN"), (text.replace("2000", "1e999"), "finito"),
                         (text.replace('"limiar": 1000', '"limiar": 1000, "limiar": 3'), "repetida"),
                         (text[:-1], "legível"), ("[" * 100000, "legível"),
                         (json.dumps(RS.evaluate(RS.validate(rule()))), "arquivo da regra")]:
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(RS.SelectionError, match=message):
            RS.load_rule(path)
    path.write_text(" " * (RS.MAX_BYTES + 1), encoding="utf-8")
    with pytest.raises(RS.SelectionError, match="maior que"):
        RS.load_rule(path)
    link = tmp_path / "atalho.json"
    link.symlink_to(path)
    with pytest.raises(RS.SelectionError, match="symlink"):
        RS.load_rule(link)
    with pytest.raises(RS.SelectionError, match="não encontrada"):
        RS.load_rule(tmp_path / "nada.json")


def test_mensagem_sem_caractere_de_controle_e_pasta_pessoal_inexistente(tmp_path):
    with pytest.raises(RS.SelectionError) as info:
        RS.validate(rule(**{"cam\x1b[31mpo\n": 1}))
    assert str(info.value).isprintable() and "cam\ufffd[31mpo\ufffd" in str(info.value)
    missing_home = "~usuario-que-nao-existe-aqui/x"
    for call in (lambda: RS.load_rule(missing_home), lambda: RS.table_names(missing_home, "nome")):
        with pytest.raises(RS.SelectionError, match="Pasta pessoal não encontrada"):
            call()


def test_nomes_da_tabela_de_saida(tmp_path):
    table = tmp_path / "t.csv"
    table.write_text("nome,x\nTH,1\n\n'=A1,2\n", encoding="utf-8-sig")
    assert RS.missing(["TH", "=A1", "th", "FUR"], RS.table_names(table, "nome")) == ["th", "FUR"]
    table.write_text("nome;x\nTH;1,5\n", encoding="utf-8")
    assert RS.table_names(table, "nome") == ["TH"]
    for text, message in [("a,b\n1,2\n", "não existe"), ("nome,nome\n1,2\n", "mais de uma vez"), ("", "não existe")]:
        table.write_text(text, encoding="utf-8")
        with pytest.raises(RS.SelectionError, match=message):
            RS.table_names(table, "nome")
    table.write_bytes(b"nome\n\xff\n")
    with pytest.raises(RS.SelectionError, match="ilegível"):
        RS.table_names(table, "nome")


# --------------------------------------------------------------------------- linha de comando


def cli(capsys, *argv: str) -> tuple[int, dict, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out) if "--json" in argv and out.strip() else {"texto": out}, err


@pytest.fixture()
def files(tmp_path):
    path = tmp_path / "regra.json"
    path.write_text(json.dumps(rule(manuais=[{**MANUAL, "motivo": "controle"}])), encoding="utf-8")
    return tmp_path, str(path)


def test_selecionar_grava_a_selecao_e_a_tabela(files, capsys):
    folder, path = files
    out, table = str(folder / "s.json"), str(folder / "s.csv")
    code, data, _ = cli(capsys, "estudo", "selecionar", path, "--saida", out, "--tabela", table, "--json")
    assert code == 0 and data["selecao"]["selecionados"] == ["TH", "FUR"]
    assert json.loads(Path(out).read_text(encoding="utf-8")) == data["selecao"]
    assert Path(table).read_text(encoding="utf-8") == RS.table_csv(data["selecao"])
    code, _, err = cli(capsys, "estudo", "selecionar", path, "--saida", out)
    assert code == 1 and "--sobrescrever" in err
    code, data, _ = cli(capsys, "estudo", "selecionar", path, "--saida", out, "--sobrescrever")
    assert code == 0 and "FUR (à mão em 2020-01-01: controle)" in data["texto"]
    for a, b in [("n.json", "n.json"), ("n.json", "N.json")]:
        code, _, err = cli(capsys, "estudo", "selecionar", path, "--saida", str(folder / a), "--tabela", str(folder / b))
        assert code == 1 and "mesmo arquivo" in err and not (folder / "n.json").exists()
    code, _, err = cli(capsys, "estudo", "selecionar", path, "--saida", path, "--sobrescrever")
    assert code == 1 and "entrada" in err


def test_conferir_selecao_avisa_com_o_nome_de_quem_falta(files, capsys):
    folder, path = files
    table = folder / "saida.csv"
    table.write_text("polimero,x\nTH,1\n", encoding="utf-8")
    argv = ["estudo", "conferir-selecao", path, "--tabela", str(table), "--coluna", "polimero"]
    code, data, _ = cli(capsys, *argv)
    assert code == 3 and "FALTA na tabela: FUR" in data["texto"] and "FALTA na tabela: TH" not in data["texto"]
    table.write_text("polimero,x\nTH,1\nFUR,2\n", encoding="utf-8")
    code, data, _ = cli(capsys, *argv, "--json")
    assert code == 0 and data["faltando"] == []
    code, _, err = cli(capsys, *argv[:-1], "outra")
    assert code == 1 and "outra" in err


def _config(n_units: list[int], *, rotate: bool | None = None, dihedral: str = CP.BOTH, seed: int = 42) -> dict:
    ff = {"builder": "units", "method": "UFF", "dihedral": dihedral, "seed": seed}
    if rotate is not None:
        ff["rotate_second"] = rotate
    return {"stages": {
        "oligomer": {"enabled": True, "params": {"n_units": n_units}}, "ff": {"enabled": True, "params": ff},
        "xtb": {"enabled": True, "params": {"charge": 0, "uhf": 0}},
        **{sid: {"enabled": False} for sid in ("stda", "dft", "tddft", "dftb", "md", "scan", "desc")}}}


# Saída mínima no formato do xtb (valores inventados e redondos).
XTB_OUT = """\
          program call               : xtb input.xyz --gfn 2 --opt
    * Orbital Energies and Occupations

         #    Occupation            Energy/Eh            Energy/eV
      -------------------------------------------------------------
        10        2.0000           -0.4000000             -10.0000
        11        2.0000           -0.3500000              -9.5000 (HOMO)
        12                         -0.2500000              -7.0000 (LUMO)
        13                         -0.2000000              -5.5000
      -------------------------------------------------------------
                  HL-Gap            0.1000000 Eh            2.5000 eV

           -------------------------------------------------
          | TOTAL ENERGY              -10.000000000000 Eh   |
          | HOMO-LUMO GAP               2.500000000000 eV   |
           -------------------------------------------------
 * finished run on 2026/01/01 at 00:00:00.000
"""


def _write_xtb(package: str) -> None:
    root = Path(package)
    for olig in json.loads((root / "manifest.json").read_text(encoding="utf-8"))["oligomers"]:
        stage = root / olig["dir"] / "01_xtb"
        stage.mkdir(parents=True, exist_ok=True)
        (stage / "xtb.out").write_text(XTB_OUT, encoding="utf-8")
        (stage / ".polycalc_status").write_text("completed\n")


@pytest.fixture()
def study(tmp_path, capsys, monkeypatch, neutral_presets):
    monkeypatch.delenv("POLYCALC_DB_URL", raising=False)
    monkeypatch.delenv("POLYCALC_PRESETS_FILE", raising=False)
    base = ["estudo", "--home", str(tmp_path / "dados")]
    assert cli(capsys, *base, "criar", "Estudo sintético", "--codigo", "SINT")[0] == 0
    polymers = tmp_path / "p.csv"
    polymers.write_text(CSV, encoding="utf-8")
    assert cli(capsys, *base, "importar-polimeros", "SINT", str(polymers))[0] == 0
    config = tmp_path / "config.json"
    config.write_text(json.dumps(_config([1], dihedral="anti")), encoding="utf-8")

    def write_rule(**change) -> str:
        path = tmp_path / "regra.json"
        path.write_text(json.dumps(rule(**change)), encoding="utf-8")
        return str(path)
    return base, ["--config", str(config)], write_rule, tmp_path


def test_pacote_so_dos_selecionados_com_a_regra_no_manifesto(study, capsys):
    base, config, write_rule, _ = study
    code, data, _ = cli(capsys, *base, "pacote", "SINT", *config, "--selecao", write_rule(), "--json")
    assert code == 0, data
    (package,) = data["pacotes"]
    assert package["nome"] == "TH" and data["selecao"]["faltando"] == [] and data["selecao"]["fora_da_regra"] == []
    root = Path(package["pasta"])
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["selecao"] == RS.evaluate(RS.validate(rule())) and "selection" not in manifest["config"]
    assert (root / "selecao.csv").read_text(encoding="utf-8") == RS.table_csv(manifest["selecao"])
    assert "todos os casos da regra de seleção, inclusive os não selecionados" in (
        root / "LEIA-ME.txt").read_text(encoding="utf-8")
    # o .zip refeito depois e a árvore da tela só levam o que está na lista do pacote
    assert {p.name for p in root.iterdir()} <= P.package_members([o["dir"] for o in manifest["oligomers"]])
    with zipfile.ZipFile(package["zip"]) as z:
        assert any(name.endswith("/selecao.csv") or name == "selecao.csv" for name in z.namelist())


def test_pacote_avisa_selecionado_que_ficou_sem_pacote(study, capsys):
    base, config, write_rule, _ = study
    path = write_rule(casos=[{"nome": "TH", "valor": 1}, {"nome": "AUSENTE", "valor": 2}])
    code, data, _ = cli(capsys, *base, "pacote", "SINT", *config, "--selecao", path)
    assert code == 3 and "FALTA pacote do selecionado: AUSENTE" in data["texto"]
    assert "não em «casos» da regra: FUR" in data["texto"]


def test_pacote_sem_geometria_de_partida_nao_conta_como_presente(study, capsys, monkeypatch):
    base, config, write_rule, _ = study

    def broken(*_args, **_kwargs):
        raise GEOM.GeometryError("geometria sintética recusada")

    monkeypatch.setattr(GEOM, "build_3d", broken)
    code, data, _ = cli(capsys, *base, "pacote", "SINT", *config, "--selecao", write_rule(), "--json")
    assert [(p["nome"], p["geometrias"]) for p in data["pacotes"]] == [("TH", {})] and data["falhas"] == []
    assert code == 3 and data["selecao"]["faltando"] == ["TH"]


def test_pacote_recusa_regra_com_nome_sem_selecionado_ou_invalida(study, capsys):
    base, config, write_rule, tmp_path = study
    argv = [*base, "pacote", "SINT", *config, "--selecao"]
    code, _, err = cli(capsys, *argv, write_rule(), "--nome", "TH")
    assert code == 1 and "--nome" in err
    code, _, err = cli(capsys, *argv, write_rule(limiar=0))
    assert code == 1 and "Nenhum caso selecionado" in err
    bad = tmp_path / "ruim.json"
    bad.write_text(json.dumps({**_config([1], dihedral="anti"), "selection": {"limiar": 1}}), encoding="utf-8")
    code, _, err = cli(capsys, *base, "pacote", "SINT", "--config", str(bad))
    assert code == 1 and "falta" in err
    # dentro da configuração só vale o objeto: um texto não vira caminho a abrir
    bad.write_text(json.dumps({**_config([1], dihedral="anti"), "selection": write_rule(limiar=None)}), encoding="utf-8")
    code, _, err = cli(capsys, *base, "pacote", "SINT", "--config", str(bad))
    assert code == 1 and "objeto" in err and "falta limiar" not in err


def test_exportar_avisa_selecionado_fora_da_tabela(study, capsys):
    base, config, write_rule, tmp_path = study

    def export(*extra: str) -> tuple[int, dict]:
        return cli(capsys, *base, "exportar", "SINT", "--saida", str(tmp_path / "t"), "--sobrescrever", *extra)[:2]

    both = write_rule(casos=[{"nome": "TH", "valor": 1}, {"nome": "FUR", "valor": 2}])
    code, data, _ = cli(capsys, *base, "pacote", "SINT", *config, "--selecao", both, "--json")
    assert code == 0, data
    folders = {p["nome"]: p["pasta"] for p in data["pacotes"]}
    code, text = export()
    assert code == 3 and "FALTA na tabela: TH" in text["texto"] and "FALTA na tabela: FUR" in text["texto"]
    _write_xtb(folders["TH"])
    assert cli(capsys, *base, "importar-saidas", "SINT", folders["TH"])[0] == 0
    code, text = export()
    assert code == 3 and "FALTA na tabela: FUR" in text["texto"] and "sem resultado de xtb" in text["texto"]
    assert "FALTA na tabela: TH" not in text["texto"]
    code, text = export("--modulo", "ff")   # a tabela pedida não tem a etapa: não dá para conferir, e isso é dito
    assert code == 0 and "sem conferir em xtb" in text["texto"] and "FALTA" not in text["texto"]
    _write_xtb(folders["FUR"])
    assert cli(capsys, *base, "importar-saidas", "SINT", folders["FUR"])[0] == 0
    code, data, _ = cli(capsys, *base, "exportar", "SINT", "--saida", str(tmp_path / "t2"), "--json")
    assert code == 0 and [(c["conferidos"], c["faltando"]) for c in data["selecoes"]] == [(["xtb"], {})]


def test_exportar_vale_a_regra_mais_recente_da_mesma_medida(study, capsys):
    base, config, write_rule, tmp_path = study
    both = write_rule(casos=[{"nome": "TH", "valor": 1}, {"nome": "FUR", "valor": 2}])
    assert cli(capsys, *base, "pacote", "SINT", *config, "--selecao", both)[0] == 0
    code, data, _ = cli(capsys, *base, "pacote", "SINT", *config, "--selecao", write_rule(), "--json")
    _write_xtb(data["pacotes"][0]["pasta"])
    assert cli(capsys, *base, "importar-saidas", "SINT", data["pacotes"][0]["pasta"])[0] == 0
    code, data, _ = cli(capsys, *base, "exportar", "SINT", "--saida", str(tmp_path / "t"), "--json")
    assert code == 0 and [c["selecionados"] for c in data["selecoes"]] == [["TH"]]


def test_exportar_nao_conta_resultado_de_pacote_anterior_sem_a_regra(study, capsys):
    base, config, write_rule, tmp_path = study

    def run(package: dict) -> None:
        _write_xtb(package["pasta"])
        assert cli(capsys, *base, "importar-saidas", "SINT", package["pasta"])[0] == 0

    def gone() -> tuple[int, list]:
        code, data, _ = cli(capsys, *base, "exportar", "SINT", "--saida", str(tmp_path / "t"), "--sobrescrever", "--json")
        return code, [c["faltando"] for c in data["selecoes"]]

    for package in cli(capsys, *base, "pacote", "SINT", *config, "--json")[1]["pacotes"]:
        run(package)
    assert gone() == (0, [])
    both = write_rule(casos=[{"nome": "TH", "valor": 1}, {"nome": "FUR", "valor": 2}])
    chosen = {p["nome"]: p for p in cli(capsys, *base, "pacote", "SINT", *config, "--selecao", both, "--json")[1]["pacotes"]}
    assert gone() == (3, [{"xtb": ["TH", "FUR"]}])   # os dois estão na tabela, mas com o resultado de antes da regra
    run(chosen["TH"])
    assert gone() == (3, [{"xtb": ["FUR"]}])
    run(chosen["FUR"])
    assert gone() == (0, [{}])
    for package in cli(capsys, *base, "pacote", "SINT", *config, "--json")[1]["pacotes"]:
        run(package)   # um pacote posterior sem a regra substitui a linha, não o fato de a seleção ter sido calculada
    assert gone() == (0, [{}])


def test_exportar_confere_cada_variante_com_a_dela(study, capsys, monkeypatch):
    base, config, write_rule, tmp_path = study
    polymers = tmp_path / "p2.csv"
    polymers.write_text(f"mol_name,smiles_F*,smiles_T*\nDUAS,{THIOPHENE},[*:1]c1ccc([*:2])o1\n", encoding="utf-8")
    assert cli(capsys, *base, "importar-polimeros", "SINT", str(polymers))[0] == 0
    path = write_rule(casos=[{"nome": "DUAS", "valor": 1}])
    packages = {}
    for variant in ("full", "truncated"):
        code, data, _ = cli(capsys, *base, "pacote", "SINT", *config, "--selecao", path, "--variante", variant, "--json")
        assert code == 0, data
        (packages[variant],) = data["pacotes"]

    def gone() -> tuple[int, dict]:
        code, data, _ = cli(capsys, *base, "exportar", "SINT", "--saida", str(tmp_path / "t"), "--sobrescrever", "--json")
        return code, {c["variante"]: c["faltando"] for c in data["selecoes"]}

    only_truncated = (3, {"full": {}, "truncated": {"xtb": ["DUAS"]}})
    for variant, expected in (("full", only_truncated), ("truncated", (0, {"full": {}, "truncated": {}}))):
        _write_xtb(packages[variant]["pasta"])
        assert cli(capsys, *base, "importar-saidas", "SINT", packages[variant]["pasta"])[0] == 0
        assert gone() == expected

    # calculado, mas fora da tabela: a linha da mesma molécula na outra variante não vale por ela
    real = datasets.export_dataset

    def without_truncated(*args, **kwargs):
        dataset = real(*args, **kwargs)
        table = Path(dataset.files["csv"])
        with table.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        with table.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, list(rows[0]))
            writer.writeheader()
            writer.writerows(r for r in rows if r["variant"] != "truncated")
        return dataset

    monkeypatch.setattr(datasets, "export_dataset", without_truncated)
    assert gone() == only_truncated


# --------------------------------------------------------------------------- pacote direto e rotação


@pytest.fixture()
def lab(tmp_path: Path):
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        project_uid = S.create_project(s, {"name": "EstudoSintetico", "code": "SR1"}).uid

    def start(config: dict, name: str = "Tio", smiles: str = THIOPHENE):
        pipe = P.start_pipeline(db, settings, InlineRunner(db), {
            "project_uid": project_uid, "name": name, "smiles": smiles, "mode": "package", "config": config})
        with db.session() as s:
            stored = P.get_pipeline(s, pipe["uid"])
            return SimpleNamespace(status=stored.status, errors=list(stored.errors or []),
                                   warnings=list(stored.warnings or []),
                                   root=Path(stored.package_dir) if stored.package_dir else None)
    return start, settings, project_uid


def test_preflight_recusa_material_que_a_regra_nao_selecionou(lab):
    _, settings, project_uid = lab
    payload = {"project_uid": project_uid, "name": "FUR", "smiles": THIOPHENE, "mode": "package",
               "config": {**_config([1], dihedral="anti"), "selection": rule()}}
    assert any("não está entre os selecionados" in e for e in P.preflight(settings, payload)["errors"])
    assert not P.preflight(settings, {**payload, "name": "TH"})["errors"]
    broken = {**payload, "config": {**payload["config"], "selection": rule(limiar=None)}}
    assert any("falta limiar" in e for e in P.preflight(settings, broken)["errors"])


def test_pacote_sem_regra_nao_muda(lab):
    start, _, _ = lab
    root = start(_config([1], dihedral="anti")).root
    assert "selecao" not in json.loads((root / "manifest.json").read_text()) and not (root / "selecao.csv").exists()
    assert "Atenção" not in (root / "LEIA-ME.txt").read_text(encoding="utf-8")


def _xyz(root: Path, folder: str) -> T.Geometry:
    return T.read_xyz((root / folder / "00_ff" / "geom.xyz").read_bytes())


def _distances(coords) -> np.ndarray:
    c = np.asarray(coords)
    return np.linalg.norm(c[:, None] - c[None], axis=-1)


def _angles(geo: T.Geometry) -> list[float]:
    """Todos os ângulos de ligação, em graus, sempre na mesma ordem."""
    c, out = np.asarray(geo.coords), []
    for center, around in enumerate(geo.adj):
        for i, k in itertools.combinations(sorted(around), 2):
            u, v = c[i] - c[center], c[k] - c[center]
            out.append(float(np.degrees(np.arccos(np.clip(u @ v / np.linalg.norm(u) / np.linalg.norm(v), -1, 1)))))
    return out


def _units(size: int, bonds, links) -> list[set[int]]:
    """Átomos de cada unidade: o que continua ligado quando se cortam as ligações entre unidades."""
    cut = {tuple(sorted(link)) for link in links}
    left, parts = set(range(size)), []
    while left:
        stack = [left.pop()]
        part = set(stack)
        while stack:
            at = stack.pop()
            for a, b in bonds:
                if tuple(sorted((a, b))) in cut or at not in (a, b):
                    continue
                other = b if at == a else a
                if other in left:
                    left.discard(other)
                    part.add(other)
                    stack.append(other)
        parts.append(part)
    return parts


@pytest.mark.parametrize("n", [2, 4])
def test_girar_so_o_diedro_nao_muda_ligacao_angulo_nem_unidade(lab, n):
    start, _, _ = lab
    pipe = start(_config([1, n], rotate=True))
    assert pipe.status == "ready", pipe.errors
    anti, syn = _xyz(pipe.root, f"Tio_N{n}_anti"), _xyz(pipe.root, f"Tio_N{n}_syn")
    assert anti.symbols == syn.symbols
    bonds = sorted(T.bond_set(anti.adj))
    assert bonds == sorted(T.bond_set(syn.adj))
    da, ds = _distances(anti.coords), _distances(syn.coords)
    assert max(abs(da[i, j] - ds[i, j]) for i, j in bonds) < 2e-5
    assert np.allclose(_angles(anti), _angles(syn), atol=2e-3)

    reports = {p: json.loads((pipe.root / f"Tio_N{n}_{p}" / "00_ff" / "ff_report.json").read_text()) for p in ("anti", "syn")}
    rows = reports["syn"]["dihedrals"]
    links = [(r["atoms"][1], r["atoms"][2]) for r in rows]
    units = _units(len(anti.symbols), bonds, links)
    assert len(rows) == n - 1 and len(units) == n
    for unit in units:   # todas as distâncias dentro da unidade, não só as ligações
        idx = sorted(unit)
        assert np.allclose(da[np.ix_(idx, idx)], ds[np.ix_(idx, idx)], atol=3e-5)
    assert [r["atoms"] for r in rows] == [r["atoms"] for r in reports["anti"]["dihedrals"]]
    for r in rows:   # só o diedro entre unidades muda, e vai para o ângulo de partida do padrão
        assert abs(T.measure(anti.coords, r["atoms"])) > 90
        assert abs(T.measure(syn.coords, r["atoms"]) - GEOM.DIHEDRAL_TARGETS["syn"]) < 0.01
        assert r["quadrant_ok"] and r["target"] == "syn"
    assert reports["syn"]["energy"] is None


def test_manifesto_diz_de_qual_geometria_a_girada_saiu(lab):
    start, settings, project_uid = lab
    pipe = start(_config([1, 2, 3], rotate=True))
    geometries = json.loads((pipe.root / "manifest.json").read_text())["geometries"]
    for n in (2, 3):
        syn, anti = geometries[f"Tio_N{n}_syn"], geometries[f"Tio_N{n}_anti"]
        assert syn["source"] == "girada" and syn["parent_sha256"] == anti["sha256"] and syn["key"] != anti["key"]
        prov = json.loads((pipe.root / f"Tio_N{n}_syn" / "00_ff" / "geom_provenance.json").read_text())
        assert prov["parent_sha256"] == anti["sha256"] and prov["parent_n_units"] == n and prov["dihedral_target"] == "syn"
    assert "parent_sha256" not in geometries["Tio_N1"] and "parent_sha256" not in geometries["Tio_N2_anti"]
    again = start(_config([1, 2, 3], rotate=True), name="Tio")   # reaproveita a anti e gira de novo: mesma syn
    second = json.loads((again.root / "manifest.json").read_text())["geometries"]
    assert second["Tio_N3_anti"]["source"] == "reutilizada" and second["Tio_N3_syn"]["source"] == "girada"
    assert {d: g["sha256"] for d, g in second.items()} == {d: g["sha256"] for d, g in geometries.items()}
    checked = G.check_package(settings.home, project_uid, again.root)
    assert len(checked) == 5 and {r["situacao"] for r in checked} == {"igual"}


def test_sem_a_opcao_a_segunda_conformacao_continua_reconstruida(lab):
    start, _, _ = lab
    params = next(s for s in STAGES if s["id"] == "ff")["params"]
    assert next(p for p in params if p["key"] == "rotate_second")["default"] is False
    first = json.loads((start(_config([1, 2])).root / "manifest.json").read_text())["geometries"]
    assert first["Tio_N2_syn"]["source"] != "girada" and "parent_sha256" not in first["Tio_N2_syn"]
    # ligar a opção depois não reaproveita nem substitui a syn reconstruída: a receita é outra
    second = json.loads((start(_config([1, 2], rotate=True)).root / "manifest.json").read_text())["geometries"]
    assert second["Tio_N2_anti"]["key"] == first["Tio_N2_anti"]["key"]
    assert second["Tio_N2_syn"]["key"] != first["Tio_N2_syn"]["key"] and not second["Tio_N2_syn"]["divergent"]


def test_receita_de_sempre_guarda_a_mesma_chave():
    rec = {"template": "X", "builder": "units", "method": "UFF", "fallback_uff": True, "dihedral": "syn", "dihedral_table": "",
           "same_unit_conformer": True, "n_conformers": 1, "max_iters": 1, "seed": 1}
    assert G.recipe_key(rec) == "37bdad7d9663a4f4" and G.recipe_key({**rec, "rotated_from": "anti"}) != G.recipe_key(rec)


@pytest.mark.parametrize(("change", "expected"), [
    ({}, "anti"), ({"rotate": False}, None), ({"dihedral": "syn"}, None)])
def test_opcao_so_vale_com_os_dois_padroes(change, expected):
    config = validate_config(_config([1, 2], **{"rotate": True, **change}))[0]
    assert CP.rotated_from("syn", config) == expected
    assert CP.rotated_from("anti", config) is None and CP.rotated_from(None, config) is None


def _dimer(template: str) -> tuple[GEOM.GeometryResult, str]:
    smiles = str(build_oligomer(template, 2).smiles)
    return GEOM.build_3d(smiles, "UFF", n_conformers=4, template=template, n_units=2, builder="units", dihedral="anti"), smiles


ROTATE_LABEL = next(p for p in next(s for s in STAGES if s["id"] == "ff")["params"] if p["key"] == "rotate_second")["label"]


# Anéis genéricos com terc-butila: os grupos encostam quando o anel vizinho vira. Qual das conferências recusa depende da
# versão do RDKit; que o giro é recusado e o que fazer, não.
@pytest.mark.parametrize("template", ["[*:1]c1cc(C(C)(C)C)c([*:2])n1C", "[*:1]c1c(C(C)(C)C)c(C(C)(C)C)c([*:2])s1"])
def test_giro_que_encosta_atomos_e_recusado(template):
    parent, smiles = _dimer(template)
    with pytest.raises(GEOM.GeometryError, match=f"Desligue a opção «{ROTATE_LABEL}»"):
        GEOM.rotate_between_units(parent, "syn", smiles, template, 2)


@pytest.mark.parametrize(("target", "name", "value", "message"), [
    (GEOM, "MIN_ATOM_DISTANCE_A", 100.0, "átomos não ligados"),
    (T, "rotated_xyz", T.TorsionError("recusa inventada."), "recusa inventada"),
    (GEOM, "_guard_valence", GEOM.FreeValenceError("valência inventada."), "valência inventada"),
    (GEOM, "_check_identity", GEOM.GeometryError("grafo inventado."), "grafo inventado")])
def test_cada_recusa_do_giro_diz_o_que_fazer_e_so_derruba_este_n(monkeypatch, target, name, value, message):
    parent, smiles = _dimer(THIOPHENE)

    def refuse(*_args, **_kwargs):
        raise value

    monkeypatch.setattr(target, name, refuse if isinstance(value, Exception) else value)
    with pytest.raises(GEOM.GeometryError, match=f"{message}.*Desligue a opção «{ROTATE_LABEL}»") as info:
        GEOM.rotate_between_units(parent, "syn", smiles, THIOPHENE, 2)
    assert not isinstance(info.value, GEOM.FreeValenceError)   # essa pararia o pacote inteiro


def test_giro_recusado_em_todos_os_n_manda_desligar_a_opcao(lab, monkeypatch):
    start, _, _ = lab
    real = GEOM.rotate_between_units

    def clash(*args, **kwargs):
        monkeypatch.setattr(GEOM, "MIN_ATOM_DISTANCE_A", 100.0)   # só no giro: a anti é construída com o limite normal
        return real(*args, **kwargs)

    monkeypatch.setattr(GEOM, "rotate_between_units", clash)
    pipe = start(_config([1, 2], rotate=True))
    text = " ".join(pipe.errors)
    assert pipe.status == "failed" and "O padrão syn ficou sem nenhuma geometria" in text
    assert text.endswith(f"Desligue a opção «{ROTATE_LABEL}» para construir o syn do zero ou escolha só o outro padrão.")
    assert "semente" not in text


@pytest.mark.parametrize(("change", "refused"), [({}, True), ({"rotate": False}, False), ({"dihedral": "syn"}, False)])
def test_giro_com_gaff_e_recusado_na_configuracao(change, refused):
    config = _config([1, 2], **{"rotate": True, **change})
    config["stages"]["ff"]["params"]["method"] = "GAFF"
    assert any(ROTATE_LABEL in e and "GAFF" in e for e in validate_config(config)[1]) is refused


ETHYL = "[*:1]c1cc(CC)c([*:2])s1"


def _side_chain(row: dict, geo: T.Geometry) -> list:
    """Um diedro da cadeia lateral: gira em torno da ligação entre os dois carbonos sp3 da etila."""
    b, c = next((b, c) for b, c in sorted(T.bond_set(geo.adj)) if len(geo.adj[b]) == len(geo.adj[c]) == 4)
    return [{**row, "atoms": [min(set(geo.adj[b]) - {c}), b, c, min(set(geo.adj[c]) - {b})]}]


def _other_reference(row: dict, geo: T.Geometry) -> list:
    """A mesma ligação central, com o outro vizinho do anel como referência."""
    a, b, c, d = row["atoms"]
    return [{**row, "atoms": [next(iter(set(geo.adj[b]) - {a, c})), b, c, d]}]


def _row(change) -> object:
    return lambda row, _geo: [{**row, "atoms": [change, *row["atoms"][1:]]}]


@pytest.mark.parametrize("tamper", [
    _side_chain, _other_reference, _row(None), _row("x"), _row(math.inf), _row(10**6), _row([]),
    lambda *_: [1], lambda *_: "z", lambda *_: None, lambda *_: {"0": 1}, lambda *_: [None], lambda *_: [{}], lambda *_: []])
def test_registro_importado_com_outros_diedros_derruba_so_a_syn_daquele_n(lab, tmp_path, tamper):
    start, settings, project_uid = lab
    first = start(_config([1, 2, 3], dihedral="anti"), smiles=ETHYL)
    assert first.status == "ready", first.errors
    bundle = G.export_bundle(settings.home, project_uid)
    (entry,) = bundle["entries"]
    item = entry["oligomers"]["2"]
    item["report"]["dihedrals"] = tamper(item["report"]["dihedrals"][0], T.read_xyz(item["xyz"].encode()))
    path = tmp_path / "geometrias.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    shutil.rmtree(G.study_dir(settings.home, project_uid))
    G.import_bundle(settings.home, project_uid, G.read_bundle(path))   # o hash só cobre as coordenadas

    pipe = start(_config([1, 2, 3], rotate=True), smiles=ETHYL)
    assert pipe.status == "ready", pipe.errors
    geometries = json.loads((pipe.root / "manifest.json").read_text(encoding="utf-8"))["geometries"]
    assert {d: g["source"] for d, g in geometries.items()} == {
        "Tio_N1": "reutilizada", "Tio_N2_anti": "reutilizada", "Tio_N3_anti": "reutilizada", "Tio_N3_syn": "girada"}
    assert not (pipe.root / "Tio_N2_syn" / "00_ff" / "geom.xyz").exists()
    (warning,) = [w for w in pipe.warnings if "Tio_N2_syn" in w]
    assert "registrados na geometria de partida não são os 1 desta unidade" in warning and ROTATE_LABEL in warning


def test_giro_recusa_geometria_com_os_atomos_em_outra_ordem():
    parent, smiles = _dimer(THIOPHENE)
    lines = parent.xyz.splitlines()
    hydrogens = [i for i, line in enumerate(lines) if line.split()[:1] == ["H"]]
    first, last = hydrogens[0], hydrogens[-1]
    lines[first], lines[last] = lines[last], lines[first]   # mesmos símbolos em cada linha, outra molécula por índice
    parent.xyz = "\n".join(lines) + "\n"
    with pytest.raises(GEOM.GeometryError, match="na mesma ordem.*Desligue"):
        GEOM.rotate_between_units(parent, "syn", smiles, THIOPHENE, 2)


@pytest.mark.parametrize("n", [2, 4])
@pytest.mark.parametrize("template", [
    THIOPHENE, "[*:1]c1ccc([*:2])o1", ETHYL, "[*:1]c1cc(F)c([*:2])s1", "[*:1]c1cc2sc([*:2])cc2s1", "[*:1]c1ccc([*:2])cc1"])
def test_giro_aceita_o_registro_que_o_proprio_construtor_faz(template, n):
    smiles = str(build_oligomer(template, n).smiles)
    parent = GEOM.build_3d(smiles, "UFF", n_conformers=2, template=template, n_units=n, builder="units", dihedral="anti")
    turned = GEOM.rotate_between_units(parent, "syn", smiles, template, n)
    assert [r["atoms"] for r in turned.dihedrals] == [r["atoms"] for r in parent.dihedrals]
    assert [r["final_deg"] for r in turned.dihedrals] == [GEOM.DIHEDRAL_TARGETS["syn"]] * (n - 1)


def test_giro_pede_um_diedro_registrado_por_ligacao_entre_unidades():
    parent, smiles = _dimer(THIOPHENE)
    before = parent.xyz
    assert GEOM.rotate_between_units(parent, "syn", smiles, THIOPHENE, 2).source == "girada" and parent.xyz == before
    parent.dihedrals = []
    with pytest.raises(GEOM.GeometryError, match="não são os 1 desta unidade"):
        GEOM.rotate_between_units(parent, "syn", smiles, THIOPHENE, 2)
