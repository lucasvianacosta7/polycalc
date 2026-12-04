"""Geração de oligômeros lineares a partir da unidade repetitiva.

``generate_oligomer`` é uma reprodução **literal** da função homônima da
célula "SMILES" do notebook de origem (GENERIC POLYMER OLIGOMER
GENERATOR), que gerou os oligômeros de referência do laboratório:

- regra de conexão: ``[*:2]`` da unidade *i* liga-se a ``[*:1]`` da unidade *i+1*;
- todos os wildcards são removidos após a conexão;
- as extremidades são terminadas por hidrogênio (H implícitos recalculados pelo RDKit);
- a estrutura é sanitizada, verificada como um único fragmento e validada por round-trip.

Não altere esta função sem atualizar os testes de regressão
(``tests/test_chem_reference.py``).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ._rdkit import Chem, Descriptors, require_rdkit
from .repeat_unit import identify_wildcards
from .structure import StructureError, formal_charge_warnings, parse_smiles

PROPAGATION_RULE = "[*:2] da unidade i liga-se a [*:1] da unidade i+1; wildcards removidos"
END_GROUP_TREATMENT = "hydrogen"  # extremidades terminadas em H (H implícito do RDKit)
GENERATOR_ID = "polycalc.chem.oligomer.generate_oligomer"
GENERATOR_VERSION = "1.0"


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

    # Remove every wildcard atom (descending indices prevent index shifts).
    wildcard_indices = []
    for unit_index in range(oligomer_size):
        offset = unit_index * atom_count
        wildcard_indices.append(dummy_1 + offset)
        wildcard_indices.append(dummy_2 + offset)
    for atom_index in sorted(wildcard_indices, reverse=True):
        editable.RemoveAtom(atom_index)

    oligomer = editable.GetMol()

    # Check chemical valences and sanitize the generated structure.
    Chem.SanitizeMol(oligomer)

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


@dataclass
class OligomerBuild:
    n_units: int
    smiles: str | None
    status: str  # "ok" | "ok_with_warnings" | "failed"
    message: str = ""
    warnings: list[str] = field(default_factory=list)
    propagation_rule: str = PROPAGATION_RULE
    end_group_treatment: str = END_GROUP_TREATMENT
    generator: str = f"{GENERATOR_ID}@{GENERATOR_VERSION}"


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
