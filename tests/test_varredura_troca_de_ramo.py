"""Varredura relaxada com troca de ramo (pedido 0820, parte B).

Tertiofeno genérico com coordenadas do RDKit; os quadros do ``xtbscan.log`` são montados aqui girando o diedro
varrido (e, nos pontos que devem trocar de ramo, a outra torção do esqueleto). Energias inventadas; nenhum programa de
química roda.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np
import pytest
from rdkit import Chem
from rdkit.Chem import AllChem

from polycalc.chem import scan_branch as SB
from polycalc.chem import torsions as T
from polycalc.cli import main as cli_main
from polycalc.parsers.scan import HARTREE_TO_KCAL, parse_xtb_scan

TERTIOFENO = "c1ccc(s1)-c1ccc(s1)-c1cccs1"
ANGULOS = (20.0, 50.0, 80.0, 110.0, 140.0, 170.0)
ENERGIAS = (-20.0030, -20.0040, -20.0050, -20.0045, -20.0035, -20.0020)  # Eh, inventadas
R_KCAL = 8.314462618 / 4184.0  # J/(mol·K) → kcal/(mol·K), escrito à parte da constante do módulo


def _geometry() -> T.Geometry:
    mol = Chem.AddHs(Chem.MolFromSmiles(TERTIOFENO))
    assert AllChem.EmbedMolecule(mol, randomSeed=11) == 0
    conf = mol.GetConformer()
    rows = [f"{a.GetSymbol()} {conf.GetAtomPosition(i).x:.6f} {conf.GetAtomPosition(i).y:.6f} "
            f"{conf.GetAtomPosition(i).z:.6f}" for i, a in enumerate(mol.GetAtoms())]
    return T.read_xyz(("\n".join([str(mol.GetNumAtoms()), "sintetica", *rows]) + "\n").encode())


def _setup(other_ref: float = 150.0):
    """Referência com o diedro varrido em 150° e a outra torção do esqueleto em ``other_ref``."""
    geo = _geometry()
    scanned, other = [tuple(t["atomos"]) for t in T.inter_ring_torsions(geo) if t["parte"] == "esqueleto"]
    coords, _ = T.rotate_dihedrals(geo, [T.Request(scanned, 150.0), T.Request(other, other_ref)])
    ref = T.read_xyz(T.write_xyz(geo.symbols, coords, "referencia").encode())
    return ref, scanned, other


def _frame(ref: T.Geometry, requests: list[T.Request], energy: float) -> str:
    coords, _ = T.rotate_dihedrals(ref, requests)
    rows = [f"{s} {x:.8f} {y:.8f} {z:.8f}" for s, (x, y, z) in zip(ref.symbols, coords)]
    return "\n".join([str(len(rows)), f" energy: {energy:.10f} gnorm: 0.0001 xtb: 6.6.1", *rows]) + "\n"


def _scan_folder(folder: Path, other_at: dict[int, float] | None = None, *, other_ref: float = 150.0,
                 reference: bool = True, sign: float = 1.0) -> tuple[Path, T.Geometry, tuple, tuple]:
    """Pasta da etapa como a do pacote: xtbscan.log, dihedral.json e dimero.xyz. ``other_at``: ponto (1…) → ângulo
    da outra torção nesse quadro."""
    ref, scanned, other = _setup(other_ref)
    frames = []
    for k, (ang, e) in enumerate(zip(ANGULOS, ENERGIAS), start=1):
        reqs = [T.Request(scanned, sign * ang)]
        if other_at and k in other_at:
            reqs.append(T.Request(other, other_at[k]))
        frames.append(_frame(ref, reqs, e))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "xtbscan.log").write_text("".join(frames))
    (folder / "dihedral.json").write_text(json.dumps({"atoms": list(scanned), "bond_type": "exemplo|exemplo"}))
    if reference:
        (folder / "dimero.xyz").write_text(T.write_xyz(ref.symbols, ref.coords, "dimero"))
    return folder, ref, scanned, other


def _expected_mean(points: list[int] | None = None) -> float:
    pts = points or list(range(len(ANGULOS)))
    e_min = min(ENERGIAS)
    w = [math.exp(-(ENERGIAS[i] - e_min) * HARTREE_TO_KCAL / (R_KCAL * 298.15)) for i in pts]
    return sum(wi * ANGULOS[i] for wi, i in zip(w, pts)) / sum(w)


# --------------------------------------------------------------------------- funções puras

def test_side_of_plane_band():
    assert SB.side_of_plane(30.0, 5.0) == 1 and SB.side_of_plane(-30.0, 5.0) == -1
    assert SB.side_of_plane(4.0, 5.0) == 0 and SB.side_of_plane(-177.0, 5.0) == 0 and SB.side_of_plane(176.0, 5.0) == 0
    assert SB.side_of_plane(174.0, 5.0) == 1


def test_boltzmann_mean_weights():
    rt = R_KCAL * 300.0
    # ΔE = RT·ln 2: o segundo ponto pesa metade do primeiro.
    assert SB.boltzmann_mean([10.0, 40.0], [0.0, rt * math.log(2.0)], 300.0) == pytest.approx(20.0, abs=1e-9)
    assert SB.boltzmann_mean([10.0, 40.0], [5.0, 5.0], 300.0) == pytest.approx(25.0, abs=1e-12)
    with pytest.raises(ValueError):
        SB.boltzmann_mean([1.0], [0.0], 0.0)
    with pytest.raises(ValueError):
        SB.boltzmann_mean([], [], 300.0)


def _pt(k: float, phi: float | None, switched: bool | None = False) -> dict:
    return {"ponto": k, "abs_dihedral_deg": 10.0 + 30.0 * (k - 1), "rel_kcal_mol": 0.0, "troca_de_ramo": switched,
            "torcoes": [{"atomos": [0, 1, 2, 3], "phi_graus": phi}]}


def test_thermal_average_labels():
    one = [_pt(1, 150.0), _pt(2, 140.0)]
    assert SB.thermal_average(one, 300.0)["valor"] == pytest.approx(25.0)
    assert SB.thermal_average(one, 300.0)["rotulo"] == SB.ONE_BRANCH
    assert "fora_do_ramo_da_partida" not in SB.thermal_average(one, 300.0)
    mixed = SB.thermal_average([one[0], _pt(2, -140.0, True)], 300.0)
    assert mixed["valor"] is None and mixed["rotulo"] == SB.MIXED and mixed["pontos_fora_do_ramo"] == [2]
    assert mixed["pontos_em_conflito"] == [1, 2]
    unchecked = SB.thermal_average([one[0], _pt(2, None, None)], 300.0)
    assert unchecked["valor"] is None and unchecked["rotulo"] == SB.UNCHECKED
    assert unchecked["pontos_sem_conferencia"] == [2]
    # Um ponto em conflito vale mais que outro sem medida: o rótulo é "misturados", não "não conferido".
    assert SB.thermal_average([*one, _pt(3, -140.0, True), _pt(4, None, None)], 300.0)["rotulo"] == SB.MIXED
    holes = SB.thermal_average(one, 300.0, unreadable=[3])
    assert holes["rotulo"] == SB.UNCHECKED and holes["valor"] is None and holes["pontos_ilegiveis"] == [3]


def test_all_points_together_away_from_the_start_is_one_branch():
    """A partida (geometria do campo de força) num ramo e todos os pontos no outro: um ramo só, com a marca."""
    away = [_pt(1, -150.0, True), _pt(2, -140.0, True), _pt(3, 3.0, False)]  # 3°: dentro da faixa plana, sem lado
    avg = SB.thermal_average(away, 300.0)
    assert avg["rotulo"] == SB.ONE_BRANCH and avg["valor"] == pytest.approx(40.0)
    assert avg["fora_do_ramo_da_partida"] == [1, 2]


def test_mixed_pairs_borders():
    check = SB.BranchCheck(threshold_deg=30.0, sign_band_deg=5.0)
    assert SB.mixed_pairs([_pt(1, 150.0), _pt(2, 120.0)], check) == []           # Δ = 30°: no limite, não passa
    assert SB.mixed_pairs([_pt(1, 150.0), _pt(2, 119.0)], check) == [1, 2]       # Δ = 31°
    assert SB.mixed_pairs([_pt(1, 5.0), _pt(2, -30.0)], SB.BranchCheck()) == []  # 5°: na borda da faixa plana
    assert SB.mixed_pairs([_pt(1, 5.5), _pt(2, -30.0)], SB.BranchCheck()) == [1, 2]
    assert SB.mixed_pairs([_pt(1, -179.0), _pt(2, 179.0)], SB.BranchCheck(threshold_deg=5.0)) == []  # Δ = 2°


def test_point_report_a_seen_switch_beats_a_missing_measure():
    ref, scanned, other = _setup()
    flipped, _ = T.rotate_dihedrals(ref, [T.Request(other, -150.0)])
    broken = (other[0], other[0], other[2], other[3])  # átomos repetidos: sem medida
    report = SB.point_report(ref.coords, flipped, [other, broken], SB.BranchCheck())
    assert report["troca_de_ramo"] is True
    assert report["torcoes"][0]["troca_de_sinal"] is True and report["torcoes"][1]["phi_graus"] is None
    same = SB.point_report(ref.coords, ref.coords, [other, broken], SB.BranchCheck())
    assert same["troca_de_ramo"] is None
    assert SB.point_report(ref.coords, ref.coords, [other], SB.BranchCheck(threshold_deg=1.0))["troca_de_ramo"] is False
    moved, _ = T.rotate_dihedrals(ref, [T.Request(other, 170.0)])  # mesmo lado, Δ ≈ 20°
    delta = abs(SB.point_report(ref.coords, moved, [other], SB.BranchCheck())["torcoes"][0]["delta_graus"])
    assert delta == pytest.approx(20.0, abs=1e-4)
    assert SB.point_report(ref.coords, moved, [other], SB.BranchCheck(threshold_deg=delta))["troca_de_ramo"] is False
    assert SB.point_report(ref.coords, moved, [other], SB.BranchCheck(threshold_deg=19.0))["troca_de_ramo"] is True


def test_restraint_input_is_one_based():
    assert SB.restraint_input([0, 1, 2, 3], -42.25, 0.5) == (
        "$constrain\n   force constant=0.5\n   dihedral: 1,2,3,4,-42.2\n$end\n")


# --------------------------------------------------------------------------- leitura da varredura

def test_one_branch_gives_the_thermal_average(tmp_path):
    folder, ref, scanned, other = _scan_folder(tmp_path / "scan")
    r = parse_xtb_scan(folder)
    assert not r.errors
    assert not [w for w in r.warnings if "ramo" in w]
    branch = r.metadata["branch_check"]
    assert branch["conferido"] and branch["pontos_com_troca"] == []
    assert branch["sha256"] == T.sha256_bytes((folder / "dimero.xyz").read_bytes())
    assert branch["torcoes"] == ["-".join(str(i + 1) for i in other)]
    avg = r.metadata["thermal_average"]
    assert avg["rotulo"] == SB.ONE_BRANCH and avg["temperatura_K"] == 298.15
    assert avg["valor"] == pytest.approx(_expected_mean(), abs=1e-6)
    assert r.get("scan_boltzmann_mean_abs_dihedral_deg") == pytest.approx(_expected_mean(), abs=1e-6)
    for p in r.metadata["profile"]:
        (row,) = p["torcoes"]
        assert row["atomos"] == list(other) and row["phi_ref_graus"] == pytest.approx(150.0, abs=1e-6)
        assert abs(row["delta_graus"]) < 1e-6 and p["troca_de_ramo"] is False


def test_branch_warning_with_one_point_is_singular(tmp_path):
    folder, *_ = _scan_folder(tmp_path / "scan", {3: -150.0})
    (warning,) = [w for w in parse_xtb_scan(folder).warnings if "Troca de ramo" in w]
    assert "no ponto 3 (diedro de 80°), outra torção" in warning and "nos pontos" not in warning
    assert "Refaça esse ponto partindo" in warning and "esses pontos" not in warning


def test_sign_flip_is_a_branch_switch_and_blocks_the_average(tmp_path):
    folder, *_ = _scan_folder(tmp_path / "scan", {3: -150.0, 4: -140.0})
    r = parse_xtb_scan(folder)
    assert not r.errors
    assert r.metadata["branch_check"]["pontos_com_troca"] == [3, 4]
    (warning,) = [w for w in r.warnings if "Troca de ramo" in w]
    assert "nos pontos 3 (diedro de 80°) e 4 (diedro de 110°), outra torção" in warning
    assert "a média térmica não é dada" in warning and "partida-da-referencia" in warning
    avg = r.metadata["thermal_average"]
    assert avg["rotulo"] == SB.MIXED and avg["valor"] is None and avg["pontos_fora_do_ramo"] == [3, 4]
    assert avg["pontos_em_conflito"] == [1, 2, 3, 4, 5, 6]
    assert "scan_boltzmann_mean_abs_dihedral_deg" not in [p.key for p in r.properties]  # nem como valor vazio
    flipped = {p["ponto"]: p for p in r.metadata["profile"]}
    assert flipped[3]["torcoes"][0]["troca_de_sinal"] is True and flipped[3]["torcoes"][0]["alem_do_limiar"] is False
    assert flipped[1]["troca_de_ramo"] is False


def test_whole_scan_away_from_the_start_gives_the_average_with_the_mark(tmp_path):
    """O xtb vira a outra torção já no 1º ponto e ela fica lá até o fim: os pontos concordam entre si."""
    folder, *_ = _scan_folder(tmp_path / "scan", {k: -150.0 for k in range(1, 7)})
    r = parse_xtb_scan(folder)
    avg = r.metadata["thermal_average"]
    assert avg["rotulo"] == SB.ONE_BRANCH and avg["fora_do_ramo_da_partida"] == [1, 2, 3, 4, 5, 6]
    assert r.get("scan_boltzmann_mean_abs_dihedral_deg") == pytest.approx(_expected_mean(), abs=1e-6)
    (warning,) = [w for w in r.warnings if "Troca de ramo" in w]
    assert "não se contradizem entre si" in warning and "mistura" not in warning
    assert "Se quiser conferir, refaça esses pontos" in warning
    assert "nos pontos 1 (diedro de 20°), 2 (diedro de 50°)" in warning and "e 6 (diedro de 170°)," in warning


def test_unreadable_point_leaves_a_hole_and_no_average(tmp_path):
    folder, *_ = _scan_folder(tmp_path / "scan")
    log = folder / "xtbscan.log"
    log.write_text(log.read_text().replace(f"energy: {ENERGIAS[1]:.10f}", "energy: ilegivel", 1))
    r = parse_xtb_scan(folder)
    assert not r.errors
    avg = r.metadata["thermal_average"]
    assert avg["rotulo"] == SB.UNCHECKED and avg["pontos_ilegiveis"] == [2] and avg["valor"] is None
    assert any("Varredura com 1 ponto sem energia ou sem diedro (2)" in w for w in r.warnings)


def test_switched_points_with_a_hole_say_why_there_is_no_average(tmp_path):
    folder, *_ = _scan_folder(tmp_path / "scan", {k: -150.0 for k in range(1, 7)})
    log = folder / "xtbscan.log"
    log.write_text(log.read_text().replace(f"energy: {ENERGIAS[1]:.10f}", "energy: ilegivel", 1))
    r = parse_xtb_scan(folder)
    assert r.metadata["thermal_average"]["rotulo"] == SB.UNCHECKED
    (warning,) = [w for w in r.warnings if "Troca de ramo" in w]
    assert "A média térmica não é dada (há pontos sem conferência)." in warning and "mistura" not in warning


def test_points_apart_within_the_limit_are_mixed_and_say_so(tmp_path):
    """Limite de 30°: cada ponto anda 25° em relação à partida (sem troca), mas 3 e 4 ficam a 50° um do outro."""
    folder, *_ = _scan_folder(tmp_path / "scan", {3: 115.0, 4: 65.0}, other_ref=90.0)
    r = parse_xtb_scan(folder, branch_threshold_deg=30.0)
    assert r.metadata["branch_check"]["pontos_com_troca"] == []
    avg = r.metadata["thermal_average"]
    assert avg["rotulo"] == SB.MIXED and avg["pontos_em_conflito"] == [3, 4] and avg["valor"] is None
    assert "scan_boltzmann_mean_abs_dihedral_deg" not in [p.key for p in r.properties]
    (warning,) = [w for w in r.warnings if "ramos diferentes entre si" in w]
    assert "nos pontos 3 (diedro de 80°) e 4 (diedro de 110°), outra torção" in warning
    assert "muda de lado do plano de um ponto para outro ou difere em mais de 30° entre eles, embora" in warning
    assert "se contradizem" in warning
    assert "a média térmica não é dada" in warning and "--pontos" in warning
    assert not [w for w in r.warnings if "Troca de ramo" in w]


def test_start_on_the_plane_with_points_on_both_sides_is_mixed_and_says_so(tmp_path):
    """Partida a 2° (dentro da faixa plana, sem lado): nenhum ponto troca, mas 2 e 5 ficam em lados opostos."""
    folder, *_ = _scan_folder(tmp_path / "scan", {2: 30.0, 5: -30.0}, other_ref=2.0)
    r = parse_xtb_scan(folder)
    assert r.metadata["branch_check"]["pontos_com_troca"] == []
    avg = r.metadata["thermal_average"]
    assert avg["rotulo"] == SB.MIXED and avg["pontos_em_conflito"] == [2, 5]
    (warning,) = [w for w in r.warnings if "ramos diferentes entre si" in w]
    assert "nos pontos 2 (diedro de 50°) e 5 (diedro de 140°)" in warning and "entre eles" not in warning


def test_warning_lists_at_most_eight_points():
    from polycalc.parsers.scan import _points_text

    pts = [{"ponto": k, "dihedral_deg": 10.0 * k} for k in range(1, 10)]
    text = _points_text(pts)
    assert text.startswith("nos pontos 1 (diedro de 10°), ") and text.endswith("e 8 (diedro de 80°), além de outro ponto")
    more = [{"ponto": k, "dihedral_deg": 10.0} for k in range(1, 12)]
    assert _points_text(more).endswith("e 8 (diedro de 10°), além de outros 3 pontos")
    from polycalc.parsers.scan import _more_text

    assert (_more_text(0), _more_text(1), _more_text(2)) == ("", ", além de outro ponto", ", além de outros 2 pontos")
    from polycalc.parsers.scan import _numbers_text

    assert _numbers_text([2]) == "2" and _numbers_text([2, 3, 5]) == "2, 3 e 5"
    assert _numbers_text(list(range(1, 10))) == "1, 2, 3, 4, 5, 6, 7 e 8, além de outro ponto"
    assert _points_text(pts[:8]).endswith("e 8 (diedro de 80°)")


def test_threshold_counts_a_large_move_on_the_same_side(tmp_path):
    folder, *_ = _scan_folder(tmp_path / "scan", {5: 110.0})  # 150° → 110°: mesmo lado, Δ = −40°
    assert parse_xtb_scan(folder).metadata["thermal_average"]["rotulo"] == SB.ONE_BRANCH  # limiar desligado
    r = parse_xtb_scan(folder, branch_threshold_deg=30.0)
    assert r.metadata["branch_check"]["pontos_com_troca"] == [5]
    row = next(p for p in r.metadata["profile"] if p["ponto"] == 5)["torcoes"][0]
    assert row["delta_graus"] == pytest.approx(-40.0, abs=1e-6)
    assert row["alem_do_limiar"] is True and row["troca_de_sinal"] is False
    assert any("ou andou mais de 30°" in w for w in r.warnings)
    assert parse_xtb_scan(folder, branch_threshold_deg=45.0).metadata["branch_check"]["pontos_com_troca"] == []


def test_near_plane_is_not_a_sign_flip(tmp_path):
    folder, *_ = _scan_folder(tmp_path / "scan", {2: -178.0}, other_ref=178.0)  # o mesmo anti plano
    r = parse_xtb_scan(folder)
    assert r.metadata["branch_check"]["pontos_com_troca"] == []
    assert r.metadata["thermal_average"]["rotulo"] == SB.ONE_BRANCH
    # Com a faixa plana zerada, 178° e −178° ficam em lados opostos.
    assert parse_xtb_scan(folder, branch_sign_band_deg=0.0).metadata["branch_check"]["pontos_com_troca"] == [2]


def test_without_reference_the_branch_is_unchecked(tmp_path):
    folder, *_ = _scan_folder(tmp_path / "scan", reference=False)
    r = parse_xtb_scan(folder)
    assert not r.errors and r.get("scan_min_dihedral_deg") == pytest.approx(80.0, abs=1e-6)
    assert any("Sem a geometria de partida da varredura (dimero.xyz: não encontrada)" in w for w in r.warnings)
    assert r.metadata["branch_check"]["conferido"] is False
    avg = r.metadata["thermal_average"]
    assert avg["rotulo"] == SB.UNCHECKED and avg["valor"] is None
    assert avg["pontos_sem_conferencia"] == [1, 2, 3, 4, 5, 6]
    assert r.get("scan_boltzmann_mean_abs_dihedral_deg") is None


def test_frame_with_other_atom_count_is_unchecked(tmp_path):
    folder, ref, *_ = _scan_folder(tmp_path / "scan")
    (folder / "dimero.xyz").write_text(T.write_xyz(ref.symbols[:-1], ref.coords[:-1], "sem um H"))
    r = parse_xtb_scan(folder)
    assert r.metadata["branch_check"]["conferido"] is True
    assert r.metadata["thermal_average"]["rotulo"] == SB.UNCHECKED
    assert all(p["troca_de_ramo"] is None for p in r.metadata["profile"])


def test_pipeline_passes_the_stage_parameters(tmp_path):
    from polycalc.pipeline.service import _parse_stage

    folder, *_ = _scan_folder(tmp_path / "scan", {5: 110.0})
    parsed, roles, _ = _parse_stage("scan", folder, params={"branch_switch_deg": 30.0, "branch_sign_band_deg": 5.0,
                                                            "boltzmann_T_K": 400.0})
    assert parsed.metadata["branch_check"]["pontos_com_troca"] == [5] and "scan_log" in roles
    parsed, _, _ = _parse_stage("scan", tmp_path / "scan", params={"boltzmann_T_K": 400.0})
    assert parsed.metadata["thermal_average"]["temperatura_K"] == 400.0
    old, _, _ = _parse_stage("scan", folder, params={"branch_switch_deg": ""})  # pacote de antes do parâmetro
    assert old.metadata["branch_check"]["limiar_graus"] == 0.0
    assert old.metadata["thermal_average"]["temperatura_K"] == 298.15


def test_schema_refuses_bad_reading_parameters():
    from polycalc.pipeline.schema import default_config, validate_config

    cfg = default_config()
    cfg["stages"]["scan"]["enabled"] = True
    cfg["stages"]["ff"]["enabled"] = True
    for key, bad in (("branch_switch_deg", "trinta"), ("branch_switch_deg", 200), ("branch_sign_band_deg", -1),
                     ("boltzmann_T_K", 0), ("boltzmann_T_K", True), ("boltzmann_T_K", float("nan"))):
        cfg["stages"]["scan"]["params"] = {**default_config()["stages"]["scan"]["params"], key: bad}
        _, errors, _ = validate_config(cfg)
        assert any("Varredura torsional" in e and "precisa ser um número" in e for e in errors), (key, bad)
    cfg["stages"]["scan"]["params"] = {**default_config()["stages"]["scan"]["params"], "branch_switch_deg": 30}
    _, errors, _ = validate_config(cfg)
    assert not [e for e in errors if "precisa ser um número" in e]


# --------------------------------------------------------------------------- segunda partida (CLI)

def _partida(folder: Path, out: Path, *extra: str) -> int:
    return cli_main(["estudo", "partida-da-referencia", str(folder), "--saida", str(out), *extra])


def test_cli_writes_a_reference_start_for_each_switched_point(tmp_path, capsys):
    folder, ref, scanned, other = _scan_folder(tmp_path / "scan", {3: -150.0, 4: -140.0})
    out = tmp_path / "refazer"
    assert _partida(folder, out, "--json") == 0, capsys.readouterr().err
    data = json.loads(capsys.readouterr().out)
    assert data["pontos_com_troca"] == [3, 4] and [p["ponto"] for p in data["pontos"]] == [3, 4]
    assert sorted(p.name for p in out.iterdir()) == ["ponto_003", "ponto_004"]
    for k, ang in ((3, 80.0), (4, 110.0)):
        sub = out / f"ponto_{k:03d}"
        start = T.read_xyz((sub / "partida.xyz").read_bytes())
        target = T.measure(start.coords, scanned)
        assert abs(target) == pytest.approx(ang, abs=1e-4)
        # A outra torção fica a da referência (partida do ramo dela), não a do ponto que trocou.
        assert T.measure(start.coords, other) == pytest.approx(150.0, abs=1e-4)
        a, b, c, d = (i + 1 for i in scanned)
        inp = (sub / "restricao.inp").read_text()
        assert f"dihedral: {a},{b},{c},{d},{target:.1f}\n" in inp and "force constant=0.5" in inp
        assert "$scan" not in inp
        origin = json.loads((sub / "origem.json").read_text())
        assert origin["ponto"] == k and origin["motivo"] == "troca de ramo"
        assert origin["referencia"]["sha256"] == T.sha256_bytes((folder / "dimero.xyz").read_bytes())
        assert origin["diedro_varrido"] == [a, b, c, d]
        assert origin["partida"]["sha256"] == T.sha256_bytes((sub / "partida.xyz").read_bytes())
        assert origin["outras_torcoes_no_ponto"][0]["atomos"] == [i + 1 for i in other]
        assert origin["outras_torcoes_no_ponto"][0]["troca_de_sinal"] is True
    assert not any("varredura" in str(p) for p in out.rglob("*") if p.is_symlink())


def test_cli_chosen_points_and_nothing_to_redo(tmp_path, capsys):
    folder, *_ = _scan_folder(tmp_path / "scan")
    out = tmp_path / "refazer"
    assert _partida(folder, out) == 0
    assert "Nenhum ponto a refazer: nada gravado" in capsys.readouterr().out and not out.exists()
    assert _partida(folder, out, "--pontos", "6", "1", "--constante-forca", "1.5", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert [(p["ponto"], p["motivo"]) for p in data["pontos"]] == [(1, "escolhido"), (6, "escolhido")]
    assert "force constant=1.5" in (out / "ponto_006" / "restricao.inp").read_text()
    assert _partida(folder, out, "--pontos", "1") == 1  # já existe
    assert "use --sobrescrever" in capsys.readouterr().err
    assert _partida(folder, out, "--pontos", "1", "--sobrescrever") == 0


def test_cli_names_the_conflicting_points_and_asks_for_a_choice(tmp_path, capsys):
    folder, *_ = _scan_folder(tmp_path / "scan", {2: 30.0, 5: -30.0}, other_ref=2.0)
    out = tmp_path / "refazer"
    assert _partida(folder, out) == 0
    text = capsys.readouterr().out
    assert "trocaram de ramo: nenhum." in text
    assert "Em ramos diferentes entre si: 2 pontos (2, 5), sem troca em relação à partida." in text
    assert "Nada gravado: os pontos se contradizem" in text and "--pontos" in text
    assert "Nenhum ponto a refazer" not in text and not out.exists()
    assert _partida(folder, out, "--pontos", "5", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["pontos_em_conflito"] == [2, 5] and [p["ponto"] for p in data["pontos"]] == [5]
    # Com pontos trocados, a lista dos trocados já diz o que refazer: sem a linha do conflito.
    switched, *_ = _scan_folder(tmp_path / "scan2", {3: -150.0})
    assert _partida(switched, tmp_path / "refazer2") == 0
    text = capsys.readouterr().out
    assert "trocaram de ramo: 3." in text and "Em ramos diferentes" not in text


def test_cli_threshold_option_selects_points(tmp_path, capsys):
    folder, *_ = _scan_folder(tmp_path / "scan", {5: 110.0})
    assert _partida(folder, tmp_path / "a", "--json") == 0
    assert json.loads(capsys.readouterr().out)["pontos"] == []
    assert _partida(folder, tmp_path / "b", "--limite-ramo", "30", "--json") == 0
    assert [p["ponto"] for p in json.loads(capsys.readouterr().out)["pontos"]] == [5]


@pytest.mark.parametrize("extra, message", [
    (("--pontos", "7"), "não é ponto legível"),
    (("--pontos", "0"), "não é ponto legível"),
    (("--limite-ramo", "200"), "--limite-ramo precisa estar entre 0 e 180"),
    (("--faixa-plana", "nan"), "--faixa-plana precisa estar entre 0 e 90"),
    (("--constante-forca", "0"), "--constante-forca precisa ser um número positivo"),
])
def test_cli_refuses_bad_options(tmp_path, capsys, extra, message):
    folder, *_ = _scan_folder(tmp_path / "scan")
    assert _partida(folder, tmp_path / "out", *extra) == 1
    assert message in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_cli_refuses_missing_or_unsafe_inputs(tmp_path, capsys):
    folder, *_ = _scan_folder(tmp_path / "scan", reference=False)
    assert _partida(folder, tmp_path / "out") == 1
    assert "dimero.xyz" in capsys.readouterr().err
    folder, *_ = _scan_folder(tmp_path / "scan2")
    assert _partida(folder, folder, "--pontos", "1") == 1
    assert "não pode ser a própria pasta da varredura" in capsys.readouterr().err
    (folder / "dihedral.json").write_text(json.dumps({"atoms": [0, 1, 2, 999]}))
    assert _partida(folder, tmp_path / "out") == 1
    assert "o diedro varrido precisa de 4 átomos" in capsys.readouterr().err
    link = tmp_path / "scan3"
    link.mkdir()
    for name in ("dihedral.json", "dimero.xyz"):
        (link / name).write_bytes((tmp_path / "scan2" / name).read_bytes())
    try:
        (link / "xtbscan.log").symlink_to(tmp_path / "scan2" / "xtbscan.log")
    except OSError:
        pytest.skip("sem link simbólico neste sistema")
    assert _partida(link, tmp_path / "out") == 1
    assert "link simbólico" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
    folder_link = tmp_path / "scan4"
    folder_link.symlink_to(tmp_path / "scan2", target_is_directory=True)
    assert _partida(folder_link, tmp_path / "out") == 1
    assert "Pasta da varredura não encontrada (ou é um link simbólico)" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_cli_never_writes_through_a_link_and_refuses_before_writing(tmp_path, capsys):
    folder, *_ = _scan_folder(tmp_path / "scan")
    out = tmp_path / "refazer"
    assert _partida(folder, out, "--pontos", "2") == 0
    ref_sha = T.sha256_bytes((folder / "dimero.xyz").read_bytes())
    outside = tmp_path / "fora.txt"
    outside.write_text("fora")
    target = out / "ponto_002" / "partida.xyz"
    target.unlink()
    target.symlink_to(outside)
    # ponto 1 seria gravado antes do 2: a recusa vem antes de qualquer gravação
    assert _partida(folder, out, "--pontos", "1", "2", "--sobrescrever") == 1
    assert "ponto_002/partida.xyz não pode ser um link simbólico" in capsys.readouterr().err
    assert outside.read_text() == "fora" and not (out / "ponto_001").exists()
    target.unlink()
    os.link(folder / "dimero.xyz", target)  # link físico do bruto
    assert _partida(folder, out, "--pontos", "2", "--sobrescrever") == 1
    assert "cairia em cima do arquivo de entrada dimero.xyz" in capsys.readouterr().err
    assert T.sha256_bytes((folder / "dimero.xyz").read_bytes()) == ref_sha
    target.unlink()
    os.link(outside, target)  # link físico de um arquivo qualquer: o PolyCalc troca o arquivo, não escreve nele
    assert _partida(folder, out, "--pontos", "2", "--sobrescrever") == 0
    assert outside.read_text() == "fora" and target.read_text().startswith(str(len(_setup()[0].symbols)))
    assert not list((out / "ponto_002").glob(".*.tmp"))


def test_cli_refuses_a_deeply_nested_dihedral_json(tmp_path, capsys):
    folder, *_ = _scan_folder(tmp_path / "scan")
    (folder / "dihedral.json").write_text("[" * 200000)
    assert _partida(folder, tmp_path / "out") == 1
    assert "dihedral.json ilegível: não é um JSON" in capsys.readouterr().err


def test_cli_force_constant_comes_from_the_scan_input(tmp_path, capsys):
    folder, *_ = _scan_folder(tmp_path / "scan")
    assert _partida(folder, tmp_path / "a", "--pontos", "1", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["constante_forca"] == 0.5 and data["constante_forca_origem"].startswith("padrão")
    (folder / "scan.inp").write_text("$constrain\n   force constant=1.25\n   dihedral: 1,2,3,4,0.0\n$end\n")
    assert _partida(folder, tmp_path / "b", "--pontos", "1", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["constante_forca"] == 1.25 and data["constante_forca_origem"] == "scan.inp"
    assert "force constant=1.25" in (tmp_path / "b" / "ponto_001" / "restricao.inp").read_text()
    assert _partida(folder, tmp_path / "c", "--pontos", "1", "--constante-forca", "2", "--json") == 0
    assert json.loads(capsys.readouterr().out)["constante_forca_origem"] == "--constante-forca"


def test_reference_start_rotates_only_the_scanned_dihedral():
    ref, scanned, other = _setup()
    text, done = SB.reference_start(ref, scanned, -63.0, "t")
    start = T.read_xyz(text.encode())
    assert T.measure(start.coords, scanned) == pytest.approx(-63.0, abs=1e-4)
    assert T.measure(start.coords, other) == pytest.approx(T.measure(ref.coords, other), abs=1e-6)
    assert done[0]["antes_graus"] == pytest.approx(150.0, abs=1e-6)
    moved = np.linalg.norm(start.coords - ref.coords, axis=1) > 1e-6
    assert moved.sum() + 1 == done[0]["atomos_movidos"]  # o 3º átomo do diedro gira no próprio eixo


def test_cli_keeps_the_sign_of_the_scanned_dihedral(tmp_path, capsys):
    folder, ref, scanned, _ = _scan_folder(tmp_path / "scan", sign=-1.0)  # varredura do lado negativo
    assert _partida(folder, tmp_path / "out", "--pontos", "2", "--json") == 0, capsys.readouterr().err
    start = T.read_xyz((tmp_path / "out" / "ponto_002" / "partida.xyz").read_bytes())
    assert T.measure(start.coords, scanned) == pytest.approx(-50.0, abs=1e-4)
    assert ",-50.0\n" in (tmp_path / "out" / "ponto_002" / "restricao.inp").read_text()
