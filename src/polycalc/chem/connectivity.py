"""Conectividade de um XYZ comparada à de outra estrutura (portões A, C e D do pipeline de produção).

A comparação é do grafo de átomos (elemento + vizinhos, H incluídos), sem ordens de ligação: o XYZ não tem ordens,
e o que se quer saber é se alguma ligação se formou ou rompeu entre o SMILES e a geometria, ou entre a geometria de
entrada e a otimizada. A chave é o SMILES canônico do grafo com todas as ligações simples e nenhum átomo aromático.
"""

from __future__ import annotations

from ._rdkit import Chem, require_rdkit


def _skeleton(mol: "Chem.Mol") -> str:
    rw = Chem.RWMol(mol)
    for atom in rw.GetAtoms():
        atom.SetIsAromatic(False)
        atom.SetFormalCharge(0)
        atom.SetNoImplicit(True)
        atom.SetNumExplicitHs(0)
        atom.SetAtomMapNum(0)
    for bond in rw.GetBonds():
        bond.SetBondType(Chem.BondType.SINGLE)
        bond.SetIsAromatic(False)
    return Chem.MolToSmiles(rw.GetMol(), canonical=True, allHsExplicit=False)


def smiles_skeleton(smiles: str) -> str | None:
    require_rdkit()
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    return _skeleton(Chem.AddHs(mol))


def xyz_skeleton(xyz: str) -> str | None:
    """Grafo do XYZ pelas distâncias (raios covalentes do RDKit). ``None`` se o RDKit não conseguir ler."""
    require_rdkit()
    from rdkit.Chem import rdDetermineBonds

    mol = Chem.MolFromXYZBlock(xyz)
    if mol is None:
        return None
    try:
        rdDetermineBonds.DetermineConnectivity(mol)
    except Exception:  # noqa: BLE001 - RDKit lança tipos variados
        return None
    return _skeleton(mol)


def electron_count(xyz: str, charge: int = 0) -> int | None:
    require_rdkit()
    mol = Chem.MolFromXYZBlock(xyz)
    if mol is None:
        return None
    return sum(a.GetAtomicNum() for a in mol.GetAtoms()) - int(charge)


def same_connectivity_xyz(xyz_a: str, xyz_b: str) -> bool | None:
    a, b = xyz_skeleton(xyz_a), xyz_skeleton(xyz_b)
    if a is None or b is None:
        return None
    return a == b
