"""Capeamento das cadeias laterais alquílicas (ADR-001, E02-S01).

Regra: cada subgrafo acíclico só de carbonos sp3, ligado ao resto da molécula por uma única
ligação simples, é uma cadeia lateral. No capeamento ``CH3`` fica só o primeiro carbono (o
ligado ao átomo de ancoragem); no ``H`` a cadeia inteira sai e a ancoragem recebe um H.
O átomo de ancoragem nunca muda (O-alquila → O-CH3, éster → éster metílico, N → N-CH3).

Não é cortado: carbono em anel, carbono ligado a heteroátomo ou halogênio dentro do subgrafo
(ex.: CF3), ponte entre dois átomos (mais de uma ligação externa) e qualquer subgrafo que
encoste num wildcard (cadeia principal sp3).

Só química: nada aqui acessa banco.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ._rdkit import Chem
from .structure import _translate_sanitize_error, parse_smiles

CAPS = ("CH3", "H")


@dataclass
class CappingResult:
    smiles: str
    removed_chains: list[str] = field(default_factory=list)  # fórmula de cada cadeia cortada, ex.: C16H33
    cut_atoms: list[int] = field(default_factory=list)  # índices (no SMILES de entrada) dos átomos removidos


def _is_chain_carbon(atom: "Chem.Atom") -> bool:
    return (atom.GetAtomicNum() == 6 and not atom.GetIsAromatic() and not atom.IsInRing()
            and atom.GetHybridization() == Chem.HybridizationType.SP3)


def _chains(mol: "Chem.Mol") -> list[tuple[int, int, list[int]]]:
    """Cadeias laterais como (ancoragem, primeiro carbono, átomos da cadeia)."""
    seen: set[int] = set()
    chains = []
    for atom in mol.GetAtoms():
        if atom.GetIdx() in seen or not _is_chain_carbon(atom):
            continue
        component, stack = [], [atom]
        seen.add(atom.GetIdx())
        while stack:
            current = stack.pop()
            component.append(current.GetIdx())
            for nb in current.GetNeighbors():
                if nb.GetIdx() not in seen and _is_chain_carbon(nb):
                    seen.add(nb.GetIdx())
                    stack.append(nb)
        inside = set(component)
        external = [bond for idx in component for bond in mol.GetAtomWithIdx(idx).GetBonds()
                    if bond.GetOtherAtomIdx(idx) not in inside]
        if len(external) != 1 or external[0].GetBondType() != Chem.BondType.SINGLE:
            continue
        bond = external[0]
        first = bond.GetBeginAtomIdx() if bond.GetBeginAtomIdx() in inside else bond.GetEndAtomIdx()
        anchor = bond.GetOtherAtomIdx(first)
        if mol.GetAtomWithIdx(anchor).GetAtomicNum() == 0:
            continue
        chains.append((anchor, first, sorted(component)))
    return chains


def _formula(mol: "Chem.Mol", atoms: list[int]) -> str:
    """Fórmula do substituinte (CnH2n+1 numa alquila), com os H reais dos seus carbonos."""
    n_h = sum(mol.GetAtomWithIdx(i).GetTotalNumHs() for i in atoms)
    return f"C{len(atoms) if len(atoms) > 1 else ''}H{n_h}"


def cap_side_chains(smiles: str, cap: str = "CH3") -> CappingResult:
    """Corta as cadeias laterais alquílicas de ``smiles`` (com ou sem wildcards ``[*:n]``)."""
    if cap not in CAPS:
        raise ValueError(f"Capeamento desconhecido: {cap!r}. Use 'CH3' ou 'H'.")
    mol = parse_smiles(smiles)

    removed, cut = [], []
    for anchor, first, atoms in _chains(mol):
        drop = atoms if cap == "H" else [i for i in atoms if i != first]
        if not drop:  # metila com capeamento CH3: nada muda
            continue
        removed.append(_formula(mol, atoms))
        cut.extend(drop)
        if cap == "H":
            a = mol.GetAtomWithIdx(anchor)
            a.SetNumExplicitHs(a.GetNumExplicitHs() + 1)

    editable = Chem.RWMol(mol)
    for idx in sorted(cut, reverse=True):
        editable.RemoveAtom(idx)
    out = editable.GetMol()
    try:
        Chem.SanitizeMol(out)
    except Exception as exc:  # RDKit lança tipos variados
        raise _translate_sanitize_error(exc) from exc
    canonical = Chem.MolToSmiles(Chem.MolFromSmiles(Chem.MolToSmiles(out)))
    return CappingResult(smiles=canonical, removed_chains=removed, cut_atoms=sorted(cut))
