"""R7 (G2), pareceres r1 do #58: regras da sugestão das pontas. Moléculas genéricas de livro-texto; nenhum dado de
pesquisa.

- Censor: o carbono de uma carbonila não conta como parte conjugada; as posições 2 e 5 de um anel aromático de 5
  membros com heteroátomo vêm primeiro; a simetria desempata (a sugestão não depende da ordem do SMILES); o aviso
  "mais afastado" só compara pontas no mesmo anel.
- Venustas: com mais de um anel ou grupo conjugado ligado, o PolyCalc não sugere (a cadeia lateral pode ser um anel);
  N e S que ligam unidades (polianilina, PPS) não são chamados de cadeia lateral.
"""
from __future__ import annotations

import pytest

pytest.importorskip("rdkit")
from rdkit import Chem  # noqa: E402

from polycalc.chem.repeat_unit import (  # noqa: E402
    ends_ambiguous,
    ends_warning,
    selectable_atom_indices,
    suggest_ends,
)
from polycalc.chem.structure import parse_smiles  # noqa: E402

SUGGESTED = ["c1ccsc1", "CCCCCCc1ccsc1", "C1COc2cscc2O1", "c1ccccc1", "Cc1ccccc1", "c1ccncc1", "c1cc[nH+]cc1",
             "CC1(C)c2ccccc2-c2ccccc21", "Cn1c2ccccc2c2ccccc21", "c1ccc2c(c1)[nH]c1ccccc12", "O=Cc1ccsc1",
             "O=Cc1ccccc1", "c1cc2cc3ccsc3cc2s1", "C=CC=C"]
# Venustas (#58 r1): anel lateral, grupo conjugado ligado ao anel, N ou S com H no anel, ou dois sistemas de anéis.
AMBIGUOUS = {
    "BDT com tienilas": "c1cc2c(-c3cccs3)c3sccc3c(-c3cccs3)c2s1",
    "9,9-difenilfluoreno": "c1ccc(C2(c3ccccc3)c3ccccc3-c3ccccc32)cc1",
    "3-feniltiofeno": "c1ccc(-c2ccsc2)cc1",
    "3-(4-hexilfenil)tiofeno": "CCCCCCc1ccc(-c2ccsc2)cc1",
    "N-fenilcarbazol": "c1ccc(-n2c3ccccc3c3ccccc32)cc1",
    "anilina": "Nc1ccccc1",
    "tiofenol": "Sc1ccccc1",
    "bitiofeno": "c1ccc(s1)-c1cccs1",
    "3-viniltiofeno": "C=Cc1ccsc1",
    "estireno": "C=Cc1ccccc1",
}


@pytest.mark.parametrize("smiles", SUGGESTED)
def test_suggestion_is_two_distinct_selectable_atoms_and_deterministic(smiles):
    mol = parse_smiles(smiles)
    a, b = suggest_ends(mol)
    assert a != b and {a, b} <= set(selectable_atom_indices(mol))
    assert suggest_ends(parse_smiles(smiles)) == (a, b)
    assert not ends_ambiguous(mol)


@pytest.mark.parametrize("name", list(AMBIGUOUS))
def test_units_with_more_than_one_ring_or_linked_group_get_no_suggestion(name):
    """Pela estrutura só não dá para saber qual anel é lateral: sugerir aí empurrava a ligação para a lateral."""
    mol = parse_smiles(AMBIGUOUS[name])
    assert suggest_ends(mol) is None and ends_ambiguous(mol)
    ring = [i for i in selectable_atom_indices(mol) if mol.GetAtomWithIdx(i).IsInRing()]
    assert ends_warning(mol, ring[0], ring[-1]) is None, "sem sugestão, sem aviso contra a escolha da pessoa"


@pytest.mark.parametrize("end", [0, 3])  # CH3 e CH2 da hexila
def test_side_chain_end_still_warns_in_a_unit_without_suggestion(end):
    """Censor (#58 r2): sem sugestão (dois anéis), a ponta na cadeia lateral ainda avisa."""
    mol = parse_smiles("CCCCCCc1cc(sc1)-c1cccs1")  # 4-hexil-2,2'-bitiofeno genérico
    assert suggest_ends(mol) is None and ends_ambiguous(mol)
    warning = ends_warning(mol, end, 14) or ""
    assert "fora de anel" in warning
    assert warning.endswith("Para trocar, clique na ponta marcada para desmarcar e escolha outro átomo."), \
        "Venustas (#58 r2): sem sugestão não há botão; o texto diz como trocar"
    assert ends_warning(mol, 10, 14) is None, "5 e 5' (anéis diferentes) não avisa"


