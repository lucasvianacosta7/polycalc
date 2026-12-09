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


def _mini(resids: list[float], *, tol: str = "1.000e-06", maxiter: str | None = None, running: bool = False,
          seconds: float = 10.0) -> str:
    """Saída mínima inventada (TDA, 4 raízes) com um resíduo por iteração; ``running`` abre mais uma iteração."""
    head = ["Tamm-Dancoff approximation     ... operative", "Generation of triplets         ... off",
            "DAVIDSON-DIAGONALIZATION", "Number of roots to be determined               ...      4",
            "Maximum size of the expansion space            ...    400"]
    if maxiter is not None:
        head.append(f"Maximum number of iterations                   ...    {maxiter}")
    head.append(f"Convergence tolerance for the residual         ...    {tol}")
    body = []
    for k, r in enumerate(resids):
        body += [_it(k), f"   Time for iteration     :  TOTAL={seconds:.1f} TRAFO=0.1",
                 f"   Size of expansion space: {12 + 4 * k}", f"   Maximum residual norm  :     {r:.12e}"]
    if running:
        body.append(_it(len(resids)))
    return "\n".join(head + body) + "\n"


@pytest.mark.parametrize("maxiter", [None, "1e18"])
def test_almost_flat_residual_and_absurd_tolerance_answer_fast(maxiter):
    import time
    text = _mini([1.0e-2 * (1 - 1e-9 * k) for k in range(6)], tol="1.000e-300", maxiter=maxiter)
    start = time.perf_counter()
    est = _status(text)["estimativa"]
    assert time.perf_counter() - start < 1.0
    assert est["faltam_iteracoes"] == [None, None] and est["faltam_s"] is None


def test_far_but_reachable_target_stays_under_the_step_cap():
    n_min, n_max = D._steps_to([(0, 1e-2), (1, 1e-3), (2, 0.999e-3), (3, 0.998e-3)], 1e-300)
    assert n_min is not None and n_min <= D.MAX_STEPS and n_max is None


def test_non_monotone_residual_keeps_a_ceiling():
    est = _status(_mini([1e-2, 3e-3, 4e-3, 1e-3, 5e-4]))["estimativa"]
    n_min, n_max = est["faltam_iteracoes"]
    assert est["sem_teto"] is False and n_max is not None and 1 <= n_min <= n_max
    assert D._steps_to([(0, 1e-2), (1, 3e-3), (2, 4e-3), (3, 1e-3), (4, 5e-4)], 1e-6) == (n_min, n_max)


def test_no_falling_trend_gives_a_floor_without_ceiling():
    est = _status(_mini([1e-2, 1e-3, 5e-3, 4e-3, 6e-3]))["estimativa"]   # uma queda, tendência subindo
    assert est["sem_teto"] and est["faltam_iteracoes"][1] is None and est["faltam_s"][1] is None
    assert est["faltam_iteracoes"][0] >= 1 and not est["limite_de_iteracoes"]
    # com limite de iterações no arquivo, o limite vira o teto
    capped = _status(_mini([1e-2, 1e-3, 5e-3, 4e-3, 6e-3], maxiter="60"))["estimativa"]
    assert not capped["sem_teto"] and capped["limite_de_iteracoes"]
    assert capped["faltam_iteracoes"] == [est["faltam_iteracoes"][0], 55]


def test_iteration_in_progress_counts_at_least_one():
    # a última completa já está abaixo da tolerância (extrapolação dá 0), mas a seguinte foi aberta
    est = _status(_mini([1e-2, 1e-4, 5e-7], running=True))["estimativa"]
    assert est["iteracao_em_curso"] and est["faltam_iteracoes"] == [1, 1]


def test_missing_triplets_line_marks_the_second_block_only_at_its_end():
    text = _text("tda_tripletos.out").replace("Generation of triplets         ... on\n", "")
    second = [i for i in range(len(text)) if text.startswith("DAVIDSON-DIAGONALIZATION", i)][1]
    before = _status(text[:second])   # sem a linha, nada diz que há um 2º bloco
    assert (before["estado"], before["blocos_esperados"]) == ("convergiu", 1)
    during = _status(text[:text.index(_it(1), second)])
    assert (during["bloco"], during["blocos_esperados"], during["tipo_do_bloco"]) == (2, 2, "singletos")
    assert _status(text)["tipo_do_bloco"] == "tripletos"   # vetores gravados em .cis3 no fim do bloco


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


