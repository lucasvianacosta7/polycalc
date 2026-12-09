"""Escada do SCF, retirada da análise de estabilidade e avisos que mudam o método (pedido 0320, itens 1 a 3).

Saídas simuladas, escritas à mão no formato das mensagens do ORCA; nenhuma vem de cálculo real. As mensagens literais
da lista de retirada são inventadas para o teste.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from polycalc.parsers import method_warnings as MW
from polycalc.parsers.orca import parse_orca_dft, parse_orca_tddft
from polycalc.pipeline import diagnose as D
from polycalc.pipeline import inputs
from polycalc.pipeline.schema import validate_config
from polycalc.services.calculations import run_dict

from .test_diagnose import MOL, ORCA_GEOM, ORCA_KEYWORD, ORCA_MEMORY, ORCA_MULT, ORCA_SCF, SLURM_OOM, config, package, rules
from .test_tabela_final_e_folga import TITLE, _orca_output, _table

DFT_OUT = f"{MOL}/04_dft/dft.out"
DFT_ERR = f"{MOL}/04_dft/dft.err"
MOL2 = "PTQ10_truncated_N2"
DROP = "MENSAGEM SINTETICA: ANALISE DE ESTABILIDADE SEM SOLUCAO"
STAB_FAIL = f"""
     *** STABILITY ANALYSIS ***
 {DROP}
