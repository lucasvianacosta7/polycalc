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


# --------------------------------------------------------------------------- #
# Pedido 1654: avisos condicionais, controle de AutoTRAH e limpeza de selo falso
# --------------------------------------------------------------------------- #

_CONDITIONAL_BLOCK = (
    "WARNING: functional X requested\n"
    "  ===> : libXC variant has now been activated\n"
    "  ===> : Any manually given DFX/HFX/RangeSep scaling parameters are IGNORED!\n\n"
)

_SCNL_BLOCK = (
    "WARNING: Analytic gradients for DFT-NL dispersion can only be done using the self-consistent method\n"
    "  ===> : Switching to SCNL\n\n"
)

_AUTOTRAH_BLOCK = (
    "WARNING: Self-consistent DFT-NL dispersion not compatible with AutoTRAH\n"
    "  ===> : Switching AutoTRAH off\n\n"
)

_ECHO_PLAIN = (
    "|  1> ! FunctionalX BasisY TightSCF Opt\n"
    "|  2> %pal nprocs 4 end\n"
    "|  3> * xyz 0 1\n"
    "|  4>   C 0.0 0.0 0.0\n"
    "|  5> *\n"
    "|  6>                          ****END OF INPUT****\n\n"
)


def _echo_with(extra_input: str) -> str:
    return (
        "|  1> ! FunctionalX BasisY TightSCF Opt\n"
        + extra_input
        + "|  9> * xyz 0 1\n"
        "| 10>   C 0.0 0.0 0.0\n"
        "| 11> *\n"
        "| 12>                          ****END OF INPUT****\n\n"
    )


def test_aviso_condicional_sem_palavra_chave_vira_informativo_sem_selo(tmp_path):
    text = _orca_out(_ECHO_PLAIN + _CONDITIONAL_BLOCK)
    changes, notes = MW.extract_classified(text)
    assert changes == []
    assert len(notes) == 1 and "Any manually given DFX/HFX/RangeSep" in notes[0]
    assert MW.extract(text) == []

    out = tmp_path / "dft_cond.out"
    out.write_text(text, encoding="utf-8")
    parsed = parse_orca_dft(out)
    assert "method_warnings" not in parsed.metadata
    assert not parsed.metadata.get("effective_method_differs")
    assert parsed.metadata["method_warnings_info"] == notes
    assert not any(w.startswith(MW.WARNING_PREFIX) for w in parsed.warnings)

    td_out = tmp_path / "td_cond.out"
    td_out.write_text(_orca_output(_ECHO_PLAIN + _CONDITIONAL_BLOCK, _table(TITLE, [2.5], [0.5])), encoding="utf-8")
    td_parsed = parse_orca_tddft(td_out)
    assert "method_warnings" not in td_parsed.metadata
    assert td_parsed.metadata["method_warnings_info"] == notes
    assert not any(w.startswith(MW.WARNING_PREFIX) for w in td_parsed.warnings)


@pytest.mark.parametrize("snippet", [
    "|  2> %method\n|  3>   ScalHFX 0.25\n|  4> end\n",
    "|  2> %method\n|  3>   ScalDFX = 0.75\n|  4> end\n",
    "|  2> %method\n|  3>   RangeSepMu 0.33\n|  4> end\n",
    "|  2> %method\n|  3>   RangeSepEXX 0.20\n|  4> end\n",
])
def test_aviso_condicional_com_palavra_chave_na_entrada_gera_selo(tmp_path, snippet):
    text = _orca_out(_echo_with(snippet) + _CONDITIONAL_BLOCK)
    changes, notes = MW.extract_classified(text)
    assert len(changes) == 1 and "Any manually given DFX/HFX/RangeSep" in changes[0]
    assert notes == []

    out = tmp_path / "dft_with_kw.out"
    out.write_text(text, encoding="utf-8")
    parsed = parse_orca_dft(out)
    assert parsed.metadata["effective_method_differs"] is True
    assert parsed.metadata["method_warnings"] == changes
    assert "method_warnings_info" not in parsed.metadata
    assert any(w.startswith(MW.WARNING_PREFIX) for w in parsed.warnings)


