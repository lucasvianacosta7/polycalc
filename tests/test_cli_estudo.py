"""``polycalc estudo``: fluxo completo pela linha de comando, só com dados sintéticos.

Estruturas didáticas (tiofeno e furano) e uma saída de xTB inventada com números redondos: nada aqui é resultado de
pesquisa. Nenhum programa de cálculo roda; as saídas são escritas pelo próprio teste.
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

import pytest

from polycalc.cli import main

pytest.importorskip("rdkit")

CSV = ("mol_name,smiles_F*\n"
       "TH,[*:1]c1ccc([*:2])s1\n"
       "FUR,[*:1]c1ccc([*:2])o1\n")

# Saída mínima no formato do xtb 6 (valores inventados e redondos).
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


def only_xtb_config() -> dict:
    """Escolha do teste: só pré-otimização + xTB (sem DFT, então sem funcional/base a escolher)."""
    off = {"enabled": False}
    return {"stages": {"xtb": {"enabled": True}, "stda": off, "dft": off, "tddft": off, "desc": off}}


def cli(capsys, *argv: str) -> tuple[int, dict | str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    if "--json" in argv and out.strip():
        return code, json.loads(out), err
    return code, out, err


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("POLYCALC_DB_URL", raising=False)
    monkeypatch.delenv("POLYCALC_PRESETS_FILE", raising=False)
    return str(tmp_path / "dados")


def write_outputs(package: Path) -> int:
    """Simula o run.sh: marca o xTB como concluído e deixa a saída sintética em cada oligômero."""
    manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
    for olig in manifest["oligomers"]:
        stage = package / olig["dir"] / "01_xtb"
        stage.mkdir(parents=True, exist_ok=True)
        (stage / "xtb.out").write_text(XTB_OUT)
        (stage / ".polycalc_status").write_text("completed\n")
    return len(manifest["oligomers"])


def test_fluxo_completo_criar_importar_pacote_saidas_exportar(home, tmp_path, capsys, neutral_presets):
    code, out, _ = cli(capsys, "estudo", "--home", home, "criar", "Estudo sintético", "--codigo", "SINT", "--json")
    assert code == 0 and out["criado"] is True
    study = out["estudo"]["uid"]
    assert study.startswith("PRJ-")

    # criar de novo localiza (pelo código ou pelo nome), não duplica
    code, out, _ = cli(capsys, "estudo", "--home", home, "criar", "Estudo sintético", "--codigo", "SINT", "--json")
    assert code == 0 and out["criado"] is False and out["estudo"]["uid"] == study

    polymers = tmp_path / "polimeros.csv"
    polymers.write_text(CSV, encoding="utf-8")
    code, out, _ = cli(capsys, "estudo", "--home", home, "importar-polimeros", "SINT", str(polymers), "--json")
    assert code == 0, out
    assert out["importados"] == 2 and out["erros"] == 0

    code, out, _ = cli(capsys, "estudo", "--home", home, "listar", "--json")
    assert code == 0 and [e["uid"] for e in out["estudos"]] == [study] and out["estudos"][0]["n_monomers"] == 2

    config = tmp_path / "config.json"
    config.write_text(json.dumps(only_xtb_config()), encoding="utf-8")
    code, out, _ = cli(capsys, "estudo", "--home", home, "pacote", study, "--config", str(config), "--n", "1", "2",
                       "--json")
    assert code == 0, out
    assert sorted(p["nome"] for p in out["pacotes"]) == ["FUR", "TH"] and out["falhas"] == []
    packages = {p["nome"]: Path(p["pasta"]) for p in out["pacotes"]}
    for name, folder in packages.items():
        assert (folder / "run.sh").is_file() and (folder / "manifest.json").is_file()
        assert len(json.loads((folder / "manifest.json").read_text())["oligomers"]) == 2  # N = 1 e 2

    n_th = write_outputs(packages["TH"])
    code, out, _ = cli(capsys, "estudo", "--home", home, "importar-saidas", study, str(packages["TH"]), "--json")
    assert code == 0, out
    assert out["importados"] == n_th == 2 and out["com_falha"] == 0

    dest = tmp_path / "tabelas"
    code, out, _ = cli(capsys, "estudo", "--home", home, "exportar", study, "--saida", str(dest), "--formato", "csv",
                       "--json")
    assert code == 0, out
    assert list(out["arquivos"]) == ["csv", "sobre"] and "xtb" in out["modulos"]
    # O .sobre.json vai junto mesmo pedindo só o CSV, igual ao que a exportação pela tela grava.
    sobre = Path(out["arquivos"]["sobre"])
    assert sobre == dest / (Path(out["arquivos"]["csv"]).stem + ".sobre.json")
    dataset_dir = Path(home) / "exports" / out["dataset"]
    assert sobre.read_bytes() == next(dataset_dir.glob("*.sobre.json")).read_bytes()
    assert {"campo", "valor"} <= set(json.loads(sobre.read_text(encoding="utf-8"))[0])
    with Path(out["arquivos"]["csv"]).open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    th_rows = [r for r in rows if any(v == "TH" for v in r.values())]
    assert len(th_rows) == 2
    homo = [k for k in rows[0] if "HOMO" in k and "eV" in k]
    assert homo and {float(r[homo[0]]) for r in th_rows} == {-9.5}

    # exportar de novo sem --sobrescrever é recusado; com ele, funciona
    exports = Path(home) / "exports"
    before = sorted(exports.iterdir())
    code, _, err = cli(capsys, "estudo", "--home", home, "exportar", study, "--saida", str(dest), "--formato", "csv")
    assert code == 1 and "sobrescrever" in err
    assert sorted(exports.iterdir()) == before  # a recusa vem antes de gravar um dataset novo
    # Só o .sobre.json na pasta de saída também é conflito: ele seria substituído sem aviso.
    Path(out["arquivos"]["csv"]).unlink()
    code, _, err = cli(capsys, "estudo", "--home", home, "exportar", study, "--saida", str(dest), "--formato", "csv")
    assert code == 1 and ".sobre.json" in err and sorted(exports.iterdir()) == before
    code, _, _ = cli(capsys, "estudo", "--home", home, "exportar", study, "--saida", str(dest), "--formato", "csv",
                     "--sobrescrever")
    assert code == 0


def test_modo_texto_sem_json(home, tmp_path, capsys, neutral_presets):
    code, out, err = cli(capsys, "estudo", "--home", home, "criar", "Outro")
    assert code == 0 and "criado" in out and err == ""


def test_erros_vao_para_o_stderr_com_codigo_diferente_de_zero(home, tmp_path, capsys, neutral_presets):
    code, out, err = cli(capsys, "estudo", "--home", home, "importar-polimeros", "NAO-EXISTE", str(tmp_path / "x.csv"),
                         "--json")
    assert code == 1 and out == "" and json.loads(err)["ok"] is False

    cli(capsys, "estudo", "--home", home, "criar", "E1")
    code, _, err = cli(capsys, "estudo", "--home", home, "importar-polimeros", "E1", str(tmp_path / "nao-existe.csv"))
    assert code == 1 and "não encontrado" in err

    code, _, err = cli(capsys, "estudo", "--home", home, "importar-saidas", "E1", str(tmp_path / "nao-existe"), "--json")
    assert code == 1 and "Pasta não encontrada" in json.loads(err)["erro"]

    sem_manifesto = tmp_path / "pasta_qualquer"
    sem_manifesto.mkdir()
    code, _, err = cli(capsys, "estudo", "--home", home, "importar-saidas", "E1", str(sem_manifesto))
    assert code == 1 and "manifest.json" in err

    arquivo = tmp_path / "arquivo.txt"
    arquivo.write_text("x")
    code, _, err = cli(capsys, "estudo", "--home", home, "exportar", "E1", "--saida", str(arquivo))
    assert code == 1 and "pasta" in err

    code, _, err = cli(capsys, "estudo", "--home", home, "exportar", "E1", "--saida", str(tmp_path / "t"))
    assert code == 1 and "resultados" in err


def test_pacote_recusa_link_para_fora_da_pasta(home, tmp_path, capsys, neutral_presets):
    cli(capsys, "estudo", "--home", home, "criar", "E2")
    pkg = tmp_path / "pacote"
    (pkg / "MOL_N1" / "01_xtb").mkdir(parents=True)
    (pkg / "manifest.json").write_text(json.dumps({"pipeline_uid": "PIPE-abcd1234"}))
    fora = tmp_path / "fora.txt"
    fora.write_text("conteúdo de fora")
    try:
        os.symlink(fora, pkg / "MOL_N1" / "01_xtb" / "xtb.out")
    except (OSError, NotImplementedError):
        pytest.skip("sistema sem links simbólicos")
    code, _, err = cli(capsys, "estudo", "--home", home, "importar-saidas", "E2", str(pkg), "--json")
    assert code == 1 and "Link para fora" in json.loads(err)["erro"]


def test_pacote_de_outro_estudo_e_recusado(home, tmp_path, capsys, neutral_presets):
    cli(capsys, "estudo", "--home", home, "criar", "A")
    cli(capsys, "estudo", "--home", home, "criar", "B")
    polymers = tmp_path / "p.csv"
    polymers.write_text(CSV, encoding="utf-8")
    cli(capsys, "estudo", "--home", home, "importar-polimeros", "A", str(polymers))
    config = tmp_path / "c.json"
    config.write_text(json.dumps(only_xtb_config()))
    code, out, _ = cli(capsys, "estudo", "--home", home, "pacote", "A", "--config", str(config), "--n", "1",
                       "--nome", "TH", "--json")
    assert code == 0, out
    code, _, err = cli(capsys, "estudo", "--home", home, "importar-saidas", "B", out["pacotes"][0]["pasta"])
    assert code == 1 and "não é do estudo" in err


def test_sem_configuracao_os_padroes_neutros_exigem_escolha_do_dft(home, tmp_path, capsys, neutral_presets):
    """Sem --config e sem pacote de padrões: o DFT não tem funcional nem base, e a CLI diz isso em vez de inventar."""
    cli(capsys, "estudo", "--home", home, "criar", "C")
    polymers = tmp_path / "p.csv"
    polymers.write_text(CSV, encoding="utf-8")
    cli(capsys, "estudo", "--home", home, "importar-polimeros", "C", str(polymers))
    code, out, err = cli(capsys, "estudo", "--home", home, "pacote", "C", "--n", "1", "--json")
    assert code == 1 and out == ""  # recusa: nada no stdout, o resumo inteiro no stderr
    doc = json.loads(err)
    assert doc["ok"] is False and doc["erro"] and doc["pacotes"] == [] and len(doc["falhas"]) == 2
    assert "funcional" in json.dumps(doc["falhas"], ensure_ascii=False)

    code, out, err = cli(capsys, "estudo", "--home", home, "pacote", "C", "--n", "1")
    assert code == 1 and out == "" and "FALHOU" in err


def test_codigo_3_quando_parte_do_csv_e_recusada(home, tmp_path, capsys, neutral_presets):
    cli(capsys, "estudo", "--home", home, "criar", "D")
    polymers = tmp_path / "misto.csv"
    polymers.write_text("mol_name,smiles_F*\nTH,[*:1]c1ccc([*:2])s1\nRUIM,nao-e-smiles\n", encoding="utf-8")
    code, out, err = cli(capsys, "estudo", "--home", home, "importar-polimeros", "D", str(polymers), "--json")
    assert code == 3 and out["ok"] is True and out["importados"] == 1 and out["erros"] == 1
    assert out["recusados"][0]["name"] == "RUIM"


def test_csv_sem_nada_valido_e_codigo_1_no_stderr(home, tmp_path, capsys, neutral_presets):
    cli(capsys, "estudo", "--home", home, "criar", "E")
    polymers = tmp_path / "ruim.csv"
    polymers.write_text("mol_name,smiles_F*\nRUIM,nao-e-smiles\n", encoding="utf-8")
    code, out, err = cli(capsys, "estudo", "--home", home, "importar-polimeros", "E", str(polymers), "--json")
    assert code == 1 and out == "" and json.loads(err)["erros"] == 1


def test_codigo_2_no_uso_incorreto(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["estudo", "pacote"])  # falta o estudo
    assert exc.value.code == 2


def test_criar_com_codigo_diferente_do_estudo_de_mesmo_nome_e_recusado(home, capsys, neutral_presets):
    cli(capsys, "estudo", "--home", home, "criar", "Alpha", "--codigo", "AA")
    code, _, err = cli(capsys, "estudo", "--home", home, "criar", "Alpha", "--codigo", "BB")
    assert code == 1 and "AA" in err
    code, out, _ = cli(capsys, "estudo", "--home", home, "listar", "--json")
    assert len(out["estudos"]) == 1


def test_help_documenta_os_comandos(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["estudo", "--help"])
    assert exc.value.code == 0
    text = capsys.readouterr().out
    for cmd in ("criar", "listar", "importar-polimeros", "pacote", "importar-saidas", "exportar"):
        assert cmd in text
