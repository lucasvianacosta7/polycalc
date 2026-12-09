"""Saída do ORCA com dois conjuntos de spin (UKS/UHF): HOMO/LUMO de cada spin, gap global e rótulo "irrestrito".

Antes, a leitura parava em "SPIN DOWN ORBITALS" e o gap saía o do spin α como se fosse a molécula toda. Tudo aqui é
sintético: energias redondas em Eh, convertidas para eV com o fator do parser.
"""

from __future__ import annotations

import pytest

from polycalc.parsers import orca, transitions as T
from polycalc.parsers.orca import HARTREE_TO_EV
from polycalc.pipeline import gates

ECHO = "|  1> ! FUNCIONAL BASE UKS\n Multiplicity           Mult            ....    1\n"
END = ("FINAL SINGLE POINT ENERGY      -100.000000000\n"
       "                             ****ORCA TERMINATED NORMALLY****\n"
       "TOTAL RUN TIME: 0 days 0 hours 0 minutes 1 seconds 0 msec\n")


def _rows(orbitals: list[tuple[float, float]]) -> str:
    return "".join(f"  {n:3d}   {occ:.4f}     {e:10.6f}     {e * HARTREE_TO_EV:10.4f}\n"
                   for n, (occ, e) in enumerate(orbitals))


def _uks_table(alpha: list[tuple[float, float]], beta: list[tuple[float, float]]) -> str:
    return ("----------------\nORBITAL ENERGIES\n----------------\n"
            "                 SPIN UP ORBITALS\n  NO   OCC          E(Eh)            E(eV) \n" + _rows(alpha) +
            "\n                 SPIN DOWN ORBITALS\n  NO   OCC          E(Eh)            E(eV) \n" + _rows(beta) + "\n")


def _rks_table(orbitals: list[tuple[float, float]]) -> str:
    return ("----------------\nORBITAL ENERGIES\n----------------\n\n  NO   OCC          E(Eh)            E(eV) \n"
            + _rows(orbitals) + "\n")


# α: ocupado mais alto −0,30 Eh, vazio −0,10 (gap α 0,20). β: ocupado −0,48, vazio −0,22 (gap β 0,26).
# Global: menor vazio (β, −0,22) − maior ocupado (α, −0,30) = 0,08 Eh, bem menor que o de cada spin.
ALPHA = [(1.0, -0.50), (1.0, -0.30), (0.0, -0.10), (0.0, 0.05)]
BETA = [(1.0, -0.48), (0.0, -0.22), (0.0, -0.09), (0.0, 0.06)]
UKS_OUT = ECHO + _uks_table(ALPHA, BETA) + END
RKS = [(2.0, -0.50), (2.0, -0.25), (0.0, -0.05), (0.0, 0.01)]
RKS_OUT = ECHO.replace("UKS", "RKS") + _rks_table(RKS) + END


def ev(eh: float) -> float:
    return eh * HARTREE_TO_EV


def _props(result) -> dict:
    return {p.key: p.value for p in result.properties}


def test_dft_reads_both_spin_sets_and_the_global_gap(tmp_path):
    out = tmp_path / "dft.out"
    out.write_text(UKS_OUT)
    r = orca.parse_orca_dft(out)
    p = _props(r)
    assert r.metadata["orbital_spin"] == "irrestrito"
    assert p["HOMO_eV"] == pytest.approx(ev(-0.30), abs=1e-4) and p["LUMO_eV"] == pytest.approx(ev(-0.22), abs=1e-4)
    assert p["gap_eV"] == pytest.approx(ev(0.08), abs=2e-4)
    assert p["gap_alpha_eV"] == pytest.approx(ev(0.20), abs=2e-4) and p["gap_beta_eV"] == pytest.approx(ev(0.26), abs=2e-4)
    assert p["HOMO_beta_eV"] == pytest.approx(ev(-0.48), abs=1e-4) and p["LUMO_alpha_eV"] == pytest.approx(ev(-0.10), abs=1e-4)
    gap = next(x for x in r.properties if x.key == "gap_eV")
    assert "α" in gap.derived_from and "β" in gap.derived_from
    warning = next(w for w in r.warnings if "irrestrita" in w)
    assert "gap global 2,18 eV" in warning and "gap α 5,44 eV" in warning and "gap β 7,08 eV" in warning
    assert not r.errors