def test_comentario_aspas_e_geometria_nao_disparam_aviso_condicional():
    tricky = _echo_with(
        "|  2> # ScalHFX 0.25\n"
        '|  3> %scf MOInp "hfx_old.gbw" end\n'
        "|  4> * xyzfile 0 1 rangesep_geom.xyz\n"
    )
    changes, notes = MW.extract_classified(_orca_out(tricky + _CONDITIONAL_BLOCK))
    assert changes == [] and len(notes) == 1

    # Palavra-chave citada com 2 letras só casa por igualdade exata (não por substring em "xyz"/"proxy").
    two_letter = "WARNING: method Y\n  ===> : if given, XY is ignored\n\n"
    assert MW.extract_classified(two_letter, ["! FunctionalX proxy"]) == ([], ["WARNING: method Y — if given, XY is ignored"])
    assert MW.extract_classified(two_letter, ["! FunctionalX XY"]) == (["WARNING: method Y — if given, XY is ignored"], [])

    # Bloco de coordenadas (* xyz ... *) é ignorado; linhas depois do "*" que fecha voltam a contar.
    he_warn = "WARNING: method Y\n  ===> : if given, He is ignored\n\n"
    assert MW.extract_classified(he_warn, ["! FunctionalX", "* xyz 0 1", "He 0.0 0.0 0.0", "*"])[0] == []
    assert len(MW.extract_classified(he_warn, ["! FunctionalX", "* xyz 0 1", "C 0.0 0.0 0.0", "*", "%method He 1 end"])[0]) == 1


def test_outras_formas_condicionais_e_combinacao_com_scnl():
    if_given = "WARNING: method Y\n  ===> : custom AuxScale / BetaCut settings, if given, are ignored\n\n"
    assert MW.extract_classified(if_given, ["! FunctionalX BasisY"])[0] == []
    assert len(MW.extract_classified(if_given, ["! FunctionalX BasisY"])[1]) == 1
    assert len(MW.extract_classified(if_given, ["! FunctionalX", "%method AuxScale 0.5 end"])[0]) == 1

    user_spec = "WARNING: method Z\n  ===> : user-specified GammaCut values will not be used\n\n"
    assert MW.extract_classified(user_spec, ["! FunctionalX"])[0] == []
    assert len(MW.extract_classified(user_spec, ["%method GammaCut 1.2 end"])[0]) == 1

    # Sem palavra-chave citada: condicional vai como informativo mesmo com entrada preenchida.
    generic_cond = "WARNING: method Z\n  ===> : Any manually given scaling parameters are ignored\n\n"
    assert MW.extract_classified(generic_cond, ["! FunctionalX BasisY"]) == (
        [], ["WARNING: method Z — Any manually given scaling parameters are ignored"],
    )

    # SCNL dá selo; junto com o bloco condicional sem a palavra-chave, cada um vai para seu lugar.
    both = _orca_out(_ECHO_PLAIN + _CONDITIONAL_BLOCK + _SCNL_BLOCK)
    changes, notes = MW.extract_classified(both)
    assert changes == [
        "WARNING: Analytic gradients for DFT-NL dispersion can only be done using the self-consistent method — Switching to SCNL"
    ]
    assert len(notes) == 1 and "Any manually given DFX/HFX/RangeSep" in notes[0]

    # Se o mesmo bloco tiver mudança incondicional e frase condicional, o bloco todo conta como mudança.
    mixed_block = (
        "WARNING: method X\n"
        "  ===> : Switching to SCNL\n"
        "  ===> : Any manually given DFX/HFX/RangeSep scaling parameters are IGNORED!\n\n"
    )
    m_changes, m_notes = MW.extract_classified(_orca_out(_ECHO_PLAIN + mixed_block))
    assert len(m_changes) == 1 and m_notes == []


