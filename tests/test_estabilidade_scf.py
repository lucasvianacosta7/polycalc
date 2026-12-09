"""Registro da análise de estabilidade do SCF (``STABPerform``) e tipo da função de onda final.

Quando a análise acha o SCF instável e o ORCA reinicia, o registro guarda o menor autovalor da 1ª análise (com
sinal), a energia antes e depois do reinício, ⟨S²⟩ e o tipo final da função de onda. Saídas sintéticas no formato do
ORCA 6 e no formato antigo; números redondos inventados.
"""

from __future__ import annotations

import pytest

from polycalc.parsers import orca
from polycalc.pipeline import gates
from polycalc.pipeline.service import stability_columns
from .test_orbitais_irrestritos import ALPHA, BETA, END, RKS, _rks_table, _uks_table

ECHO = "|  1> ! FUNCIONAL BASE UKS\n|  2> %scf STABPerform true end\n Multiplicity           Mult            ....    1\n"


def _analysis(roots: list[float], stable: bool) -> str:
    verdict = ("The stability analysis shows that the wavefunction is stable" if stable else
               "The stability analysis indicates that the wavefunction is unstable")
    return ("------------------------------------------\nWAVEFUNCTION STABILITY ANALYSIS\n"
            "------------------------------------------\nThe eigenvalues of the stability matrix:\n"
            + "".join(f"   E({k:2d}) = {v:12.8f} Eh\n" for k, v in enumerate(roots)) + verdict + "\n")


def _scf_total(energy: float) -> str:
    return f"----------------\nTOTAL SCF ENERGY\n----------------\nTotal Energy       :   {energy:.9f} Eh   {energy * 27.2114:.5f} eV\n"


def _spin(s2: float, ideal: float = 0.0) -> str:
    return (f"Expectation value of <S**2>     :     {s2:.6f}\n"
            f"Ideal value S*(S+1) for S=0.0   :     {ideal:.6f}\n")


# Singleto: 1ª análise instável (menor autovalor −0,05; a outra raiz positiva), reinício, 2ª análise estável.
# Energia antes −100,000000, depois −100,010000 Eh; α ≠ β com o mesmo número de elétrons: simetria quebrada.
ALPHA_BS = [(1.0, -0.50), (1.0, -0.30), (0.0, -0.10), (0.0, 0.05)]
BETA_BS = [(1.0, -0.49), (1.0, -0.28), (0.0, -0.12), (0.0, 0.04)]
RESTART_OUT = (ECHO + "Total energy after final integration           :   -100.000000000 Eh\n"
               + _analysis([0.02, -0.05, 0.10], stable=False)
               + "Restart requested: Orbitals will be transformed and reconvergence attempted\n"
               + "* The wavefunction in try  1/ 5 is unstable.     *\n"
               + _analysis([0.03, 0.07], stable=True) + _scf_total(-100.01) + _uks_table(ALPHA_BS, BETA_BS)
               + _spin(0.75) + END)
STABLE_OUT = (ECHO.replace("UKS", "RKS") + _scf_total(-100.0) + _analysis([0.04, 0.08], stable=True)
              + _rks_table(RKS) + END)
OLD_FORMAT = (ECHO.replace("UKS", "RKS") + _scf_total(-100.0) + "SCF STABILITY ANALYSIS RESULT\n"
              "-----------------------------\nRoot  Eigenvalue (au)\n   0     -0.100000\n   1      0.250000\n"
              "Stability Analysis indicates an UNSTABLE HF/KS wave function.\n" + _rks_table(RKS) + END)


def test_restart_records_eigenvalue_energies_s2_and_broken_symmetry():
    rec = orca.extract_stability(RESTART_OUT)
    assert rec["restarted"] is True
    assert rec["first_lowest_eigenvalue_Eh"] == pytest.approx(-0.05, abs=1e-9)  # mínimo, não a 1ª raiz; sinal mantido
    assert [a["verdict"] for a in rec["analyses"]] == ["instável", "estável"]
    assert rec["analyses"][1]["lowest_eigenvalue_Eh"] == pytest.approx(0.03, abs=1e-9)
    assert rec["energy_before_restart_Eh"] == pytest.approx(-100.0, abs=1e-9)
    assert rec["energy_after_restart_Eh"] == pytest.approx(-100.01, abs=1e-9)
    assert rec["s2"] == pytest.approx(0.75, abs=1e-9) and rec["s2_ideal"] == 0.0
    assert rec["final_wavefunction"] == orca.BROKEN_SYMMETRY


