"""Testes sintéticos para construção por corte (n+1 → n) e extensão rígida (n−1 → n) preservando diedros.

Apenas oligômeros sintéticos genéricos (oligotiofeno e metoxitiofeno), sem dados científicos reais.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from polycalc.chem.geometry_check import check_optimized_geometry, dihedral_deg
from polycalc.chem.oligomer import build_oligomer
from polycalc.cli import main as cli_main
from polycalc.config import load_settings
from polycalc.db import Database
from polycalc.db.migrate import ensure_schema
from polycalc.parsers.geometry import read_xyz_block
from polycalc.pipeline import geometry, geometry_neighbor as GN, geometry_store as G
from polycalc.pipeline.geometry import GeometryError
from polycalc.services import structures as S

pytest.importorskip("rdkit")

THIOPHENE = "[*:1]c1ccc([*:2])s1"
METHOXY_THIOPHENE = "[*:1]c1cc(OC)c([*:2])s1"


def _shuffle_xyz(xyz: str, seed: int = 7) -> str:
    symbols, coords = read_xyz_block(xyz)
    rng = np.random.default_rng(seed)
    perm = rng.permutation(len(symbols))
    body = "\n".join(
        f"{symbols[i]:<2} {coords[i][0]:15.8f} {coords[i][1]:15.8f} {coords[i][2]:15.8f}"
        for i in perm
    )
    return f"{len(symbols)}\nshuffled\n{body}\n"


# =========================================================================== #
# Item 1 — Corte n+1 → n preservando diedros
# =========================================================================== #


def test_cut_n4_to_n3_preserves_syn_dihedrals_and_provenance():
    geo4 = geometry.build_3d_units(THIOPHENE, 4, method="UFF", dihedral="syn", seed=42)
    parent_degs = [abs(d["final_deg"]) for d in geo4.dihedrals]
    assert len(parent_degs) == 3
    assert all(deg < 45.0 for deg in parent_degs)

    cut3, meta = GN.cut_oligomer(THIOPHENE, geo4.xyz, 4, end="tail", cap="H")
    assert cut3.source == "corte"
    assert cut3.connectivity_ok is True
    assert cut3.valence is not None and cut3.valence["ok"] is True
    assert meta["origem"] == "corte"
    assert meta["parent_n_units"] == 4
    assert meta["target_n_units"] == 3
    assert meta["parent_sha256"] == G.xyz_sha256(geo4.xyz)

    # Todos os diedros inter-unidades restantes preservam |φ| < 45° e coincidem com a geometria-mãe.
    cut_degs = [abs(d["final_deg"]) for d in cut3.dihedrals]
    assert len(cut_degs) == 2
    assert all(deg < 45.0 for deg in cut_degs)
    for got, want in zip(cut_degs, parent_degs[:2]):
        assert got == pytest.approx(want, abs=0.2)

    # Geometria resultante passa na validação pós-otimização contra o SMILES de N=3.
    smi3 = build_oligomer(THIOPHENE, 3).smiles
    assert smi3 is not None
    check = check_optimized_geometry(cut3.xyz, smi3)
    assert check["ok"] is True

    # Proveniência registra origem=corte e hash da geometria-mãe.
    rec = G.recipe(THIOPHENE, {"builder": "neighbor_cut", "method": "corte", "dihedral": "none"})
    prov = G.provenance(cut3, rec, 3, source="corte", derived_meta=meta)
    assert prov["origem"] == "corte"
    assert prov["source"] == "corte"
    assert prov["parent_sha256"] == G.xyz_sha256(geo4.xyz)
    assert prov["parent_n_units"] == 4


def test_cut_works_on_shuffled_xyz_head_end_and_ch3_cap():
    geo3 = geometry.build_3d_units(METHOXY_THIOPHENE, 3, method="UFF", dihedral="syn", seed=42)
    shuffled = _shuffle_xyz(geo3.xyz, seed=11)

    cut2_head, meta_h = GN.cut_oligomer(METHOXY_THIOPHENE, shuffled, 3, end="head", cap="H")
    assert cut2_head.connectivity_ok is True
    assert len(cut2_head.dihedrals) == 1
    assert abs(cut2_head.dihedrals[0]["final_deg"]) < 45.0
    assert meta_h["parent_sha256"] == G.xyz_sha256(shuffled)

    # Tampa configurada CH3 preserva diedro e valência íntegra.
    geo3_anti = geometry.build_3d_units(THIOPHENE, 3, method="UFF", dihedral="anti", seed=42)
    cut2_ch3, meta_ch3 = GN.cut_oligomer(THIOPHENE, geo3_anti.xyz, 3, end="tail", cap="CH3")
    assert cut2_ch3.connectivity_ok is True
    assert cut2_ch3.valence is not None and cut2_ch3.valence["ok"] is True
    assert meta_ch3["cap"] == "CH3"
    assert len(cut2_ch3.dihedrals) == 1
    assert abs(cut2_ch3.dihedrals[0]["final_deg"]) > 135.0


# =========================================================================== #
# Item 2 — Extensão rígida n−1 → n preservando diedros e acertando quadrante
# =========================================================================== #


def test_extend_n3_to_n4_preserves_anti_dihedrals_and_sets_new_junction():
    geo3 = geometry.build_3d_units(THIOPHENE, 3, method="UFF", dihedral="anti", seed=42)
    parent_degs = [abs(d["final_deg"]) for d in geo3.dihedrals]
    assert len(parent_degs) == 2
    assert all(deg > 135.0 for deg in parent_degs)

    ext4, meta = GN.extend_oligomer(THIOPHENE, geo3.xyz, 3, dihedral="anti", end="tail")
    assert ext4.source == "extensao"
    assert ext4.connectivity_ok is True
    assert ext4.valence is not None and ext4.valence["ok"] is True
    assert meta["origem"] == "extensao"
    assert meta["parent_n_units"] == 3
    assert meta["target_n_units"] == 4
    assert meta["parent_sha256"] == G.xyz_sha256(geo3.xyz)

    # Os 2 diedros existentes permanecem idênticos e a nova junção entra no quadrante anti (|φ| > 135°).
    ext_degs = [abs(d["final_deg"]) for d in ext4.dihedrals]
    assert len(ext_degs) == 3
    assert all(deg > 135.0 for deg in ext_degs)
    for got, want in zip(ext_degs[:2], parent_degs):
        assert got == pytest.approx(want, abs=0.2)
    assert ext4.dihedrals[-1]["target"] == "anti"
    assert ext4.dihedrals[-1]["quadrant_ok"] is True

    # Medição independente sobre o XYZ final confirma |φ| > 135° em todas as junções.
    _, final_coords = read_xyz_block(ext4.xyz)
    arr = np.asarray(final_coords, dtype=float)
    for d in ext4.dihedrals:
        assert abs(dihedral_deg(arr, *d["atoms"])) > 135.0

    # Validação pós-otimização contra o SMILES de N=4 passa limpa.
    smi4 = build_oligomer(THIOPHENE, 4).smiles
    assert smi4 is not None
    check = check_optimized_geometry(ext4.xyz, smi4)
    assert check["ok"] is True


def test_extend_supports_syn_monomer_head_and_asymmetric_side_chain():
    # N=1 → N=2 com quadrante syn
    geo1 = geometry.build_3d_units(THIOPHENE, 1, method="UFF", seed=42)
    ext2, _ = GN.extend_oligomer(THIOPHENE, geo1.xyz, 1, dihedral="syn", end="tail")
    assert ext2.connectivity_ok is True
    assert len(ext2.dihedrals) == 1
    assert abs(ext2.dihedrals[0]["final_deg"]) < 45.0
    assert ext2.dihedrals[0]["quadrant_ok"] is True

    # Extensão pela ponta head em unidade assimétrica (metoxitiofeno N=2 → N=3)
    geo2 = geometry.build_3d_units(METHOXY_THIOPHENE, 2, method="UFF", dihedral="anti", seed=42)
    ext3, _ = GN.extend_oligomer(METHOXY_THIOPHENE, _shuffle_xyz(geo2.xyz), 2, dihedral="anti", end="head")
    assert ext3.connectivity_ok is True
    assert len(ext3.dihedrals) == 2
    assert all(abs(d["final_deg"]) > 135.0 for d in ext3.dihedrals)


# =========================================================================== #
# Item 3 — Sem sobrescrever (diretório versionado + histórico no store + CLI)
# =========================================================================== #


def test_store_and_output_never_overwrite_previous_geometries(tmp_path: Path):
    home = tmp_path / "home"
    out_dir = tmp_path / "derivadas"
    geo4 = geometry.build_3d_units(THIOPHENE, 4, method="UFF", dihedral="syn", seed=42)
    geo3_orig = geometry.build_3d_units(THIOPHENE, 3, method="UFF", dihedral="anti", seed=42)
    cut3, meta = GN.cut_oligomer(THIOPHENE, geo4.xyz, 4, end="tail", cap="H")

    rec = G.recipe(THIOPHENE, {"builder": "neighbor_cut", "method": "corte", "dihedral": "none"})
    prov_orig = G.provenance(geo3_orig, rec, 3, source="gerada")
    prov_cut = G.provenance(cut3, rec, 3, source="corte", derived_meta=meta)

    # 1) Diretório versionado: duas chamadas geram v1 e v2 sem sobrescrever v1.
    w1 = G.write_derived_output(out_dir, "Tiofeno_N3_corte", cut3, prov_cut)
    w2 = G.write_derived_output(out_dir, "Tiofeno_N3_corte", cut3, prov_cut)
    assert w1["version"] == 1 and w2["version"] == 2
    assert Path(w1["xyz"]).is_file() and Path(w2["xyz"]).is_file()
    assert w1["dir"] != w2["dir"]
    prov_disk = json.loads(Path(w1["provenance"]).read_text(encoding="utf-8"))
    assert prov_disk["origem"] == "corte"
    assert prov_disk["parent_sha256"] == meta["parent_sha256"]

    # 2) Store do estudo: preserva explicitamente a geometria anterior em previous_oligomers.
    entry = G.new_entry(rec)
    G.set_oligomer_preserve(entry, 3, geo3_orig, prov_orig)
    prev = G.set_oligomer_preserve(entry, 3, cut3, prov_cut)
    assert prev is not None
    assert prev["sha256"] == prov_orig["coords_sha256"]
    assert entry["oligomers"]["3"]["provenance"]["previous_sha256"] == prov_orig["coords_sha256"]
    assert len(entry["previous_oligomers"]["3"]) == 1

    G.save_entry(home, "PRJ-TESTE001", entry)
    reloaded = G.load_entry(home, "PRJ-TESTE001", entry["key"])
    assert reloaded is not None
    assert len(reloaded["previous_oligomers"]["3"]) == 1
    assert reloaded["oligomers"]["3"]["provenance"]["origem"] == "corte"
    assert reloaded["oligomers"]["3"]["provenance"]["parent_sha256"] == meta["parent_sha256"]


def test_cli_cut_extend_versioning_and_security_guards(tmp_path: Path, capsys):
    home = tmp_path / "home"
    settings = load_settings(home)
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)

    with db.session() as s:
        proj = S.create_project(s, {"name": "EstudoVizinho", "code": "EV6"})
        S.create_monomer(s, proj, name="Tiofeno", smiles=THIOPHENE, variant="full")

    geo4 = geometry.build_3d_units(THIOPHENE, 4, method="UFF", dihedral="syn", seed=42)
    xyz4 = tmp_path / "n4_syn.xyz"
    xyz4.write_text(geo4.xyz, encoding="utf-8")
    out_dir = tmp_path / "out"

    # Corte N=4 → N=3 via CLI (v1)
    rc1 = cli_main([
        "estudo", "--home", str(home), "geometrias", "cortar", "EV6", "Tiofeno",
        "--de-n", "4", "--xyz", str(xyz4), "--saida", str(out_dir), "--salvar-no-estudo", "--json",
    ])
    assert rc1 == 0
    doc1 = json.loads(capsys.readouterr().out)
    assert doc1["ok"] is True
    assert doc1["origem"] == "corte"
    assert doc1["n_alvo"] == 3
    assert doc1["versao"] == 1
    assert doc1["parent_sha256"] == G.xyz_sha256(geo4.xyz)
    assert all(abs(d["final_deg"]) < 45.0 for d in doc1["diedros"])

    # Novo corte não sobrescreve v1 (gera v2 e preserva v1 no store).
    rc2 = cli_main([
        "estudo", "--home", str(home), "geometrias", "cortar", "EV6", "Tiofeno",
        "--de-n", "4", "--xyz", str(xyz4), "--saida", str(out_dir), "--salvar-no-estudo", "--json",
    ])
    assert rc2 == 0
    doc2 = json.loads(capsys.readouterr().out)
    assert doc2["versao"] == 2
    assert doc2["anterior_preservada_sha256"] == doc1["coords_sha256"]
    assert Path(doc1["xyz"]).is_file() and Path(doc2["xyz"]).is_file()

    # Extensão N=3 → N=4 com --diedro anti via CLI usando o N=3 recém-gerado ou N=3 anti
    geo3_anti = geometry.build_3d_units(THIOPHENE, 3, method="UFF", dihedral="anti", seed=42)
    xyz3 = tmp_path / "n3_anti.xyz"
    xyz3.write_text(geo3_anti.xyz, encoding="utf-8")
    rc3 = cli_main([
        "estudo", "--home", str(home), "geometrias", "estender", "EV6", "Tiofeno",
        "--de-n", "3", "--xyz", str(xyz3), "--diedro", "anti", "--saida", str(out_dir), "--json",
    ])
    assert rc3 == 0
    doc3 = json.loads(capsys.readouterr().out)
    assert doc3["origem"] == "extensao"
    assert doc3["n_alvo"] == 4
    assert doc3["parent_sha256"] == G.xyz_sha256(geo3_anti.xyz)
    assert all(abs(d["final_deg"]) > 135.0 for d in doc3["diedros"])

    # Segurança: recusa link simbólico no --xyz
    sym = tmp_path / "link.xyz"
    sym.symlink_to(xyz4)
    rc_sym = cli_main([
        "estudo", "--home", str(home), "geometrias", "cortar", "EV6", "Tiofeno",
        "--de-n", "4", "--xyz", str(sym), "--saida", str(out_dir), "--json",
    ])
    assert rc_sym == 1
    assert "link" in json.loads(capsys.readouterr().err)["erro"].lower()

    # Erro claro para grafo incompatível (passando N=3 dizendo --de-n 4) e coordenadas NaN
    with pytest.raises(GeometryError):
        GN.cut_oligomer(THIOPHENE, geo3_anti.xyz, 4)
    with pytest.raises(ValueError, match="não finitos"):
        GN.extend_oligomer(THIOPHENE, "2\nbad\nC 0 0 nan\nH 1 0 0\n", 1)