def test_controle_autotrah_e_avisos_nao_metodologicos_ficam_de_fora():
    extra = (
        _AUTOTRAH_BLOCK
        + "WARNING: Self-consistent DFT-NL dispersion\n  ===> : Switching off AutoTRAH\n\n"
        + "WARNING: CIS/ROCIS methods need fully converged wavefunctions\n\n"
        + "WARNING: small HOMO-LUMO gap\n\n"
    )
    assert MW.extract_classified(_orca_out(_ECHO_PLAIN + extra)) == ([], [])


def test_teto_de_avisos_informativos_em_saida_hostil():
    hostile = "".join(
        f"WARNING: functional X {i}\n  ===> : Any manually given Key{i} scaling parameters are IGNORED!\n\n"
        for i in range(100)
    )
    changes, notes = MW.extract_classified(hostile, ["! FunctionalX"])
    assert changes == [] and len(notes) == MW.MAX_WARNINGS and all(len(n) <= 200 for n in notes)


def test_recontagem_na_leitura_e_dataset_limpa_selo_falso_sem_apagar_aviso(tmp_path: Path):
    pytest.importorskip("rdkit")
    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.parsers.common import ParseResult
    from polycalc.services import calculations as C
    from polycalc.services import datasets as DS
    from polycalc.services import structures as S

    false_warn = (
        "WARNING: functional X requested — libXC variant has now been activated — "
        "Any manually given DFX/HFX/RangeSep scaling parameters are IGNORED!"
    )
    scnl_warn = (
        "WARNING: Analytic gradients for DFT-NL dispersion can only be done using the self-consistent method — "
        "Switching to SCNL"
    )
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        proj = S.create_project(s, {"name": "Reclassifica", "code": "RC1"})
        mon = S.create_monomer(s, proj, name="Unidade", smiles="[*:1]c1ccc([*:2])s1", variant="full")
        oligs = {o.n_units: o for o in S.generate_oligomers(s, mon.templates[0], [1, 2, 3])}

        # N=1: corrida antiga só com falso positivo (entrada sem DFX/HFX/RangeSep)
        p1 = ParseResult(module="dft")
        p1.add("HOMO_eV", -5.1, "eV")
        p1.metadata = {"input_echo": ["! FunctionalX BasisY TightSCF"], "method_warnings": [false_warn],
                       "effective_method_differs": True}
        p1.warnings = [MW.format_warning([false_warn])]
        r1 = C.store_parse_result(s, settings, oligs[1], p1, file_roles={}, parameters={},
                                  software={"name": "orca", "version": "6"}, source_dir=None, copy_files=False,
                                  job_uid=None, mode="imported")

        # N=2: corrida antiga com falso positivo + SCNL real
        p2 = ParseResult(module="dft")
        p2.add("HOMO_eV", -5.2, "eV")
        p2.metadata = {"input_echo": ["! FunctionalX BasisY TightSCF"], "method_warnings": [false_warn, scnl_warn],
                       "effective_method_differs": True}
        p2.warnings = [MW.format_warning([false_warn, scnl_warn])]
        r2 = C.store_parse_result(s, settings, oligs[2], p2, file_roles={}, parameters={},
                                  software={"name": "orca", "version": "6"}, source_dir=None, copy_files=False,
                                  job_uid=None, mode="imported")

        # N=3: corrida antiga com aviso condicional E ScalHFX na entrada (mudança real!)
        p3 = ParseResult(module="dft")
        p3.add("HOMO_eV", -5.3, "eV")
        p3.metadata = {"input_echo": ["! FunctionalX BasisY", "%method", "  ScalHFX 0.25", "end"],
                       "method_warnings": [false_warn], "effective_method_differs": True}
        p3.warnings = [MW.format_warning([false_warn])]
        r3 = C.store_parse_result(s, settings, oligs[3], p3, file_roles={}, parameters={},
                                  software={"name": "orca", "version": "6"}, source_dir=None, copy_files=False,
                                  job_uid=None, mode="imported")

        # Antes mesmo do reprocessamento no banco, a leitura e o dataset já filtram o falso positivo.
        d1 = C.run_dict(r1)
        assert d1["method_warnings"] == [] and d1["method_warnings_info"] == [false_warn]
        d2 = C.run_dict(r2)
        assert d2["method_warnings"] == [scnl_warn] and d2["method_warnings_info"] == [false_warn]
        d3 = C.run_dict(r3)
        assert d3["method_warnings"] == [false_warn] and d3["method_warnings_info"] == []

        built = DS.build_dataset(s, proj.uid, {"mode": "oligomer", "modules": [{"module": "dft"}]})
        prov = built["provenance"].set_index("n_units")["method_warnings"].fillna("—").to_dict()
        assert prov == {1: "—", 2: scnl_warn, 3: false_warn}

        # Reprocessamento limpa o registro no banco sem apagar o aviso.
        summary = C.reprocess_method_warnings(s, proj.uid)
        assert summary == {"checked": 3, "updated": 2, "cleared": 1, "kept": 1}

        assert r1.status == "completed"
        assert r1.warnings == []
        assert "method_warnings" not in r1.run_metadata
        assert r1.run_metadata["effective_method_differs"] is False
        assert r1.run_metadata["method_warnings_info"] == [false_warn]

        assert r2.status == "completed_with_warnings"
        assert r2.run_metadata["method_warnings"] == [scnl_warn]
        assert r2.run_metadata["effective_method_differs"] is True
        assert r2.run_metadata["method_warnings_info"] == [false_warn]
        assert r2.warnings == [MW.format_warning([scnl_warn])]

        assert r3.status == "completed_with_warnings"
        assert r3.run_metadata["method_warnings"] == [false_warn]
        assert "method_warnings_info" not in r3.run_metadata

        # Idempotente na segunda passagem.
        assert C.reprocess_method_warnings(s, proj.uid) == {"checked": 3, "updated": 0, "cleared": 0, "kept": 0}


