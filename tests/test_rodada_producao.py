"""Rodada de produção (protocolo de 30/11/2026): construtor, xTB, ORCA, sTDA e portões C–F."""
import json

import pytest

from polycalc.pipeline import gates, inputs
from polycalc.pipeline.schema import default_config, validate_config

P3HT_T = "[*:1]c1sc([*:2])cc1C"


def _p3ht_oligomer(n):
    from polycalc.chem._rdkit import Chem
    from polycalc.chem.oligomer import generate_oligomer
    from polycalc.chem.repeat_unit import repeat_unit_from_wildcard_smiles

    ru = repeat_unit_from_wildcard_smiles(P3HT_T)
    return ru.template_smiles, generate_oligomer(Chem.MolFromSmiles(ru.template_smiles), n)


@pytest.mark.rdkit
def test_units_builder_sets_interunit_dihedrals_and_reports_them():
    from polycalc.pipeline.geometry import build_3d

    template, smi = _p3ht_oligomer(3)
    anti = build_3d(smi, "MMFF94s", 20, 2000, 42, template=template, n_units=3, builder="units", dihedral="anti")
    assert len(anti.dihedrals) == 2 and all(d["start_deg"] == 165.0 and d["quadrant_ok"] for d in anti.dihedrals)
    assert all(abs(d["final_deg"]) > 90 for d in anti.dihedrals) and anti.dihedrals[0]["bond_type"] == "tiofeno|tiofeno"
    assert anti.connectivity_ok is True and anti.electrons_even is True and anti.method_used == "MMFF94s"
    syn = build_3d(smi, "MMFF94s", 20, 2000, 42, template=template, n_units=3, builder="units", dihedral="tabela",
                   dihedral_table={"tiofeno|tiofeno": "syn"})
    assert all(d["target"] == "syn" and abs(d["final_deg"]) < 90 for d in syn.dihedrals)


@pytest.mark.rdkit
def test_units_builder_reuses_the_series_conformer():
    from polycalc.pipeline.geometry import build_3d

    template, smi4 = _p3ht_oligomer(4)
    big = build_3d(smi4, "MMFF94s", 20, 2000, 42, template=template, n_units=4, builder="units", dihedral="anti")
    _, smi3 = _p3ht_oligomer(3)
    small = build_3d(smi3, "MMFF94s", 20, 2000, 42, template=template, n_units=3, builder="units", dihedral="anti",
                     unit_conformer=big.unit_conformer_id)
    assert small.unit_conformer_id == big.unit_conformer_id and not small.warnings


def test_dihedral_table_is_validated():
    cfg = default_config()
    cfg["stages"]["ff"]["params"].update(builder="units", dihedral="tabela", dihedral_table='{"a|b": "quase"}')
    _, errors, _ = validate_config(cfg)
    assert any("tabela de ligações" in e for e in errors)


def test_xtb_stage_restarts_until_converged_then_hessian_and_alpb():
    prm = {**default_config()["stages"]["xtb"]["params"], "opt_level": "tight", "iterations": 1000, "max_restarts": 4,
           "hessian_max_n": 2, "gfnff_preopt_min_n": 5, "vipea": True, "vipea_solvents": "chloroform, x;rm"}
    script = inputs.xtb_stage_script(prm)
    assert "for i in $(seq 1 4)" in script and "GEOMETRY OPTIMIZATION CONVERGED" in script and "NOT_CONVERGED" in script
    assert "--cycles" not in script and "--opt tight" in script and "--iterations 1000" in script
    assert 'if [ "$N" -ge 5 ]' in script and "--gfnff --opt normal" in script
    assert 'if [ "$N" -le 2 ]' in script and "--ohess tight" in script and "xtbhess.xyz" in script
    assert "--alpb chloroform --vipea > props_alpb_chloroform.out" in script and "x;rm" not in script
    assert 'exit 1' in script  # portão C no script: sem convergir, a etapa falha


def test_orca_inputs_change_with_n():
    dft = {**default_config()["stages"]["dft"]["params"], "functional": "B97-3c", "task": "Opt", "geom_maxiter": 500,
           "freq_max_n": 1, "grid": "DefGrid3"}
    assert "! B97-3c RIJCOSX TightSCF DefGrid3 Opt Freq" in inputs.orca_dft_input(dft, n_units=1)
    two = inputs.orca_dft_input(dft, n_units=2)
    assert "Opt Freq" not in two and "%geom\n  MaxIter 500\nend" in two
    td = {**default_config()["stages"]["tddft"]["params"], "functional": "CAM-B3LYP", "basis": "def2-TZVP",
          "aux_basis": "def2/J", "grid": "DefGrid3", "stability": True, "nroots": 30, "nto": True, "nto_states": "1,2,3",
          "large_from_n": 3, "basis_large": "def2-SVP", "nroots_large": 50}
    small, large = inputs.orca_tddft_input(td, n_units=2), inputs.orca_tddft_input(td, n_units=4)
    assert small.startswith("! CAM-B3LYP def2-TZVP def2/J RIJCOSX TightSCF DefGrid3")
    assert "STABPerform true" in small and "nroots 30" in small and "DoNTO true" in small and "NTOStates 1,2,3" in small
    assert "def2-SVP" in large and "nroots 50" in large
    stdda = inputs.orca_tddft_input({**td, "orca_mode": "sTDDFT", "ethresh": 7.0}, n_units=2)
    assert "Mode sTDDFT" in stdda and "EThresh 7" in stdda and "nroots" not in stdda


