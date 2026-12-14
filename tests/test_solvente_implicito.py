"""Solvente implícito usado de fato, copiado da saída do ORCA com a linha (pedido 2026-12-13 18:45, item 2).

Saídas **sintéticas**: o formato do bloco "CPCM SOLVATION MODEL" e do cabeçalho "LR-CPCM (...)" do ORCA 5 e 6, com
números e nome de solvente inventados.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from polycalc.parsers import orca as O
from polycalc.pipeline import gates
from polycalc.services import provenance as PROV

HEAD = ("                                 * O   R   C   A *\n"
        "                           Program Version 6.0.1 -  RELEASE  -\n"
        "================================================================================\n"
        "|  1> ! SYNTHETIC-METHOD SYNTHETIC-BASIS CPCM(SOLVENTE-X)\n"
        "|  2> * xyz 0 1\n|  3> H 0.0 0.0 0.0\n|  4> H 0.0 0.0 0.74\n|  5> *\n"
        "|  6>                          ****END OF INPUT****\n"
        "================================================================================\n\n")
GAS_HEAD = HEAD.replace(" CPCM(SOLVENTE-X)", "")
TAIL = ("\nFINAL SINGLE POINT ENERGY      -100.000000000000\n"
        "                             ****ORCA TERMINATED NORMALLY****\n"
        "TOTAL RUN TIME: 0 days 0 hours 1 minutes 0 seconds 0 msec\n")


def block(eps: str = "7.1234", refrac: str = "1.4321", rsolv: str = "1.2500", solvent: bool = True,
          smd: bool = False) -> str:
    """Bloco do ORCA 6 (com ``Solvent:``); ``solvent=False`` dá o do ORCA 5 com CPCM, que não imprime o nome."""
    return ("--------------------\n"
            "CPCM SOLVATION MODEL\n"
            "--------------------\n"
            "CPCM parameters:\n"
            f"  Epsilon                                         ...      {eps}\n"
            f"  Refrac                                          ...       {refrac}\n"
            f"  Rsolv                                           ...       {rsolv}\n"
            "  Surface type                                    ... GAUSSIAN VDW\n"
            "  Epsilon function type                           ...         CPCM\n"
            + ("Solvent:                                          ... SOLVENTE-X\n" if solvent else "")
            + ("SMD-CDS solvent descriptors:\n"
               "  Soln                                            ...       1.1111\n" if smd else "")
            + "Radii:\n"
            " Radius for H  used is    2.0000 Bohr (=   1.0000 Ang.)\n"
            "Calculating surface                               ...        done! (  0.0s)\n"
            "Overall time for CPCM initialization              ...                 0.0s\n\n")


def lr_header(kind: str) -> str:
    return ("                    *** TD-DFT CALCULATION INITIALIZED ***\n\n"
            "---------------------------------\n"
            f"    LR-CPCM ({kind})\n"
            "---------------------------------\n\n"
            "Setting up CPCM data             ... done\n\n")


ABSORPTION = ("-----------------------------------------------------------------------------\n"
              "         ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS\n"
              "-----------------------------------------------------------------------------\n"
              "  0-1A  ->  1-1A    3.000000   24196.6   413.3   0.100000000   0.1   0.1   0.1   0.1\n\n")


def line_of(text: str, needle: str, nth: int = -1) -> int:
    """Linha (a partir de 1) da ``nth`` ocorrência de ``needle`` no texto."""
    found = [i + 1 for i, row in enumerate(text.split("\n")) if needle in row]
    return found[nth]


# ---------------------------------------------------------------- leitura do bloco


def test_orca6_copia_os_parametros_com_a_linha():
    text = HEAD + block() + TAIL
    rec = O.implicit_solvation(text, "saida.out")
    assert rec is not None and rec["file"] == "saida.out" and rec["n_blocks"] == 1
    assert rec["model"] == {"value": "CPCM", "raw": "CPCM SOLVATION MODEL", "line": 13, "why": None}
    assert rec["epsilon"] == {"value": 7.1234, "raw": "7.1234", "line": 16, "why": None}
    assert rec["refractive_index"]["value"] == 1.4321 and rec["refractive_index"]["line"] == 17
    assert rec["rsolv"]["value"] == 1.25 and rec["rsolv"]["raw"] == "1.2500" and rec["rsolv"]["line"] == 18
    assert rec["epsilon_function"]["value"] == "CPCM" and rec["epsilon_function"]["line"] == 20
    assert rec["solvent"]["value"] == "SOLVENTE-X" and rec["solvent"]["line"] == line_of(text, "Solvent:")
    assert rec["tddft_regime"]["value"] is None and rec["tddft_regime"]["why"] == "a saída não tem TD-DFT/CIS"
    assert set(rec) == {"file", "n_blocks", *O.SOLVATION_FIELDS}
    assert O.solvation_label(rec) == ("saida.out: CPCM (l. 13) · solvente SOLVENTE-X (l. 21) · ε 7.1234 (l. 16) · "
                                      "n 1.4321 (l. 17) · Rsolv 1.2500 (l. 18) · função ε CPCM (l. 20)")


def test_orca5_sem_linha_do_solvente_fica_none_com_motivo():
    rec = O.implicit_solvation(HEAD + block(solvent=False) + TAIL)
    assert rec["solvent"]["value"] is None and rec["solvent"]["line"] is None
    assert rec["solvent"]["why"] == ("o bloco CPCM SOLVATION MODEL não traz a linha Solvent: "
                                     "(o ORCA 5 só a imprime com SMD)")
    assert rec["epsilon"]["value"] == 7.1234   # o resto continua lido
    assert "solvente não lido (o bloco CPCM SOLVATION MODEL não traz a linha Solvent:" in O.solvation_label(rec)


def test_smd_pelos_descritores_cds():
    text = HEAD + block(smd=True) + TAIL
    rec = O.implicit_solvation(text)
    assert rec["model"]["value"] == "SMD" and rec["model"]["line"] == line_of(text, "SMD-CDS solvent descriptors")


def test_otimizacao_usa_o_ultimo_bloco():
    text = HEAD + block(eps="7.1234") + "GEOMETRY OPTIMIZATION CYCLE   2\n" + block(eps="9.8765") + TAIL
    rec = O.implicit_solvation(text)
    assert rec["n_blocks"] == 2
    assert rec["epsilon"]["value"] == 9.8765 and rec["epsilon"]["line"] == line_of(text, "Epsilon  ")


def test_linha_ausente_no_bloco_nao_vira_padrao():
    text = HEAD + block().replace("  Refrac      ", "  Outra       ") + TAIL
    rec = O.implicit_solvation(text)
    assert rec["refractive_index"] == {"value": None, "raw": None, "line": None,
                                       "why": "o bloco CPCM SOLVATION MODEL não traz a linha Refrac"}
    assert "n não lido (o bloco CPCM SOLVATION MODEL não traz a linha Refrac)" in O.solvation_label(rec)


def test_pedido_na_entrada_sem_bloco_na_saida_tudo_none_com_motivo():
    rec = O.implicit_solvation(HEAD + TAIL)
    assert rec is not None and rec["n_blocks"] == 0
    for key in O.SOLVATION_FIELDS[:-1]:
        assert rec[key]["value"] is None and rec[key]["why"] == "a saída não traz o bloco CPCM SOLVATION MODEL"
    assert O.solvation_label(rec).startswith("modelo não lido (a saída não traz o bloco CPCM SOLVATION MODEL)")


def test_fase_gasosa_nao_tem_registro():
    assert O.implicit_solvation(GAS_HEAD + TAIL) is None
    assert O.solvation_label(None) is None and O.solvation_label({"model": "x"}) is None


@pytest.mark.parametrize("asked", [("%cpcm", "  epsilon 7.0", "end"), ("! SMD(SOLVENTE-X)",), ("! CPCMC(SOLVENTE-X)",)])
def test_outras_formas_de_pedir_solvente_sem_bloco(asked: tuple[str, ...]):
    echo = "".join(f"|  {9 + i}> {row}\n" for i, row in enumerate(asked))
    rec = O.implicit_solvation(GAS_HEAD.replace("|  2> * xyz", echo + "|  2> * xyz") + TAIL)
    assert rec is not None and rec["epsilon"]["why"] == O.WHY_NO_BLOCK


def test_cpcm_so_em_comentario_da_entrada_e_fase_gasosa():
    assert O.implicit_solvation(GAS_HEAD.replace("SYNTHETIC-BASIS", "SYNTHETIC-BASIS # CPCM(SOLVENTE-X)") + TAIL) is None


# ---------------------------------------------------------------- limites do bloco


def test_linha_depois_do_fim_do_bloco_nao_conta():
    after = "  Refrac                                          ...       9.9999\n"
    text = HEAD + block().replace("  Refrac      ", "  Outra       ") + after + TAIL
    assert O.implicit_solvation(text)["refractive_index"]["why"] == "o bloco CPCM SOLVATION MODEL não traz a linha Refrac"


def test_bloco_sem_linha_de_fechamento_para_em_80_linhas():
    cut = block().replace("  Refrac      ", "  Outra       ").split("Overall time")[0]
    far = "".join(f"linha de enchimento {i}\n" for i in range(O._SOLV_BLOCK_LINES))
    text = HEAD + cut + far + "  Refrac                                          ...       9.9999\n" + TAIL
    rec = O.implicit_solvation(text)
    assert rec["refractive_index"]["value"] is None and rec["epsilon"]["value"] == 7.1234


def test_smd_cds_fora_do_bloco_nao_muda_o_modelo():
    text = HEAD + block() + "SMD-CDS solvent descriptors:\n" + TAIL
    assert O.implicit_solvation(text)["model"]["value"] == "CPCM"


def test_campo_ausente_no_ultimo_bloco_nao_vem_do_anterior():
    text = HEAD + block() + "GEOMETRY OPTIMIZATION CYCLE   2\n" + block().replace("  Rsolv  ", "  Outra  ") + TAIL
    rec = O.implicit_solvation(text)
    assert rec["n_blocks"] == 2 and rec["rsolv"]["value"] is None and rec["epsilon"]["value"] == 7.1234


def test_valor_nao_numerico_tem_motivo_proprio():
    rec = O.implicit_solvation(HEAD + block(eps="infinito", rsolv="1.2.3") + TAIL)
    assert rec["epsilon"]["value"] is None and rec["epsilon"]["why"] == "a linha Epsilon traz um valor não numérico"
    assert rec["rsolv"]["why"] == "a linha Rsolv traz um valor não numérico"
    assert rec["refractive_index"]["value"] == 1.4321


def test_texto_com_caractere_de_controle_ou_longo_nao_e_copiado():
    text = HEAD + block().replace("... SOLVENTE-X", "... SOLV\x1b[31mX\x07").replace(
        "...         CPCM", "...         " + "A" * 61) + TAIL
    rec = O.implicit_solvation(text)
    for key, label in (("solvent", "Solvent:"), ("epsilon_function", "Epsilon function type")):
        assert rec[key]["value"] is None and rec[key]["raw"] is None
        assert rec[key]["why"] == f"a linha {label} traz texto com caractere de controle ou longo demais"
    assert "\x1b" not in O.solvation_label(rec) and "\x07" not in O.solvation_label(rec)


def test_linha_enorme_de_espacos_e_lida_rapido():
    text = HEAD + block().replace("... SOLVENTE-X", "... SOLVENTE-X" + " " * 5_000_000) + TAIL
    start = time.perf_counter()
    rec = O.implicit_solvation(text)
    assert time.perf_counter() - start < 1.0
    assert rec["solvent"]["value"] == "SOLVENTE-X"


# ---------------------------------------------------------------- regime do TD-DFT


def test_td_dft_nao_equilibrio_e_equilibrio():
    text = HEAD + block() + lr_header("non-equilibrium") + ABSORPTION + TAIL
    rec = O.implicit_solvation(text, "td.out")
    assert rec["tddft_regime"] == {"value": O.SOLV_NONEQUILIBRIUM, "raw": "LR-CPCM (non-equilibrium)",
                                   "line": line_of(text, "LR-CPCM ("), "why": None}
    assert O.solvation_label(rec).startswith("td.out: CPCM (l. 13) · solvente SOLVENTE-X (l. 21) · "
                                             f"TD-DFT não equilíbrio (l. {line_of(text, 'LR-CPCM (')}) · ε 7.1234")
    # gradiente do estado excitado: o ORCA troca para equilíbrio; vale o último cabeçalho
    text = HEAD + block() + lr_header("non-equilibrium") + block() + lr_header("equilibrium") + TAIL
    rec = O.implicit_solvation(text)
    assert rec["tddft_regime"]["value"] == O.SOLV_EQUILIBRIUM
    assert rec["tddft_regime"]["line"] == line_of(text, "LR-CPCM (equilibrium)")


def test_td_dft_sem_cabecalho_lr_cpcm_fica_none_com_motivo():
    text = HEAD + block() + "                    *** TD-DFT CALCULATION INITIALIZED ***\n\n" + ABSORPTION + TAIL
    rec = O.implicit_solvation(text)
    assert rec["tddft_regime"]["value"] is None
    assert rec["tddft_regime"]["why"] == O.WHY_NO_LR_HEADER
    assert ("· TD-DFT não lido (TD-DFT/CIS sem o cabeçalho LR-CPCM (equilibrium/non-equilibrium) na saída) · ε"
            in O.solvation_label(rec))


# ---------------------------------------------------------------- linhas como o editor conta


def test_linha_do_editor_com_retorno_de_carro_solto(tmp_path: Path):
    """Um ``\\r`` solto antes do bloco não conta como linha no editor (mesma convenção da última iteração do SCF)."""
    out = tmp_path / "dft.out"
    text = HEAD + "progresso 10%\r20%\r30%\n" + block() + TAIL
    out.write_bytes(text.encode("utf-8"))
    parsed = O.parse_orca_dft(out)
    rec = parsed.metadata["implicit_solvation"]
    editor = out.read_bytes().split(b"\n")
    assert b"Epsilon  " in editor[rec["epsilon"]["line"] - 1]
    assert b"LR-CPCM" not in out.read_bytes() and rec["file"] == "dft.out"


# ---------------------------------------------------------------- importação, portões, manifesto e proveniência


def test_importacao_grava_o_registro(tmp_path: Path):
    out = tmp_path / "dft.out"
    out.write_text(HEAD + block() + TAIL, encoding="utf-8")
    parsed = O.parse_orca_dft(out)
    assert parsed.metadata["implicit_solvation"]["epsilon"]["value"] == 7.1234
    json.dumps(parsed.metadata)   # vai para o banco como JSON
    out.write_text(GAS_HEAD + TAIL, encoding="utf-8")
    assert "implicit_solvation" not in O.parse_orca_dft(out).metadata
    td = tmp_path / "tddft.out"
    td.write_text(HEAD + block() + lr_header("non-equilibrium") + ABSORPTION + TAIL, encoding="utf-8")
    parsed = O.parse_orca_tddft(td)
    assert parsed.states and parsed.metadata["implicit_solvation"]["tddft_regime"]["value"] == O.SOLV_NONEQUILIBRIUM


def test_portoes_registram_sem_mudar_o_veredito(tmp_path: Path):
    (tmp_path / "dft.out").write_text(HEAD + block() + TAIL, encoding="utf-8")
    gate = gates.gate_dft(tmp_path)
    assert gate["checks"]["solvation"].startswith("dft.out: CPCM (l. 13) · solvente SOLVENTE-X")
    assert not any("solv" in f.lower() for f in gate["failures"])
    (tmp_path / "tddft.out").write_text(HEAD + block() + lr_header("equilibrium") + ABSORPTION + TAIL,
                                        encoding="utf-8")
    gate = gates.gate_tddft(tmp_path, [{"energy_eV": 4.0}])
    assert gate["checks"]["solvation"].startswith("tddft.out: CPCM (l. 13) · solvente SOLVENTE-X (l. 21) · "
                                                  "TD-DFT equilíbrio (l. "
                                                  f"{line_of(HEAD + block() + lr_header('equilibrium'), 'LR-CPCM')})")
    (tmp_path / "dft.out").write_text(GAS_HEAD + TAIL, encoding="utf-8")
    assert "solvation" not in gates.gate_dft(tmp_path)["checks"]


def test_manifesto_tem_a_coluna_do_solvente(tmp_path: Path):
    import csv

    from polycalc.pipeline import inputs, service
    from polycalc.pipeline.schema import default_config

    cfg = default_config()
    cfg["stages"]["dft"]["enabled"] = True
    (tmp_path / "manifest.json").write_text(json.dumps({"polycalc_version": "0.0.0-ficticia"}), encoding="utf-8")
    (tmp_path / "A_N1" / inputs.STAGE_DIRS["ff"]).mkdir(parents=True)
    stage = tmp_path / "A_N1" / inputs.STAGE_DIRS["dft"]
    stage.mkdir(parents=True)
    (stage / "dft.out").write_text(HEAD + block() + TAIL, encoding="utf-8")
    (stage / "gate_D.json").write_text(json.dumps(gates.gate_dft(stage)), encoding="utf-8")
    rows = {r["etapa"]: r for r in csv.DictReader(
        service.write_calc_manifest(tmp_path, cfg, {"A_N1": "x"}).open(encoding="utf-8"))}
    assert rows["dft"]["solvente_implicito"].startswith("dft.out: CPCM (l. 13) · ")
    assert "ε 7.1234 (l. 16)" in rows["dft"]["solvente_implicito"]
    assert rows["ff"]["solvente_implicito"] == ""


def test_proveniencia_da_exportacao_leva_o_solvente():
    rec = O.implicit_solvation(HEAD + block() + lr_header("non-equilibrium") + TAIL, "td.out")
    run = SimpleNamespace(polycalc_version="9.9.9", software={"name": "ORCA", "version": "6.0.1"}, parameters={},
                          run_metadata={"implicit_solvation": rec})
    prov = PROV.run_provenance(run)
    assert tuple(prov) == PROV.FIELDS and PROV.FIELDS[-1] == "solvation"
    assert prov["solvation"].startswith("td.out: CPCM (l. 13)") and "TD-DFT não equilíbrio (l. " in prov["solvation"]
    junk = {"implicit_solvation": {"model": {"value": "<b>", "line": "x"}, "epsilon": "não é dict"}}
    assert PROV.solvation(junk) == "modelo não lido · ε não lido · n não lido · Rsolv não lido · função ε não lido"
    assert PROV.solvation({}) is None and PROV.solvation(None) is None


def test_nome_longo_orca5_e_td_dft_chegam_inteiros_na_proveniencia():
    name = "n" * 76 + ".out"
    text = HEAD + block(solvent=False) + lr_header("non-equilibrium") + ABSORPTION + TAIL
    rec = O.implicit_solvation(text, name)
    run = SimpleNamespace(polycalc_version="9.9.9", software={"name": "ORCA", "version": "5.0.4"}, parameters={},
                          run_metadata={"implicit_solvation": rec})
    label = PROV.run_provenance(run)["solvation"]
    assert label == O.solvation_label(rec) and label.count(name) == 1 and len(label) <= O.SOLVATION_LABEL_MAX
    assert f"TD-DFT não equilíbrio (l. {line_of(text, 'LR-CPCM (')})" in label
    assert label.endswith("função ε CPCM (l. 20)")