def test_reclassify_record_preserva_outro_aviso_falha_e_admissao():
    false_warn = (
        "WARNING: functional X requested — libXC variant has now been activated — "
        "Any manually given DFX/HFX/RangeSep scaling parameters are IGNORED!"
    )
    meta = {"input_echo": ["! FunctionalX BasisY"], "method_warnings": [false_warn], "effective_method_differs": True}

    # Com outro aviso de cálculo: limpa o selo, mantém o outro aviso e o estado completed_with_warnings.
    changed, m1, w1, st1 = MW.reclassify_record(meta, [MW.format_warning([false_warn]), "Outro aviso"], "completed_with_warnings")
    assert changed is True and st1 == "completed_with_warnings" and w1 == ["Outro aviso"]
    assert m1["method_warnings_info"] == [false_warn] and m1["effective_method_differs"] is False

    # Com aviso apenas de Admissão: volta para completed preservando o aviso de Admissão.
    changed, m2, w2, st2 = MW.reclassify_record(meta, [MW.format_warning([false_warn]), "Admissão: aviso: núcleos"], "completed_with_warnings")
    assert changed is True and st2 == "completed" and w2 == ["Admissão: aviso: núcleos"]
    assert m2["method_warnings_info"] == [false_warn]

    # Corrida failed continua failed.
    changed, m3, w3, st3 = MW.reclassify_record(meta, [MW.format_warning([false_warn])], "failed")
    assert changed is True and st3 == "failed" and w3 == [] and m3["method_warnings_info"] == [false_warn]


