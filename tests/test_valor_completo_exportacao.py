"""Valor completo até o fim: a exportação não arredonda, e diferenças saem dos valores completos.

- Teste de regressão: o dataset exportado (CSV e XLSX) é recalculado a partir da fonte (os valores guardados) e tem
  de bater **exatamente**, inclusive em empates decimais (…5), negativos e números que o ponto flutuante binário não
  representa (2,675; 1,005).
- Checagens que subtraem valores (salto de energia por unidade, ligação intra-anel entre vizinhos) usam os valores
  completos, não os já arredondados para o relatório.

Só dados sintéticos: valores inventados para cair em empates de arredondamento.
"""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pytest

from polycalc.config import load_settings
from polycalc.db import Database
from polycalc.db.migrate import ensure_schema
from polycalc.parsers.common import ParseResult
from polycalc.services import calculations as C
from polycalc.services import datasets as D
from polycalc.services import series_consistency as SC
from polycalc.services import structures as S

UNIT = "[*:1]c1ccc([*:2])s1"  # tiofeno genérico
# Fonte sintética por N: empates na casa seguinte, negativos e valores sem representação binária exata.
SOURCE = {
    1: {"total_energy_Eh": -10.0000000005, "hl_gap_eV": 2.675, "IP_eV": 0.125, "EA_eV": -0.0005},
    2: {"total_energy_Eh": -19.12345678905, "hl_gap_eV": 1.005, "IP_eV": 7.5, "EA_eV": -2.5},
    3: {"total_energy_Eh": -28.5, "hl_gap_eV": 0.1 + 0.2, "IP_eV": 1e-12, "EA_eV": -1234.56785},
}


def _export(tmp_path: Path):
    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        proj = S.create_project(s, {"name": "Arredondamento", "code": "AR1"})
        mon = S.create_monomer(s, proj, name="Exemplo", smiles=UNIT, variant="full")
        by_n = {o.n_units: o for o in S.generate_oligomers(s, mon.templates[0], sorted(SOURCE))}
        for n, values in SOURCE.items():
            pr = ParseResult(module="xtb")
            for key, value in values.items():
                pr.add(key, value, key.rsplit("_", 1)[-1])
            C.store_parse_result(s, settings, by_n[n], pr, file_roles={}, parameters={},
                                 software={"name": "xtb", "version": "6.6.1"}, source_dir=None, copy_files=False,
                                 job_uid=None, mode="imported")
        ds = D.export_dataset(s, settings, proj.uid, "teste", {"mode": "oligomer", "modules": [{"module": "xtb"}]})
        return dict(ds.files)


def _n_column(header: list) -> str:
    return next(h for h in header if h in ("n_units", "N", "n"))