def test_stda_both_runs_tda_and_rpa():
    prm = {**default_config()["stages"]["stda"]["params"], "method": "both"}
    script = inputs.stda_stage_script(prm, 0)
    assert "mv tda.dat tda_stda.dat" in script and "-xtb -e 7 -rpa > stda_rpa.out" in script and "tda_rpa.dat" in script


XTB_OUT_OK = """
 * xtb version 6.6.1 (8d0f1dd)
   *** GEOMETRY OPTIMIZATION CONVERGED AFTER 42 ITERATIONS ***
          | TOTAL ENERGY              -32.811490590461 Eh   |
          | GRADIENT NORM               0.000412345678 Eh/α |
          | HOMO-LUMO GAP               3.123456789012 eV   |
 total:
 * wall-time:     0 d,  0 h,  0 min,  1.500 sec
"""

XYZ = "3\nagua\nO 0.0 0.0 0.0\nH 0.96 0.0 0.0\nH -0.24 0.93 0.0\n"
XYZ_BROKEN = "3\nagua\nO 0.0 0.0 0.0\nH 0.96 0.0 0.0\nH -2.4 3.0 0.0\n"


def _xtb_folder(tmp_path, out=XTB_OUT_OK, opt=XYZ, hessian=None):
    (tmp_path / "00_ff").mkdir()
    (tmp_path / "00_ff" / "geom.xyz").write_text(XYZ)
    folder = tmp_path / "01_xtb"
    folder.mkdir()
    (folder / "xtb.out").write_text(out)
    (folder / "xtb_1.out").write_text(out)
    (folder / "xtbopt.xyz").write_text(opt)
    (folder / ".polycalc_attempts").write_text("1\n")
    if hessian:
        (folder / ".polycalc_hessian").write_text(hessian)
    return folder


@pytest.mark.rdkit
def test_gate_c_passes_and_records_gradient_cycles_time(tmp_path):
    gate = gates.gate_xtb(_xtb_folder(tmp_path), {}, {"hl_gap_eV": 3.12})
    assert gate["passed"], gate
    c = gate["checks"]
    assert c["cycles"] == 42 and c["final_gradient_Eh_bohr"] == pytest.approx(0.000412345678) and c["walltime_s"] == 3.0
    assert c["connectivity_preserved"] is True and c["formula_preserved"] is True


@pytest.mark.rdkit
def test_gate_c_fails_without_convergence_broken_bond_or_imaginary(tmp_path):
    bad = XTB_OUT_OK.replace("*** GEOMETRY OPTIMIZATION CONVERGED AFTER 42 ITERATIONS ***", "FAILED TO CONVERGE GEOMETRY OPTIMIZATION")
    folder = _xtb_folder(tmp_path, out=bad, opt=XYZ_BROKEN, hessian="imaginary")
    (folder / "NOT_CONVERGED").write_text("")
    gate = gates.gate_xtb(folder, {}, {"hl_gap_eV": -0.1})
    text = " ".join(gate["failures"])
    assert not gate["passed"]
    assert "convergência" in text and "gap" in text and "conectividade" in text and "imaginária" in text


ORCA_TD = """
|  1> ! CAM-B3LYP def2-TZVP def2/J RIJCOSX TightSCF
 Total Charge           Charge          ....    {charge}
 Multiplicity           Mult            ....    1
                  ORBITAL ENERGIES
                  ----------------

  NO   OCC          E(Eh)            E(eV)
   0   2.0000     -10.000000      -272.1139
   1   2.0000      -0.250000        -6.8028
   2   0.0000      -0.050000        -1.3606
   3   0.0000       0.010000         0.2721

 Stability Analysis indicates a stable solution
                                     ****ORCA TERMINATED NORMALLY****
TOTAL RUN TIME: 0 days 0 hours 6 minutes 30 seconds 100 msec
"""


def test_gate_tddft_checks_charge_gap_and_highest_root(tmp_path):
    folder = tmp_path / "05_tddft"
    folder.mkdir()
    (folder / "tddft.out").write_text(ORCA_TD.format(charge=0))
    states = [{"energy_eV": 2.0}, {"energy_eV": 3.6}]
    ok = gates.gate_tddft(folder, states)
    assert ok["passed"], ok
    assert ok["checks"]["ks_gap_Eh"] == pytest.approx(0.2) and ok["checks"]["scf_stable"] is True
    assert ok["checks"]["walltime_s"] == pytest.approx(390.1) and ok["checks"]["highest_root_eV"] == 3.6
    (folder / "tddft.out").write_text(ORCA_TD.format(charge=1).replace("-0.050000", "-0.150000"))
    bad = gates.gate_tddft(folder, [{"energy_eV": 2.0}, {"energy_eV": 3.0}])
    text = " ".join(bad["failures"])
    assert "carga 1" in text and "0,1 Eh" in text and "mais raízes" in text


