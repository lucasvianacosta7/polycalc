"""Leitura, validação e descrição de estruturas a partir de SMILES.

A validação segue o notebook de origem (célula de propagação):
``Chem.MolFromSmiles`` com sanitização. Aqui separamos o erro de sintaxe do
erro de sanitização (valência, aromaticidade) para dar uma mensagem
compreensível ao usuário, sem alterar a estrutura informada.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ._rdkit import Chem, Descriptors, rdMolDescriptors, require_rdkit


class StructureError(ValueError):
    """Estrutura inválida, com mensagem destinada ao usuário (pt-BR)."""

    def __init__(self, message: str, *, code: str = "INVALID_STRUCTURE", detail: str | None = None):
        super().__init__(message)
        self.code = code
        self.detail = detail


_VALENCE_RE = re.compile(r"[Vv]alence for atom # ?(\d+) (\w+),? (\d+)")
_KEKULIZE_RE = re.compile(r"Can't kekulize mol")


def _translate_sanitize_error(exc: Exception) -> StructureError:
    text = str(exc)
    match = _VALENCE_RE.search(text)
    if match:
        idx, symbol, valence = match.groups()
        return StructureError(
            f"Valência inválida no átomo {idx} ({symbol}): valência {valence} acima do permitido. "
            "Verifique ligações e cargas formais nessa posição.",
            code="VALENCE_ERROR",
            detail=text,
        )
    if _KEKULIZE_RE.search(text):
        return StructureError(
            "Não foi possível atribuir um padrão de ligações (kekulização) ao sistema aromático. "
            "Verifique se anéis aromáticos e heteroátomos (ex.: [nH]) estão escritos corretamente.",
            code="KEKULIZE_ERROR",
            detail=text,
        )
    return StructureError(
        "O RDKit não conseguiu sanitizar a estrutura (valências/aromaticidade).",
        code="SANITIZE_ERROR",
        detail=text,
    )


def parse_smiles(smiles: str) -> "Chem.Mol":
    """Interpreta e sanitiza um SMILES. Lança :class:`StructureError` com mensagem amigável."""

    require_rdkit()
    if smiles is None or not str(smiles).strip():
        raise StructureError("O SMILES está vazio.", code="EMPTY_SMILES")
    smiles = str(smiles).strip()

    raw = Chem.MolFromSmiles(smiles, sanitize=False)
    if raw is None:
        raise StructureError(
            "SMILES com erro de sintaxe: verifique parênteses, números de fechamento de anel e colchetes.",
            code="SYNTAX_ERROR",
        )
    try:
        Chem.SanitizeMol(raw)
    except Exception as exc:  # RDKit lança tipos variados
        raise _translate_sanitize_error(exc) from exc

    # Mesmo caminho do notebook: a molécula usada daqui em diante é a de MolFromSmiles.
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:  # pragma: no cover - redundante com o bloco acima
        raise StructureError("O RDKit não conseguiu interpretar a estrutura.", code="INVALID_SMILES")
    return mol


def canonical_smiles(mol: "Chem.Mol") -> str:
    return Chem.MolToSmiles(mol, canonical=True, isomericSmiles=True)


def count_wildcards(mol: "Chem.Mol") -> int:
    return sum(1 for atom in mol.GetAtoms() if atom.GetAtomicNum() == 0)


@dataclass
class StructureSummary:
    canonical_smiles: str
    formula: str
    molecular_weight: float | None
    heavy_atoms: int
    n_atoms: int
    n_wildcards: int
    n_fragments: int
    formal_charge: int
    radical_electrons: int
    warnings: list[str] = field(default_factory=list)


def summarize(mol: "Chem.Mol") -> StructureSummary:
    require_rdkit()
    n_wild = count_wildcards(mol)
    warnings: list[str] = []
    n_frag = len(Chem.GetMolFrags(mol))
    if n_frag > 1:
        warnings.append(f"A estrutura contém {n_frag} fragmentos desconectados.")
    radicals = int(Descriptors.NumRadicalElectrons(mol))
    if radicals:
        warnings.append(f"A estrutura contém {radicals} elétron(s) desemparelhado(s) (radical).")
    charge = int(Chem.GetFormalCharge(mol))
    return StructureSummary(
        canonical_smiles=canonical_smiles(mol),
        formula=rdMolDescriptors.CalcMolFormula(mol),
        molecular_weight=None if n_wild else float(Descriptors.MolWt(mol)),
        heavy_atoms=mol.GetNumHeavyAtoms(),
        n_atoms=mol.GetNumAtoms(),
        n_wildcards=n_wild,
        n_fragments=n_frag,
        formal_charge=charge,
        radical_electrons=radicals,
        warnings=warnings,
    )