def test_closed_shell_output_is_unchanged(tmp_path):
    """Regressão do RKS: mesmas propriedades, na mesma ordem, sem chave por spin e sem aviso novo."""
    out = tmp_path / "dft.out"
    out.write_text(RKS_OUT)
    r = orca.parse_orca_dft(out)
    assert [p.key for p in r.properties] == ["final_energy_Eh", "HOMO_eV", "LUMO_eV", "gap_eV", "walltime_min"]
    p = _props(r)
    assert p["HOMO_eV"] == pytest.approx(ev(-0.25), abs=1e-4) and p["LUMO_eV"] == pytest.approx(ev(-0.05), abs=1e-4)
    assert p["gap_eV"] == pytest.approx(ev(0.20), abs=2e-4)
    assert next(x for x in r.properties if x.key == "gap_eV").derived_from == "LUMO - HOMO"
    assert r.metadata["orbital_spin"] == "restrito" and r.warnings == [] and not r.errors


def test_first_or_last_table_of_an_unrestricted_optimization(tmp_path):
    first = _uks_table([(1.0, -0.40), (0.0, -0.05)], [(1.0, -0.45), (0.0, -0.15)])
    out = tmp_path / "dft.out"
    out.write_text(ECHO + first + "\n GEOMETRY OPTIMIZATION CYCLE\n" + _uks_table(ALPHA, BETA) + END)
    assert _props(orca.parse_orca_dft(out))["gap_eV"] == pytest.approx(ev(0.08), abs=2e-4)
    early = _props(orca.parse_orca_dft(out, orbital_table="first"))
    assert early["gap_eV"] == pytest.approx(ev(0.25), abs=2e-4) and early["gap_beta_eV"] == pytest.approx(ev(0.30), abs=2e-4)


def test_spin_set_without_electrons_leaves_the_global_from_the_other():
    one_electron = orca.frontier_from_sets(orca.extract_orbital_sets(_uks_table(
        [(1.0, -0.50), (0.0, 0.10)], [(0.0, -0.05), (0.0, 0.20)]))[-1])
    assert one_electron["beta"] == {"HOMO": None, "LUMO": pytest.approx(ev(-0.05), abs=1e-4)}
    assert one_electron["HOMO"] == pytest.approx(ev(-0.50), abs=1e-4)
    assert one_electron["LUMO"] == pytest.approx(ev(-0.05), abs=1e-4)


def test_extract_sets_keeps_each_table_apart():
    sets = orca.extract_orbital_sets(_rks_table(RKS) + _uks_table(ALPHA, BETA))
    assert [sorted(s) for s in sets] == [["restrito"], ["alfa", "beta"]]
    assert [o.no for o in sets[1]["beta"]] == [0, 1, 2, 3] and sets[1]["beta"][1].e_eh == -0.22


def test_scf_gate_uses_the_global_gap_and_labels_the_spin():
    failures, checks = gates.gate_scf(UKS_OUT)
    assert not failures
    assert checks["ks_gap_Eh"] == pytest.approx(0.08) and checks["orbitais"] == "irrestrito"
    assert checks["ks_gap_alfa_Eh"] == pytest.approx(0.20) and checks["ks_gap_beta_Eh"] == pytest.approx(0.26)


def test_scf_gate_closed_shell_keeps_its_checks():
    failures, checks = gates.gate_scf(RKS_OUT)
    assert not failures and checks == {"charge": None, "multiplicity": 1, "ks_gap_Eh": pytest.approx(0.20),
                                        "wavefunction": orca.CLOSED_SHELL}


def test_scf_gate_flags_a_negative_global_gap_hidden_by_the_alpha_set():
    """Os dois gaps de spin positivos, mas o vazio β abaixo do ocupado α: o global é negativo e reprova."""
    text = ECHO + _uks_table([(1.0, -0.30), (0.0, -0.10)], [(1.0, -0.50), (0.0, -0.35)]) + END
    failures, checks = gates.gate_scf(text)
    assert checks["ks_gap_Eh"] == pytest.approx(-0.05) and failures == [
        "gap entre spins negativo (-0.0500 Eh): LUMO β abaixo do HOMO α (gap α 0.2000 Eh, gap β 0.1500 Eh); "
        "confira a multiplicidade"]
    mirrored = ECHO + _uks_table([(1.0, -0.50), (0.0, -0.35)], [(1.0, -0.30), (0.0, -0.10)]) + END
    assert "LUMO α abaixo do HOMO β" in gates.gate_scf(mirrored)[0][0]


def test_scf_gate_zero_gap_between_spins_is_not_called_negative():
    """LUMO β == HOMO α (gap global 0): reprova como não positivo, sem dizer "negativo" nem inverter os spins."""
    text = ECHO + _uks_table([(1.0, -0.30), (0.0, -0.10)], [(1.0, -0.50), (0.0, -0.30)]) + END
    failures, checks = gates.gate_scf(text)
    assert checks["ks_gap_Eh"] == 0.0 and failures == ["gap de Kohn–Sham não positivo (0.0000 Eh)"]