def test_exported_dataset_recomputed_from_source_matches_exactly(tmp_path: Path):
    files = _export(tmp_path)

    with open(files["csv"], encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == len(SOURCE)
    ncol = _n_column(list(rows[0]))
    for row in rows:
        for key, value in SOURCE[int(row[ncol])].items():
            assert float(row[f"xtb_{key}"]) == value, (key, row[f"xtb_{key}"], value)

    # XLSX: o openpyxl grava cada número uma vez com 16 algarismos significativos ("%.16g"). Só valores que pedem 17
    # algarismos (como 0,1 + 0,2) perdem a última casa binária; o CSV é a cópia exata.
    openpyxl = pytest.importorskip("openpyxl")
    sheet = openpyxl.load_workbook(files["xlsx"], read_only=True)["dataset"]
    table = list(sheet.iter_rows(values_only=True))
    header = list(table[0])
    ncol_x = header.index(_n_column(header))
    for line in table[1:]:
        for key, value in SOURCE[int(line[ncol_x])].items():
            got = line[header.index(f"xtb_{key}")]
            assert got == float("%.16g" % value), (key, got, value)


def test_reference_values_cover_ties_and_17_digit_floats():
    # Garante que a fonte sintética continua exercitando os casos difíceis.
    flat = [v for row in SOURCE.values() for v in row.values()]
    assert any(v < 0 for v in flat)
    assert 2.675 in flat and 1.005 in flat  # empates decimais que o binário guarda um pouco abaixo
    assert any(float("%.16g" % v) != v for v in flat)  # ao menos um valor de 17 algarismos


def test_energy_jump_comes_from_full_increments():
    # Incrementos por unidade 4e-9 e 1,6e-8: arredondados a 8 casas (0 e 2e-8), o salto seria 2e-8;
    # com os valores completos ele é 1,2e-8, que o relatório mostra como 1e-8.
    pts = [{"n": 1, "value": 0.0}, {"n": 2, "value": 4e-9}, {"n": 3, "value": 2e-8}]
    res = SC.check_energy_increments(pts, max_jump_kcal_mol=1e-9, unit="kcal/mol")
    assert len(res["alerts"]) == 1
    alert = res["alerts"][0]
    assert alert["jump"] == pytest.approx(1e-8, abs=1e-15)
    full_jump = (2e-8 - 4e-9) - 4e-9
    assert alert["margin_kcal_mol"] == round(1e-9 - abs(full_jump), 2)


def test_xtb_chain_length_keeps_full_value(tmp_path: Path):
    from polycalc.parsers.xtb import max_interatomic_distance

    xyz = tmp_path / "xtbopt.xyz"
    xyz.write_text("3\nsintetico\nC 0 0 0\nC 1.23456789 0 0\nH 0.5 0.5 0\n")
    assert max_interatomic_distance(xyz) == pytest.approx(1.23456789, abs=1e-12)  # antes: 1.235


def test_torsion_scan_keeps_full_values_and_decides_before_rounding(tmp_path: Path):
    import json
    import math

    from polycalc.parsers.scan import HARTREE_TO_KCAL, parse_xtb_scan

    # Mínimo em 90,004°: arredondado a 2 casas viraria 90,0 e cairia em "syn" (> 90 é anti).
    points = [(0.0, -10.0000123), (45.0, -10.0004567), (90.004, -10.0009999), (135.0, -10.0001234), (179.995, -10.0000789)]
    frames = []
    for ang, e in points:
        rad = math.radians(ang)
        frames.append(f"4\n energy: {e:.7f} gnorm: 0.0001 xtb: 6.6.1\nC 0 1 0\nC 0 0 0\nC 1.5 0 0\n"
                      f"C 1.5 {math.cos(rad)!r} {math.sin(rad)!r}\n")
    (tmp_path / "xtbscan.log").write_text("".join(frames))
    (tmp_path / "dihedral.json").write_text(json.dumps({"atoms": [0, 1, 2, 3], "bond_type": "exemplo"}))
    r = parse_xtb_scan(tmp_path)
    assert not r.errors
    assert r.get("scan_min_dihedral_deg") == pytest.approx(90.004, abs=1e-9)
    assert r.metadata["preferred"] == "anti"
    e_min = min(e for _, e in points)
    assert r.get("scan_barrier_kcal_mol") == pytest.approx((-10.0000123 - e_min) * HARTREE_TO_KCAL, abs=1e-12)
    assert r.get("scan_syn_minus_anti_kcal_mol") == pytest.approx((-10.0000123 - -10.0000789) * HARTREE_TO_KCAL,
                                                                  abs=1e-12)


def test_ring_bond_lengths_keep_full_value():
    pytest.importorskip("rdkit")
    from rdkit import Chem
    from rdkit.Chem import AllChem

    from polycalc.chem import geometry_check as GC
    from polycalc.parsers.geometry import read_xyz_block

    smi = "c1ccsc1"
    mol = Chem.AddHs(Chem.MolFromSmiles(smi))
    assert AllChem.EmbedMolecule(mol, randomSeed=11) == 0
    AllChem.MMFFOptimizeMolecule(mol)
    xyz = Chem.MolToXYZBlock(mol)
    rep = GC.check_optimized_geometry(xyz, smi)
    _, coords_list = read_xyz_block(xyz)
    coords = np.asarray(coords_list, dtype=float)
    assert rep["ring_bonds"]
    for bond in rep["ring_bonds"]:
        u, v = bond["atoms"]
        assert bond["length_A"] == float(np.linalg.norm(coords[u] - coords[v]))
