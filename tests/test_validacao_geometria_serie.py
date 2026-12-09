"""Testes sintéticos para validação geométrica, distância mínima não-ligada e consistência de séries.

Todas as estruturas e saídas são sintéticas (tiofeno, metoxitiofeno, benzeno, naftaleno e números redondos),
sem nenhum dado científico real.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from polycalc.chem import geometry_check as GC
from polycalc.chem.oligomer import build_oligomer
from polycalc.cli import main as cli_main
from polycalc.config import load_settings
from polycalc.db import CalculationRun, Database
from polycalc.db.migrate import ensure_schema
from polycalc.parsers.common import ParseResult
from polycalc.parsers.geometry import read_xyz_block
from polycalc.pipeline import geometry, service as P
from polycalc.runners import InlineRunner
from polycalc.services import analysis as A
from polycalc.services import calculations as C
from polycalc.services import datasets as D
from polycalc.services import series_consistency as SC
from polycalc.services import structures as S
from polycalc.services.errors import ServiceError

pytest.importorskip("rdkit")
from rdkit import Chem  # noqa: E402
from rdkit.Chem import AllChem, rdMolTransforms  # noqa: E402

THIOPHENE = "[*:1]c1ccc([*:2])s1"
METHOXY_THIOPHENE = "[*:1]c1cc(OC)c([*:2])s1"
NAPHTHALENE_SMILES = "c1ccc2ccccc2c1"


def _write_xyz(symbols: list[str], coords: np.ndarray, title: str = "synthetic") -> str:
    body = "\n".join(f"{s:<2} {x:15.8f} {y:15.8f} {z:15.8f}" for s, (x, y, z) in zip(symbols, coords))
    return f"{len(symbols)}\n{title}\n{body}\n"


def _embed_opt(smiles: str, seed: int = 42) -> tuple[Chem.Mol, str]:
    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    params = AllChem.ETKDGv3()
    params.randomSeed = seed
    assert AllChem.EmbedMolecule(mol, params) == 0
    AllChem.UFFOptimizeMolecule(mol, maxIters=1000)
    return mol, Chem.MolToXYZBlock(mol)


# =========================================================================== #
# Item 1 — Distância mínima na construção 3D excluindo ligações covalentes
# =========================================================================== #


def test_min_nonbonded_distance_ignores_covalent_and_geminal_pairs():
    mol, _ = _embed_opt("c1ccsc1")  # tiofeno
    conf = mol.GetConformer()
    pos = np.array([list(conf.GetAtomPosition(i)) for i in range(mol.GetNumAtoms())], dtype=float)

    d_nb = GC.min_nonbonded_distance(mol, pos, min_topo_distance=3)
    assert d_nb is not None
    # Em tiofeno normal, C-H tem ~1,08 Å, mas o menor par com d_topo >= 3 passa de 2,0 Å.
    assert d_nb > 2.0

    # Encurtar artificialmente uma ligação C-H (d_topo = 1) não pode alterar min_nonbonded_distance.
    ch_bond = next(b for b in mol.GetBonds() if {b.GetBeginAtom().GetSymbol(), b.GetEndAtom().GetSymbol()} == {"C", "H"})
    c_idx = ch_bond.GetBeginAtomIdx() if ch_bond.GetBeginAtom().GetSymbol() == "C" else ch_bond.GetEndAtomIdx()
    h_idx = ch_bond.GetOtherAtomIdx(c_idx)
    pos_short_ch = pos.copy()
    pos_short_ch[h_idx] = pos[c_idx] + 0.5 * (pos[h_idx] - pos[c_idx])  # C-H ~ 0,54 Å (d_topo = 1)
    assert GC.min_nonbonded_distance(mol, pos_short_ch, min_topo_distance=3) > 1.8

    # Mas aproximar um par com d_topo >= 3 para 0,80 Å é capturado exatamente.
    topo = Chem.GetDistanceMatrix(mol)
    i_far, j_far = next(
        (i, j) for i in range(mol.GetNumAtoms()) for j in range(i + 1, mol.GetNumAtoms()) if topo[i, j] >= 3
    )
    pos_clash = pos.copy()
    vec = pos[j_far] - pos[i_far]
    pos_clash[j_far] = pos[i_far] + 0.80 * vec / np.linalg.norm(vec)
    assert GC.min_nonbonded_distance(mol, pos_clash, min_topo_distance=3) == pytest.approx(0.80, abs=1e-4)


def test_min_nonbonded_distance_returns_none_for_methane():
    mol, _ = _embed_opt("C")  # todos os pares em CH4 têm d_topo <= 2
    assert GC.min_nonbonded_distance(mol, min_topo_distance=3) is None


def test_builders_report_nonbonded_distance_without_ch_false_positive():
    for template in (THIOPHENE, METHOXY_THIOPHENE):
        res_units = geometry.build_3d_units(template, 3, method="UFF", seed=42)
        assert res_units.min_nonbonded_distance_A is not None
        assert res_units.min_nonbonded_distance_A > 1.5
        assert not any("sobrepostos" in w.lower() or "contato" in w.lower() for w in res_units.warnings)

    smi = build_oligomer(THIOPHENE, 2).smiles
    assert smi is not None
    res_whole = geometry.build_3d(smi, method="UFF", seed=42, builder="whole")
    assert res_whole.min_nonbonded_distance_A is not None
    assert res_whole.min_nonbonded_distance_A > 1.5
    assert not any("contato" in w.lower() for w in res_whole.warnings)


# =========================================================================== #
# Item 2 — Validação geométrica pós-otimização
# =========================================================================== #


def test_optimized_geometry_normal_thiophene_and_fused_naphthalene_pass():
    for smi in (build_oligomer(THIOPHENE, 2).smiles, NAPHTHALENE_SMILES):
        assert smi is not None
        _, xyz = _embed_opt(smi)
        rep = GC.check_optimized_geometry(xyz, smi)
        assert rep["ok"] is True
        assert rep["graph_preserved"] is True
        assert rep["nonplanar_rings"] == []
        assert rep["short_contacts"] == []
        assert rep["ring_piercings"] == []
        assert rep["warnings"] == []
        assert len(rep["ring_planarity"]) >= 1


def test_detects_nonplanar_aromatic_ring_and_fused_system():
    # Anel aromático isolado distorcido fora do plano (tiofeno)
    smi = "c1ccsc1"
    _, xyz = _embed_opt(smi)
    symbols, coords_list = read_xyz_block(xyz)
    coords = np.asarray(coords_list, dtype=float)
    # Desloca o enxofre 0,40 Å perpendicularmente ao plano do anel.
    s_idx = symbols.index("S")
    ring_pts = coords[:5]
    _, _, vh = np.linalg.svd(ring_pts - ring_pts.mean(axis=0))
    coords[s_idx] += 0.40 * vh[-1]
    distorted = _write_xyz(symbols, coords)
    rep = GC.check_optimized_geometry(distorted, smi)
    assert rep["ok"] is False
    assert rep["graph_preserved"] is True
    assert len(rep["nonplanar_rings"]) == 1
    assert rep["nonplanar_rings"][0]["max_out_of_plane_A"] > GC.DEFAULT_PLANARITY_MAX_A

    # Sistema fundido (naftaleno) dobrado fora do plano
    _, nap_xyz = _embed_opt(NAPHTHALENE_SMILES)
    nap_sym, nap_coords_list = read_xyz_block(nap_xyz)
    nap_coords = np.asarray(nap_coords_list, dtype=float)
    heavy = nap_coords[:10]
    _, _, vh_n = np.linalg.svd(heavy - heavy.mean(axis=0))
    nap_coords[0] += 0.45 * vh_n[-1]
    rep_nap = GC.check_optimized_geometry(_write_xyz(nap_sym, nap_coords), NAPHTHALENE_SMILES)
    assert rep_nap["ok"] is False
    assert any(r["fused"] for r in rep_nap["nonplanar_rings"])


def test_detects_intra_ring_bond_length_variation_between_neighbors():
    series = []
    for n in (1, 2, 3):
        smi = build_oligomer(THIOPHENE, n).smiles
        assert smi is not None
        res = geometry.build_3d_units(THIOPHENE, n, method="UFF", seed=42)
        series.append({"n_units": n, "label": f"T_N{n}", "xyz": res.xyz, "smiles": smi})

    clean = GC.validate_series_geometries(series)
    assert clean["neighbor_bond_deltas"] == []
    assert clean["ok"] is True

    # Estica uma ligação C-C intra-anel em N=2 em +0,09 Å mantendo conectividade intacta.
    symbols, coords_list = read_xyz_block(series[1]["xyz"])
    coords = np.asarray(coords_list, dtype=float)
    cc_bond = next(b for b in clean["oligomers"][1]["ring_bonds"] if b["elements"] == ["C", "C"])
    u, v = cc_bond["atoms"]
    delta_vec = coords[v] - coords[u]
    unit_vec = delta_vec / np.linalg.norm(delta_vec)
    # Move o átomo v (e o H ligado a ele, se houver) +0,09 Å ao longo da ligação.
    coords[v] += 0.09 * unit_vec
    mutated = list(series)
    mutated[1] = {**series[1], "xyz": _write_xyz(symbols, coords)}

    checked = GC.validate_series_geometries(mutated, ring_bond_delta_A=0.05)
    assert checked["ok"] is False
    assert len(checked["neighbor_bond_deltas"]) >= 1
    assert any(a["suspect_n"] == 2 and a["delta_A"] > 0.05 for a in checked["neighbor_bond_deltas"])

    # Limiar configurável: com max_delta_A=0,20 Å não dispara.
    relaxed = GC.validate_series_geometries(mutated, ring_bond_delta_A=0.20)
    assert relaxed["neighbor_bond_deltas"] == []


def test_detects_short_nonbonded_hh_contact_and_ignores_geminal_hh():
    # Metoxitiofeno tem grupo -OCH3 com H···H geminais (~1,77 Å, d_topo = 2): não pode dar falso positivo.
    smi_me = build_oligomer(METHOXY_THIOPHENE, 1).smiles
    assert smi_me is not None
    _, xyz_me = _embed_opt(smi_me)
    rep_me = GC.check_optimized_geometry(xyz_me, smi_me)
    assert rep_me["short_contacts"] == []

    # Em 3,3'-dimetil-2,2'-bitiofeno forçado a ficar plano (diedro 0°), os H das metilas (d_topo >= 4)
    # colidem abaixo de 1,8 Å mantendo o grafo molecular intacto → contato curto H···H detectado!
    smi = "Cc1ccsc1-c2sccc2C"
    mol, _ = _embed_opt(smi)
    link = next(b for b in mol.GetBonds() if not b.IsInRing() and b.GetBeginAtom().IsInRing() and b.GetEndAtom().IsInRing())
    b_idx, c_idx = link.GetBeginAtomIdx(), link.GetEndAtomIdx()
    a_idx = next(n.GetIdx() for n in mol.GetAtomWithIdx(b_idx).GetNeighbors() if n.GetIdx() != c_idx and n.GetSymbol() == "C")
    d_idx = next(n.GetIdx() for n in mol.GetAtomWithIdx(c_idx).GetNeighbors() if n.GetIdx() != b_idx and n.GetSymbol() == "C")
    rdMolTransforms.SetDihedralDeg(mol.GetConformer(), a_idx, b_idx, c_idx, d_idx, 0.0)
    rep = GC.check_optimized_geometry(Chem.MolToXYZBlock(mol), smi)
    assert any(
        sc["kind"] == "H···H" and sc["distance_A"] < GC.DEFAULT_SHORT_CONTACT_HH_A and (sc["topo_distance"] or 99) >= 4
        for sc in rep["short_contacts"]
    )


def test_detects_ring_piercing_and_broken_graph():
    # Anel de benzeno no plano xy (raio 1,40 Å) + molécula de etano (C-C de z=-0,77 a z=+0,77) atravessando o centro.
    angles = np.linspace(0, 2 * np.pi, 6, endpoint=False)
    symbols: list[str] = []
    pts: list[list[float]] = []
    for ang in angles:
        symbols.append("C")
        pts.append([1.40 * np.cos(ang), 1.40 * np.sin(ang), 0.0])
    for ang in angles:
        symbols.append("H")
        pts.append([2.48 * np.cos(ang), 2.48 * np.sin(ang), 0.0])
    # H2 (ou C-C) atravessando o centro do benzeno perpendicularmente em (0, 0, ±0.77)
    symbols += ["C", "C"]
    pts += [[0.0, 0.0, -0.77], [0.0, 0.0, 0.77]]
    xyz_pierced = _write_xyz(symbols, np.asarray(pts))
    rep_pierced = GC.check_optimized_geometry(xyz_pierced)
    assert rep_pierced["ok"] is False
    assert len(rep_pierced["ring_piercings"]) == 1
    assert rep_pierced["ring_piercings"][0]["bond_atoms"] == [12, 13]

    # Mesmo C-C deslocado para z = +3,5 Å acima do anel: sem atravessamento.
    pts_above = np.asarray(pts, dtype=float)
    pts_above[12:, 2] += 4.5
    rep_above = GC.check_optimized_geometry(_write_xyz(symbols, pts_above))
    assert rep_above["ring_piercings"] == []

    # Preservação do grafo: romper uma ligação no tiofeno (puxando S 2,0 Å para fora).
    _, xyz_th = _embed_opt("c1ccsc1")
    sym_th, c_th_list = read_xyz_block(xyz_th)
    c_th = np.asarray(c_th_list, dtype=float)
    c_th[sym_th.index("S")] += np.array([0.0, 0.0, 2.5])
    rep_broken = GC.check_optimized_geometry(_write_xyz(sym_th, c_th), "c1ccsc1")
    assert rep_broken["graph_preserved"] is False
    assert rep_broken["ok"] is False


# =========================================================================== #
# Item 3 — Troca de quadrante de diedro inter-unidades (syn ↔ anti)
# =========================================================================== #


def test_dihedral_deg_matches_rdkit_and_flags_syn_to_anti_switch():
    res = geometry.build_3d_units(THIOPHENE, 2, method="UFF", dihedral="syn", seed=42)
    assert len(res.dihedrals) == 1
    assert res.dihedrals[0]["target"] == "syn"
    assert res.dihedrals[0]["quadrant_ok"] is True

    # Confere concordância exata da função pura dihedral_deg com o RDKit.
    mol = Chem.MolFromXYZBlock(res.xyz)
    assert mol is not None
    atoms = res.dihedrals[0]["atoms"]
    symbols, coords_list = read_xyz_block(res.xyz)
    coords = np.asarray(coords_list, dtype=float)
    rdk_deg = float(rdMolTransforms.GetDihedralDeg(mol.GetConformer(), *atoms))
    our_deg = GC.dihedral_deg(coords, *atoms)
    assert our_deg == pytest.approx(rdk_deg, abs=1e-5)

    # Na geometria original syn: sem troca.
    ok_check = GC.check_dihedral_quadrants(res.xyz, res.dihedrals, reference_xyz=res.xyz)
    assert ok_check["checked"] is True
    assert ok_check["n_switched"] == 0
    assert ok_check["warnings"] == []

    # Gira o diedro para 170° (anti) usando a conectividade do XYZ para simular migração pós-otimização.
    from rdkit.Chem import rdDetermineBonds

    rdDetermineBonds.DetermineConnectivity(mol)
    Chem.GetSymmSSSR(mol)
    rdMolTransforms.SetDihedralDeg(mol.GetConformer(), *atoms, 170.0)
    flipped_xyz = Chem.MolToXYZBlock(mol)

    sw_check = GC.check_dihedral_quadrants(flipped_xyz, res.dihedrals, reference_xyz=res.xyz)
    assert sw_check["n_switched"] == 1
    assert sw_check["switched"][0]["target"] == "syn"
    assert sw_check["switched"][0]["quadrant"] == "anti"
    assert abs(sw_check["switched"][0]["opt_deg"]) == pytest.approx(170.0, abs=0.5)
    assert any("syn" in w and "anti" in w for w in sw_check["warnings"])


# =========================================================================== #
# Item 4 — Alerta de quebra de consistência na série (ΔE e 1/n)
# =========================================================================== #


def test_series_consistency_energy_increments():
    # Série normal: incremento quase constante de -9,500 Eh por unidade (~0,3 kcal/mol de variação)
    normal = [
        {"n": 1, "value": -10.0000},
        {"n": 2, "value": -19.5002},
        {"n": 3, "value": -29.0006},
        {"n": 4, "value": -38.5009},
    ]
    res_ok = SC.check_energy_increments(normal, max_jump_kcal_mol=5.0, unit="Eh")
    assert res_ok["checked"] is True
    assert res_ok["alerts"] == []
    assert res_ok["suspect_n"] is None

    # Outlier em N=3 (+0,020 Eh ≈ +12,55 kcal/mol)
    outlier_mid = [
        {"n": 1, "value": -10.0000},
        {"n": 2, "value": -19.5000},
        {"n": 3, "value": -28.9800},
        {"n": 4, "value": -38.5000},
    ]
    res_mid = SC.check_energy_increments(outlier_mid, max_jump_kcal_mol=5.0, unit="Eh")
    assert len(res_mid["alerts"]) >= 1
    assert res_mid["suspect_n"] == 3

    # Outlier na ponta N=4 (+0,020 Eh)
    outlier_end = [
        {"n": 1, "value": -10.0000},
        {"n": 2, "value": -19.5000},
        {"n": 3, "value": -29.0000},
        {"n": 4, "value": -38.4800},
    ]
    res_end = SC.check_energy_increments(outlier_end, max_jump_kcal_mol=5.0, unit="Eh")
    assert len(res_end["alerts"]) == 1
    assert res_end["suspect_n"] == 4


def test_series_consistency_inverse_n_trend():
    # Série suave (curvatura realista sem quebra): 0 outliers
    smooth = [
        {"n": 1, "value": 4.61},
        {"n": 2, "value": 3.40},
        {"n": 3, "value": 2.95},
        {"n": 4, "value": 2.72},
    ]
    res_ok = SC.check_inverse_n_trend(smooth, max_residual=0.15)
    assert res_ok["checked"] is True
    assert res_ok["outliers"] == []

    # Outlier sintético de +0,35 eV em N=3 (reta exata 2,0 + 3,0/N nos outros 3 pontos)
    broken = [
        {"n": 1, "value": 5.00},
        {"n": 2, "value": 3.50},
        {"n": 3, "value": 3.35},  # esperado: 3,00 → desvio +0,35 eV
        {"n": 4, "value": 2.75},
    ]
    res_bad = SC.check_inverse_n_trend(broken, max_residual=0.15)
    assert len(res_bad["outliers"]) == 1
    assert res_bad["outliers"][0]["n"] == 3
    assert res_bad["outliers"][0]["residual"] == pytest.approx(0.35, abs=1e-4)


# =========================================================================== #
# Integração: import_results (pipeline), datasets, analysis e CLI
# =========================================================================== #


def _synthetic_xtb_out(total_energy_eh: float, gap_ev: float) -> str:
    return (
        "      * xtb version 6.6.1\n"
        "   GEOMETRY OPTIMIZATION CONVERGED AFTER 12 ITERATIONS\n"
        f"         | TOTAL ENERGY              {total_energy_eh:16.8f} Eh   |\n"
        f"         | HOMO-LUMO GAP             {gap_ev:16.6f} eV   |\n"
        "   delta SCC IP (eV):      7.0000\n"
        "   delta SCC EA (eV):      3.0000\n"
        " total:\n"
        " * wall-time:     0 d,  0 h,  0 min,  1.234 sec\n"
    )


def _imported_series_with_bond_alert(tmp_path: Path):
    """Pipeline sintético (tiofeno N=1 e 2, modo pacote) importado com o N=2 girado e com uma ligação esticada."""
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    runner = InlineRunner(db)

    with db.session() as s:
        proj = S.create_project(s, {"name": "EstudoSintetico", "code": "ES5"})
        project_uid = proj.uid

    cfg = {
        "stages": {
            "oligomer": {"enabled": True, "params": {"n_units": [1, 2]}},
            "ff": {"enabled": True, "params": {"builder": "units", "method": "UFF", "dihedral": "syn", "seed": 42}},
            "xtb": {"enabled": True, "params": {"charge": 0, "uhf": 0}},
            "stda": {"enabled": False},
            "dft": {"enabled": False},
            "tddft": {"enabled": False},
            "dftb": {"enabled": False},
            "md": {"enabled": False},
            "scan": {"enabled": False},
            "desc": {"enabled": False},
        }
    }
    pipe = P.start_pipeline(db, settings, runner, {
        "project_uid": project_uid, "name": "TiofenoSyn", "smiles": THIOPHENE, "mode": "package", "config": cfg,
    })
    pkg = Path(pipe["package_dir"])

    # Simula saídas xTB: em N=1 copia geom.xyz normal; em N=2 gira o diedro syn → anti.
    for mol_dir in sorted(pipe["molecule_dirs"]):
        ff_xyz = (pkg / mol_dir / "00_ff" / "geom.xyz").read_text(encoding="utf-8")
        xtb_dir = pkg / mol_dir / "01_xtb"
        xtb_dir.mkdir(parents=True, exist_ok=True)
        (xtb_dir / "input.xyz").write_text(ff_xyz, encoding="utf-8")
        if mol_dir.endswith("_N2"):
            ff_rep = json.loads((pkg / mol_dir / "00_ff" / "ff_report.json").read_text(encoding="utf-8"))
            atoms = ff_rep["dihedrals"][0]["atoms"]
            mol = Chem.MolFromXYZBlock(ff_xyz)
            assert mol is not None
            from rdkit.Chem import rdDetermineBonds

            rdDetermineBonds.DetermineConnectivity(mol)
            Chem.GetSymmSSSR(mol)
            rdMolTransforms.SetDihedralDeg(mol.GetConformer(), *atoms, 170.0)
            # Também estica uma ligação C-C intra-anel em +0,09 Å para exercitar neighbor_bond_deltas no import_results.
            opt_xyz_raw = Chem.MolToXYZBlock(mol)
            syms2, c2_list = read_xyz_block(opt_xyz_raw)
            c2 = np.asarray(c2_list, dtype=float)
            smi2 = build_oligomer(THIOPHENE, 2).smiles
            assert smi2 is not None
            rep_tmp = GC.check_optimized_geometry(opt_xyz_raw, smi2)
            cc = next(b for b in rep_tmp["ring_bonds"] if b["elements"] == ["C", "C"])
            u_b, v_b = cc["atoms"]
            dv = c2[v_b] - c2[u_b]
            c2[v_b] += 0.09 * dv / np.linalg.norm(dv)
            opt_xyz = _write_xyz(syms2, c2)
            (xtb_dir / "xtb.out").write_text(_synthetic_xtb_out(-19.500, 3.50), encoding="utf-8")
        else:
            opt_xyz = ff_xyz
            (xtb_dir / "xtb.out").write_text(_synthetic_xtb_out(-10.000, 5.00), encoding="utf-8")
        (xtb_dir / "xtbopt.xyz").write_text(opt_xyz, encoding="utf-8")
        (xtb_dir / ".polycalc_status").write_text("completed\n", encoding="utf-8")

    return db, settings, P.import_results(db, settings, pipe["uid"], pkg, announce=False), \
        lambda: P.import_results(db, settings, pipe["uid"], pkg, announce=False)


def test_pipeline_import_results_flags_dihedral_switch_and_neighbor_bond_delta(tmp_path: Path):
    db, _, imported, _ = _imported_series_with_bond_alert(tmp_path)
    assert len(imported["imported"]) == 2
    assert any("syn" in w and "anti" in w for w in imported["geometry_warnings"])
    assert any(a["suspect_n"] == 2 and a["delta_A"] > 0.05 for a in imported["neighbor_bond_deltas"])

    with db.session() as s:
        runs = list(s.scalars(
            __import__("sqlalchemy").select(CalculationRun).where(CalculationRun.uid.in_(imported["imported"]))
        ))
        by_n = {r.oligomer.n_units: r for r in runs}
        assert by_n[1].run_metadata["geometry_check"]["ok"] is True
        assert by_n[2].run_metadata["geometry_check"]["ok"] is False
        assert by_n[2].run_metadata["geometry_check"]["dihedrals"]["n_switched"] == 1
        assert len(by_n[2].run_metadata["geometry_check"]["neighbor_bond_deltas"]) >= 1
        assert by_n[2].status == "completed_with_warnings"


def _xtb_result(errors: list[str] | None = None, module: str = "xtb") -> ParseResult:
    pr = ParseResult(module=module, errors=list(errors or []))
    pr.add("total_energy_Eh", -10.0, "Eh")
    return pr


def test_series_label_keeps_the_compared_items_and_is_marked_when_the_set_changes(tmp_path: Path):
    """O alerta de ligação contra o vizinho depende da série: guarda os itens e vira "recalcular" quando ela muda."""
    from sqlalchemy import select

    from polycalc.services import set_labels

    db, settings, imported, _ = _imported_series_with_bond_alert(tmp_path)
    label = f"{P.SERIES_BOND_LABEL}, etapa xtb"

    def suspect():
        runs = s.scalars(select(CalculationRun).where(CalculationRun.uid.in_(imported["imported"]))).all()
        return {r.oligomer.n_units: r for r in runs}

    def store(n: int, pr: ParseResult) -> None:
        C.store_parse_result(s, settings, by_n[n].oligomer, pr, file_roles={}, parameters={},
                             software={"name": "xtb", "version": "0.0.0"}, source_dir=None, copy_files=False,
                             job_uid=None)

    with db.session() as s:
        by_n = suspect()
        uids = sorted(r.uid for r in by_n.values())
        assert by_n[2].run_metadata[set_labels.KEY] == [
            {"rotulo": label, "itens": uids, "conjunto": uids, "recalcular": False}]
        assert set_labels.KEY not in by_n[1].run_metadata, "o rótulo fica só no cálculo marcado"
        compared = [{"n": n, "calculo": by_n[n].uid} for n in (1, 2)]
        assert all(a["itens_comparados"] == compared
                   for a in by_n[2].run_metadata["geometry_check"]["neighbor_bond_deltas"])
        assert all(a["itens_comparados"] == compared for a in imported["neighbor_bond_deltas"])

        # Outro módulo ou um cálculo com falha não mudam a série comparada.
        store(1, _xtb_result(module="stda"))
        store(1, _xtb_result(errors=["falha sintética"]))
        assert set_labels.refresh(s, by_n[1].oligomer.template_id, "xtb") == []
        assert suspect()[2].run_metadata[set_labels.KEY][0]["recalcular"] is False
        before = list(suspect()[2].warnings)

        # Um cálculo novo da série (aqui o N=1 refeito) muda o conjunto: o rótulo do N=2 fica marcado, com aviso.
        store(1, _xtb_result())
        by_n = suspect()
        entry = by_n[2].run_metadata[set_labels.KEY][0]
        assert entry["recalcular"] is True and entry["itens"] == uids, "a lista dos itens usados fica"
        stale = set_labels.STALE.format(label=label, itens="2 cálculos")
        assert stale == (f'O alerta "{label}" foi calculado com 2 cálculos da série, e a série mudou depois. '
                         "Importe a série de novo para refazer a comparação antes de confiar nesse alerta.")
        assert "com 1 cálculo da série" in set_labels.STALE.format(label=label, itens=set_labels._count(1))
        assert by_n[2].warnings == [*before, stale] and by_n[2].status == "completed_with_warnings"
        store(1, _xtb_result())
        assert suspect()[2].warnings.count(stale) == 1, "marcado uma vez: o aviso não se repete"


def test_reimport_labels_against_the_runs_in_force_only(tmp_path: Path):
    """Importar a série de novo substitui os cálculos: o rótulo novo guarda só a série em vigor."""
    from sqlalchemy import select

    from polycalc.services import set_labels

    db, _, first, reimport = _imported_series_with_bond_alert(tmp_path)
    second = reimport()
    with db.session() as s:
        new = {r.oligomer.n_units: r for r in s.scalars(
            select(CalculationRun).where(CalculationRun.uid.in_(second["imported"])))}
        old = {r.oligomer.n_units: r for r in s.scalars(
            select(CalculationRun).where(CalculationRun.uid.in_(first["imported"])))}
        uids = sorted(r.uid for r in new.values())
        assert new[2].run_metadata[set_labels.KEY][0]["conjunto"] == uids
        assert old[2].superseded and old[2].run_metadata[set_labels.KEY][0]["recalcular"] is True, \
            "o rótulo antigo foi marcado quando o N=1 foi refeito, antes de o N=2 ser substituído"
        assert new[2].run_metadata[set_labels.KEY][0]["recalcular"] is False


def test_set_label_marks_a_plain_completed_run(tmp_path: Path):
    """Cálculo sem outro aviso: a marca de recálculo também troca o status para "com avisos"."""
    from polycalc.services import set_labels

    db, settings, imported, _ = _imported_series_with_bond_alert(tmp_path)
    with db.session() as s:
        runs = s.scalars(__import__("sqlalchemy").select(CalculationRun)
                         .where(CalculationRun.uid.in_(imported["imported"]))).all()
        first = next(r for r in runs if r.oligomer.n_units == 1)
        assert first.status == "completed"
        set_labels.attach(s, first, "rótulo sintético", [r.uid for r in runs])
        assert set_labels.refresh(s, first.oligomer.template_id, "xtb") == []
        C.store_parse_result(s, settings, next(r for r in runs if r.oligomer.n_units == 2).oligomer, _xtb_result(),
                             file_roles={}, parameters={}, software={"name": "xtb"}, source_dir=None,
                             copy_files=False, job_uid=None)
        assert first.status == "completed_with_warnings" and first.run_metadata[set_labels.KEY][0]["recalcular"]


def test_set_label_ignores_other_templates_and_compares_the_set_not_the_items(tmp_path: Path):
    """Outro molde no mesmo módulo não mexe no rótulo; o que vale é o conjunto em vigor, não só os itens comparados."""
    from sqlalchemy import select

    from polycalc.services import set_labels

    db, settings, imported, _ = _imported_series_with_bond_alert(tmp_path)
    with db.session() as s:
        runs = {r.oligomer.n_units: r for r in s.scalars(
            select(CalculationRun).where(CalculationRun.uid.in_(imported["imported"])))}
        first = runs[1]
        template_id = first.oligomer.template_id
        # Rótulo comparado só com o N=1, num conjunto em vigor com N=1 e N=2: itens e conjunto diferem.
        entry = set_labels.attach(s, first, "rótulo sintético", [first.uid])
        assert entry["itens"] == [first.uid] and entry["conjunto"] == sorted(r.uid for r in runs.values())
        assert set_labels.refresh(s, template_id, "xtb") == [], "o conjunto não mudou: nada a marcar"

        # Um cálculo xtb de outro molde (outra unidade, outra série) não muda o conjunto deste.
        project = first.oligomer.template.monomer.project
        other = S.create_monomer(s, project, name="OutraUnidade", smiles="[*:1]c1ccc([*:2])o1", variant="full")
        s.flush()
        other_oligomer = S.generate_oligomers(s, other.templates[0], [1])[0]
        C.store_parse_result(s, settings, other_oligomer, _xtb_result(), file_roles={}, parameters={},
                             software={"name": "xtb"}, source_dir=None, copy_files=False, job_uid=None)
        assert other_oligomer.template_id != template_id
        assert set_labels.refresh(s, template_id, "xtb") == []
        assert first.run_metadata[set_labels.KEY][0]["recalcular"] is False

        # Conjunto que mudou: refresh devolve o cálculo marcado agora (e só uma vez).
        first.run_metadata = {**first.run_metadata,
                              set_labels.KEY: [{**first.run_metadata[set_labels.KEY][0], "conjunto": [first.uid]}]}
        assert set_labels.refresh(s, template_id, "xtb") == [first.uid]
        assert set_labels.refresh(s, template_id, "xtb") == []


def test_dataset_analysis_and_cli_flag_series_consistency_outliers(tmp_path: Path, capsys):
    home = tmp_path / "home"
    settings = load_settings(home)
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)

    with db.session() as s:
        proj = S.create_project(s, {"name": "SerieOutlier", "code": "SO5"})
        mon = S.create_monomer(s, proj, name="Tiofeno", smiles=THIOPHENE, variant="full")
        oligs = S.generate_oligomers(s, mon.templates[0], [1, 2, 3, 4])
        by_n = {o.n_units: o for o in oligs}
        # Dados sintéticos: N=3 tem salto de +0,020 Eh na energia e +0,35 eV no gap (tendência 2,0 + 3,0/N).
        synth = {
            1: (-10.000, 5.00, 7.50, 2.50),
            2: (-19.500, 3.50, 6.50, 3.00),
            3: (-28.980, 3.35, 6.55, 3.20),  # outlier sintético em energia e gap!
            4: (-38.500, 2.75, 6.00, 3.25),
        }
        for n, (e_tot, gap, ip, ea) in synth.items():
            pr = ParseResult(module="xtb")
            pr.add("total_energy_Eh", e_tot, "Eh")
            pr.add("hl_gap_eV", gap, "eV")
            pr.add("IP_eV", ip, "eV")
            pr.add("EA_eV", ea, "eV")
            pr.add("fundamental_gap_eV", ip - ea, "eV")
            pr.metadata = {"xtb_version": "6.6.1", "program_call": "xtb --opt --gfn 2"}
            C.store_parse_result(
                s, settings, by_n[n], pr, file_roles={}, parameters={}, software={"name": "xtb", "version": "6.6.1"},
                source_dir=None, copy_files=False, job_uid=None, mode="imported",
            )
        project_uid = proj.uid

        # 1) Dataset consolidado sinaliza tanto ΔE(n)-ΔE(n-1) quanto 1/n em N=3.
        built = D.build_dataset(s, project_uid, {"mode": "oligomer", "modules": [{"module": "xtb"}]})
        series_alerts = built["report"]["alerts"]["series"]
        assert any(a["suspect_n"] == 3 and a["column"] == "xtb_total_energy_Eh" for a in series_alerts["energy"])
        assert any(
            a["column"] == "xtb_hl_gap_eV" and any(o["n"] == 3 for o in a["outliers"])
            for a in series_alerts["trend"]
        )
        assert any("ΔE(n)−ΔE(n−1)" in w for w in built["report"]["warnings"])
        assert any("1/n" in w for w in built["report"]["warnings"])

        # 2) Análise de convergência em 1/N também expõe outlier em N=3.
        recs = A.collect(s, proj)
        label = recs[0]["label"]
        conv = A.convergence(recs, "gap", label)
        assert len(conv["polymers"]) == 1
        assert any(o["n"] == 3 for o in conv["polymers"][0]["outliers"])

        # Validação de parâmetro inválido em series_consistency → ServiceError
        with pytest.raises(ServiceError):
            D.build_dataset(s, project_uid, {
                "mode": "oligomer", "modules": [{"module": "xtb"}],
                "series_consistency": {"energy_jump_kcal_mol": float("nan")},
            })

    # 3) CLI exportar --json traz avisos_serie
    out_dir = tmp_path / "export"
    code = cli_main(["estudo", "--home", str(home), "exportar", "SO5", "--saida", str(out_dir), "--formato", "csv", "--json"])
    assert code == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True
    assert any("ΔE(n)−ΔE(n−1)" in msg for msg in doc["avisos_serie"])
    assert any("1/n" in msg for msg in doc["avisos_serie"])


def test_preflight_validates_geometry_check_config(tmp_path: Path):
    settings = load_settings(tmp_path / "home")
    bad_payload = {
        "name": "Tiofeno",
        "smiles": THIOPHENE,
        "mode": "package",
        "config": {
            "stages": {"xtb": {"enabled": False}, "stda": {"enabled": False}, "dft": {"enabled": False},
                       "tddft": {"enabled": False}, "desc": {"enabled": False}},
            "geometry_check": {"ring_bond_delta_A": -0.05, "planarity_max_A": True, "desconhecida": 1.0},
        },
    }
    res = P.preflight(settings, bad_payload)
    assert any("ring_bond_delta_A" in e for e in res["errors"])
    assert any("planarity_max_A" in e for e in res["errors"])
    assert any("desconhecida" in e for e in res["errors"])


def test_check_dataframe_series_sanitizes_nan_protocol_for_strict_json():
    import pandas as pd

    df = pd.DataFrame([
        {"polymer": "Tiofeno", "variant": "full", "n_units": 1, "xtb_protocol": None, "xtb_total_energy_Eh": -10.000, "xtb_hl_gap_eV": 5.00},
        {"polymer": "Tiofeno", "variant": "full", "n_units": 2, "xtb_protocol": float("nan"), "xtb_total_energy_Eh": -19.500, "xtb_hl_gap_eV": 3.50},
        {"polymer": "Tiofeno", "variant": "full", "n_units": 3, "xtb_protocol": None, "xtb_total_energy_Eh": -28.980, "xtb_hl_gap_eV": 3.35},
        {"polymer": "Tiofeno", "variant": "full", "n_units": 4, "xtb_protocol": float("nan"), "xtb_total_energy_Eh": -38.500, "xtb_hl_gap_eV": 2.75},
    ])
    cols = [
        {"column": "xtb_total_energy_Eh", "kind": "feature", "module": "xtb", "key": "total_energy_Eh", "unit": "Eh"},
        {"column": "xtb_hl_gap_eV", "kind": "feature", "module": "xtb", "key": "hl_gap_eV", "unit": "eV"},
    ]
    res = SC.check_dataframe_series(df, cols)
    assert len(res["energy"]) == 1 and res["energy"][0]["protocol"] is None
    assert len(res["trend"]) == 1 and res["trend"][0]["protocol"] is None
    # Serialização JSON estrita (como FastAPI) não pode falhar por NaN.
    dumped = json.dumps(res, allow_nan=False)
    assert '"protocol": null' in dumped


def test_nonfinite_xyz_coordinates_raise_and_do_not_return_ok():
    nan_xyz = "2\nbad\nC  0.0  0.0  nan\nH  1.0  0.0  0.0\n"
    inf_xyz = "2\nbad\nC  0.0  0.0  inf\nH  1.0  0.0  0.0\n"
    for bad in (nan_xyz, inf_xyz):
        with pytest.raises(ValueError, match="não finitos"):
            GC.check_optimized_geometry(bad, "C")
        with pytest.raises(ValueError, match="não finitos"):
            GC.check_dihedral_quadrants(bad, [])

    mol, _ = _embed_opt("c1ccsc1")
    coords_nan = np.zeros((mol.GetNumAtoms(), 3), dtype=float)
    coords_nan[0, 0] = float("nan")
    with pytest.raises(ValueError, match="não finitos"):
        GC.min_nonbonded_distance(mol, coords_nan)


def test_check_dihedral_quadrants_reference_mismatch_contract_and_non_dict_entries():
    res = geometry.build_3d_units(THIOPHENE, 2, method="UFF", dihedral="syn", seed=42)
    other_xyz = "2\nother\nH 0.0 0.0 0.0\nH 0.0 0.0 0.74\n"

    mismatch = GC.check_dihedral_quadrants(res.xyz, res.dihedrals, reference_xyz=other_xyz)
    assert mismatch["checked"] is False
    assert mismatch["n_checked"] == 0
    assert mismatch["n_switched"] == 0
    assert mismatch["switched"] == []
    assert mismatch["dihedrals"] == []
    assert mismatch["warnings"]

    # Itens não-dict em reference_dihedrals são ignorados sem AttributeError.
    mixed = GC.check_dihedral_quadrants(res.xyz, [None, 123, "invalido", res.dihedrals[0]], reference_xyz=res.xyz)  # type: ignore[list-item]
    assert mixed["checked"] is True
    assert mixed["n_checked"] == 1
    assert mixed["n_switched"] == 0


def test_safe_read_within_rejects_symlinks(tmp_path: Path):
    real = tmp_path / "real.xyz"
    real.write_text("1\nt\nH 0 0 0\n", encoding="utf-8")
    link = tmp_path / "link.xyz"
    link.symlink_to(real)
    assert P._safe_read_within(tmp_path, real, 1024) is not None
    assert P._safe_read_within(tmp_path, link, 1024) is None