def test_scf_gate_negative_gap_inside_one_spin_keeps_the_plain_message():
    """Um gap de spin negativo é ocupação errada, não troca de spin: a mensagem segue a de antes."""
    text = ECHO + _uks_table([(1.0, -0.10), (0.0, -0.30)], BETA) + END
    assert gates.gate_scf(text)[0] == ["gap de Kohn–Sham não positivo (-0.2000 Eh)"]


def _excited(pairs: list[str]) -> str:
    block = "\n".join(f"    {p}  :     0.{900 - 100 * k:06d} (c=  0.50000000)" for k, p in enumerate(pairs))
    return ("------------------------\nTD-DFT EXCITED STATES\n------------------------\n"
            f"STATE  1:  E=   0.100000 au      2.721 eV    21947.5 cm**-1 <S**2> =   0.750000\n{block}\n\n")


def test_unrestricted_transitions_use_the_homo_of_each_spin():
    # α: HOMO = 1; β: HOMO = 0. "0b -> 1b" é HOMO β → LUMO β, não HOMO−1 → HOMO.
    parsed = T.orca_transitions(UKS_OUT + _excited(["1a ->   2a", "0b ->   1b"]))
    assert (parsed["homo"], parsed["homo_beta"], parsed["unrestricted"]) == (1, 0, True)
    contributions = T.labelled(parsed)[0]["contributions"]
    assert [(c["from"], c["to"], c["spin"]) for c in contributions] == [
        ("HOMO α", "LUMO α", "α"), ("HOMO β", "LUMO β", "β")]
    info = T.homo_and_note(parsed)
    assert (info["homo_index"], info["homo_index_beta"]) == (1, 0) and "cada spin" in info["note"]


def test_restricted_transitions_have_no_spin_label():
    parsed = T.orca_transitions(RKS_OUT + _excited(["1a ->   2a", "0a ->   2a"]))
    assert parsed == {"homo": 1, "states": parsed["states"]}
    contributions = T.labelled(parsed)[0]["contributions"]
    assert [(c["from"], c["to"]) for c in contributions] == [("HOMO", "LUMO"), ("HOMO−1", "LUMO")]
    assert all("spin" not in c for c in contributions)
    info = T.homo_and_note(parsed)
    assert set(info) == {"homo_index", "note"} and info["note"].endswith("Rótulos relativos ao HOMO do cálculo.")


def test_tddft_parser_gets_the_same_frontier(tmp_path):
    absorption = ("-" * 78 + "\n         ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS\n" + "-" * 78 + "\n"
                  "     Transition      Energy     Energy  Wavelength fosc(D2)\n" + "-" * 78 + "\n"
                  "  0-1A  ->  1-1A    2.721000   21946.5   455.7   0.100000000   0.1   0.1   0.0   0.0\n\n")
    out = tmp_path / "tddft.out"
    out.write_text(UKS_OUT.replace(END, "") + absorption + END)
    r = orca.parse_orca_tddft(out)
    p = _props(r)
    assert r.metadata["orbital_spin"] == "irrestrito" and p["gap_eV"] == pytest.approx(ev(0.08), abs=2e-4)
    assert any("irrestrita" in w for w in r.warnings)
    out.write_text(RKS_OUT.replace(END, "") + absorption + END)
    r = orca.parse_orca_tddft(out)
    assert r.metadata["orbital_spin"] == "restrito" and r.warnings == []
    assert "gap_alpha_eV" not in _props(r) and _props(r)["gap_eV"] == pytest.approx(ev(0.20), abs=2e-4)


def test_spin_title_far_from_the_header_is_still_unrestricted():
    """Linhas em branco a mais entre o título e "SPIN UP ORBITALS" não podem fazer o α passar por camada fechada."""
    text = _uks_table(ALPHA, BETA).replace("----------------\n                 SPIN UP", "----------------\n\n\n\n\n SPIN UP")
    assert "\n\n\n\n\n SPIN UP" in text
    assert sorted(orca.extract_orbital_sets(text)[0]) == ["alfa", "beta"]


# Censor (#84 r1): tabela irrestrita cortada antes do "SPIN DOWN ORBITALS".
CUT_OUT = ECHO + _uks_table(ALPHA, BETA).split("\n                 SPIN DOWN")[0] + "\n" + END