def test_unit_without_conjugation_or_with_a_single_hydrogen_is_not_ambiguous():
    assert suggest_ends(parse_smiles("CCCC")) is None and not ends_ambiguous(parse_smiles("CCCC"))
    penta = parse_smiles("Cc1cc(C)c(C)c(C)c1C")  # um H só no anel: nada a sugerir, mas não por ambiguidade
    assert suggest_ends(penta) is None and not ends_ambiguous(penta)


def test_thiophene_with_a_carbonyl_side_group_is_suggested_at_2_and_5():
    mol = parse_smiles("O=Cc1ccsc1")
    a, b = suggest_ends(mol)
    assert all(mol.GetAtomWithIdx(i).GetIsAromatic() and "S" in {n.GetSymbol() for n in mol.GetAtomWithIdx(i).GetNeighbors()}
               for i in (a, b)), "posições 2 e 5 do tiofeno, não o CHO"
    assert ends_warning(mol, a, b) is None
    assert "fora de anel" in (ends_warning(mol, 1, a) or ""), "ponta no carbono do CHO avisa"


@pytest.mark.parametrize("smiles", ["CC1(C)c2ccccc2-c2ccccc21", "Cn1c2ccccc2c2ccccc21", "c1ccc2c(c1)[nH]c1ccccc12"])
def test_symmetric_units_get_equivalent_ends_whatever_the_smiles_order(smiles):
    ref = Chem.MolFromSmiles(smiles)
    for root in range(ref.GetNumAtoms()):
        mol = parse_smiles(Chem.MolToSmiles(ref, rootedAtAtom=root, canonical=False))
        rank = list(Chem.CanonicalRankAtoms(mol, breakTies=False))
        a, b = suggest_ends(mol)
        assert rank[a] == rank[b], "fluoreno e carbazol: 2 e 7, não 2 e 6"


def test_ring_warning_only_compares_ends_in_the_same_ring():
    carbazole = parse_smiles("c1ccc2c(c1)[nH]c1ccccc12")
    assert ends_warning(carbazole, 1, 10) is None, "carbazol 3,6 (anéis diferentes) não avisa"
    benzene = parse_smiles("c1ccccc1")
    assert ends_warning(benzene, 0, 1) and ends_warning(benzene, 0, 2), "orto e meta avisam"
    assert ends_warning(benzene, 0, 3) is None, "para não avisa"
    hexyl = parse_smiles("CCCCCCc1ccsc1")
    assert ends_warning(hexyl, 7, 10), "tiofeno 2,4 avisa"


def test_fused_five_membered_ring_is_suggested_at_its_two_alpha_positions_and_other_rings_are_not_compared():
    """Isotianafteno (benzo[c]tiofeno, genérico): as posições 1 e 3, ao lado do S, vêm antes do par mais afastado no
    benzeno; uma ponta no benzeno e outra no tiofeno (anéis diferentes) não recebe o aviso "mais afastado"."""
    mol = parse_smiles("c1ccc2cscc2c1")
    a, b = suggest_ends(mol)
    assert all("S" in {n.GetSymbol() for n in mol.GetAtomWithIdx(i).GetNeighbors()} for i in (a, b))
    assert ends_warning(mol, 1, a) is None, "anéis diferentes: não compara"
    assert ends_warning(mol, 1, 2), "as duas no benzeno, vizinhas: avisa"


def test_acyclic_double_bond_counts_as_conjugated():
    assert suggest_ends(parse_smiles("C=CC=C")) == (0, 3), "butadieno: pontas nos CH2 das duplas"


def test_charged_ring_nitrogen_is_not_suggested_as_an_end():
    mol = parse_smiles("c1cc[nH+]cc1")  # piridínio genérico
    assert all(mol.GetAtomWithIdx(i).GetSymbol() == "C" for i in suggest_ends(mol)), "não o N+"


def test_heteroatom_bridging_the_ring_is_not_called_a_side_chain():
    """Venustas (#58 r1): N ou S ligado ao anel pode ser a ponta (polianilina, PPS); o aviso não o chama de lateral."""
    from polycalc.chem import repeat_unit as ru

    aniline = parse_smiles("Nc1ccccc1")
    assert ru._end_ok(aniline, 0) and not ru._end_ok(parse_smiles("Cc1ccccc1"), 0)
    thiophenol = parse_smiles("Sc1ccccc1")
    assert ru._end_ok(thiophenol, 0)
