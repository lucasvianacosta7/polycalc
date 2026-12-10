"""Pedido 1350: a etapa herda o pior estado das suas execuções ("Concluído com aviso"), com a lista de avisos em frase
simples. Dados sintéticos (tiofeno de 1 a 3 unidades, avisos forjados)."""
from __future__ import annotations

from polycalc.pipeline import inputs
from polycalc.pipeline import service as P

from .test_analysis import client  # noqa: F401  (fixture: API com login)
from .test_leigo_r4 import quad_origin_warning

PKG = "/pacotes/sintetico"


def _pipeline(client, raw: str, runs: list[tuple]) -> str:  # noqa: F811
    """Pipeline com as execuções dadas, na ordem de importação: (n, etapa, estado, avisos, erros[, campos extras]).
    A pasta de cada uma segue o pacote."""
    from polycalc.db import CalculationRun, Oligomer, PipelineRun, Project

    from .test_api import new_project, seed

    uid = new_project(client)
    olig = seed(client, uid, "Teste", "truncated", {1: "C4H4S", 2: "C8H6S2", 3: "C12H8S3"})
    stage_status = {f"Teste_N{n}": {"ff": "completed", "xtb": "completed", "stda": "completed"} for n in (1, 2, 3)}
    with client.app.state.db.session() as s:
        project = s.query(Project).filter_by(uid=uid).one()
        run_uids = []
        for n, sid, status, warnings, errors, *extra in runs:
            oligo = s.query(Oligomer).filter_by(uid=olig[n]).one()
            run = CalculationRun(oligomer_id=oligo.id, module=sid, mode="imported", status=status, warnings=warnings,
                                 errors=errors, source_dir=f"{PKG}/Teste_N{n}/{inputs.STAGE_DIRS[sid]}",
                                 **(extra[0] if extra else {}))
            s.add(run)
            s.flush()
            run_uids.append(run.uid)
        monomer_id = s.query(Oligomer).filter_by(uid=olig[1]).one().template.monomer_id
        pipe = PipelineRun(project_id=project.id, monomer_id=monomer_id, name="Teste", mode="package",
                           status="completed_with_warnings", run_uids=run_uids, stage_status=stage_status)
        s.add(pipe)
        s.flush()
        return pipe.uid


def test_etapa_com_execucao_com_aviso_mostra_o_aviso_e_as_outras_nao_mudam(client, tmp_path):  # noqa: F811
    raw = quad_origin_warning(tmp_path)
    uid = _pipeline(client, raw, [(1, "xtb", "completed", [], []), (1, "stda", "completed", [], []),
                                  (2, "xtb", "completed_with_warnings", [raw], []), (2, "stda", "completed", [], []),
                                  (3, "xtb", "completed", [], []), (3, "stda", "completed", [], [])])
    data = client.get(f"/api/pipeline/{uid}").json()
    assert data["status"] == "completed_with_warnings"                                 # o pacote mostra o aviso
    assert data["stage_status"]["Teste_N2"] == {"ff": "completed", "xtb": "completed_with_warnings", "stda": "completed"}
    for n in (1, 3):                                                                   # sem aviso: nada muda
        assert data["stage_status"][f"Teste_N{n}"] == {"ff": "completed", "xtb": "completed", "stda": "completed"}
    assert list(data["stage_warnings"]) == ["Teste_N2"] and list(data["stage_warnings"]["Teste_N2"]) == ["xtb"]
    (w,) = data["stage_warnings"]["Teste_N2"]["xtb"]
    assert set(w) == {"text", "affects", "fix"}                                        # frase simples, sem o texto cru
    assert "centro de massa" in w["text"] and "Å" not in w["text"] and "só o quadrupolo" in w["affects"]
    assert PKG not in str(data["stage_warnings"])                                      # a pasta do pacote não sai
    listed = next(p for p in client.get("/api/pipeline").json() if p["uid"] == uid)    # a lista (bolinhas) também
    assert listed["stage_status"] == data["stage_status"] and listed["stage_warnings"] == data["stage_warnings"]
    with client.app.state.db.session() as s:                                           # o estado gravado não muda
        assert P.get_pipeline(s, uid).stage_status["Teste_N2"]["xtb"] == "completed"


