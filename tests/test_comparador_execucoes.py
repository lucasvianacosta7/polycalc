"""Comparador de execuções do mesmo cálculo e aviso de passadas × limite de tempo (pedido 2026-12-08 2015, item 3).

Compara execuções sub-cálculo por sub-cálculo (estado de convergência e energias em todas as casas impressas, com
limites configuráveis), compara as entradas depois de normalizar o fim de linha e avisa antes do envio quando o limite
de tempo do job não cobre as passadas pedidas.

Saídas, entradas, energias, tempos e nós são fictícios; nenhum programa de química roda.
"""

from __future__ import annotations

import json
import math
import time
import tracemalloc
from pathlib import Path

import pytest

from polycalc.cli import main as cli_main
from polycalc.pipeline import gates, sizing
from polycalc.services import run_compare as rc

from .conftest import make_symlink

PBS = "#PBS -l nodes=1:ppn=4\n#PBS -l mem=8gb\n"
INPUT = "! Metodo-Ficticio Base-Ficticia Opt\n%pal nprocs 4 end\n%maxcore 1000\n\n* xyzfile 0 1 geom.xyz\n"


def _cycle(n: int, energy: str, scf_cycles: int = 10, *, scf_ok: bool = True) -> str:
    scf = f"SCF CONVERGED AFTER  {scf_cycles} CYCLES" if scf_ok else f"SCF NOT CONVERGED AFTER {scf_cycles} CYCLES"
    return f"""
                         *************************************************
                         *        GEOMETRY OPTIMIZATION CYCLE   {n}        *
                         *************************************************
                    *****************************************************
                    *          {scf}          *
                    *****************************************************
----------------
TOTAL SCF ENERGY
----------------

Total Energy       :         {energy} Eh           -9999.99999 eV
"""


def _opt(energies: tuple[str, ...] = ("-100.12345678", "-100.22345678"), *, converged: bool = True,
         final: str | None = "-100.223456780", scf_cycles: tuple[int, ...] = (12, 9)) -> str:
    text = "ORCA ficticio\n" + "".join(_cycle(i + 1, e, c) for i, (e, c) in enumerate(zip(energies, scf_cycles)))
    text += "\n                    ***        THE OPTIMIZATION HAS CONVERGED     ***\n" if converged else \
        "\nThe optimization did not converge but reached the maximum number of optimization cycles.\n"
    if final is not None:
        text += f"\n-------------------------   --------------------\nFINAL SINGLE POINT ENERGY      {final}\n"
    return text + "\n                             ****ORCA TERMINATED NORMALLY****\nTOTAL RUN TIME: 0 days 0 hours 30 " \
                  "minutes 0 seconds 0 msec\n"


def _write(tmp_path: Path, name: str, text: str, newline: str = "\n") -> Path:
    path = tmp_path / name
    path.write_bytes(text.replace("\n", newline).encode("utf-8"))
    return path


# --------------------------------------------------------------------------- aceite e fim de linha

