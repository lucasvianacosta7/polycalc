"""Desenho 2D (SVG) com coordenadas de cada átomo, para seleção por clique na interface."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ._rdkit import Chem, rdMolDraw2D, require_rdkit

ATOM_COLORS = {
    "tail": (0.20, 0.45, 0.90),  # [*:1]
    "head": (0.90, 0.35, 0.20),  # [*:2]
}


@dataclass
class AtomPosition:
    idx: int
    symbol: str
    x: float
    y: float
    total_hs: int
    is_aromatic: bool
    selectable: bool
    map_number: int


def depict(
    mol: "Chem.Mol",
    width: int = 640,
    height: int = 420,
    highlight: dict[str, int] | None = None,
    show_indices: bool = True,
    transparent: bool = True,
) -> dict:
    """Devolve ``{"svg": str, "width", "height", "atoms": [AtomPosition...]}``.

    ``highlight`` mapeia "tail"/"head" → índice do átomo a destacar.
    """

    require_rdkit()
    mol = Chem.Mol(mol)
    from rdkit.Chem import rdDepictor  # import local: só necessário aqui

    rdDepictor.SetPreferCoordGen(True)
    rdDepictor.Compute2DCoords(mol)

    drawer = rdMolDraw2D.MolDraw2DSVG(width, height)
    opts = drawer.drawOptions()
    opts.addAtomIndices = show_indices
    opts.annotationFontScale = 0.55
    opts.bondLineWidth = 1.6
    opts.padding = 0.08
    if transparent:
        opts.clearBackground = False

    highlight_atoms: list[int] = []
    colors: dict[int, tuple[float, float, float]] = {}
    for role, idx in (highlight or {}).items():
        if idx is None or idx < 0 or idx >= mol.GetNumAtoms():
            continue
        highlight_atoms.append(idx)
        colors[idx] = ATOM_COLORS.get(role, (0.3, 0.7, 0.3))

    drawer.DrawMolecule(mol, highlightAtoms=highlight_atoms, highlightAtomColors=colors, highlightBonds=[])
    drawer.FinishDrawing()
    svg = drawer.GetDrawingText()

    atoms = []
    for atom in mol.GetAtoms():
        point = drawer.GetDrawCoords(atom.GetIdx())
        atoms.append(
            AtomPosition(
                idx=atom.GetIdx(),
                symbol=atom.GetSymbol(),
                x=round(point.x, 2),
                y=round(point.y, 2),
                total_hs=atom.GetTotalNumHs(),
                is_aromatic=atom.GetIsAromatic(),
                selectable=atom.GetAtomicNum() > 0 and atom.GetTotalNumHs() >= 1,
                map_number=atom.GetAtomMapNum(),
            )
        )
    return {"svg": svg, "width": width, "height": height, "atoms": [asdict(a) for a in atoms]}


def depict_smiles(smiles: str, **kwargs) -> dict:
    from .structure import parse_smiles

    return depict(parse_smiles(smiles), **kwargs)