def test_migracao_0008_limpa_selo_falso_em_banco_existente(tmp_path: Path):
    pytest.importorskip("rdkit")
    import sqlite3
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    from polycalc.config import load_settings
    from polycalc.db import CalculationRun, Database
    from polycalc.db.migrate import SCRIPT_LOCATION, ensure_schema, head_revision
    from polycalc.parsers.common import ParseResult
    from polycalc.services import calculations as C
    from polycalc.services import structures as S

    false_warn = (
        "WARNING: functional X requested — libXC variant has now been activated — "
        "Any manually given DFX/HFX/RangeSep scaling parameters are IGNORED!"
    )
    settings = load_settings(tmp_path / "home")
    cfg = Config()
    cfg.set_main_option("script_location", str(SCRIPT_LOCATION))
    engine = create_engine(settings.db_url)
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0007_experimental_scale")
    engine.dispose()

    db = Database(settings.db_url)
    with db.session() as s:
        proj = S.create_project(s, {"name": "Mig0008", "code": "M8"})
        mon = S.create_monomer(s, proj, name="Unidade", smiles="[*:1]c1ccc([*:2])s1", variant="full")
        oligs = {o.n_units: o for o in S.generate_oligomers(s, mon.templates[0], [1, 2])}
        p_false = ParseResult(module="dft")
        p_false.add("HOMO_eV", -5.1, "eV")
        p_false.metadata = {"input_echo": ["! FunctionalX BasisY"], "method_warnings": [false_warn],
                            "effective_method_differs": True}
        p_false.warnings = [MW.format_warning([false_warn])]
        r_false = C.store_parse_result(s, settings, oligs[1], p_false, file_roles={}, parameters={},
                                       software={"name": "orca", "version": "6"}, source_dir=None, copy_files=False,
                                       job_uid=None, mode="imported")
        p_real = ParseResult(module="dft")
        p_real.add("HOMO_eV", -5.2, "eV")
        p_real.metadata = {"input_echo": ["! FunctionalX", "%method", "ScalHFX 0.25", "end"],
                           "method_warnings": [false_warn], "effective_method_differs": True}
        p_real.warnings = [MW.format_warning([false_warn])]
        r_real = C.store_parse_result(s, settings, oligs[2], p_real, file_roles={}, parameters={},
                                      software={"name": "orca", "version": "6"}, source_dir=None, copy_files=False,
                                      job_uid=None, mode="imported")
        uid_false, uid_real = r_false.uid, r_real.uid

    backup = ensure_schema(settings)
    assert backup is not None and backup.is_file()
    with db.session() as s:
        rf = s.query(CalculationRun).filter_by(uid=uid_false).one()
        rr = s.query(CalculationRun).filter_by(uid=uid_real).one()
        assert rf.status == "completed" and rf.warnings == []
        assert "method_warnings" not in rf.run_metadata
        assert rf.run_metadata["effective_method_differs"] is False
        assert rf.run_metadata["method_warnings_info"] == [false_warn]
        assert rr.status == "completed_with_warnings"
        assert rr.run_metadata["method_warnings"] == [false_warn]

    # Downgrade + upgrade de volta para head funciona sem erro nem perda de dados.
    db_file = Path(make_url(settings.db_url).database or "")
    engine = create_engine(settings.db_url)
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0007_experimental_scale")
        command.upgrade(cfg, "head")
    engine.dispose()
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == head_revision()


# ------------------------------------------------------------------ PR #105 r1: corte em 200, eco curto, regex e lacunas

_FALSE_WARN = (
    "WARNING: functional X requested — libXC variant has now been activated — "
    "Any manually given DFX/HFX/RangeSep scaling parameters are IGNORED!"
)


def test_aviso_real_cortado_em_200_caracteres_mantem_o_selo(tmp_path):
    long_block = (
        "WARNING: Analytic gradients for synthetic dispersion model Q need the self-consistent treatment "
        + "of the density in every iteration of the optimization cycle " * 3
        + "\n  ===> : Switching to SCNL\n\n"
    )
    out = tmp_path / "dft_longo.out"
    out.write_text(_orca_out(_ECHO_PLAIN + long_block), encoding="utf-8")
    parsed = parse_orca_dft(out)
    stored = parsed.metadata["method_warnings"]
    assert len(stored) == 1 and len(stored[0]) == 200 and "SCNL" not in stored[0]   # o verbo ficou depois do corte

    assert MW.effective_warnings(parsed.metadata) == stored
    assert MW.info_warnings(parsed.metadata) == []
    changed, _, warnings, status = MW.reclassify_record(parsed.metadata, parsed.warnings, "completed_with_warnings")
    assert changed is False and warnings == parsed.warnings and status == "completed_with_warnings"