ORCA finished by error termination in SCF
"""


# ------------------------------------------------------------------ item 1: a escada só desce por falha do SCF


def test_escada_desce_so_com_falha_de_convergencia_do_scf(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: ORCA_SCF})
    cfg = config(dft={})
    plan = D.plan(cfg, D.diagnose(root, cfg))
    assert plan.config["stages"]["dft"]["params"]["auto_keywords"] == "SlowConv" and plan.can_auto


# Cada causa que para a escada, no arquivo em que aparece (saída da etapa, erro da etapa ou log do job).
STOPPERS = {
    "orca_memory": (DFT_OUT, ORCA_MEMORY),
    "orca_keyword": (DFT_OUT, ORCA_KEYWORD),
    "orca_multiplicity": (DFT_OUT, ORCA_MULT),
    "disk_full": (DFT_ERR, "write error: No space left on device\n"),
    "node_memory": ("slurm-4242.out", SLURM_OOM),
    "missing_program": (DFT_ERR, "orca: command not found\n"),
    "segfault": (DFT_ERR, "Segmentation fault (core dumped)\n"),
}


def test_lista_de_paradas_cobre_todas_as_causas():
    assert set(STOPPERS) == set(D.LADDER_STOPPERS)


@pytest.mark.parametrize("stopper", sorted(STOPPERS))
def test_escada_para_com_outra_causa_na_mesma_etapa_ou_no_job(tmp_path, stopper):
    rel, text = STOPPERS[stopper]
    files = {DFT_OUT: ORCA_SCF + text} if rel == DFT_OUT else {DFT_OUT: ORCA_SCF, rel: text}
    root = package(tmp_path, {"dft": "failed"}, files)
    cfg = config(dft={"maxcore": 2000})
    found = D.diagnose(root, cfg)
    assert {"orca_scf", stopper} <= set(rules(found))
    plan = D.plan(cfg, found)
    assert not plan.config["stages"]["dft"]["params"].get("auto_keywords")
    assert not any(c["param"] == "auto_keywords" for c in plan.changes)
    assert any(d.rule == "orca_scf" for d in plan.manual) and not plan.can_auto


def test_causa_em_outra_molecula_nao_para_a_escada_desta(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {
        DFT_OUT: ORCA_SCF, f"{MOL2}/04_dft/.polycalc_status": "failed\n", f"{MOL2}/04_dft/dft.out": ORCA_MEMORY})
    cfg = config(dft={"maxcore": 2000})
    found = D.diagnose(root, cfg)
    assert {(d.rule, d.mol_dir) for d in found} >= {("orca_scf", MOL), ("orca_memory", MOL2)}
    plan = D.plan(cfg, found)
    assert plan.config["stages"]["dft"]["params"]["auto_keywords"] == "SlowConv"
    assert not any(d.rule == "orca_scf" for d in plan.manual)


def test_degrau_grava_copia_e_a_entrada_original_fica_guardada(tmp_path):
    original = "! B3LYP def2-SVP TightSCF\n* xyzfile 0 1 geom.xyz\n"
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: ORCA_SCF, f"{MOL}/04_dft/dft.inp": original})
    cfg = config(dft={"functional": "B3LYP", "basis": "def2-SVP"})
    plan = D.plan(cfg, D.diagnose(root, cfg))
    D.archive_attempt(root, [f"{MOL}/04_dft"], "2026-12-09_1200_t1")
    kept = root / MOL / "04_dft" / D.ATTEMPTS_DIR / "2026-12-09_1200_t1" / "dft.inp"
    assert kept.read_text() == original
    new_input = inputs.orca_dft_input(plan.config["stages"]["dft"]["params"])
    assert "SlowConv" in new_input and "SlowConv" not in original
    # o degrau usado fica nos parâmetros da etapa, que vão para o registro do cálculo importado
    assert plan.changes[0]["param"] == "auto_keywords" and plan.changes[0]["after"] == "SlowConv"


# ------------------------------------------------------------------ item 2: retirar a checagem só com mensagem literal


def _stab(**extra):
    return config(dft={"stability": True, "stability_drop_messages": DROP, **extra})


def test_mensagem_literal_retira_a_estabilidade_e_parte_da_entrada_original(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: STAB_FAIL})
    cfg = _stab(restart_from_last=True)
    found = D.diagnose(root, cfg)
    assert rules(found) == ["stability_drop"]
    assert found[0].data["message"] == DROP and DROP in found[0].evidence
    plan = D.plan(cfg, found)
    prm = plan.config["stages"]["dft"]["params"]
    assert plan.can_auto
    assert prm["stability"] is False and prm["stability_dropped_because"] == DROP
    assert prm["restart_from_last"] is False
    assert "STABPerform" not in inputs.orca_dft_input({**prm, "functional": "B3LYP", "basis": "def2-SVP"})
    assert "STABPerform" in inputs.orca_dft_input({**cfg["stages"]["dft"]["params"], "functional": "B3LYP", "basis": "def2-SVP"})


def test_linha_da_mensagem_vai_para_a_tela_sem_controle(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: f"\x1b[31m  {DROP}\x07 fim\x1b[0m\n"})
    (found,) = D.diagnose(root, _stab())
    assert found.evidence == f"{DROP} fim" and found.data["message"] == DROP


def test_estabilidade_retirada_ganha_da_retomada_pedida_por_outra_correcao(tmp_path):
    geom = "The optimization did not converge but reached the maximum number of\noptimization cycles.\n"
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: STAB_FAIL + geom})
    cfg = _stab()
    plan = D.plan(cfg, D.diagnose(root, cfg))
    assert {"stability_drop", "orca_geom"} <= {d.rule for d in plan.fixed}
    assert plan.config["stages"]["dft"]["params"]["restart_from_last"] is False


def test_retirada_numa_molecula_ganha_da_retomada_pedida_por_outra_depois(tmp_path):
    # A retirada vem antes na ordem (N1); a falha de geometria de N2 pede a última geometria depois. A entrada original
    # vence, porque os parâmetros são da etapa e valem para as duas moléculas.
    root = package(tmp_path, {"dft": "failed"}, {
        DFT_OUT: STAB_FAIL, f"{MOL2}/04_dft/.polycalc_status": "failed\n", f"{MOL2}/04_dft/dft.out": ORCA_GEOM})
    cfg = _stab(restart_from_last=True)
    found = D.diagnose(root, cfg)
    assert [(d.rule, d.mol_dir) for d in found] == [("stability_drop", MOL), ("orca_geom", MOL2)]
    plan = D.plan(cfg, found)
    prm = plan.config["stages"]["dft"]["params"]
    assert prm["stability"] is False and prm["restart_from_last"] is False
    assert [c["after"] for c in plan.changes if c["param"] == "restart_from_last"] == [False, True, False]


def test_degrau_e_retirada_vao_no_mesmo_reenvio(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: STAB_FAIL + ORCA_SCF})
    cfg = _stab()
    plan = D.plan(cfg, D.diagnose(root, cfg))
    prm = plan.config["stages"]["dft"]["params"]
    assert plan.can_auto and prm["stability"] is False and prm["auto_keywords"] == "SlowConv"


def test_codigo_de_saida_sozinho_nao_retira_a_checagem(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {
        DFT_OUT: "ORCA finished by error termination in SCF\n",
        f"{MOL}/04_dft/polycalc_step_failed.log": "a etapa saiu com o código 1\n"})
    cfg = _stab()
    found = D.diagnose(root, cfg)
    assert "stability_drop" not in rules(found)
    assert cfg["stages"]["dft"]["params"]["stability"] is True


def test_comparacao_e_literal_sem_mudar_maiusculas(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: STAB_FAIL.lower()})
    assert "stability_drop" not in rules(D.diagnose(root, _stab()))


def test_sem_lista_ou_sem_analise_nada_e_retirado(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: STAB_FAIL})
    assert "stability_drop" not in rules(D.diagnose(root, config(dft={"stability": True})))
    off = config(dft={"stability": False, "stability_drop_messages": DROP})
    assert "stability_drop" not in rules(D.diagnose(root, off))


def test_falha_de_entrada_para_sem_repetir(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: STAB_FAIL + ORCA_KEYWORD})
    cfg = _stab()
    plan = D.plan(cfg, D.diagnose(root, cfg))
    assert not plan.can_auto and not D.should_auto_retry(cfg, plan)
    assert any(d.rule == "orca_keyword" for d in plan.manual)


def test_lista_de_mensagens_e_conferida_na_configuracao():
    cfg = config(dft={"stability": True, "stability_drop_messages": DROP + "\n\ncurta\n" + "y" * 201,
                      "functional": "B3LYP"})
    _, errors, _ = validate_config(cfg)
    assert ("DFT: na lista de mensagens que retiram a análise de estabilidade, a linha 3 tem 5 caracteres, a linha 4 "
            "tem 201 caracteres; cada linha precisa ter de 8 a 200 caracteres.") in errors
    cfg["stages"]["dft"]["params"]["stability_drop_messages"] = "\n".join(f"{DROP} {i}" for i in range(21))
    _, errors, _ = validate_config(cfg)
    assert any("a lista tem 21 linhas; o máximo é 20" in e for e in errors)
    cfg["stages"]["dft"]["params"]["stability_drop_messages"] = "\n".join(["a", "bb", "ccc", "dddd", DROP])
    _, errors, _ = validate_config(cfg)
    assert any("a linha 1 tem 1 caractere, a linha 2 tem 2 caracteres, a linha 3 tem 3 caracteres (e mais 1)" in e
               for e in errors)
    cfg["stages"]["dft"]["params"]["stability_drop_messages"] = DROP + "\n\n"
    _, errors, _ = validate_config(cfg)
    assert not any("estabilidade" in e for e in errors)


def test_lista_vale_tambem_para_o_td_dft_e_tem_teto_de_200():
    cfg = config(tddft={"stability": True, "stability_drop_messages": "x" * 201, "functional": "B3LYP"})
    _, errors, _ = validate_config(cfg)
    assert any(e.startswith("Estados excitados TD-DFT: na lista") and "a linha 1 tem 201 caracteres" in e for e in errors)
    cfg["stages"]["tddft"]["params"]["stability_drop_messages"] = "x" * 200
    _, errors, _ = validate_config(cfg)
    assert not any("estabilidade" in e for e in errors)


def test_lista_invalida_nao_retira_nada_no_diagnostico(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: STAB_FAIL + " ERRO\n"})
    cfg = config(dft={"stability": True, "stability_drop_messages": "ERRO\n" + DROP})
    assert "stability_drop" not in rules(D.diagnose(root, cfg))


# ------------------------------------------------------------------ item 3: avisos que mudam o método pedido

WARN_OUT = """
WARNING: Geometry Optimization
  ===> : Switching off AutoStart
         For restart on a previous wavefunction, please use MOREAD