def test_inputs_that_differ_only_in_line_endings_are_equal(tmp_path, capsys):
    """Aceite do pedido: duas entradas que só diferem no fim de linha dão "iguais"."""
    got = rc.compare_inputs([("lf.inp", INPUT), ("crlf.inp", INPUT.replace("\n", "\r\n"))])
    assert got["veredito"] == rc.IGUAIS
    assert got["comparacoes"] == [{"entrada": "crlf.inp", "veredito": rc.IGUAIS, "nota": "só o fim de linha difere"}]
    assert rc.compare_inputs([("lf.inp", INPUT), ("cr.inp", INPUT.replace("\n", "\r"))])["veredito"] == rc.IGUAIS
    platform = rc.compare_inputs([("lf.inp", INPUT), ("sem-quebra.inp", INPUT.rstrip("\n")),
                                  ("bom.inp", "\ufeff" + INPUT), ("bom-crlf.inp", "\ufeff" + INPUT.replace("\n", "\r\n"))])
    assert platform["veredito"] == rc.IGUAIS, "quebra no fim do arquivo e marca BOM são artefatos de plataforma"
    assert [c["nota"] for c in platform["comparacoes"]] == [
        "só o fim de linha difere", "só a marca BOM difere", "só a marca BOM e o fim de linha diferem"]
    lf, crlf = _write(tmp_path, "lf.inp", INPUT), _write(tmp_path, "crlf.inp", INPUT, "\r\n")
    assert b"\r\n" in crlf.read_bytes() and b"\r\n" not in lf.read_bytes()
    home = str(tmp_path / "home")
    assert cli_main(["estudo", "--home", home, "comparar-execucoes", "--entrada", str(lf), "--entrada", str(crlf)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Resultado: iguais") and "só o fim de linha difere" in out


def test_inputs_that_really_differ_say_where(tmp_path, capsys):
    other = INPUT.replace("nprocs 4", "nprocs 8").replace("\n", "\r\n")
    got = rc.compare_inputs([("a.inp", INPUT), ("b.inp", other), ("c.inp", INPUT + "\n")])
    assert got["veredito"] == rc.DIFERENTES
    first, extra = got["comparacoes"]
    assert (first["linha"], first["referencia"], first["outra"]) == (2, "%pal nprocs 4 end", "%pal nprocs 8 end")
    assert extra["veredito"] == rc.DIFERENTES and extra["outra"] == "", "uma linha a mais não é fim de linha"
    a, b = _write(tmp_path, "a.inp", INPUT), _write(tmp_path, "b.inp", other)
    home = str(tmp_path / "home")
    assert cli_main(["estudo", "--home", home, "comparar-execucoes", "--entrada", str(a), "--entrada", str(b)]) == 4
    assert "a partir da linha 2" in capsys.readouterr().out
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    same_name = _write(tmp_path / "x", "a.inp", INPUT), _write(tmp_path / "y", "a.inp", other)
    assert cli_main(["estudo", "--home", home, "comparar-execucoes", "--entrada", str(same_name[0]),
                     "--entrada", str(same_name[1])]) == 4
    out = capsys.readouterr().out.splitlines()
    assert out[1] == (f"Entradas (referência {same_name[0]}; fim de linha, quebra final e marca BOM normalizados):")
    assert out[2].startswith(f"  {same_name[1]}: diferentes"), "mesmo nome em pastas diferentes: vale o caminho digitado"


def test_outputs_that_differ_only_in_line_endings_are_equal(tmp_path, capsys):
    a, b = _write(tmp_path, "a.out", _opt()), _write(tmp_path, "b.out", _opt(), "\r\n")
    got = rc.compare_runs([("a.out", a.read_text()), ("b.out", b.read_bytes().decode())])
    assert got["veredito"] == rc.IGUAIS and got["comparacoes"][0]["notas"] == []
    assert [r["subcalculo"] for r in got["comparacoes"][0]["subcalculos"]] == ["ciclo 1", "ciclo 2"]
    home = str(tmp_path / "home")
    assert cli_main(["estudo", "--home", home, "comparar-execucoes", str(a), str(b), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True and doc["veredito"] == rc.IGUAIS and doc["entradas"] is None


# --------------------------------------------------------------------------- sub-cálculos

def test_subcalculations_follow_jobs_and_optimization_cycles():
    two_jobs = ("$$$$$$$$$$$$$$$$  JOB NUMBER  1 $$$$$$$$$$$$$$\n" + _opt()
                + "$$$$$$$$$$$$$$$$  JOB NUMBER  2 $$$$$$$$$$$$$$\n" + _opt(("-50.5",), scf_cycles=(7,)))
    subs = rc.subcalculations(two_jobs)
    assert [s.label for s in subs] == ["job 1 · ciclo 1", "job 1 · ciclo 2", "job 2 · ciclo 1"]
    first, last_of_job1, job2 = subs
    assert first.energies == {"SCF (Total Energy)": "-100.12345678"} and first.scf_cycles == 12
    assert last_of_job1.energies == {"SCF (Total Energy)": "-100.22345678",
                                     "FINAL SINGLE POINT ENERGY": "-100.223456780"}
    assert (last_of_job1.scf, last_of_job1.optimization) == (rc.CONVERGED, rc.CONVERGED)
    assert first.optimization is None, "a otimização só converge no último ciclo"
    assert job2.energies["SCF (Total Energy)"] == "-50.5" and job2.scf_cycles == 7
    xtb_out = "   * xtb version 9.9.9 (ficticia)\n   *** GEOMETRY OPTIMIZATION CONVERGED AFTER 5 ITERATIONS ***\n" \
              "          | TOTAL ENERGY  -10.0000000000 Eh   |\n"
    (whole,) = rc.subcalculations(xtb_out)
    assert (whole.label, whole.energies, whole.optimization) == \
        ("saída inteira", {"TOTAL ENERGY (xtb)": "-10.0000000000"}, rc.CONVERGED)


# --------------------------------------------------------------------------- vereditos e limites

def test_last_printed_digit_counts_and_limits_are_configurable():
    ref, other = _opt(), _opt(("-100.12345678", "-100.22345679"), final="-100.223456790")
    got = rc.compare_runs([("a", ref), ("b", other)])
    assert got["veredito"] == rc.DIFERENTES, "padrão: todas as casas impressas iguais"
    row = got["comparacoes"][0]["subcalculos"][1]
    assert row["notas"] == ["SCF (Total Energy): -100.22345678 × -100.22345679 (diferença 0.00000001 Eh)",
                            "FINAL SINGLE POINT ENERGY: -100.223456780 × -100.223456790 (diferença 0.00000001 Eh)"]
    assert got["comparacoes"][0]["subcalculos"][0]["veredito"] == rc.IGUAIS
    assert rc.compare_runs([("a", ref), ("b", other)], rc.Limits(energy_Eh=1e-8))["veredito"] == rc.DENTRO, \
        "diferença igual ao limite está dentro (aritmética decimal exata)"
    assert rc.compare_runs([("a", ref), ("b", other)], rc.Limits(energy_Eh=9e-9))["veredito"] == rc.DIFERENTES
    tiny = _opt(final="-100.233456780000000000000000000001")
    assert rc.compare_runs([("a", _opt(final="-100.22345678")), ("b", tiny)],
                           rc.Limits(energy_Eh=0.01))["veredito"] == rc.DIFERENTES, \
        "um pouco acima do limite reprova, mesmo quando o float arredondaria para o limite"
    mixed = _opt(("-100.12345678", "-100.32345678"), final="-100.223456781")
    assert rc.compare_runs([("a", ref), ("b", mixed)], rc.Limits(energy_Eh=1e-8))["veredito"] == rc.DIFERENTES, \
        "uma energia dentro do limite não apaga outra fora dele"


def test_printed_decimals_and_scf_cycles():
    short = rc.compare_runs([("a", _opt(final="-100.2234567800")), ("b", _opt(final="-100.22345678"))])
    assert short["veredito"] == rc.DENTRO, "mesmo valor com outro número de casas não é 'iguais'"
    assert "casas impressas 10 × 8" in short["comparacoes"][0]["subcalculos"][1]["notas"][0]
    cycles = [("a", _opt()), ("b", _opt(scf_cycles=(12, 11)))]
    assert rc.compare_runs(cycles)["veredito"] == rc.DENTRO
    assert rc.compare_runs(cycles, rc.Limits(scf_cycles=2))["veredito"] == rc.DENTRO
    assert rc.compare_runs(cycles, rc.Limits(scf_cycles=1))["veredito"] == rc.DIFERENTES


def test_convergence_state_and_structure_must_match():
    ref = _opt()
    not_scf = ref.replace("SCF CONVERGED AFTER  9 CYCLES", "SCF NOT CONVERGED AFTER 9 CYCLES")
    got = rc.compare_runs([("a", ref), ("b", not_scf)], rc.Limits(energy_Eh=1.0, scf_cycles=100))
    assert got["veredito"] == rc.DIFERENTES
    assert "SCF: convergiu × não convergiu" in got["comparacoes"][0]["subcalculos"][1]["notas"]
    got = rc.compare_runs([("a", ref), ("b", _opt(converged=False))])
    assert "otimização: convergiu × não convergiu" in got["comparacoes"][0]["subcalculos"][1]["notas"]
    got = rc.compare_runs([("a", ref), ("b", _opt(("-100.12345678", "-100.22345678", "-100.22345678"),
                                                  scf_cycles=(12, 9, 3)))])
    assert got["veredito"] == rc.DIFERENTES and "número de sub-cálculos: 2 × 3" in got["comparacoes"][0]["notas"]
    got = rc.compare_runs([("a", ref), ("b", _opt(final=None))], rc.Limits(energy_Eh=1.0))
    assert got["veredito"] == rc.DIFERENTES, "energia ausente reprova mesmo com limite folgado"
    assert "FINAL SINGLE POINT ENERGY: -100.223456780 × ausente" in got["comparacoes"][0]["subcalculos"][1]["notas"]
    got = rc.compare_runs([("a", "nada aqui\n"), ("b", "nem aqui\n")])
    assert got["veredito"] == rc.DIFERENTES, "duas saídas sem nada reconhecido não são 'iguais'"
    three = rc.compare_runs([("a", ref), ("b", ref), ("c", not_scf)])
    assert [c["veredito"] for c in three["comparacoes"]] == [rc.IGUAIS, rc.DIFERENTES]
    assert three["veredito"] == rc.DIFERENTES


def test_reading_inside_a_subcalculation():
    pre = rc.subcalculations("SCF CONVERGED AFTER 5 CYCLES\nGEOMETRY OPTIMIZATION CYCLE 1\nx\n"
                             "GEOMETRY OPTIMIZATION CYCLE 2\n")
    assert pre[0].scf_cycles == 5, "o que vem antes da primeira marca fica com o primeiro sub-cálculo"
    (two,) = rc.subcalculations("FINAL SINGLE POINT ENERGY -1.5\nFINAL SINGLE POINT ENERGY -2.5\n")
    assert two.energies == {"FINAL SINGLE POINT ENERGY": "-2.5"}, "vale a última energia impressa"
    (late_fail,) = rc.subcalculations("SCF CONVERGED AFTER 5 CYCLES\nSCF NOT CONVERGED AFTER 50 CYCLES\n")
    assert late_fail.scf == rc.NOT_CONVERGED
    (late_ok,) = rc.subcalculations("SCF NOT CONVERGED AFTER 50 CYCLES\nSCF CONVERGED AFTER 5 CYCLES\n")
    assert (late_ok.scf, late_ok.scf_cycles) == (rc.CONVERGED, 5)
    xtb_ok = "   *** convergence criteria satisfied after 9 iterations ***\n          | TOTAL ENERGY  -10.0 Eh   |\n"
    (xtb,) = rc.subcalculations(xtb_ok)
    assert (xtb.scf, xtb.scf_cycles) == (rc.CONVERGED, 9), "SCC do xtb"
    for failed in ("convergence criteria cannot be satisfied within 250 iterations",
                   "Self consistent charge iterator did not converge", "SCC not converged"):
        xtb_fail = f"   {failed}\n          | TOTAL ENERGY  -10.0 Eh   |\n"
        got = rc.compare_runs([("a", xtb_ok), ("b", xtb_fail)])
        assert got["veredito"] == rc.DIFERENTES, failed
        assert got["comparacoes"][0]["subcalculos"][0]["notas"] == ["SCF: convergiu × não convergiu"]
    jobs = "JOB NUMBER 1\nFINAL SINGLE POINT ENERGY -1.5\nJOB NUMBER 2\nFINAL SINGLE POINT ENERGY -1.5\n"
    got = rc.compare_runs([("a", jobs), ("b", jobs.replace("JOB NUMBER", "GEOMETRY OPTIMIZATION CYCLE"))])
    assert got["veredito"] == rc.DIFERENTES
    assert got["comparacoes"][0]["subcalculos"][0]["notas"] == ["sub-cálculos diferentes: job 1 × ciclo 1"]


def test_limits_and_arguments_are_validated(tmp_path, capsys):
    for bad in (-1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            rc.Limits(energy_Eh=bad)
    with pytest.raises(ValueError):
        rc.Limits(scf_cycles=-1)
    with pytest.raises(ValueError):
        rc.compare_runs([("a", _opt())])
    a = _write(tmp_path, "a.out", _opt())
    home = str(tmp_path / "home")
    base = ["estudo", "--home", home, "comparar-execucoes"]
    assert cli_main([*base, str(a)]) == 1
    assert "pelo menos duas" in capsys.readouterr().err
    assert cli_main([*base, str(a), str(a), "--limite-energia", "-1"]) == 1
    assert "não negativo" in capsys.readouterr().err
    link = tmp_path / "link.out"
    make_symlink(link, a)
    assert cli_main([*base, str(a), str(link)]) == 1
    assert "link simbólico" in capsys.readouterr().err
    assert cli_main([*base, str(a), str(a), "--entrada", str(a)]) == 1
    assert "--entrada precisa aparecer pelo menos duas vezes" in capsys.readouterr().err


def test_cli_report_lists_only_what_differs(tmp_path, capsys):
    a = _write(tmp_path, "a.out", _opt())
    b = _write(tmp_path, "b.out", _opt(scf_cycles=(12, 11)))
    home = str(tmp_path / "home")
    assert cli_main(["estudo", "--home", home, "comparar-execucoes", str(a), str(b), "--limite-ciclos-scf", "3"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Resultado: dentro dos limites"
    assert "ciclos do SCF 3" in out[1] and "ciclo 2: dentro dos limites" in "\n".join(out)
    assert not any("ciclo 1:" in line for line in out), "sub-cálculo igual não aparece"
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    ref, rep_ = _write(tmp_path / "x", "dft.out", _opt()), _write(tmp_path / "y", "dft.out", _opt(final="-1.5"))
    assert cli_main(["estudo", "--home", home, "comparar-execucoes", str(ref), str(rep_), "--limite-energia", "1e-5"]) == 4
    out = capsys.readouterr().out.splitlines()
    assert f"referência {ref};" in out[1] and "energia 0.00001 Eh, ciclos do SCF não reprova" in out[1]
    assert out[2] == f"  {rep_}: diferentes", "mesmo nome de arquivo em pastas diferentes: vale o caminho digitado"


def _gxtb(cycles: int, total: str = "-20.123456789012") -> str:
    """Saída sintética no formato do g-xTB: tabela do SCC sem frase de convergência, depois as energias."""
    rows = "".join(f"{i:>7d}     {total}  -1.2345678E-0{i % 9}   1.0000000E-0{i % 9}\n" for i in range(1, cycles + 1))
    return ("g-xTB ficticio\n\n  cycle        total energy    energy error   density error\n\n" + rows +
            "\n  electronic energy   -20.000000000001 Eh\n  total energy        " + total + " Eh\n")


def test_gxtb_scc_table_gives_cycles_but_not_the_state():
    """Achado A: o g-xTB não imprime "convergence criteria satisfied"; os ciclos vêm da tabela, o estado fica sem
    registro."""
    (sub,) = rc.subcalculations(_gxtb(14))
    assert sub.scf_cycles == 14 and sub.scf is None, "sem frase de falha não quer dizer 'convergiu'"
    assert sub.energies == {"electronic energy (g-xTB)": "-20.000000000001", "total energy (g-xTB)": "-20.123456789012"}
    assert rc.compare_runs([("a", _gxtb(14)), ("b", _gxtb(14))])["veredito"] == rc.IGUAIS
    cycles = rc.compare_runs([("a", _gxtb(14)), ("b", _gxtb(16))])
    assert cycles["veredito"] == rc.DENTRO
    assert cycles["comparacoes"][0]["subcalculos"][0]["notas"] == ["ciclos do SCF: 14 × 16"]
    assert rc.compare_runs([("a", _gxtb(14)), ("b", _gxtb(16))], rc.Limits(scf_cycles=1))["veredito"] == rc.DIFERENTES
    energy = rc.compare_runs([("a", _gxtb(14)), ("b", _gxtb(14, "-20.123456789013"))])
    assert energy["veredito"] == rc.DIFERENTES, "a última casa da energia do g-xTB conta"
    (two_tables,) = rc.subcalculations(_gxtb(30) + _gxtb(3))
    assert two_tables.scf_cycles == 3, "vale a última tabela"
    dashed = _gxtb(5).replace("density error\n\n", "density error\n  " + "-" * 60 + "\n")
    assert rc.subcalculations(dashed)[0].scf_cycles == 5, "linha de traços entre o cabeçalho e a tabela"
    header_only = "  cycle        total energy    energy error   density error\n  sem linhas\n"
    assert rc.subcalculations(header_only)[0].scf_cycles is None
    after_blank = _gxtb(5).replace("\n\n  electronic", "\n\n     99     -1.0   -1.0E-01   1.0E-01\n  electronic")
    assert rc.subcalculations(after_blank)[0].scf_cycles == 5, "a tabela acaba na primeira linha em branco"
    after_text = _gxtb(5).replace("\n\n  electronic", "\n  fim da tabela\n     99  a  b  c\n  electronic")
    assert rc.subcalculations(after_text)[0].scf_cycles == 5, "a tabela acaba na primeira linha que não é ciclo"
    short_row = _gxtb(5).replace("\n\n  electronic", "\n     6  texto\n  electronic")
    assert rc.subcalculations(short_row)[0].scf_cycles == 5, "linha com número mas sem as 4 colunas não é ciclo"
    (table_only,) = rc.subcalculations(_gxtb(3).split("\n\n  electronic")[0])
    assert not table_only.energies and not table_only.empty, "só os ciclos já é algo lido"
    no_table = _gxtb(14).replace("  cycle  ", "  ciclo  ")  # cabeçalho irreconhecível: mesmas energias, sem ciclos
    one_side = rc.compare_runs([("a", _gxtb(14)), ("b", no_table)])
    assert one_side["veredito"] == rc.DENTRO, "ciclos lidos só de um lado não dão 'iguais'"
    assert one_side["comparacoes"][0]["subcalculos"][0]["notas"] == ["ciclos do SCF: 14 × não lido"]
    xtb = "   *** convergence criteria satisfied after 9 iterations ***\n"
    assert rc.subcalculations(xtb + _gxtb(4))[0].scf_cycles == 9, "frase de convergência do xtb vence a tabela"


def test_gxtb_table_reading_does_not_copy_the_rest_of_the_output():
    """Custos O16: depois do cabeçalho, a leitura anda linha a linha, sem copiar nem quebrar em lista o resto."""
    text = "  cycle        total energy    energy error   density error\n" + "\n" * 2_000_000 + "     1  a  b  c\n"
    tracemalloc.start()
    try:
        assert rc._gxtb_cycles(text) == 1
        assert rc._gxtb_cycles(text[:-1]) == 1, "a última linha, sem quebra no fim, também conta inteira"
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 10 * 2**20, peak  # a lista de 2 milhões de linhas passaria de 100 MB


def test_reading_is_linear_on_long_lines():
    """Linhas enormes (saída forjada) não podem travar a leitura."""
    junk = ("|" + " " * 50_000) * 4 + "\n" + "Total Energy" + " " * 100_000 + "\n" + "SCF CONVERGED AFTER" + " " * 100_000
    start = time.perf_counter()
    assert rc.subcalculations(junk)[0].empty
    assert time.perf_counter() - start < 1.0
    header = "  cycle        total energy    energy error   density error\n"
    forged = header * 20_000 + ("  1 " + " " * 100_000 + "x\n") * 3 + header + "1 a b c\n" * 50_000
    start = time.perf_counter()
    assert rc.subcalculations(forged)[0].scf_cycles == 1
    for name in ("total energy", "electronic energy"):
        assert rc.subcalculations(name + " " * 200_000 + "\n")[0].empty
    assert time.perf_counter() - start < 1.0


def test_giant_counters_neither_crash_nor_cut(tmp_path, capsys):
    """Custos O19: contador com mais algarismos do que o int() aceita não derruba o comparador nem vira marca."""
    huge = "9" * 5000
    forged = (f"JOB NUMBER {huge}\nGEOMETRY OPTIMIZATION CYCLE {huge}\nSCF CONVERGED AFTER {huge} CYCLES\n"
              f"convergence criteria satisfied after {huge} iterations\n"
              f"cycle  total energy  energy error  density error\n {huge}  -1.0  0.1  0.1\n"
              "FINAL SINGLE POINT ENERGY  -1.000000\n")
    subs = rc.subcalculations(forged)
    assert len(subs) == 1 and subs[0].scf is None and subs[0].scf_cycles is None
    assert [s.label for s in rc.subcalculations("JOB NUMBER 123456789\nJOB NUMBER 2\n")] == ["job 123456789", "job 2"]
    assert [s.label for s in rc.subcalculations("JOB NUMBER 1234567890\nJOB NUMBER 2\n")] == ["job 2"], \
        "10 algarismos não viram a marca 123456789"
    cycles = "GEOMETRY OPTIMIZATION CYCLE 1234567890\nGEOMETRY OPTIMIZATION CYCLE 2\n"
    assert [s.label for s in rc.subcalculations(cycles)] == ["ciclo 2"]
    a = _write(tmp_path, "a.out", forged)
    b = _write(tmp_path, "b.out", forged)
    assert cli_main(["estudo", "--home", str(tmp_path / "home"), "comparar-execucoes", str(a), str(b)]) == 0
    assert "Traceback" not in capsys.readouterr().err


def test_comparing_does_not_create_the_database(tmp_path, capsys):
    """Censor, #75 nit 6: comparar só lê arquivos; não cria a pasta --home nem o banco."""
    a = _write(tmp_path, "a.out", "FINAL SINGLE POINT ENERGY  -1.000000\n")
    home = tmp_path / "home"
    assert cli_main(["estudo", "--home", str(home), "comparar-execucoes", str(a), str(a)]) == 0
    assert not home.exists()
    assert cli_main(["estudo", "--home", str(home), "listar"]) == 0, "os outros subcomandos continuam abrindo o banco"
    assert (home / "polycalc.sqlite3").exists()


# --------------------------------------------------------------------------- passadas × limite de tempo

def test_duration_formats():
    assert sizing.duration_s("02:00:00") == 7200 and sizing.duration_s("1-12") == 129600
    assert sizing.duration_s("1-00:30:15") == 88215 and sizing.duration_s("90") == 5400
    assert sizing.duration_s("90", bare="s") == 90 and sizing.duration_s("10:30") == 630
    assert sizing.duration_s("UNLIMITED") is None and sizing.duration_s("0") is None and sizing.duration_s(None) is None
    assert sizing.fmt_duration(88215) == "24:30:15" and sizing.fmt_duration(None) == "?"
    for absurd in ("9" * 5000, "9" * 400 + ":00:00", "9" * 10):
        assert sizing.duration_s(absurd) is None, "número absurdo não derruba a checagem"
    assert sizing.duration_s("999999999-23:59:59") == 999999999 * 86400 + 86399


def test_queue_scripts_give_the_time_limit():
    pbs = sizing.parse_queue_script("#PBS -l nodes=1:ppn=4\n#PBS -l walltime=02:00:00\n")
    assert pbs is not None and pbs.walltime_s == 7200
    assert sizing.parse_queue_script("#PBS -l nodes=1:ppn=4,walltime=3600\n").walltime_s == 3600  # type: ignore[union-attr]
    slurm = sizing.parse_queue_script("#SBATCH --ntasks=4\n#SBATCH --time=1-00:00:00\n")
    assert slurm is not None and slurm.walltime_s == 86400
    assert sizing.parse_queue_script("#SBATCH -n 4\n#SBATCH -t 90\n").walltime_s == 5400  # type: ignore[union-attr]
    assert sizing.parse_queue_script("#SBATCH -n 4\n").walltime_s is None  # type: ignore[union-attr]
    assert sizing.parse_queue_script("#SBATCH -n4\n#SBATCH -t1:00:00\n").walltime_s == 3600  # type: ignore[union-attr]
    absurd = sizing.parse_queue_script("#SBATCH -n 4\n#SBATCH --time=" + "9" * 5000 + "\n")
    assert absurd is not None and absurd.walltime_s is None


def test_passes_that_do_not_fit_the_time_limit_warn_before_sending():
    job = sizing.parse_orca_resources(INPUT, "a.inp")
    assert job is not None
    queue = sizing.parse_queue_script(PBS + "#PBS -l walltime=02:00:00\n")
    report = sizing.evaluate([job], queue=queue, node_ram_mb=16 * 1024, passes=5, pass_s=1800)
    assert report.ok, "é aviso, não bloqueio"
    assert report.warnings == ["O limite de tempo do job (2:00:00) não cobre 5 passadas de 0:30:00 (total 2:30:00)."]
    assert report.lines()[-1] == "  resultado: apto para envio (com aviso)"
    assert report.as_dict()["passadas"] == {"passadas": 5, "tempo_por_passada_s": 1800, "tempo_total_s": 9000,
                                            "limite_s": 7200}
    assert "  passadas: 5 × 0:30:00 = 2:30:00 (limite do job 2:00:00)" in report.lines()
    fits = sizing.evaluate([job], queue=queue, node_ram_mb=16 * 1024, passes=4, pass_s=1800)
    assert fits.warnings == [], "4 × 30 min = 2 h cabe no limite de 2 h"
    assert fits.lines()[-1] == "  resultado: apto para envio", "sem aviso, sem ressalva"
    no_limit = sizing.evaluate([job], queue=sizing.parse_queue_script(PBS),
                               node_ram_mb=16 * 1024, passes=2, pass_s=60)
    assert no_limit.warnings == ["Script de fila sem limite de tempo legível: não deu para conferir se as 2 "
                                 "passadas cabem no job."]
    no_queue = sizing.evaluate([job], node_ram_mb=16 * 1024, passes=2, pass_s=60)
    assert no_queue.warnings == ["Sem script de fila (--fila): não deu para conferir se as 2 passadas cabem no job."]
    no_time = sizing.evaluate([job], queue=queue, node_ram_mb=16 * 1024, passes=2)
    assert no_time.warnings == ["Sem o tempo de cada passada (2 passadas): limite de tempo do job não conferido."]
    # singular: 1 passada
    one = sizing.evaluate([job], queue=queue, node_ram_mb=16 * 1024, passes=1, pass_s=3 * 3600)
    assert one.warnings == ["O limite de tempo do job (2:00:00) não cobre 1 passada de 3:00:00 (total 3:00:00)."]
    one_no_queue = sizing.evaluate([job], node_ram_mb=16 * 1024, passes=1, pass_s=60)
    assert one_no_queue.warnings == ["Sem script de fila (--fila): não deu para conferir se a 1 passada cabe no job."]
    one_no_time = sizing.evaluate([job], queue=queue, node_ram_mb=16 * 1024, passes=1)
    assert one_no_time.warnings == ["Sem o tempo de cada passada (1 passada): limite de tempo do job não conferido."]
    one_no_time.warnings.append("outro aviso")
    assert one_no_time.lines()[-1] == "  resultado: apto para envio (com avisos)"
    assert sizing.evaluate([job], queue=queue, node_ram_mb=16 * 1024).as_dict()["passadas"] is None


def test_cli_envio_checar_with_passes(tmp_path, capsys):
    inp = _write(tmp_path, "a.inp", INPUT)
    job = _write(tmp_path, "job.pbs", "#!/bin/bash\n" + PBS + "#PBS -l walltime=01:00:00\n")
    ref = _write(tmp_path, "ref.out", _opt())  # TOTAL RUN TIME de 30 min
    base = ["estudo", "--home", str(tmp_path / "home"), "envio", "checar", "--entrada", str(inp), "--fila", str(job),
            "--ram-no", "16gb"]
    assert cli_main([*base, "--passadas", "3", "--saida-referencia", str(ref)]) == 0
    out = capsys.readouterr().out
    assert "AVISO: O limite de tempo do job (1:00:00) não cobre 3 passadas de 0:30:00 (total 1:30:00)." in out
    assert cli_main([*base, "--passadas", "2", "--tempo-por-passada", "00:30:00", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["avisos"] == [] and doc["passadas"]["tempo_total_s"] == 3600 and doc["fila"]["tempo_limite_s"] == 3600
    for extra, msg in ((["--passadas", "0"], "1 ou mais"), (["--passadas", "100001"], "no máximo 100000"),
                       (["--tempo-por-passada", "00:30:00"], "só valem com --passadas"),
                       (["--passadas", "2", "--tempo-por-passada", "1", "--saida-referencia", str(ref)], "não os dois"),
                       (["--passadas", "2", "--tempo-por-passada", "meia hora"], "ilegível"),
                       (["--passadas", "2", "--saida-referencia", str(inp)], "tempo total da execução")):
        assert cli_main([*base, *extra]) == 1, extra
        assert msg in capsys.readouterr().err


# --------------------------------------------------------------------------- tempo da saída de referência (Custos O15)
# A leitura do tempo (gates, parsers/orca) é testada em tests/test_timing.py; aqui fica só o uso no envio checar.

XTB_WALL = " total:\n * wall-time:     0 d,  0 h,  1 min,  1.500 sec\n *  cpu-time:     0 d,  0 h,  4 min,  6.000 sec\n"


def test_cli_refuses_a_reference_without_a_usable_time(tmp_path, capsys, monkeypatch):
    inp = _write(tmp_path, "a.inp", INPUT)
    base = ["estudo", "--home", str(tmp_path / "home"), "envio", "checar", "--entrada", str(inp), "--ram-no", "16gb",
            "--passadas", "2", "--saida-referencia"]
    forged = _write(tmp_path, "forjada.out", XTB_WALL.replace("1.500", "9" * 400))
    assert cli_main([*base, str(forged)]) == 1
    assert "não traz o tempo total da execução" in capsys.readouterr().err
    good = _write(tmp_path, "xtb.out", XTB_WALL)
    assert cli_main([*base, str(good), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["passadas"]["tempo_por_passada_s"] == 61.5
    monkeypatch.setattr(gates, "xtb_walltime_s", lambda text: math.inf)
    assert cli_main([*base, str(good)]) == 1, "tempo infinito não chega à conta das passadas"
    assert "não traz o tempo total da execução" in capsys.readouterr().err
