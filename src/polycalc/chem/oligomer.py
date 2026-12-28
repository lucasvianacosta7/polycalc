"""Geração de oligômeros lineares a partir da unidade repetitiva.

``generate_oligomer`` segue a função homônima da célula "SMILES" do
notebook de origem (GENERIC POLYMER OLIGOMER GENERATOR), que gerou os
oligômeros de referência do laboratório:

- regra de conexão: ``[*:2]`` da unidade *i* liga-se a ``[*:1]`` da unidade *i+1*;
- todos os wildcards são removidos após a conexão;
- as extremidades são terminadas por hidrogênio (H implícitos recalculados pelo RDKit);
- a estrutura é sanitizada, verificada como um único fragmento e validada por round-trip.

Duas correções sobre o notebook, sem efeito nas unidades que ele já montava certo: a ponta que é um átomo entre
colchetes ou um heteroátomo aromático recebe o H que o RDKit não completa sozinho (``end_hydrogens``), e o centro
quiral ligado à unidade vizinha mantém a configuração da unidade.

Não altere esta função sem atualizar os testes de regressão
(``tests/test_chem_reference.py``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ._rdkit import Chem, Descriptors, require_rdkit
from .repeat_unit import cap_wildcard, end_hydrogens, identify_wildcards, remove_end_hydrogens
from .structure import StructureError, formal_charge_warnings, parse_smiles

PROPAGATION_RULE = "[*:2] da unidade i liga-se a [*:1] da unidade i+1; wildcards removidos"
END_GROUP_TREATMENT = "hydrogen"  # extremidades terminadas em H (ver repeat_unit.end_hydrogens)
GENERATOR_ID = "polycalc.chem.oligomer.generate_oligomer"
GENERATOR_VERSION = "1.1"  # 1.0: ponta entre colchetes sem H e centro quiral de conexão que podia inverter
GENERATOR = f"{GENERATOR_ID}@{GENERATOR_VERSION}"


def generate_oligomer(base_mol: "Chem.Mol", oligomer_size: int) -> str:
    """Gera o SMILES canônico de um oligômero linear com ``oligomer_size`` unidades idênticas."""

    require_rdkit()
    if oligomer_size < 1:
        raise ValueError("Oligomer size must be at least 1.")

    atom_count = base_mol.GetNumAtoms()
    wildcard_info = identify_wildcards(base_mol)

    dummy_1, neighbor_1, bond_type_1 = (
        wildcard_info[1].dummy_idx,
        wildcard_info[1].neighbor_idx,
        base_mol.GetBondBetweenAtoms(wildcard_info[1].dummy_idx, wildcard_info[1].neighbor_idx).GetBondType(),
    )
    dummy_2, neighbor_2, bond_type_2 = (
        wildcard_info[2].dummy_idx,
        wildcard_info[2].neighbor_idx,
        base_mol.GetBondBetweenAtoms(wildcard_info[2].dummy_idx, wildcard_info[2].neighbor_idx).GetBondType(),
    )

    if bond_type_1 != bond_type_2:
        raise ValueError(
            "The attachment bonds of [*:1] and [*:2] have different bond types. "
            "Check the intended polymer connectivity."
        )
    end_hs = end_hydrogens(base_mol, oligomer_size)

    # Assemble identical copies of the repeat unit.
    combined = Chem.Mol(base_mol)
    for _ in range(1, oligomer_size):
        combined = Chem.CombineMols(combined, base_mol)

    editable = Chem.RWMol(combined)

    # Connect consecutive repeat units.
    for unit_index in range(oligomer_size - 1):
        current_offset = unit_index * atom_count
        next_offset = (unit_index + 1) * atom_count
        current_chain_atom = neighbor_2 + current_offset
        next_tail_atom = neighbor_1 + next_offset
        editable.AddBond(current_chain_atom, next_tail_atom, bond_type_1)

    # Chain ends: the wildcard becomes the terminal H where RDKit would not add it.
    last_offset = (oligomer_size - 1) * atom_count
    kept = {
        dummy
        for dummy, neighbor, count in (
            (dummy_1, neighbor_1, end_hs[1]),
            (dummy_2 + last_offset, neighbor_2 + last_offset, end_hs[2]),
        )
        if cap_wildcard(editable, dummy, neighbor, count)
    }

    # Remove every other wildcard atom (descending indices prevent index shifts).
    replaced_by = {}  # wildcard -> atom of the next/previous unit that takes its place
    for unit_index in range(oligomer_size):
        offset = unit_index * atom_count
        replaced_by[dummy_1 + offset] = neighbor_2 + offset - atom_count
        replaced_by[dummy_2 + offset] = neighbor_1 + offset + atom_count
    chiral = _chiral_link_atoms(combined, {k: v for k, v in replaced_by.items() if k not in kept})
    for atom in editable.GetAtoms():
        atom.SetIntProp("_chainIdx", atom.GetIdx())
    for atom_index in sorted(set(replaced_by) - kept, reverse=True):
        editable.RemoveAtom(atom_index)
    _restore_chirality(editable, chiral)

    oligomer = editable.GetMol()

    # Check chemical valences and sanitize the generated structure.
    Chem.SanitizeMol(oligomer)
    if kept:
        oligomer = remove_end_hydrogens(oligomer)

    # A linear oligomer must be a single connected molecule.
    fragments = Chem.GetMolFrags(oligomer)
    if len(fragments) != 1:
        raise ValueError(f"Expected one connected molecule; found {len(fragments)}.")

    result_smiles = Chem.MolToSmiles(oligomer, canonical=True, isomericSmiles=True)

    # Round-trip validation.
    check_mol = Chem.MolFromSmiles(result_smiles)
    if check_mol is None:
        raise ValueError("The generated SMILES failed round-trip validation.")
    if any(atom.GetAtomicNum() == 0 for atom in check_mol.GetAtoms()):
        raise ValueError("The generated oligomer still contains wildcard atoms.")

    return result_smiles


def _chiral_link_atoms(mol: "Chem.Mol", replaced_by: dict[int, int]) -> dict[int, tuple[Any, list[int]]]:
    """Centros quirais ligados a um wildcard: ``{átomo: (marca, vizinhos com o wildcard já trocado pelo novo par)}``."""

    out = {}
    for dummy_idx in replaced_by:
        atom = mol.GetAtomWithIdx(dummy_idx).GetNeighbors()[0]
        if atom.GetChiralTag() != Chem.ChiralType.CHI_UNSPECIFIED:
            order = [b.GetOtherAtomIdx(atom.GetIdx()) for b in atom.GetBonds()]
            out[atom.GetIdx()] = (atom.GetChiralTag(), [replaced_by.get(i, i) for i in order])
    return out


def _restore_chirality(rw: "Chem.RWMol", chiral: dict[int, tuple[Any, list[int]]]) -> None:
    """A marca @/@@ depende da ordem das ligações, e a ligação nova entra no fim da lista: troca ímpar inverte a marca."""

    for atom in rw.GetAtoms():
        if atom.GetIntProp("_chainIdx") not in chiral:
            continue
        tag, before = chiral[atom.GetIntProp("_chainIdx")]
        after = [b.GetOtherAtom(atom).GetIntProp("_chainIdx") for b in atom.GetBonds()]
        order = [before.index(i) for i in after]
        swaps = sum(a > b for i, a in enumerate(order) for b in order[i + 1:])
        atom.SetChiralTag(tag)
        if swaps % 2:
            atom.InvertChirality()


@dataclass
class OligomerBuild:
    n_units: int
    smiles: str | None
    status: str  # "ok" | "ok_with_warnings" | "failed"
    message: str = ""
    warnings: list[str] = field(default_factory=list)
    propagation_rule: str = PROPAGATION_RULE
    end_group_treatment: str = END_GROUP_TREATMENT
    generator: str = GENERATOR


def build_oligomer(template_smiles: str, n_units: int) -> OligomerBuild:
    """Gera um oligômero e devolve status explícito (nunca lança para falhas químicas)."""

    try:
        base = parse_smiles(template_smiles)
        smiles = generate_oligomer(base, n_units)
    except (StructureError, ValueError) as exc:
        return OligomerBuild(n_units=n_units, smiles=None, status="failed", message=str(exc))
    except Exception as exc:  # erros do RDKit (ex.: AtomValenceException)
        return OligomerBuild(n_units=n_units, smiles=None, status="failed", message=f"{type(exc).__name__}: {exc}")

    # Validação adicional (não altera a estrutura): radicais indicam que algum átomo
    # de conexão era um átomo entre colchetes sem H implícito.
    warnings: list[str] = []
    mol = Chem.MolFromSmiles(smiles)
    radicals = int(Descriptors.NumRadicalElectrons(mol))
    if radicals:
        warnings.append(
            f"O oligômero gerado tem {radicals} elétron(s) desemparelhado(s); verifique os átomos de conexão."
        )
    warnings.extend(formal_charge_warnings(mol))
    return OligomerBuild(
        n_units=n_units,
        smiles=smiles,
        status="ok_with_warnings" if warnings else "ok",
        warnings=warnings,
    )
