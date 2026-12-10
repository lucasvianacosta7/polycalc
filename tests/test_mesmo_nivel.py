"""Outra estrutura do mesmo oligômero no mesmo nível: ΔE e Δgap contra a mais baixa (pedido 0320, itens 4b e 5b).

Só moléculas genéricas (tiofeno gerado pelo RDKit) e saídas de xTB escritas aqui com números redondos; nenhum programa
de química roda e nenhum valor vem de cálculo.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from polycalc.db import CalculationRun
from polycalc.db.models import Result
from polycalc.services import calculations as C

from .test_manifesto_por_padrao import _start

BASE = "xtb 6.6.1 | opt: --gfn 2"


def _xtb_out(energy: float, gap: float) -> str:
    """Saída de xTB mínima que a importação aceita como concluída (números redondos, escritos à mão)."""
    return ("      * xtb version 6.6.1\n   GEOMETRY OPTIMIZATION CONVERGED AFTER 5 ITERATIONS\n"
            f"          | TOTAL ENERGY  {energy:.10f} Eh   |\n"
            f"         | HOMO-LUMO GAP               {gap:.6f} eV   |\n   delta SCC IP (eV):      7.0000\n"
            "   delta SCC EA (eV):      3.0000\n total:\n * wall-time:     0 d,  0 h,  0 min,  1.234 sec\n")


# Chaves escritas aqui, não lidas do módulo: um erro de digitação lá apareceria como teste vermelho (Censor #97)
KEYS = {"xtb": ("total_energy_Eh", "hl_gap_eV"), "dft": ("final_energy_Eh", "gap_eV")}


def _run(uid: str, pattern: str | None, energy: float | None, gap: float | None = 4.0, *, module: str = "xtb",
         oligomer: int = 1, status: str = "completed", superseded: bool = False, base: str = BASE,
         energy_status: str | None = None) -> CalculationRun:
    keys = KEYS.get(module, ("total_energy_Eh", "gap_eV"))
    results = [Result(key=keys[0], value=energy, status=energy_status or ("ok" if energy is not None else "missing")),
               Result(key=keys[1], value=gap, status="ok" if gap is not None else "missing")]
    sig = f"{base} | padrão: {pattern}" if pattern else base
    return CalculationRun(uid=uid, module=module, oligomer_id=oligomer, status=status, superseded=superseded,
                          protocol_signature=sig, results=results)


def test_anti_e_syn_no_mesmo_nivel_saem_lado_a_lado_contra_a_mais_baixa():
    level = C.same_level([_run("A", "anti", -10.0, 4.0), _run("S", "syn", -10.002, 3.75)])
    assert set(level) == {"A", "S"}
    assert (level["S"]["lowest"], level["A"]["lowest"]) == (True, False)
    assert level["A"]["pattern"] == "anti" and level["A"]["rows"] is level["S"]["rows"]
    low, other = level["A"]["rows"]
    assert (low["uid"], low["energy_rel_kcal_mol"], low["delta_gap_eV"]) == ("S", 0.0, 0.0)
    assert other["uid"] == "A" and other["pattern"] == "anti"
    assert other["energy_rel_kcal_mol"] == pytest.approx(1.25502, abs=1e-5)   # 0,002 Eh
    assert other["gap_eV"] == 4.0 and other["delta_gap_eV"] == pytest.approx(0.25)


def test_so_compara_o_mesmo_nivel_e_o_que_tem_energia():
    runs = [
        _run("A", "anti", -10.0),
        _run("S2", "syn", -10.1, base="xtb 6.6.1 | opt: --gfn 1"),   # outro nível: não entra
        _run("S3", "syn", -10.1, oligomer=2),                          # outro oligômero
        _run("S4", "syn", -10.1, status="failed"),
        _run("S5", "syn", -10.1, superseded=True),
        _run("S6", "syn", None),                                       # sem energia
        _run("N", None, -10.1),                                        # pacote de um padrão só
        _run("T", "syn", -10.1, module="tddft"),                       # energia de estado excitado não compara
    ]
    assert C.same_level(runs) == {}
    level = C.same_level([*runs, _run("S", "syn", -9.9, gap=None)])
    assert set(level) == {"A", "S"} and level["A"]["lowest"]
    assert level["S"]["rows"][1]["gap_eV"] is None and level["S"]["rows"][1]["delta_gap_eV"] is None


DFT = "ORCA 6.0.1 | ! B3LYP def2-SVP Opt | geometria: xtb"


def test_dft_usa_a_energia_final_e_dftb_fica_de_fora():
    dft = C.same_level([_run("A", "anti", -500.0, module="dft", base=DFT), _run("S", "syn", -500.001, module="dft", base=DFT)])
    assert dft["S"]["lowest"] and dft["A"]["rows"][1]["energy_rel_kcal_mol"] == pytest.approx(0.627509, abs=1e-5)
    # Censor #97: a assinatura do DFTB+ (nome e versão) não separa parametrização nem método; não forma par
    assert C.same_level([_run("A", "anti", -20.0, module="dftb", base="DFTB+ 24.1"),
                         _run("S", "syn", -19.0, module="dftb", base="DFTB+ 24.1")]) == {}


def test_escada_automatica_do_scf_nao_separa_o_par_dft():
    """Censor #97: anti convergiu de primeira, syn precisou de SlowConv (e depois VerySlowConv): mesmo nível."""
    slow = "ORCA 6.0.1 | ! B3LYP def2-SVP Opt SlowConv | %scf MaxIter 500 end | geometria: xtb"
    very = ("ORCA 6.0.1 | ! B3LYP def2-SVP Opt VerySlowConv | %scf MaxIter 1000 DIISMaxEq 15 directresetfreq 1 end"
            " | geometria: xtb")
    for base in (slow, very):
        level = C.same_level([_run("A", "anti", -500.0, module="dft", base=DFT),
                              _run("S", "syn", -500.001, module="dft", base=base)])
        assert set(level) == {"A", "S"} and level["S"]["lowest"]
    # o que o usuário escolheu continua separando: outro funcional, ou um %scf escrito à mão
    for other in ("ORCA 6.0.1 | ! PBE0 def2-SVP Opt SlowConv | %scf MaxIter 500 end | geometria: xtb",
                  "ORCA 6.0.1 | ! B3LYP def2-SVP Opt | %scf TolE 1e-9 end | geometria: xtb"):
        assert C.same_level([_run("A", "anti", -500.0, module="dft", base=DFT),
                             _run("S", "syn", -500.001, module="dft", base=other)]) == {}


