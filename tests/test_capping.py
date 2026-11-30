"""Capeamento das cadeias laterais (E02-S01: AC-02-1, AC-02-2; ADR-001; risco R-1).

Os valores esperados foram
escritos à mão (química), não copiados da implementação. A integração usa os quatro polímeros de
``exemplos/polimeros_teste.csv`` (estruturas publicadas).
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

pytestmark = [pytest.mark.rdkit]


def canon(smiles: str) -> str:
    from rdkit import Chem

    return Chem.MolToSmiles(Chem.MolFromSmiles(smiles))


def cap(smiles: str, kind: str = "CH3"):
    from polycalc.chem.capping import cap_side_chains

    return cap_side_chains(smiles, cap=kind)


# ---------------------------------------------------------------- unidade (AC-02-1)


def test_u1_o_alkyl_becomes_o_methyl():
    full = "CCCCCCCCC(CCCCCC)COC1=NC2=C(C(=C(C(=C2[*:1])F)F)C3=CC=C([*:2])S3)N=C1"
    truncated = "COC1=NC2=C(C(=C(C(=C2[*:1])F)F)C3=CC=C([*:2])S3)N=C1"
    assert cap(full).smiles == canon(truncated)


def test_u2_n_alkyl_becomes_n_methyl():
    assert cap("CCCCCCCCC(CCCCCCCC)n1c2ccccc2c2ccccc21").smiles == canon("Cn1c2ccccc2c2ccccc21")


def test_u3_ester_becomes_methyl_ester():
    assert cap("CCCCC(CC)COC(=O)c1ccsc1").smiles == canon("COC(=O)c1ccsc1")


def test_u4_aryl_alkyl_becomes_aryl_methyl():
    assert cap("CCCCC(CC)Cc1ccsc1").smiles == canon("Cc1ccsc1")


@pytest.mark.parametrize(("full", "expected"), [
    ("CCCCCCCCOc1ccsc1", "Oc1ccsc1"),
    ("CCCCCCCCC(CCCCCCCC)n1c2ccccc2c2ccccc21", "[nH]1c2ccccc2c2ccccc21"),
    ("CCCCC(CC)Cc1ccsc1", "c1ccsc1"),
])
def test_u5_h_cap_leaves_hydrogen(full, expected):
    assert cap(full, "H").smiles == canon(expected)


def test_u6_wildcards_keep_their_neighbours():
    from rdkit import Chem

    def sites(smiles):
        mol = Chem.MolFromSmiles(smiles)
        return sorted((a.GetAtomMapNum(), a.GetNeighbors()[0].GetSymbol(), a.GetNeighbors()[0].GetIsAromatic())
                      for a in mol.GetAtoms() if a.GetAtomicNum() == 0)

    full = "[*:1]c1cc(CCCCCC)c([*:2])s1"
    result = cap(full)
    assert result.smiles == canon("[*:1]c1cc(C)c([*:2])s1")
    assert sites(result.smiles) == sites(full) == [(1, "C", True), (2, "C", True)]


def test_u7_result_lists_removed_chains_and_cut_atoms():
    # índices de entrada: C0..C5 (hexila), O6, c7..
    ch3 = cap("CCCCCCOc1ccsc1")
    assert ch3.removed_chains == ["C6H13"]
    assert ch3.cut_atoms == [0, 1, 2, 3, 4]  # o C5 (ligado ao O) fica como CH3
    h = cap("CCCCCCOc1ccsc1", "H")
    assert h.removed_chains == ["C6H13"]
    assert h.cut_atoms == [0, 1, 2, 3, 4, 5]
    assert cap("CCCCCCCCC(CCCCCC)COc1ccsc1").removed_chains == ["C16H33"]


def test_u8_same_molecule_any_atom_order_same_result():
    a = cap("[*:1]c1sc(CCCCCC)cc1OCCCC").smiles
    b = cap("CCCCOc1cc(CCCCCC)sc1[*:1]").smiles
    assert a == b == canon("COc1cc(C)sc1[*:1]")


@pytest.mark.parametrize("bad", ["C1CC", "c1cccc1", "", "Xx"])
def test_u9_invalid_smiles_is_a_friendly_error(bad):
    from polycalc.chem.structure import StructureError

    with pytest.raises(StructureError) as exc:
        cap(bad)
    assert str(exc.value) and "rdkit" not in str(exc.value).lower().split(":")[0]


def test_unknown_cap_kind_is_rejected():
    with pytest.raises(ValueError, match="Capeamento"):
        cap("Cc1ccsc1", "C2H5")


# ---------------------------------------------------------------- bordas


def test_e1_unit_without_side_chain_is_unchanged():
    result = cap("[*:1]c1ccc([*:2])s1")
    assert result.smiles == canon("[*:1]c1ccc([*:2])s1")
    assert result.removed_chains == [] and result.cut_atoms == []


def test_e2_existing_methyl():
    assert cap("Cc1ccsc1").smiles == canon("Cc1ccsc1")
    assert cap("Cc1ccsc1").removed_chains == []
    assert cap("Cc1ccsc1", "H").smiles == canon("c1ccsc1")


@pytest.mark.parametrize(("full", "formula"), [
    ("CCCCCCCCCCC(CCCCCCCC)Cc1ccsc1", "C20H41"),  # 2-octil-dodecila
    ("CCCCC(CC)Cc1ccsc1", "C8H17"),                # 2-etil-hexila
])
def test_e3_branched_chain_becomes_one_methyl(full, formula):
    result = cap(full)
    assert result.smiles == canon("Cc1ccsc1")
    assert result.removed_chains == [formula]


@pytest.mark.parametrize(("full", "expected"), [
    ("CCCCCCSc1ccsc1", "CSc1ccsc1"),
    ("CCCC[Si](CCCC)(CCCC)c1ccsc1", "C[Si](C)(C)c1ccsc1"),
])
def test_e4_s_and_si_alkyl(full, expected):
    assert cap(full).smiles == canon(expected)


@pytest.mark.parametrize("smiles", [
    "C1CCC(CC1)c1ccsc1",       # ciclo-hexila
    "c1ccc2CCCCc2c1",          # anel alifático fundido
    "FC(F)(F)c1ccsc1",         # CF3 não é alquila
    "[*:1]c1cc2CCc3cc([*:2])sc3-c2s1",  # ponte etileno entre anéis
])
def test_e5_rings_and_non_alkyl_are_preserved(smiles):
    assert cap(smiles).smiles == canon(smiles)


def test_e6_alkyl_next_to_wildcard_site():
    assert cap("[*:1]c1sc([*:2])c(CCCCCC)c1CCCCCC").smiles == canon("[*:1]c1sc([*:2])c(C)c1C")


def test_e7_sp3_backbone_between_wildcards_is_not_cut():
    assert cap("[*:1]CC[*:2]").smiles == canon("[*:1]CC[*:2]")


# ---------------------------------------------------------------- integração (AC-02-2)


EXAMPLES = Path(__file__).resolve().parents[1] / "exemplos" / "polimeros_teste.csv"


def example_rows():
    with open(EXAMPLES, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def test_examples_have_the_four_published_polymers():
    assert [r["mol_name"] for r in example_rows()] == ["P3HT", "PTQ10", "PM6", "D18"]


@pytest.mark.parametrize("row", example_rows(), ids=lambda r: r["mol_name"])
def test_i1_capped_examples_build_oligomers_without_alkyl_chains(row):
    from polycalc.chem.identity import compute_identity
    from polycalc.chem.oligomer import build_oligomer

    capped = cap(row["smiles_F*"]).smiles
    assert "CCCC" not in capped and "[*:1]" in capped and "[*:2]" in capped
    for n in (1, 2):
        build = build_oligomer(capped, n)
        assert build.smiles, f"N={n}: {build.message}"
        assert compute_identity(build.smiles).inchikey