def test_gate_dft_needs_converged_optimization(tmp_path):
    folder = tmp_path / "04_dft"
    folder.mkdir()
    text = ORCA_TD.format(charge=0).replace("CAM-B3LYP def2-TZVP def2/J RIJCOSX TightSCF", "B97-3c Opt Freq")
    (folder / "dft.out").write_text(text + "\nVIBRATIONAL FREQUENCIES\n  6:   -45.2 cm**-1 ***imaginary mode***\n")
    gate = gates.gate_dft(folder)
    assert not gate["passed"] and gate["checks"]["imaginary_modes"] == 1
    assert any("OPTIMIZATION HAS CONVERGED" in f for f in gate["failures"])
    json.dumps(gate)  # vai para gate_D.json


def test_scan_input_and_profile(tmp_path):
    from polycalc.parsers.scan import parse_xtb_scan

    assert inputs.scan_input([0, 1, 2, 3], {"steps": 19}) == (
        "$constrain\n   force constant=0.5\n   dihedral: 1,2,3,4,0.0\n$scan\n   1: 0.0,180.0,19\n$end\n")
    script = inputs.scan_stage_script({**default_config()["stages"]["scan"]["params"]})
    assert "--input scan.inp" in script and ".not_applicable" in script
    import math

    frames = []
    for k, ang in enumerate((0, 60, 120, 180)):  # mínimo em 180° (anti)
        rad = math.radians(ang)
        e = -10.0 - 0.001 * k
        frames.append(f"4\n energy: {e:.6f} gnorm: 0.0001 xtb: 6.6.1\nC 0 1 0\nC 0 0 0\nC 1.5 0 0\nC 1.5 {math.cos(rad):.6f} {math.sin(rad):.6f}\n")
    (tmp_path / "xtbscan.log").write_text("".join(frames))
    (tmp_path / "dihedral.json").write_text(json.dumps({"atoms": [0, 1, 2, 3], "bond_type": "tiofeno|tiofeno"}))
    r = parse_xtb_scan(tmp_path)
    assert not r.errors and r.metadata["preferred"] == "anti" and r.get("scan_min_dihedral_deg") == 180.0
    assert r.get("scan_syn_minus_anti_kcal_mol") > 0 and r.metadata["bond_type"] == "tiofeno|tiofeno"


def test_profile_modules_and_env_exports_in_submit_script():
    profile = {"ntasks": 16, "mem": "96gb", "modules": "orca-6.1.1",
               "env_exports": "XTB4STDAHOME=$HOME/xtb4stda\nLD_LIBRARY_PATH=$HOME/local/lib:${LD_LIBRARY_PATH}"}
    script = inputs.submit_script("pbs", "PIPE-X", profile)
    assert script.index(". /etc/profile") < script.index("module load orca-6.1.1")
    assert 'export XTB4STDAHOME="$HOME/xtb4stda"' in script and 'LD_LIBRARY_PATH="$HOME/local/lib:${LD_LIBRARY_PATH}"' in script
    assert "/etc/profile" not in inputs.submit_script("pbs", "PIPE-X", {"ntasks": 4})
    for bad in ("X=$(rm -rf ~)", "X=a b", 'X="a"', "X=a;rm", "1X=a", "X=`id`"):
        with pytest.raises(ValueError):
            inputs.parse_env_exports(bad)


def test_orca_runs_in_node_scratch_when_configured():
    prm = {**default_config()["stages"]["dft"]["params"], "functional": "B97-3c", "task": "Opt"}
    script = inputs.orca_stage_script("dft", prm)
    assert 'if [ -n "${POLYCALC_SCRATCH:-}" ]' in script and 'cd "$w" && "$ORCA" dft.inp > dft.out' in script
    assert '"$w"/*.gbw' in script and 'rm -rf "$w"' in script and "grep -q 'ORCA TERMINATED NORMALLY' dft.out" in script


def test_stda_and_rpa_have_distinct_protocols():
    from polycalc.services.analysis import short_label
    from polycalc.services.calculations import protocol_signature

    meta = {"stda_version": "1.6.2", "spectral_range_eV": 7.0, "ax_DF": 0.5}
    tda = protocol_signature("stda", {}, meta, {"geometry": "xtb", "method": "stda"})
    rpa = protocol_signature("stda", {}, meta, {"geometry": "xtb", "method": "rpa"})
    assert tda != rpa and short_label("stda", tda, "xtb") == "sTDA · xtb" and short_label("stda", rpa, "xtb") == "sTD-DFT-xTB · xtb"


def test_xtb_convergence_message_in_cycles_or_iterations():
    from polycalc.parsers.xtb import extract_run_metadata

    for word in ("ITERATIONS", "CYCLES"):
        meta = extract_run_metadata(f"   *** GEOMETRY OPTIMIZATION CONVERGED AFTER 162 {word} ***\n finished run on x")
        assert meta["optimization_converged"] is True and meta["optimization_iterations"] == 162