WARNING: synthetic approximation XY requested
  ===> : approximation XY is switched off for this method

WARNING: synthetic option Q
  ===> : option Q changed to option R

WARNING: just a note about printing
  ===> : nothing else happens here
"""


def test_avisos_que_mudam_o_pedido_sao_lidos_e_os_de_rotina_nao():
    found = MW.extract(WARN_OUT)
    assert len(found) == 2
    assert found[0] == "WARNING: synthetic approximation XY requested — approximation XY is switched off for this method"
    assert "changed to option R" in found[1]
    assert not any("AutoStart" in w for w in found)


def test_rotina_so_fica_de_fora_quando_e_a_unica_mudanca():
    assert MW.extract("WARNING: synthetic note\n  ===> : this line can be safely ignored\n") == []
    assert MW.extract("WARNING: synthetic note\n  ===> : this can be ignored\n") == []
    both = MW.extract("WARNING: synthetic option Z\n  ===> : Switching off AutoStart and option Z switched off\n")
    assert both == ["WARNING: synthetic option Z — Switching off AutoStart and option Z switched off"]


def test_aviso_repetido_conta_uma_vez_e_linha_em_branco_fecha_o_bloco():
    text = "WARNING: synthetic option Q\n  ===> : option Q switched off\n\n" * 3
    assert MW.extract(text) == ["WARNING: synthetic option Q — option Q switched off"]
    apart = MW.extract("WARNING: synthetic note\n\n  option Q switched off\n")
    assert apart == []


def test_leitura_tem_teto_de_avisos_e_de_tamanho():
    hostile = "".join(f"WARNING: item {i} {'x' * 1000}\n  ===> : turned off\n\n" for i in range(500))
    found = MW.extract(hostile)
    assert len(found) == MW.MAX_WARNINGS and all(len(w) <= 200 for w in found)
    assert MW.extract("WARNING: \x1b[31mopção\x07 ignored\n") == ["WARNING: opção ignored"]


def _orca_out(extra: str) -> str:
    return ("                                 * O   R   C   A *\n"
            "                           Program Version 6.0.1 -  RELEASE  -\n"
            + extra +
            "\nFINAL SINGLE POINT ENERGY      -100.000000000000\n"
            "                             ****ORCA TERMINATED NORMALLY****\n")


def test_metodo_efetivo_vai_para_os_metadados_e_avisa(tmp_path):
    out = tmp_path / "dft.out"
    out.write_text(_orca_out(WARN_OUT))
    parsed = parse_orca_dft(out)
    assert parsed.metadata["effective_method_differs"] is True
    assert len(parsed.metadata["method_warnings"]) == 2
    assert any(w.startswith("Método efetivo ≠ pedido: o programa avisou que trocou ou desligou algo da entrada (texto "
                            "do ORCA, em inglês: WARNING: synthetic approximation XY requested — ") for w in parsed.warnings)
    clean = tmp_path / "limpo.out"
    clean.write_text(_orca_out("WARNING: Geometry Optimization\n  ===> : Switching off AutoStart\n\n"))
    parsed = parse_orca_dft(clean)
    assert "method_warnings" not in parsed.metadata and not any("Método efetivo" in w for w in parsed.warnings)


def test_execucao_expoe_os_avisos_para_o_selo():
    monomer = SimpleNamespace(name="X", variant="full")
    oligomer = SimpleNamespace(uid="o1", template=SimpleNamespace(monomer=monomer), n_units=2)
    run = SimpleNamespace(uid="r1", module="dft", mode="imported", status="completed", superseded=False,
                          protocol_signature="", parameters={}, software={}, warnings=[], errors=[], source_dir=None,
                          job_uid=None, created_at=None, finished_at=None, oligomer=oligomer, results=[], states=[],
                          run_metadata={"method_warnings": ["WARNING: a ===> : b switched off"]})
    assert run_dict(run)["method_warnings"] == ["WARNING: a ===> : b switched off"]   # type: ignore[arg-type]
    run.run_metadata = None
    assert run_dict(run)["method_warnings"] == []   # type: ignore[arg-type]


def test_td_dft_tambem_le_os_avisos(tmp_path):
    out = tmp_path / "td.out"
    out.write_text(_orca_output(WARN_OUT, _table(TITLE, [2.5, 2.9], [0.8, 0.2])), encoding="utf-8")
    parsed = parse_orca_tddft(out)
    assert parsed.errors == [] and parsed.metadata["effective_method_differs"] is True
    assert len(parsed.metadata["method_warnings"]) == 2
    assert any(w.startswith("Método efetivo ≠ pedido") for w in parsed.warnings)


def test_dataset_leva_os_avisos_na_procedencia(tmp_path: Path):
    pytest.importorskip("rdkit")
    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.parsers.common import ParseResult
    from polycalc.services import calculations as C
    from polycalc.services import datasets as DS
    from polycalc.services import structures as S

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        proj = S.create_project(s, {"name": "Avisos", "code": "AV1"})
        mon = S.create_monomer(s, proj, name="Unidade", smiles="[*:1]c1ccc([*:2])s1", variant="full")
        oligs = {o.n_units: o for o in S.generate_oligomers(s, mon.templates[0], [1, 2])}
        for n, found in ((1, ["WARNING: a — b switched off", "WARNING: c — d ignored"]), (2, None)):
            pr = ParseResult(module="dft")
            pr.add("HOMO_eV", -5.0 - n / 10, "eV")
            pr.metadata = {"method_warnings": found} if found else {}
            C.store_parse_result(s, settings, oligs[n], pr, file_roles={}, parameters={},
                                 software={"name": "orca", "version": "0"}, source_dir=None, copy_files=False,
                                 job_uid=None, mode="imported")
        built = DS.build_dataset(s, proj.uid, {"mode": "oligomer", "modules": [{"module": "dft"}]})
    column = sorted(built["provenance"]["method_warnings"].fillna("—"))
    assert column == sorted(["WARNING: a — b switched off | WARNING: c — d ignored", "—"])
