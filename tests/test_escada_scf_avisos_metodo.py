"""Escada do SCF, retirada da análise de estabilidade e avisos que mudam o método (pedido 0320, itens 1 a 3).

Saídas simuladas, escritas à mão no formato das mensagens do ORCA; nenhuma vem de cálculo real. As mensagens literais
da lista de retirada são inventadas para o teste.
"""

from __future__ import annotations

from types import SimpleNamespace

from polycalc.parsers import method_warnings as MW
from polycalc.parsers.orca import parse_orca_dft
from polycalc.pipeline import diagnose as D
from polycalc.pipeline import inputs
from polycalc.pipeline.schema import validate_config
from polycalc.services.calculations import run_dict

from .test_diagnose import MOL, ORCA_KEYWORD, ORCA_MEMORY, ORCA_SCF, SLURM_OOM, config, package, rules

DFT_OUT = f"{MOL}/04_dft/dft.out"
DFT_ERR = f"{MOL}/04_dft/dft.err"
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


def test_escada_para_com_memoria_entrada_ou_disco_na_mesma_etapa(tmp_path):
    cases = {
        "memória": {DFT_OUT: ORCA_SCF + ORCA_MEMORY},
        "entrada": {DFT_OUT: ORCA_SCF + ORCA_KEYWORD},
        "disco": {DFT_OUT: ORCA_SCF, DFT_ERR: "write error: No space left on device\n"},
    }
    for name, files in cases.items():
        root = package(tmp_path / name, {"dft": "failed"}, files)
        cfg = config(dft={})
        found = D.diagnose(root, cfg)
        assert "orca_scf" in rules(found), name
        plan = D.plan(cfg, found)
        assert not plan.config["stages"]["dft"]["params"].get("auto_keywords"), name
        assert not any(c["param"] == "auto_keywords" for c in plan.changes), name
        assert any(d.rule == "orca_scf" for d in plan.manual) and not plan.can_auto, name


def test_escada_para_com_memoria_do_no_no_log_do_job(tmp_path):
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: ORCA_SCF, "slurm-4242.out": SLURM_OOM})
    cfg = config(dft={"maxcore": 2000})
    plan = D.plan(cfg, D.diagnose(root, cfg))
    assert not plan.config["stages"]["dft"]["params"].get("auto_keywords")
    assert any(d.rule == "orca_scf" for d in plan.manual)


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


def test_estabilidade_retirada_ganha_da_retomada_pedida_por_outra_correcao(tmp_path):
    geom = "The optimization did not converge but reached the maximum number of\noptimization cycles.\n"
    root = package(tmp_path, {"dft": "failed"}, {DFT_OUT: STAB_FAIL + geom})
    cfg = _stab()
    plan = D.plan(cfg, D.diagnose(root, cfg))
    assert {"stability_drop", "orca_geom"} <= {d.rule for d in plan.fixed}
    assert plan.config["stages"]["dft"]["params"]["restart_from_last"] is False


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
    cfg = config(dft={"stability": True, "stability_drop_messages": "curta\n" + DROP, "functional": "B3LYP"})
    _, errors, _ = validate_config(cfg)
    assert any("ao menos 8 caracteres" in e for e in errors)
    cfg["stages"]["dft"]["params"]["stability_drop_messages"] = "\n".join(f"{DROP} {i}" for i in range(21))
    _, errors, _ = validate_config(cfg)
    assert any("no máximo 20 mensagens" in e for e in errors)
    cfg["stages"]["dft"]["params"]["stability_drop_messages"] = DROP + "\n\n"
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
    assert found[0].startswith("WARNING: synthetic approximation XY requested") and "switched off" in found[0]
    assert "changed to option R" in found[1]
    assert not any("AutoStart" in w for w in found)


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
    assert any(w.startswith("Método efetivo ≠ pedido") for w in parsed.warnings)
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
