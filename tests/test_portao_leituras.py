"""Leituras do portão do xTB e do SCF com texto malformado (Custos O17).

Gradiente final, tentativas e ciclos: número malformado, gigante ou com algarismos de outros alfabetos vira "não lido"
(None), sem derrubar o portão. Carga e multiplicidade ilegíveis reprovam o SCF (o portão não fica mais frouxo).
Saídas sintéticas; nenhum programa de química roda.
"""

from __future__ import annotations

import time

import pytest

from polycalc.pipeline import gates

LINE = "          | GRADIENT NORM               {} Eh/α |\n"


def test_final_gradient_is_the_last_line_as_printed():
    text = LINE.format("0.123") + LINE.format("0.000412345678")
    assert gates.xtb_final_gradient(text) == pytest.approx(0.000412345678)
    assert gates.xtb_final_gradient(LINE.format("4.1E-04")) == pytest.approx(4.1e-4)
    assert gates.xtb_final_gradient("sem gradiente\n") is None


@pytest.mark.parametrize("bad", ["1.2.3", "-", ".", "٣.٥", "9" * 5000, "1." + "9" * 5000, "1e999", "nan", "inf",
                                 "0x10", "1_0", "1" * 10, "-0.5"])
def test_malformed_gradient_is_not_read_and_never_falls_back(bad):
    assert gates.xtb_final_gradient(LINE.format(bad)) is None, bad
    assert gates.xtb_final_gradient(LINE.format("0.5") + LINE.format(bad)) is None, "não volta à linha anterior"


@pytest.mark.parametrize(("text", "want"), [("3\n", 3), (" 2 \n", 2), ("0", 0), ("123456789", 123456789),
                                           ("", None), ("1234567890", None), ("²", None), ("٣", None), ("-1", None),
                                           ("1.0", None), ("9" * 5000, None), ("1 2", None)])
def test_attempt_counter(text, want):
    assert gates.read_count(text) == want


def _stage(tmp_path, out: str, attempts: str | None = None):
    folder = tmp_path / "mol" / "01_xtb"
    folder.mkdir(parents=True)
    (folder / "xtb.out").write_text(out, encoding="utf-8")
    if attempts is not None:
        (folder / ".polycalc_attempts").write_text(attempts, encoding="utf-8")
    return folder


def test_gate_xtb_survives_forged_numbers(tmp_path):
    huge = "9" * 5000
    out = (LINE.format("1.2.3") + f"   *** GEOMETRY OPTIMIZATION CONVERGED AFTER {huge} ITERATIONS ***\n")
    gate = gates.gate_xtb(_stage(tmp_path, out, "²\n"), {}, {})
    c = gate["checks"]
    assert (c["final_gradient_Eh_bohr"], c["attempts"], c["cycles"]) == (None, None, None)
    assert c["converged"] is True, "a frase de convergência continua valendo"


def test_gate_xtb_cycles_only_ascii(tmp_path):
    out = "   *** GEOMETRY OPTIMIZATION CONVERGED AFTER ٣ ITERATIONS ***\n"
    assert gates.gate_xtb(_stage(tmp_path, out), {}, {})["checks"]["cycles"] is None


def test_gate_xtb_reads_good_numbers(tmp_path):
    out = LINE.format("0.000412") + "   *** GEOMETRY OPTIMIZATION CONVERGED AFTER 17 ITERATIONS ***\n"
    c = gates.gate_xtb(_stage(tmp_path, out, "2\n"), {}, {})["checks"]
    assert (c["final_gradient_Eh_bohr"], c["attempts"], c["cycles"]) == (pytest.approx(0.000412), 2, 17)


def test_scf_charge_and_multiplicity_with_forged_numbers():
    good = "Total Charge           Charge          ....    0\nMultiplicity           Mult            ....    1\n"
    assert gates.gate_scf(good)[1]["charge"] == 0 and gates.gate_scf(good)[1]["multiplicity"] == 1
    assert gates.gate_scf(good.replace("0\n", "-1\n", 1), want_charge=-1)[0] == []
    for charge, mult in (("9" * 5000, "٣"), ("٣", "9" * 5000), ("1234567890", "1" * 10), ("0.0", "-1")):
        forged = good.replace("    0\n", f"    {charge}\n").replace("    1\n", f"    {mult}\n")
        failures, checks = gates.gate_scf(forged)
        assert (checks["charge"], checks["multiplicity"]) == (None, None), (charge[:3], mult[:3])
        assert failures == ["carga não lida no output (pedido: 0)", "multiplicidade não lida no output (pedido: 1)"]
    assert gates.gate_scf("sem as linhas\n") == ([], {"charge": None, "multiplicity": None, "ks_gap_Eh": None}), \
        "sem linha nenhuma, nada a conferir (como antes)"


def test_scf_charge_never_falls_back_to_an_earlier_block():
    good = "Total Charge           Charge          ....    0\nMultiplicity           Mult            ....    1\n"
    forged = good + good.replace("    0\n", "    1234567890\n").replace("    1\n", "    ٣\n")
    failures, checks = gates.gate_scf(forged)
    assert (checks["charge"], checks["multiplicity"]) == (None, None) and len(failures) == 2
    assert gates.gate_scf(good + good.replace("    0\n", "    -2\n"))[0] == ["carga -2 no output (pedido: 0)"]


def test_reading_is_linear():
    forged = "GRADIENT NORM " + "9" * 1_000_000 + "\n" + ("GRADIENT NORM " * 100_000)
    start = time.perf_counter()
    assert gates.xtb_final_gradient(forged) is None
    charge = "Total Charge  Charge  ....  " + "9" * 1_000_000 + "\n" + ("Total Charge  Charge  .... \n" * 100_000)
    assert gates.gate_scf(charge)[1]["charge"] is None
    assert time.perf_counter() - start < 1.0