@pytest.mark.parametrize(("seconds", "text"), [(89, "89 s"), (89.6, "90 s"), (89.99, "90 s"), (90, "2 min"), (5369, "89 min"), (5370, "1 h 30 min"),
                                               (7170, "2 h 00 min"), (7180, "2 h 00 min"), (7199, "2 h 00 min"),
                                               (7140, "1 h 59 min")])
def test_duration_never_prints_sixty_minutes(seconds, text):
    from polycalc.cli_estudo import _duration
    assert _duration(seconds) == text


def test_duration_range_writes_a_shared_unit_once():
    from polycalc.cli_estudo import _duration_range
    assert _duration_range(300, 900) == "5 a 15 min"
    assert _duration_range(20, 40) == "20 a 40 s"
    assert _duration_range(60, 900) == "60 s a 15 min"
    assert _duration_range(3600, 7200) == "60 min a 2 h 00 min"
    assert _duration_range(300, 310) == "5 min"


def test_cli_one_iteration_and_no_ceiling(tmp_path, capsys):
    one = tmp_path / "um.out"
    one.write_text(_mini([1e-2, 1e-4, 5e-7], running=True), encoding="utf-8")
    assert _run(str(one)) == 0
    assert "Estimativa do que falta no bloco: 1 iteração, " in capsys.readouterr().out
    flat = tmp_path / "sem_teto.out"
    flat.write_text(_mini([1e-2, 1e-3, 5e-3, 4e-3, 6e-3]), encoding="utf-8")
    assert _run(str(flat)) == 0
    assert "pelo menos" in (out := capsys.readouterr().out) and "o máximo não dá para estimar" in out


def test_cli_states_explain_themselves(tmp_path, capsys):
    text = _text("tda_tripletos.out")
    second = [i for i in range(len(text)) if text.startswith("DAVIDSON-DIAGONALIZATION", i)][1]
    waiting = tmp_path / "espera.out"
    waiting.write_text(text[:second], encoding="utf-8")
    assert _run(str(waiting)) == 0
    assert ("Estado: o bloco 1 (singletos) terminou; o bloco 2 (tripletos) ainda não começou."
            in capsys.readouterr().out)
    broken = tmp_path / "erro.out"
    broken.write_text(_cut_before(_text("tda_reconstrucao.out"), _it(5)) + "\nORCA finished by error termination\n",
                      encoding="utf-8")
    assert _run(str(broken)) == 0   # o código de saída é 0 em todos os estados
    assert "Estado: interrompido (o ORCA terminou com erro" in capsys.readouterr().out
    assert _run(str(_file(tmp_path, "nao_convergiu.out"))) == 0
    assert "Estado: não convergiu (o ORCA" in capsys.readouterr().out


@pytest.mark.parametrize("value", ["1e300", "1e308", "0", "-4", "2000000"])
def test_absurd_header_counts_are_ignored(value):
    text = _mini([1e-2, 1e-3, 5e-4], maxiter=value).replace(
        "Number of roots to be determined               ...      4",
        f"Number of roots to be determined               ...    {value}")
    st = _status(text)
    assert st["raizes"] is None and st["limite_de_iteracoes"] is None
    assert st["estimativa"]["faltam_s"] is None   # sem raízes não há custo: sem base, sem traceback


def test_one_iteration_limit_reads_in_the_singular(tmp_path, capsys):
    text = _text("nao_convergiu.out")
    import re
    one = re.sub(r"(Maximum number of iterations\s+\.\.\.\s+)\d+", r"\g<1>1", text)
    out = tmp_path / "um.out"
    out.write_text(one, encoding="utf-8")
    assert _run(str(out)) == 0
    assert "limite de 1 iteração deste bloco" in capsys.readouterr().out