def test_parser_stores_the_record_and_warns_on_restart(tmp_path):
    out = tmp_path / "dft.out"
    out.write_text(RESTART_OUT)
    r = orca.parse_orca_dft(out)
    assert r.metadata["scf_stability"]["restarted"] is True
    assert r.metadata["wavefunction"] == orca.BROKEN_SYMMETRY
    warning = next(w for w in r.warnings if "reiniciou o SCF" in w)
    assert "−0,050000 Eh" in warning and "antes −100,000000 Eh" in warning and "depois −100,010000 Eh" in warning
    assert "Δ −6,28 kcal/mol: o reinício achou uma solução mais baixa" in warning and "sem conferir esses números" in warning
    assert "-" not in warning.split("SCF:", 1)[1], "sinal menos tipográfico nos números"
    assert "⟨S²⟩ final 0,7500" in warning and orca.BROKEN_SYMMETRY in warning


def test_restart_to_a_higher_energy_does_not_say_lower(tmp_path):
    out = tmp_path / "dft.out"
    out.write_text(RESTART_OUT.replace(_scf_total(-100.01), _scf_total(-99.99)))
    warning = next(w for w in orca.parse_orca_dft(out).warnings if "reiniciou o SCF" in w)
    assert "Δ 6,28 kcal/mol)" in warning and "mais baixa" not in warning


def test_restart_is_seen_by_the_restart_line_or_by_a_second_analysis():
    """Só a linha do reinício (uma análise, o SCF novo não chegou a outra) ou só duas análises (sem a linha)."""
    only_line = _scf_total(-99.9) + RESTART_OUT.split("* The wavefunction in try")[0] + END  # SCF antes da análise
    rec = orca.extract_stability(only_line)
    assert rec["restarted"] is True and len(rec["analyses"]) == 1
    assert rec["energy_after_restart_Eh"] is None, "o SCF reiniciado não terminou: sem energia depois, nada inventado"
    assert rec["energy_before_restart_Eh"] == pytest.approx(-100.0), "a linha da integração final vence o bloco SCF"
    no_line = RESTART_OUT.replace("Restart requested: Orbitals will be transformed and reconvergence attempted\n", "")
    no_line = no_line.replace("* The wavefunction in try  1/ 5 is unstable.     *\n", "")
    assert orca.extract_stability(no_line)["restarted"] is True
    stable_twice = STABLE_OUT + _analysis([0.05], stable=True)
    assert orca.extract_stability(stable_twice)["restarted"] is False


def _cycle(n: int) -> str:
    return "\n*" + " " * 20 + f"GEOMETRY OPTIMIZATION CYCLE {n:3d}" + " " * 20 + "*\n"


def test_after_restart_energy_stays_in_the_geometry_cycle_of_the_analysis():
    """Numa otimização, a energia depois do reinício é a do SCF reiniciado, não a da última geometria (Censor #89 r1)."""
    opt = _cycle(1) + RESTART_OUT.replace(END, "") + _cycle(2) + _scf_total(-100.5) + END
    rec = orca.extract_stability(opt)
    assert rec["restarted"] is True and rec["energy_after_restart_Eh"] == pytest.approx(-100.01, abs=1e-9)
    assert rec["energy_before_restart_Eh"] == pytest.approx(-100.0, abs=1e-9)


def test_restart_line_in_a_later_geometry_step_does_not_count():
    """A linha de reinício só vale no ciclo de geometria da 1ª análise."""
    opt = (ECHO.replace("UKS", "RKS") + _cycle(1) + _scf_total(-100.0) + _analysis([-0.05, 0.10], stable=False)
           + _cycle(2) + "Restart requested: Orbitals will be transformed and reconvergence attempted\n"
           + _scf_total(-100.2) + _rks_table(RKS) + END)
    assert orca.extract_stability(opt)["restarted"] is False


def test_analysis_in_a_later_geometry_step_is_not_a_restart():
    """1ª análise instável sem reinício e outra análise no passo seguinte da otimização: não houve reinício."""
    opt = (ECHO.replace("UKS", "RKS") + _cycle(1) + _scf_total(-100.0) + _analysis([-0.05, 0.10], stable=False)
           + _cycle(2) + _scf_total(-100.2) + _analysis([0.03, 0.07], stable=True) + _rks_table(RKS) + END)
    rec = orca.extract_stability(opt)
    assert rec["restarted"] is False and "energy_after_restart_Eh" not in rec
    assert [a["verdict"] for a in rec["analyses"]] == ["instável", "estável"]