def test_energia_com_status_missing_nao_entra():
    """Censor #97: valor presente mas marcado ``missing`` (o parser não confiou nele) não compara."""
    assert C.same_level([_run("A", "anti", -10.0), _run("S", "syn", -10.1, energy_status="missing")]) == {}


def test_empate_de_energia_poe_anti_primeiro():
    """Censor #97 (nit): energias iguais não dependem da ordem de entrada."""
    for runs in ([_run("A", "anti", -10.0), _run("S", "syn", -10.0)], [_run("S", "syn", -10.0), _run("A", "anti", -10.0)]):
        assert C.same_level(runs)["A"]["lowest"]


def test_diferenca_que_estoura_vira_none_e_a_resposta_continua_json():
    """Custos #97 C1: energias finitas mas absurdas (arquivo forjado) estouravam na subtração, inf derrubava o JSON."""
    import json

    level = C.same_level([_run("A", "anti", 1e308, 1e308), _run("S", "syn", -1e308, -1e308),
                          _run("B", "anti", -10.0, True, oligomer=2), _run("T", "syn", -9.0, oligomer=2)])
    rows = level["A"]["rows"]
    assert rows[1]["energy_rel_kcal_mol"] is None and rows[1]["delta_gap_eV"] is None
    json.dumps(level, allow_nan=False)   # como a resposta da API (Starlette: allow_nan=False)
    # booleano não é número de energia nem de gap
    assert level["B"]["lowest"] and level["B"]["rows"][0]["gap_eV"] is None


@pytest.fixture()
def lab(tmp_path: Path):
    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.services import structures as S

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        project_uid = S.create_project(s, {"name": "EstudoSintetico", "code": "MN1"}).uid
    return db, settings, project_uid


def test_lista_e_detalhe_levam_a_comparacao(lab):
    """Pacote sintético com anti e syn: o syn sai com energia mais baixa; a lista e o detalhe trazem as duas."""
    from polycalc.api.routes.calculations import get_run, list_runs
    from polycalc.pipeline import service as P

    db, settings, project_uid = lab
    pipe = _start(lab, [1, 2])
    with db.session() as s:
        stored = P.get_pipeline(s, pipe["uid"])
        dirs = dict(stored.molecule_dirs)
        pkg = Path(stored.package_dir)
    energy = {"TioPadroes_N1": (-5.0, 5.0), "TioPadroes_N2_anti": (-10.0, 4.0), "TioPadroes_N2_syn": (-10.001, 3.9)}
    for d in dirs:
        xtb = pkg / d / "01_xtb"
        (xtb / "xtbopt.xyz").write_text((pkg / d / "00_ff" / "geom.xyz").read_text(encoding="utf-8"), encoding="utf-8")
        (xtb / "xtb.out").write_text(_xtb_out(*energy[d]), encoding="utf-8")
        (xtb / ".polycalc_status").write_text("completed\n", encoding="utf-8")
    assert len(P.import_results(db, settings, pipe["uid"], pkg, announce=False)["imported"]) == 3
    with db.session() as s:
        listed = {(r["n_units"], (r["same_level"] or {}).get("pattern")): r for r in list_runs(project_uid, s=s)
                  if r["module"] == "xtb"}
        assert listed[(1, None)]["same_level"] is None
        anti, syn = listed[(2, "anti")], listed[(2, "syn")]
        assert (anti["same_level"]["lowest"], syn["same_level"]["lowest"]) == (False, True)
        assert [x["pattern"] for x in anti["same_level"]["rows"]] == ["syn", "anti"]
        assert anti["same_level"]["rows"][1]["energy_rel_kcal_mol"] == pytest.approx(0.627509, abs=1e-5)   # 0,001 Eh
        assert anti["same_level"]["rows"][1]["delta_gap_eV"] == pytest.approx(0.1)
        detail = get_run(anti["uid"], s=s)
        assert detail["same_level"] == anti["same_level"]
        assert get_run(listed[(1, None)]["uid"], s=s)["same_level"] is None
        runs = list(s.scalars(select(CalculationRun).where(CalculationRun.module == "xtb")))
        assert len(runs) == 3
