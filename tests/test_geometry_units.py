"""Construção por unidades e origem padronizada (E15-S01, E15-S02: AC-15-1..5).

Valores esperados escritos à mão a partir do
método de referência (semente 42, 50 conformeros, maior distância entre as pontas, 180° nas unidades ímpares,
ligação de 1,46 Å) e da física do centro de massa, não lidos da implementação.
"""

from __future__ import annotations

from collections import Counter

import numpy as np
import pytest

from polycalc.chem.oligomer import build_oligomer
from polycalc.pipeline import geometry

pytest.importorskip("rdkit")
from rdkit import Chem  # noqa: E402
from rdkit.Chem import AllChem, rdMolDescriptors  # noqa: E402

THIOPHENE = "[*:1]c1ccc([*:2])s1"
# Unidade com cadeia lateral (O-CH3, como a variante capeada) e dois anéis.
WITH_SIDE = "[*:1]c1cc(OC)c([*:2])s1"
MASS = {"H": 1.00794, "C": 12.0107, "N": 14.0067, "O": 15.9994, "F": 18.9984, "S": 32.065}


def parse(xyz: str):
    lines = xyz.strip().splitlines()
    n = int(lines[0])
    rows = [line.split() for line in lines[2:2 + n]]
    return [r[0] for r in rows], np.array([[float(x) for x in r[1:4]] for r in rows])


def formula_counts(smiles: str) -> Counter:
    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    return Counter(a.GetSymbol() for a in mol.GetAtoms())


def build(template=THIOPHENE, n=4, **kw):
    return geometry.build_3d_units(template, n, method=kw.pop("method", "UFF"), **kw)


# ---------------------------------------------------------------- AC-15-1


def test_ac15_1_unit_is_the_most_stretched_of_50_conformers_with_seed_42():
    result = build(THIOPHENE, 1)
    mol = Chem.AddHs(Chem.MolFromSmiles(THIOPHENE.replace("[*:1]", "[Fr]").replace("[*:2]", "[Cs]")))
    params = AllChem.ETKDGv3()
    params.randomSeed = 42
    cids = list(AllChem.EmbedMultipleConfs(mol, numConfs=50, params=params))
    head = next(a.GetNeighbors()[0].GetIdx() for a in mol.GetAtoms() if a.GetSymbol() == "Fr")
    tail = next(a.GetNeighbors()[0].GetIdx() for a in mol.GetAtoms() if a.GetSymbol() == "Cs")
    best = max(float(np.linalg.norm(np.array(mol.GetConformer(c).GetAtomPosition(head))
                                    - np.array(mol.GetConformer(c).GetAtomPosition(tail)))) for c in cids)
    assert result.report()["unit_head_tail_A"] == pytest.approx(best, abs=1e-6)
    assert result.report()["builder"] == "units" and result.seed == 42


# ---------------------------------------------------------------- AC-15-2


@pytest.mark.parametrize(("template", "n"), [(THIOPHENE, 1), (THIOPHENE, 4), (WITH_SIDE, 3)])
def test_ac15_2_formula_matches_the_oligomer_smiles_with_h_on_both_ends(template, n):
    smiles = build_oligomer(template, n).smiles
    result = build(template, n, method="UFF")
    symbols, coords = parse(result.xyz)
    assert Counter(symbols) == formula_counts(smiles)
    assert result.formula == rdMolDescriptors.CalcMolFormula(Chem.AddHs(Chem.MolFromSmiles(smiles)))
    assert result.n_atoms == len(symbols)
    dist = np.linalg.norm(coords[:, None] - coords[None], axis=-1) + np.eye(len(symbols)) * 9
    assert dist.min() > 0.8, "átomos sobrepostos"