def test_rotina_gravada_por_versao_antiga_vai_para_informativo():
    routine = "WARNING: synthetic note — this can be ignored"
    assert MW.reclassify([routine], ["! FunctionalX"]) == ([], [routine])
    # Aviso curto sem verbo de mudança e sem frase de rotina não se prova inofensivo: fica como efetivo.
    plain = "WARNING: synthetic note about option Q"
    assert MW.reclassify([plain], ["! FunctionalX"]) == ([plain], [])
    # A mesma frase num texto cortado em 200 não prova nada: fica como efetiva.
    cut = ("WARNING: synthetic note — this can be ignored " + "x" * 200)[:200]
    assert MW.reclassify([cut], ["! FunctionalX"]) == ([cut], [])


def test_bloco_method_depois_de_geometria_grande_fica_no_eco_e_mantem_o_selo(tmp_path):
    atoms = "".join(f"| {i + 3:2d}>   C {i * 1.5:.1f} 0.0 0.0\n" for i in range(65))
    n = 3 + 65
    echo = (
        "|  1> ! FunctionalX BasisY TightSCF Opt\n"
        "|  2> * xyz 0 1\n"
        + atoms
        + f"| {n}> *\n| {n + 1}> %method\n| {n + 2}>   ScalHFX 0.25\n| {n + 3}> end\n"
        f"| {n + 4}>                          ****END OF INPUT****\n\n"
    )
    out = tmp_path / "dft_grande.out"
    out.write_text(_orca_out(echo + _CONDITIONAL_BLOCK), encoding="utf-8")
    parsed = parse_orca_dft(out)
    assert len(parsed.metadata["method_warnings"]) == 1
    echo_meta = parsed.metadata["input_echo"]
    assert "* xyz 0 1" in echo_meta and "%method" in echo_meta and "  ScalHFX 0.25" in echo_meta
    assert not any(line.strip().startswith("C ") for line in echo_meta)

    # A recontagem na leitura e no reprocessamento vê o ScalHFX e mantém o selo real.
    assert MW.effective_warnings(parsed.metadata) == parsed.metadata["method_warnings"]
    changed, *_ = MW.reclassify_record(parsed.metadata, parsed.warnings, "completed_with_warnings")
    assert changed is False
    monomer = SimpleNamespace(name="X", variant="full")
    oligomer = SimpleNamespace(uid="o1", template=SimpleNamespace(monomer=monomer), n_units=2)
    run = SimpleNamespace(uid="r1", module="dft", mode="imported", status="completed_with_warnings", superseded=False,
                          protocol_signature="", parameters={}, software={}, warnings=parsed.warnings, errors=[],
                          source_dir=None, job_uid=None, created_at=None, finished_at=None, oligomer=oligomer,
                          results=[], states=[], run_metadata=parsed.metadata)
    assert run_dict(run)["method_warnings"] == parsed.metadata["method_warnings"]   # type: ignore[arg-type]


def test_eco_sem_geometria_mantem_cabecalho_e_fechamento():
    from polycalc.parsers.orca import without_geometry

    lines = ["! FunctionalX", "* xyz 0 1", "C 0 0 0", "H 1 0 0", "*", "%method", "ScalHFX 0.25", "end",
             "* xyzfile 0 1 geom.xyz", "%scf MaxIter 50 end"]
    assert without_geometry(["! FunctionalX", "* int 0 1", "C 0 0 0 0 0 0", "*", "%method", "end"]) == [
        "! FunctionalX", "* int 0 1", "*", "%method", "end"]
    assert without_geometry(lines) == ["! FunctionalX", "* xyz 0 1", "*", "%method", "ScalHFX 0.25", "end",
                                       "* xyzfile 0 1 geom.xyz", "%scf MaxIter 50 end"]


