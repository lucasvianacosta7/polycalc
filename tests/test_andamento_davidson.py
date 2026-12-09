"""Andamento do Davidson do TD-DFT do ORCA 6 e estimativa do que falta (``estudo andamento-tddft``).

As saídas em ``_davidson_sintetico.py`` são SINTÉTICAS: números inventados no formato das linhas do ORCA 6.1 (TDA
com reconstrução do espaço, RPA, dois blocos com tripletos, limite de iterações). No arquivo dos tripletos, o valor
``on`` da linha ``Generation of triplets`` é suposto (só o ``off`` foi visto); o 2º bloco também é reconhecido pelos
vetores gravados em ``.cis3``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from polycalc.cli import main as cli_main
from polycalc.parsers import davidson as D

from ._davidson_sintetico import SAIDAS
from .conftest import make_symlink

def _text(name: str) -> str:
    return SAIDAS[name]


def _file(tmp_path: Path, name: str) -> Path:
    out = tmp_path / name
    out.write_text(SAIDAS[name], encoding="utf-8")
    return out


def _status(text: str) -> dict:
    return D.status(D.parse(text.splitlines()))


def _cut_before(text: str, marker: str) -> str:
    return text[:text.index(marker)]


def _it(k: int) -> str:
    return f"****Iteration {k:4d}****"


# --------------------------------------------------------------------------- leitura


def test_tda_with_rebuild_counts_vectors_per_iteration():
    block = D.parse(_text("tda_reconstrucao.out").splitlines())["blocos"][0]
    assert block.kind == "TDA" and block.converged_by == "resíduo" and block.done
    assert block.header == {"nroots": 20, "maxdim": 200, "maxiter": 100, "tol_residual": 2.5e-7, "tol_energy": 2.5e-7}
    # 0: o Size inteiro; normais: o aumento; depois do Rebuilding (7 → 8) e da queda sem aviso (10 → 11): o Size inteiro
    assert [it.vectors for it in block.iterations] == [60, 20, 20, 20, 20, 20, 20, 20, 40, 20, 19, 18]
    assert [it.k for it in block.iterations if it.rebuilt_after] == [7]
    assert block.total_block_s == pytest.approx(1219.683)


def test_tda_converged_status():
    st = _status(_text("tda_reconstrucao.out"))
    assert (st["estado"], st["metodo"], st["raizes"], st["bloco"], st["blocos_esperados"]) == \
        ("convergiu", "TDA", 20, 1, 1)
    assert st["convergencia"] == "resíduo" and st["estimativa"] is None
    assert st["tempo_informado_total_s"] == pytest.approx(1209.9)


def test_rpa_converges_by_energies_without_a_last_residual():
    st = _status(_text("rpa.out"))
    assert (st["estado"], st["metodo"], st["convergencia"]) == ("convergiu", "RPA", "energias")
    assert st["ultima_iteracao"]["residuo"] is None and st["limite_de_iteracoes"] is None
    block = D.parse(_text("rpa.out").splitlines())["blocos"][0]
    assert [it.vectors for it in block.iterations] == [24] + [8] * 7


def test_triplets_two_blocks_and_total_without_rij():
    text = _text("tda_tripletos.out")
    parsed = D.parse(text.splitlines())
    first, second = parsed["blocos"]
    assert parsed["tripletos"] and not first.triplets and second.triplets
    assert first.total_block_s == pytest.approx(219.1) and second.total_block_s is None
    assert [it.total_s for it in second.iterations] == [90.2, 41.3, 40.8, 41.1]   # linhas sem RIJ=
    st = _status(text)
    assert (st["estado"], st["bloco"], st["blocos_esperados"], st["tipo_do_bloco"]) == ("convergiu", 2, 2, "tripletos")
    # Entre os dois blocos: o 1º convergiu, o 2º ainda não começou
    mid = _status(_cut_before(text, "TD-DFT/TDA EXCITED STATES (SINGLETS)"))
    assert (mid["estado"], mid["aguardando_proximo_bloco"], mid["estimativa"]) == ("em_andamento", True, None)
    # No meio do 2º bloco
    start = text.index("calc.cis1")
    inside = _status(text[:text.index(_it(2), start)])
    assert (inside["estado"], inside["bloco"], inside["tipo_do_bloco"]) == ("em_andamento", 2, "tripletos")
    assert inside["estimativa"]["iteracoes_lidas"] == 2


def test_iteration_limit_is_not_converged():
    st = _status(_text("nao_convergiu.out"))
    assert st["estado"] == "nao_convergiu" and st["limite_de_iteracoes"] == 1 and st["estimativa"] is None


def test_error_termination_with_an_open_block_is_interrupted():
    text = _cut_before(_text("tda_reconstrucao.out"), _it(5)) + "\nORCA finished by error termination in CIS\n"
    assert _status(text)["estado"] == "interrompido"


def test_no_davidson_block():
    assert _status("ORCA TERMINATED NORMALLY\n") == {"estado": "sem_davidson"}


# --------------------------------------------------------------------------- estimativa


def _remaining(text: str, cut: int) -> tuple[dict, int, float]:
    block = D.parse(text.splitlines())["blocos"][0]
    left = block.iterations[cut:]
    est = _status(_cut_before(text, _it(cut)))["estimativa"]
    return est, len(left), sum(it.total_s or 0.0 for it in left)


@pytest.mark.parametrize("cut", range(3, 11))
def test_tda_range_holds_the_real_remainder(cut):
    est, n_left, t_left = _remaining(_text("tda_reconstrucao.out"), cut)
    n_min, n_max = est["faltam_iteracoes"]
    t_min, t_max = est["faltam_s"]
    assert n_min <= n_left <= n_max
    assert t_min <= t_left <= t_max
    assert t_min < t_max


def test_rebuild_enters_the_estimate():
    est, _, _ = _remaining(_text("tda_reconstrucao.out"), 6)   # Size 180 com máximo 200: reconstrução à frente
    assert est["reconstrucoes_previstas"] == 1
    no_rebuild, _, _ = _remaining(_text("tda_reconstrucao.out"), 9)   # já reconstruiu; Size 40
    assert no_rebuild["reconstrucoes_previstas"] == 0


@pytest.mark.parametrize("cut", range(2, 8))
def test_rpa_range_holds_the_real_remainder(cut):
    est, n_left, t_left = _remaining(_text("rpa.out"), cut)
    assert est["faltam_iteracoes"][0] <= n_left <= est["faltam_iteracoes"][1]
    assert est["faltam_s"][0] <= t_left <= est["faltam_s"][1]


def test_iteration_zero_alone_gives_no_number():
    est = _status(_cut_before(_text("tda_reconstrucao.out"), _it(1)))["estimativa"]
    assert est["faltam_s"] is None and est["custo_por_vetor_s"] is None


def test_cost_per_vector_uses_iterations_after_zero_as_ceiling():
    est, _, _ = _remaining(_text("tda_reconstrucao.out"), 4)
    low, high = est["custo_por_vetor_s"]
    assert high == pytest.approx(88.9 / 20, abs=1e-3)   # iteração 1
    assert low == pytest.approx(213.7 / 60, abs=1e-3)   # iteração 0 entra só no piso


def test_partial_output_cut_inside_an_iteration():
    text = _text("tda_reconstrucao.out")
    cut = text.index("   Size of expansion space: 140")   # iteração 4 com o TOTAL e sem o Size
    st = _status(text[:cut])
    est = st["estimativa"]
    assert st["estado"] == "em_andamento" and st["ultima_iteracao"]["iteracao"] == 3
    assert est["iteracao_em_curso"] and est["iteracoes_lidas"] == 4
    assert est["faltam_iteracoes"][0] >= 1
    # Linha cortada no meio do número também não quebra a leitura
    half = text[:text.index("TOTAL=84.9") + len("TOTAL=8")]
    assert _status(half)["estimativa"]["iteracoes_lidas"] == 4


def test_iteration_cap_limits_the_range():
    text = _text("tda_reconstrucao.out").replace("Maximum number of iterations                   ...    100",
                                                 "Maximum number of iterations                   ...      6")
    est = _status(_cut_before(text, _it(4)))["estimativa"]
    assert est["limite_de_iteracoes"] and est["faltam_iteracoes"][1] == 2


# --------------------------------------------------------------------------- CLI


def _run(*args: str) -> int:
    return cli_main(["estudo", "andamento-tddft", *args])


def test_cli_text_running(tmp_path, capsys):
    out = tmp_path / "tddft.out"
    out.write_text(_cut_before(_text("tda_reconstrucao.out"), _it(7)), encoding="utf-8")
    assert _run(str(out)) == 0
    text = capsys.readouterr().out
    assert "tddft.out: TD-DFT/TDA, 20 raízes; bloco 1 de 1 (singletos)." in text
    assert "Estado: em andamento." in text
    assert "Estimativa do que falta no bloco: 4 a 8 iterações" in text
    assert "inclui 1 reconstrução do espaço" in text and "estimativa grosseira" in text
    assert "Tempo informado pelo ORCA até aqui:" in text


def test_cli_json_converged(tmp_path, capsys):
    assert _run(str(_file(tmp_path, "rpa.out")), "--json") == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] and doc["estado"] == "convergiu" and doc["arquivo"] == "rpa.out"
    assert doc["tempo_do_bloco_impresso_s"] == [pytest.approx(56.79)]


def test_cli_refuses_no_davidson_and_symlinks(tmp_path, capsys):
    plain = tmp_path / "scf.out"
    plain.write_text("****ORCA TERMINATED NORMALLY****\n", encoding="utf-8")
    assert _run(str(plain)) == 1
    assert "nenhum bloco do Davidson" in capsys.readouterr().err
    link = tmp_path / "link.out"
    make_symlink(link, _file(tmp_path, "rpa.out"))
    assert _run(str(link)) == 1
    assert "link simbólico" in capsys.readouterr().err
    assert _run(str(tmp_path / "nao_existe.out")) == 1