def test_ac15_2_odd_units_are_rotated_180_degrees_around_the_growth_axis():
    """Antes da pré-otimização o 3º anel (índice 2) é o 1º repetido e o 2º anel é o espelho girado dele."""
    raw = build(WITH_SIDE, 4, method="none")
    symbols, coords = parse(raw.xyz)
    per_unit = (len(symbols) - 2) // 4  # os 2 H das pontas da cadeia vêm depois dos átomos das unidades
    assert per_unit * 4 + 2 == len(symbols)
    u = [coords[i * per_unit:(i + 1) * per_unit] for i in range(4)]
    step = u[2] - u[0]  # unidades de mesma paridade: só translação, igual para todos os átomos
    assert np.allclose(step, step[0], atol=1e-3)
    assert not np.allclose(u[1] - u[0], (u[1] - u[0])[0], atol=1e-3)  # a ímpar não é só translação


# ---------------------------------------------------------------- AC-15-3


@pytest.mark.parametrize("method", ["UFF", "MMFF94"])
def test_ac15_3_preoptimization_keeps_at_least_90_percent_of_the_end_to_end_distance(method):
    r = build(THIOPHENE, 4, method=method).report()
    assert r["end_to_end_after_A"] >= 0.9 * r["end_to_end_before_A"]
    assert r["end_to_end_before_A"] > 12.0  # 4 tiofenos esticados passam de 12 Å


def test_ac15_3_stretched_builder_is_longer_than_whole_oligomer_embedding():
    units = build(WITH_SIDE, 4, method="UFF")
    whole = geometry.build_3d(build_oligomer(WITH_SIDE, 4).smiles, "UFF", 10, 2000, 42)

    def extent(xyz):
        _, c = parse(xyz)
        return float(np.linalg.norm(c[:, None] - c[None], axis=-1).max())

    assert extent(units.xyz) >= extent(whole.xyz) - 0.5


# ---------------------------------------------------------------- AC-15-4


def test_ac15_4_same_input_same_bytes_and_manifest_records_builder_and_seed():
    a, b = build(WITH_SIDE, 3), build(WITH_SIDE, 3)
    assert a.xyz == b.xyz
    assert a.report()["builder"] == "units" and a.report()["seed"] == 42
    assert build(WITH_SIDE, 3, seed=7).seed == 7


def test_build_3d_entry_point_uses_units_when_the_template_is_given():
    r = geometry.build_3d("ignorado", "UFF", 10, 2000, 42, template=THIOPHENE, n_units=2, builder="units")
    assert r.report()["builder"] == "units"
    r = geometry.build_3d(build_oligomer(THIOPHENE, 2).smiles, "UFF", 10, 2000, 42, builder="whole")
    assert r.report()["builder"] == "whole"


# ---------------------------------------------------------------- AC-15-5


def center_of_mass(symbols, coords):
    m = np.array([MASS[s] for s in symbols])
    return (coords * m[:, None]).sum(0) / m.sum()


@pytest.mark.parametrize("builder_args", [
    {"template": THIOPHENE, "n_units": 3, "builder": "units"},
    {"builder": "whole"},
])
def test_ac15_5_xyz_is_centered_at_the_center_of_mass_with_principal_axes(builder_args):
    smiles = build_oligomer(THIOPHENE, 3).smiles
    result = geometry.build_3d(smiles, "UFF", 10, 2000, 42, **builder_args)
    symbols, coords = parse(result.xyz)
    assert np.linalg.norm(center_of_mass(symbols, coords)) < 1e-4
    m = np.array([MASS[s] for s in symbols])
    inertia = sum(mi * (np.dot(c, c) * np.eye(3) - np.outer(c, c)) for mi, c in zip(m, coords))
    off_diagonal = inertia - np.diag(np.diag(inertia))
    assert np.abs(off_diagonal).max() < 1e-2 * np.diag(inertia).max()
    d = np.diag(inertia)
    assert d[0] <= d[1] <= d[2]  # a cadeia (menor momento) fica em x


def test_ac15_5_centering_does_not_change_any_interatomic_distance():
    xyz = "3\nt\nC 1.0 2.0 3.0\nC 2.5 2.0 3.0\nO 1.0 4.0 3.0\n"
    _, before = parse(xyz)
    _, after = parse(geometry.center_xyz_block(xyz))
    d = lambda c: np.linalg.norm(c[:, None] - c[None], axis=-1)  # noqa: E731
    assert np.allclose(d(before), d(after), atol=1e-5)
