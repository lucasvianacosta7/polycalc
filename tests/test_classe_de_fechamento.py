"""Classe de fechamento da otimização do ORCA e resíduos do último ciclo (pedido 1616, item 1).

Saídas **sintéticas**: o formato da tabela "Geometry convergence" e as mensagens do ORCA, com números inventados.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from polycalc.parsers import orca as O
from polycalc.pipeline import gates
from polycalc.services import provenance as PROV

TOL = {"Energy change": 0.000005, "RMS gradient": 0.0001, "MAX gradient": 0.0003, "RMS step": 0.002,
       "MAX step": 0.004}


def _table(values: dict[str, float]) -> str:
    rows = "".join(f"          {item:<16}{values[item]:>16.10f}{tol:>22.10f}      "
                   f"{'YES' if abs(values[item]) <= tol else 'NO'}\n" for item, tol in TOL.items())
    return ("\n                                .--------------------.\n"
            "          ----------------------|Geometry convergence|-------------------------\n"
            "          Item                value                   Tolerance       Converged\n"
            "          ---------------------------------------------------------------------\n"
            + rows +
            "          ........................................................\n"
            "          Max(Bonds)      0.0010      Max(Angles)    0.05\n"
            "          Max(Dihed)        0.10      Max(Improp)    0.00\n"
            "          ---------------------------------------------------------------------\n\n")


HURRAY = ("\n                    ***********************HURRAY********************\n"
          "                    ***        THE OPTIMIZATION HAS CONVERGED     ***\n"
          "                    *************************************************\n")
NOT_YET = "The optimization has not yet converged - more geometry cycles are needed\n"
MSG_GRADIENT = ("       The gradient convergence is overachieved with \n"
                "       reasonable convergence on the displacements\n"
                "       Convergence will therefore be signaled now\n\n")
MSG_STEP = ("       The step convergence is overachieved with \n"
            "       reasonable convergence on the gradient\n"
            "       Convergence will therefore be signaled now\n\n")
MSG_ENERGY = ("       Everything but the energy has converged. However, the energy\n"
              "       appears to be close enough to convergence to make sure that the\n"
              "       final evaluation at the new geometry represents the equilibrium energy.\n"
              "       Convergence will therefore be signaled now\n\n")

BIG = {"Energy change": -0.00002, "RMS gradient": 0.0005, "MAX gradient": 0.0012, "RMS step": 0.01, "MAX step": 0.03}
ALL_OK = {"Energy change": -0.000001, "RMS gradient": 0.00001, "MAX gradient": 0.00006, "RMS step": 0.0004,
          "MAX step": 0.0008}
STEP_OUT = {**ALL_OK, "MAX step": 0.006}            # 1,5 × a tolerância
GRAD_OUT = {**ALL_OK, "MAX gradient": 0.00045}      # 1,5 × a tolerância
ENERGY_OUT = {**ALL_OK, "Energy change": -0.00001}  # 2 × a tolerância


def _out(*parts: str, opt: bool = True) -> str:
    head = ("                                 * O   R   C   A *\n"
            "                           Program Version 6.0.1 -  RELEASE  -\n"
            "================================================================================\n"
            f"|  1> ! SYNTHETIC-METHOD SYNTHETIC-BASIS{' Opt' if opt else ''}\n"
            "|  2> * xyz 0 1\n|  3> H 0.0 0.0 0.0\n|  4> H 0.0 0.0 0.74\n|  5> *\n"
            "|  6> \n|  7>                          ****END OF INPUT****\n"
            "================================================================================\n")
    tail = ("\nFINAL SINGLE POINT ENERGY      -100.000000000000\n"
            "                             ****ORCA TERMINATED NORMALLY****\n"
            "TOTAL RUN TIME: 0 days 0 hours 1 minutes 0 seconds 0 msec\n")
    return head + "".join(parts) + tail


def _cycles(last: dict[str, float], message: str = "", converged: bool = True) -> str:
    """Dois ciclos: o primeiro longe da convergência, o segundo com ``last``, a mensagem e o HURRAY."""
    return _out(_table(BIG), NOT_YET, _table(last), message if converged else NOT_YET, HURRAY if converged else "")


# ---------------------------------------------------------------- as três classes da mensagem do ORCA


def test_todos_os_criterios_em_yes_sem_mensagem():
    rec = O.optimization_closure(_cycles(ALL_OK))
    assert rec is not None
    assert rec["converged"] is True and rec["closure"] == O.CLOSURE_ALL and rec["message"] is None
    assert rec["overachieved"] is None and rec["n_convergence_tables"] == 2
    assert [r["item"] for r in rec["criteria"]] == list(TOL)
    assert all(r["converged"] for r in rec["criteria"])
    e = rec["criteria"][0]
    assert e["value"] == pytest.approx(-0.000001, abs=1e-15) and e["tolerance"] == pytest.approx(0.000005, abs=1e-15)
    assert e["ratio"] == pytest.approx(0.2, rel=1e-9)   # |valor| / tolerância, sem sinal
    assert O.closure_label(rec) == "todos os critérios"


def test_overachieved_de_passo_le_a_mensagem_literal_e_o_criterio_em_no():
    rec = O.optimization_closure(_cycles(STEP_OUT, MSG_STEP))
    assert rec["closure"] == O.CLOSURE_OVERACHIEVED and rec["overachieved"] == "step"
    assert rec["message"] == ("The step convergence is overachieved with reasonable convergence on the gradient "
                              "Convergence will therefore be signaled now")
    step = {r["item"]: r for r in rec["criteria"]}["MAX step"]
    assert step["converged"] is False and step["ratio"] == pytest.approx(1.5, rel=1e-9)
    assert O.closure_label(rec) == "overachieved (passo)"


def test_overachieved_de_gradiente():
    rec = O.optimization_closure(_cycles(GRAD_OUT, MSG_GRADIENT))
    assert rec["closure"] == O.CLOSURE_OVERACHIEVED and rec["overachieved"] == "gradient"
    assert rec["message"].startswith("The gradient convergence is overachieved with reasonable convergence on the "
                                     "displacements")
    assert O.closure_label(rec) == "overachieved (gradiente)"
    grad = {r["item"]: r for r in rec["criteria"]}["MAX gradient"]
    assert grad["converged"] is False and grad["ratio"] == pytest.approx(1.5, rel=1e-9)


def test_gradiente_overachieved_com_o_passo_acima_da_tolerancia_guarda_os_cinco_criterios():
    """O caso que "convergiu" esconde: o ORCA aceita porque o gradiente ficou muito abaixo da tolerância, com os dois
    critérios de passo acima dela. A classe e as razões valor/tolerância dos 5 critérios do último ciclo ficam gravadas."""
    last = {**ALL_OK, "RMS step": 0.003, "MAX step": 0.008}    # 1,5 × e 2 × a tolerância
    rec = O.optimization_closure(_cycles(last, MSG_GRADIENT))
    assert rec["converged"] is True and rec["closure"] == O.CLOSURE_OVERACHIEVED and rec["overachieved"] == "gradient"
    assert O.closure_label(rec) == "overachieved (gradiente)"
    rows = {r["item"]: r for r in rec["criteria"]}
    assert list(rows) == list(TOL)
    want = {"Energy change": (0.2, True), "RMS gradient": (0.1, True), "MAX gradient": (0.2, True),
            "RMS step": (1.5, False), "MAX step": (2.0, False)}
    for item, (ratio, converged) in want.items():
        assert rows[item]["value"] == pytest.approx(last[item], abs=1e-15)
        assert rows[item]["tolerance"] == pytest.approx(TOL[item], abs=1e-15)
        assert rows[item]["ratio"] == pytest.approx(ratio, rel=1e-9) and rows[item]["converged"] is converged
    assert O.closure_residuals(rec).endswith("RMS step 0.003 / 0.002 = 1.50× NO; MAX step 0.008 / 0.004 = 2.00× NO")


def test_tudo_menos_a_energia():
    rec = O.optimization_closure(_cycles(ENERGY_OUT, MSG_ENERGY))
    assert rec["closure"] == O.CLOSURE_ENERGY and rec["overachieved"] is None
    assert rec["message"].startswith("Everything but the energy has converged. However, the energy appears")
    energy = rec["criteria"][0]
    assert energy["item"] == "Energy change" and energy["converged"] is False
    assert energy["ratio"] == pytest.approx(2.0, rel=1e-9)
    assert O.closure_label(rec) == "tudo menos a energia"


# ---------------------------------------------------------------- fora das três classes: não inventa regra


def test_convergiu_com_criterio_em_no_e_sem_mensagem_conhecida_fica_nao_identificada():
    rec = O.optimization_closure(_cycles(STEP_OUT, "       Some other synthetic sentence.\n\n"))
    assert rec["converged"] is True and rec["closure"] == O.CLOSURE_UNIDENTIFIED and rec["message"] is None


def test_sem_aviso_de_convergencia_nao_convergiu_e_guarda_o_ultimo_ciclo():
    rec = O.optimization_closure(_cycles(STEP_OUT, converged=False))
    assert rec["converged"] is False and rec["closure"] == O.CLOSURE_NOT_CONVERGED
    assert {r["item"]: r for r in rec["criteria"]}["MAX step"]["value"] == pytest.approx(0.006, abs=1e-15)


def test_mensagem_de_um_ciclo_anterior_nao_conta():
    """A mensagem lida é a que fica entre a última tabela e o HURRAY; uma frase igual num ciclo antigo não vale."""
    text = _out(_table(BIG), MSG_STEP, NOT_YET, _table(ALL_OK), HURRAY)
    rec = O.optimization_closure(text)
    assert rec["closure"] == O.CLOSURE_ALL and rec["message"] is None


def test_sem_tabela_e_sem_aviso_nao_ha_registro():
    assert O.optimization_closure(_out(opt=False)) is None
    assert O.closure_label(None) is None and O.closure_residuals(None) is None
    assert O.closure_label({"closure": "inventada"}) is None


def test_linha_hostil_e_numero_nao_finito_nao_quebram():
    hostile = "          " + "Energy change " * 2000 + "1.0 1.0 YES\n"
    text = _out("          ----------------------|Geometry convergence|-------------------------\n", hostile,
                "          RMS gradient        1.0e999            0.0001000000      NO\n", HURRAY)
    rec = O.optimization_closure(text)
    assert rec["closure"] == O.CLOSURE_UNIDENTIFIED
    assert rec["criteria"] == [{"item": "RMS gradient", "value": None, "tolerance": 0.0001, "ratio": None,
                                "converged": False}]
    assert O.closure_residuals(rec) == "RMS gradient — / 0.0001 = — NO"


def test_residuos_numa_linha():
    rec = O.optimization_closure(_cycles(STEP_OUT, MSG_STEP))
    line = O.closure_residuals(rec)
    assert line.startswith("Energy change -1e-06 / 5e-06 = 0.20× YES; RMS gradient 1e-05 / 0.0001 = 0.10× YES")
    assert line.endswith("MAX step 0.006 / 0.004 = 1.50× NO")


# ---------------------------------------------------------------- importação, portão, manifesto e exportação


def test_importacao_grava_a_classe_sem_mudar_o_estado(tmp_path: Path):
    out = tmp_path / "dft.out"
    out.write_text(_cycles(ENERGY_OUT, MSG_ENERGY), encoding="utf-8")
    parsed = O.parse_orca_dft(out)
    assert parsed.metadata["optimization_converged"] is True
    assert parsed.metadata["optimization_closure"]["closure"] == O.CLOSURE_ENERGY
    json.dumps(parsed.metadata)   # vai para o banco como JSON
    assert not any("fechou" in w or "overachieved" in w for w in parsed.warnings)   # só informa
    out.write_text(_cycles(ALL_OK, converged=False), encoding="utf-8")
    parsed = O.parse_orca_dft(out)
    assert parsed.metadata["optimization_converged"] is False
    assert parsed.metadata["optimization_closure"]["closure"] == O.CLOSURE_NOT_CONVERGED
    assert "Não foi encontrada a indicação de convergência da otimização." in parsed.warnings


def test_portao_dft_registra_classe_e_residuos_sem_mudar_o_veredito(tmp_path: Path):
    (tmp_path / "dft.out").write_text(_cycles(STEP_OUT, MSG_STEP), encoding="utf-8")
    gate = gates.gate_dft(tmp_path)
    assert gate["checks"]["opt_closure"] == "overachieved (passo)"
    assert gate["checks"]["opt_residuals"].endswith("MAX step 0.006 / 0.004 = 1.50× NO")
    assert not any("overachieved" in f for f in gate["failures"])


def test_proveniencia_da_exportacao_leva_classe_e_residuos():
    rec = O.optimization_closure(_cycles(GRAD_OUT, MSG_GRADIENT))
    run = SimpleNamespace(polycalc_version="9.9.9", software={"name": "ORCA", "version": "6.0.1"}, parameters={},
                          run_metadata={"optimization_closure": rec})
    prov = PROV.run_provenance(run)
    assert tuple(prov) == PROV.FIELDS
    assert prov["opt_closure"] == "overachieved (gradiente)"
    assert "MAX gradient 0.00045 / 0.0003 = 1.50× NO" in prov["opt_residuals"]
    junk = SimpleNamespace(polycalc_version=None, software=None, parameters=None,
                           run_metadata={"optimization_closure": {"closure": "x", "criteria": "não é lista"}})
    assert PROV.closure(junk.run_metadata) == {"opt_closure": None, "opt_residuals": None}


def test_manifesto_tem_as_colunas_do_fechamento(tmp_path: Path):
    import csv

    from polycalc.pipeline import inputs, service
    from polycalc.pipeline.schema import default_config

    cfg = default_config()
    cfg["stages"]["dft"]["enabled"] = True
    (tmp_path / "manifest.json").write_text(json.dumps({"polycalc_version": "0.0.0-ficticia"}), encoding="utf-8")
    (tmp_path / "A_N1" / inputs.STAGE_DIRS["ff"]).mkdir(parents=True)
    stage = tmp_path / "A_N1" / inputs.STAGE_DIRS["dft"]
    stage.mkdir(parents=True)
    (stage / "dft.out").write_text(_cycles(ENERGY_OUT, MSG_ENERGY), encoding="utf-8")
    (stage / "gate_D.json").write_text(json.dumps(gates.gate_dft(stage)), encoding="utf-8")
    rows = {r["etapa"]: r for r in csv.DictReader(
        service.write_calc_manifest(tmp_path, cfg, {"A_N1": "x"}).open(encoding="utf-8"))}
    assert rows["dft"]["fechamento_otimizacao"] == "tudo menos a energia"
    assert rows["dft"]["residuos_ultimo_ciclo"].startswith("Energy change -1e-05 / 5e-06 = 2.00× NO; ")
    assert rows["ff"]["fechamento_otimizacao"] == "" and rows["ff"]["residuos_ultimo_ciclo"] == ""