def test_one_printed_digit_apart_is_not_the_same_spin_set():
    """α = β só com os dígitos impressos iguais: uma unidade na 6ª casa já é diferente, para qualquer valor."""
    for a, b in [(-0.123456, -0.123457), (-10.234567, -10.234568), (-0.500001, -0.500002), (0.05, 0.050001),
                 (-1.0, -1.000001)]:
        alpha = [orca.Orbital(0, 1.0, a, a * 27.2114), orca.Orbital(1, 0.0, 0.2, 5.44)]
        beta = [orca.Orbital(0, 1.0, b, b * 27.2114), orca.Orbital(1, 0.0, 0.2, 5.44)]
        assert orca._same_spin_sets(alpha, beta) is False, (a, b)
        assert orca._same_spin_sets(alpha, list(alpha)) is True


def test_stable_analysis_has_no_restart_fields_and_no_warning(tmp_path):
    rec = orca.extract_stability(STABLE_OUT)
    assert rec["restarted"] is False and rec["first_lowest_eigenvalue_Eh"] == pytest.approx(0.04, abs=1e-9)
    assert "energy_before_restart_Eh" not in rec and rec["s2"] is None
    assert rec["final_wavefunction"] == orca.CLOSED_SHELL
    out = tmp_path / "dft.out"
    out.write_text(STABLE_OUT)
    r = orca.parse_orca_dft(out)
    assert not any("reiniciou" in w for w in r.warnings)
    assert r.metadata["wavefunction"] == orca.CLOSED_SHELL


def test_old_format_unstable_without_restart():
    rec = orca.extract_stability(OLD_FORMAT)
    assert rec["analyses"] == [{"lowest_eigenvalue_Eh": pytest.approx(-0.100000, abs=1e-9), "verdict": "instável"}]
    assert rec["restarted"] is False


def test_no_analysis_no_record(tmp_path):
    assert orca.extract_stability(ECHO + _rks_table(RKS) + END) is None


@pytest.mark.parametrize(("alpha", "beta", "kind"), [
    (ALPHA_BS, BETA_BS, orca.BROKEN_SYMMETRY),  # mesmo número de α e β, orbitais diferentes
    (ALPHA, BETA, orca.UNRESTRICTED),  # 2 α, 1 β: camada aberta irrestrita
    (ALPHA_BS, ALPHA_BS, orca.CLOSED_SHELL),  # irrestrito que convergiu para α = β
])
def test_final_wavefunction_kinds(alpha, beta, kind):
    assert orca.final_wavefunction(_uks_table(alpha, beta)) == kind


def test_restricted_open_shell_and_last_table_wins():
    rohf = [(2.0, -0.5), (1.0, -0.3), (0.0, 0.1)]
    assert orca.final_wavefunction(_rks_table(rohf)) == orca.RESTRICTED_OPEN
    assert orca.final_wavefunction(_rks_table(RKS) + _uks_table(ALPHA_BS, BETA_BS)) == orca.BROKEN_SYMMETRY
    assert orca.final_wavefunction("sem tabela") is None


def test_gate_keeps_failing_but_says_it_restarted_and_records_it():
    failures, checks = gates.gate_scf(RESTART_OUT)
    assert checks["scf_stable"] is False
    assert checks["scf_stability"]["energy_after_restart_Eh"] == pytest.approx(-100.01, abs=1e-9)
    assert checks["wavefunction"] == orca.BROKEN_SYMMETRY
    fail = next(f for f in failures if "estabilidade" in f)
    assert "reiniciou o SCF" in fail and orca.BROKEN_SYMMETRY in fail
    assert "fica fora das análises e dos datasets" in fail and "gate_*.json" in fail


def test_gate_unstable_without_restart_keeps_the_old_message():
    failures, checks = gates.gate_scf(OLD_FORMAT)
    assert "análise de estabilidade do SCF indica solução instável" in failures
    assert checks["scf_stability"]["restarted"] is False


def test_manifest_columns():
    cols = stability_columns(gates.gate_scf(RESTART_OUT)[1]["scf_stability"])
    assert cols == {"estabilidade_reiniciou_scf": True, "estabilidade_menor_autovalor_Eh": pytest.approx(-0.05),
                    "energia_antes_reinicio_Eh": pytest.approx(-100.0), "energia_depois_reinicio_Eh": pytest.approx(-100.01),
                    "s2": pytest.approx(0.75), "s2_ideal": 0.0}
    assert set(stability_columns(None).values()) == {None}
    no_restart = stability_columns(gates.gate_scf(OLD_FORMAT)[1]["scf_stability"])
    assert no_restart["energia_antes_reinicio_Eh"] is None and no_restart["estabilidade_menor_autovalor_Eh"] == pytest.approx(-0.100000)
