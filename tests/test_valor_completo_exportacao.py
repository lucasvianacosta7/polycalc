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