def test_pior_estado_vence_e_avisos_iguais_nao_se_repetem(client, tmp_path):  # noqa: F811
    raw = quad_origin_warning(tmp_path)
    # sTDA "both": dois cálculos na mesma pasta. Um com aviso, outro que falhou na leitura: a etapa fica com a falha.
    uid = _pipeline(client, raw, [(1, "xtb", "completed_with_warnings", [raw, raw], []),
                                  (1, "stda", "completed_with_warnings", ["Ocupação fracionária no HOMO."], [],
                                   {"parameters": {"method": "tda"}}),
                                  (1, "stda", "failed", [], ["Espectro tda_rpa.dat não encontrado."],
                                   {"parameters": {"method": "rpa"}})])
    data = client.get(f"/api/pipeline/{uid}").json()
    st = data["stage_status"]["Teste_N1"]
    assert st["xtb"] == "completed_with_warnings" and st["stda"] == "failed"
    assert len(data["stage_warnings"]["Teste_N1"]["xtb"]) == 1                          # mesma frase, uma vez
    assert [w["text"] for w in data["stage_warnings"]["Teste_N1"]["stda"]] == [       # na ordem dos cálculos
        "Ocupação fracionária no HOMO.", "Espectro tda_rpa.dat não encontrado."]


def test_reenvio_que_deu_certo_vale_a_importacao_mais_recente(client, tmp_path):  # noqa: F811
    """Censor #100 r1, item 1: falhou e depois concluiu na mesma pasta (reenvio) → a etapa fica concluída."""
    uid = _pipeline(client, "", [(1, "xtb", "failed", [], ["SCF não convergiu."]),
                                 (1, "xtb", "completed", [], []),
                                 (2, "xtb", "completed_with_warnings", ["Ocupação fracionária no HOMO."], []),
                                 (2, "xtb", "completed", [], [], {"superseded": True}),    # substituído não conta
                                 (3, "xtb", "completed", [], []),
                                 (3, "xtb", "failed", [], ["SCF não convergiu."])])         # o mais recente falhou
    data = client.get(f"/api/pipeline/{uid}").json()
    assert data["stage_status"]["Teste_N1"]["xtb"] == "completed" and "Teste_N1" not in data["stage_warnings"]
    assert data["stage_status"]["Teste_N2"]["xtb"] == "completed_with_warnings"
    assert data["stage_status"]["Teste_N3"]["xtb"] == "failed"


def test_antigo_substituido_tambem_sai(client, tmp_path):  # noqa: F811
    uid = _pipeline(client, "", [(1, "xtb", "failed", [], ["SCF não convergiu."], {"superseded": True}),
                                 (1, "xtb", "completed", [], [])])
    data = client.get(f"/api/pipeline/{uid}").json()
    assert data["stage_status"]["Teste_N1"]["xtb"] == "completed" and data["stage_warnings"] == {}


def test_stda_both_reenviado_fica_com_o_pior_dos_mais_recentes(client, tmp_path):  # noqa: F811
    tda, rpa = {"parameters": {"method": "tda"}}, {"parameters": {"method": "rpa"}}
    uid = _pipeline(client, "", [(1, "stda", "failed", [], ["Espectro não encontrado."], tda),
                                 (1, "stda", "failed", [], ["Espectro não encontrado."], rpa),
                                 (1, "stda", "completed", [], [], tda),                     # reenvio: os dois de novo
                                 (1, "stda", "completed_with_warnings", ["Ocupação fracionária no HOMO."], [], rpa)])
    data = client.get(f"/api/pipeline/{uid}").json()
    assert data["stage_status"]["Teste_N1"]["stda"] == "completed_with_warnings"
    assert [w["text"] for w in data["stage_warnings"]["Teste_N1"]["stda"]] == ["Ocupação fracionária no HOMO."]


def test_etapa_que_nao_rodou_nao_herda_estado_de_execucao():
    """Só etapa marcada como rodada herda; pendente, rodando ou falha do run.sh ficam como estão."""
    d = {"stage_status": {"A_N1": {"xtb": "pending", "stda": "failed", "dft": "running", "dftb": "done"}}}
    states = {"A_N1": {sid: {"status": "completed_with_warnings", "warnings": []} for sid in ("xtb", "stda", "dft", "dftb")}}
    got = P.with_stage_states(d, states)
    assert got["stage_status"]["A_N1"] == {"xtb": "pending", "stda": "failed", "dft": "running", "dftb": "completed_with_warnings"}
    assert got["stage_warnings"] == {"A_N1": {"dftb": []}}
    assert d["stage_status"]["A_N1"]["dftb"] == "done"                                 # não altera o dicionário de entrada


def test_pasta_da_execucao_vira_oligomero_e_etapa():
    assert P._stage_of_run("/x/pacote/Teste_N2_anti/01_xtb") == ("Teste_N2_anti", "xtb")
    assert P._stage_of_run("C:\\pacote\\Teste_N1\\02_stda\\") == ("Teste_N1", "stda")
    assert P._stage_of_run("/x/pacote/Teste_N1/outra") is None and P._stage_of_run(None) is None
    assert P._stage_of_run("01_xtb") is None