def test_espacos_longos_e_seta_solta_nao_travam_a_leitura():
    import time

    t0 = time.perf_counter()
    assert MW.classify_warning(" " * 50_000 + "x", {"dfx"}) == "ignore"
    assert MW.classify_warning(" " * 50_000 + ">" + " " * 50_000 + "x", {"dfx"}) == "ignore"
    assert time.perf_counter() - t0 < 1.0

    block = "WARNING: x" + " " * 380 + ">\n" + ("  " + " " * 380 + "> y\n") * 3 + "\n"
    hostile = block * 2_000   # ~3 MB de blocos que não chegam ao teto de avisos
    t0 = time.perf_counter()
    assert MW.extract_classified(hostile, ["! FunctionalX"]) == ([], [])
    assert time.perf_counter() - t0 < 2.0

    # Com a seta "=>" presente o ARROW roda de fato: espaço longo antes dela não pode voltar atrás em tempo quadrático.
    t0 = time.perf_counter()
    assert MW.classify_warning("x" + " " * 40_000 + "y ===> : z", {"dfx"}) == "ignore"
    assert time.perf_counter() - t0 < 1.0

    # A seta do ORCA continua virando " — " com o espaço normalizado.
    assert MW.extract("WARNING: method Y   ===>   :   option Q switched off\n") == [
        "WARNING: method Y — option Q switched off"
    ]


def test_palavras_chave_valem_quando_nao_ha_eco_da_entrada():
    meta = {"keywords": ["! FunctionalX HFX"], "method_warnings": [_FALSE_WARN], "effective_method_differs": True}
    assert MW.effective_warnings(meta) == [_FALSE_WARN]
    meta_sem = {"keywords": ["! FunctionalX"], "method_warnings": [_FALSE_WARN], "effective_method_differs": True}
    assert MW.effective_warnings(meta_sem) == []
    assert MW.info_warnings(meta_sem) == [_FALSE_WARN]


def test_informativos_ja_gravados_sao_preservados_na_leitura_e_na_limpeza():
    meta = {"input_echo": ["! FunctionalX BasisY"], "method_warnings": [_FALSE_WARN],
            "method_warnings_info": ["WARNING: aviso informativo antigo"], "effective_method_differs": True}
    assert MW.info_warnings(meta) == ["WARNING: aviso informativo antigo", _FALSE_WARN]
    changed, m, _, _ = MW.reclassify_record(meta, [MW.format_warning([_FALSE_WARN])], "completed_with_warnings")
    assert changed is True
    assert m["method_warnings_info"] == ["WARNING: aviso informativo antigo", _FALSE_WARN]
    # Depois da limpeza, a leitura só devolve os informativos gravados (sem repetir).
    assert MW.info_warnings(m) == ["WARNING: aviso informativo antigo", _FALSE_WARN]


def test_reprocessamento_por_projeto_nao_mexe_em_outro_projeto(tmp_path: Path):
    pytest.importorskip("rdkit")
    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.parsers.common import ParseResult
    from polycalc.services import calculations as C
    from polycalc.services import structures as S

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        runs = {}
        for code in ("PA", "PB"):
            proj = S.create_project(s, {"name": f"Projeto {code}", "code": code})
            mon = S.create_monomer(s, proj, name="Unidade", smiles="[*:1]c1ccc([*:2])s1", variant="full")
            olig = S.generate_oligomers(s, mon.templates[0], [1])[0]
            p = ParseResult(module="dft")
            p.add("HOMO_eV", -5.1, "eV")
            p.metadata = {"input_echo": ["! FunctionalX BasisY"], "method_warnings": [_FALSE_WARN],
                          "effective_method_differs": True}
            p.warnings = [MW.format_warning([_FALSE_WARN])]
            runs[code] = (proj.uid, C.store_parse_result(
                s, settings, olig, p, file_roles={}, parameters={}, software={"name": "orca", "version": "6"},
                source_dir=None, copy_files=False, job_uid=None, mode="imported"))

        summary = C.reprocess_method_warnings(s, runs["PA"][0])
        assert summary == {"checked": 1, "updated": 1, "cleared": 1, "kept": 0}
        assert runs["PA"][1].status == "completed" and "method_warnings" not in runs["PA"][1].run_metadata
        assert runs["PB"][1].status == "completed_with_warnings"
        assert runs["PB"][1].run_metadata["method_warnings"] == [_FALSE_WARN]