def test_dft_without_the_beta_set_leaves_the_globals_empty_and_says_why(tmp_path):
    """Sem o β, o global viria só do α (o bug que o PR corrige): fica vazio, com erro próprio, sem o erro genérico."""
    assert "SPIN UP" in CUT_OUT and "SPIN DOWN" not in CUT_OUT
    out = tmp_path / "dft.out"
    out.write_text(CUT_OUT)
    r = orca.parse_orca_dft(out)
    p = _props(r)
    assert (p["HOMO_eV"], p["LUMO_eV"], p["gap_eV"]) == (None, None, None)
    assert p["gap_alpha_eV"] == pytest.approx(ev(0.20), abs=2e-4) and p["gap_beta_eV"] is None
    assert len(r.errors) == 1 and "conjunto β" in r.errors[0] and not r.warnings[1:]
    assert r.status == "failed"


def test_scf_gate_fails_an_unrestricted_table_without_beta():
    failures, checks = gates.gate_scf(CUT_OUT)
    assert checks["ks_gap_Eh"] is None and checks["ks_gap_alfa_Eh"] == pytest.approx(0.20)
    assert len(failures) == 1 and "sem o conjunto β" in failures[0]


def test_scf_gate_fails_a_non_finite_gap_and_keeps_checks_json_safe():
    """Custos (#84 r1, O28): energia nan na tabela não pode passar no portão nem ir como NaN para checks."""
    text = ECHO + _uks_table([(1.0, -0.50), (1.0, -0.30), (0.0, float("nan"))], BETA) + END
    failures, checks = gates.gate_scf(text)
    assert failures == ["gap de Kohn–Sham não finito: confira a tabela ORBITAL ENERGIES"]
    assert checks["ks_gap_alfa_Eh"] is None and checks["ks_gap_beta_Eh"] == pytest.approx(0.26)
    rks = ECHO + _rks_table([(2.0, -0.50), (0.0, float("inf"))]) + END
    assert gates.gate_scf(rks)[0] == ["gap de Kohn–Sham não finito: confira a tabela ORBITAL ENERGIES"]


def test_scf_gate_reads_the_last_unrestricted_table():
    """Otimização: duas tabelas irrestritas; o portão usa a última (a da geometria final)."""
    first = _uks_table([(1.0, -0.40), (0.0, -0.10)], [(1.0, -0.45), (0.0, -0.05)])
    failures, checks = gates.gate_scf(ECHO + first + _uks_table(ALPHA, BETA) + END)
    assert not failures and checks["ks_gap_Eh"] == pytest.approx(0.08) and checks["ks_gap_alfa_Eh"] == pytest.approx(0.20)


def test_global_frontier_says_where_it_comes_from(tmp_path):
    """Venustas (#84 r1): HOMO e LUMO globais de saída irrestrita levam a origem; os de camada fechada, não."""
    out = tmp_path / "dft.out"
    out.write_text(UKS_OUT)
    origin = {p.key: p.derived_from for p in orca.parse_orca_dft(out).properties}
    assert (origin["HOMO_eV"], origin["LUMO_eV"]) == ("max(HOMO α, HOMO β)", "min(LUMO α, LUMO β)")
    out.write_text(RKS_OUT)
    origin = {p.key: p.derived_from for p in orca.parse_orca_dft(out).properties}
    assert (origin["HOMO_eV"], origin["LUMO_eV"], origin["gap_eV"]) == (None, None, "LUMO - HOMO")


def test_dft_without_orbital_table_keeps_the_gap_key_and_the_error(tmp_path):
    """DFT sem tabela: o gap fica gravado vazio (``always``) e o erro genérico continua."""
    out = tmp_path / "dft.out"
    out.write_text(ECHO + END)
    r = orca.parse_orca_dft(out)
    assert "gap_eV" in _props(r) and _props(r)["gap_eV"] is None
    assert r.errors == ["Tabela ORBITAL ENERGIES não encontrada ou incompleta."]


def test_manifest_has_the_spin_label_of_the_orbitals(tmp_path):
    """Censor (#84 r1): a coluna ``orbitais_spin`` do manifesto vem do portão do SCF."""
    import csv
    import json

    from polycalc.pipeline import inputs, service
    from polycalc.pipeline.schema import default_config

    cfg = default_config()
    cfg["stages"]["dft"]["enabled"] = True
    stage = tmp_path / "A_N1" / inputs.STAGE_DIRS["dft"]
    stage.mkdir(parents=True)
    checks = gates.gate_scf(UKS_OUT)[1]
    (stage / "gate_scf.json").write_text(json.dumps({"gate": "scf", "checks": checks}))
    rows = list(csv.DictReader(service.write_calc_manifest(tmp_path, cfg, {"A_N1": "x"}).open(encoding="utf-8")))
    row = next(r for r in rows if r["etapa"] == "dft")
    assert (row["orbitais_spin"], float(row["gap_ks_Eh"])) == ("irrestrito", pytest.approx(0.08))
