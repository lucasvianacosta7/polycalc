"""Unidade repetitiva com wildcards ``[*:1]`` / ``[*:2]``.

Convenção (extraída dos exemplos de referência do laboratório e da função
``identify_wildcards`` do notebook de origem):

- A unidade repetitiva contém **exatamente um** ``[*:1]`` e **exatamente um** ``[*:2]``.
- Cada wildcard tem **exatamente um** vizinho (o átomo de conexão).
- ``[*:1]`` marca a "cauda" (liga-se à unidade anterior) e ``[*:2]`` marca a
  "cabeça" (liga-se à próxima unidade).
- As duas ligações de conexão devem ter o mesmo tipo (nos exemplos de referência: simples).

Fluxo guiado do PolyCalc: o usuário informa o SMILES da unidade monomérica
**sem** wildcards e escolhe dois átomos que possuam ao menos um hidrogênio. O
PolyCalc substitui um H de cada átomo por um wildcard (ligação simples), na
ordem: primeiro átomo → ``[*:1]``, segundo átomo → ``[*:2]``.

Remover os wildcards de uma unidade repetitiva (com reposição implícita de H)
devolve exatamente o oligômero N = 1 do notebook, de modo que o caminho
"seleção de átomos" e o caminho "SMILES com wildcards" são equivalentes e
testáveis entre si.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from ._rdkit import Chem, require_rdkit
from .structure import StructureError, canonical_smiles, parse_smiles

WILDCARD_LABELS = (1, 2)
TAIL_LABEL = 1  # [*:1] — liga-se à unidade anterior
HEAD_LABEL = 2  # [*:2] — liga-se à próxima unidade


@dataclass(frozen=True)
class WildcardSite:
    label: int
    dummy_idx: int
    neighbor_idx: int
    bond_type: str


def identify_wildcards(mol: "Chem.Mol") -> dict[int, WildcardSite]:
    """Localiza exatamente um ``[*:1]`` e um ``[*:2]`` (lógica idêntica ao notebook)."""

    require_rdkit()
    info: dict[int, WildcardSite] = {}
    for atom in mol.GetAtoms():
        if atom.GetAtomicNum() != 0:
            continue
        label = atom.GetAtomMapNum()
        if label not in WILDCARD_LABELS:
            raise StructureError(
                f"Wildcard com rótulo inesperado :{label}. Apenas [*:1] e [*:2] são aceitos.",
                code="WILDCARD_LABEL",
            )
        if label in info:
            raise StructureError(f"Há mais de um wildcard com o rótulo :{label}.", code="WILDCARD_DUPLICATE")
        neighbors = list(atom.GetNeighbors())
        if len(neighbors) != 1:
            raise StructureError(
                f"O wildcard :{label} deve ter exatamente um átomo vizinho.", code="WILDCARD_NEIGHBORS"
            )
        neighbor = neighbors[0]
        bond = mol.GetBondBetweenAtoms(atom.GetIdx(), neighbor.GetIdx())
        info[label] = WildcardSite(label, atom.GetIdx(), neighbor.GetIdx(), str(bond.GetBondType()))

    if set(info) != set(WILDCARD_LABELS):
        raise StructureError(
            "A unidade repetitiva deve conter exatamente um [*:1] e um [*:2].", code="WILDCARD_MISSING"
        )
    if info[1].bond_type != info[2].bond_type:
        raise StructureError(
            "As ligações de [*:1] e [*:2] têm tipos diferentes. Verifique a conectividade pretendida do polímero.",
            code="WILDCARD_BOND_MISMATCH",
        )
    return info


def normalize_unlabeled_wildcards(mol: "Chem.Mol") -> tuple["Chem.Mol", list[str]]:
    """Aceita dois ``*`` sem rótulo e os rotula na ordem de aparição (1, depois 2), com aviso."""

    dummies = [a for a in mol.GetAtoms() if a.GetAtomicNum() == 0]
    if len(dummies) == 2 and all(a.GetAtomMapNum() == 0 for a in dummies):
        rw = Chem.RWMol(mol)
        for label, atom in zip(WILDCARD_LABELS, dummies):
            rw.GetAtomWithIdx(atom.GetIdx()).SetAtomMapNum(label)
        out = rw.GetMol()
        Chem.SanitizeMol(out)
        return out, [
            "Os wildcards não tinham rótulo; o primeiro '*' do SMILES foi tratado como [*:1] (cauda) "
            "e o segundo como [*:2] (cabeça). Confira se a direção está correta."
        ]
    return mol, []


def selectable_atom_indices(mol: "Chem.Mol") -> list[int]:
    """Átomos que podem receber um ponto de conexão: não-wildcard e com ≥ 1 hidrogênio."""

    return [a.GetIdx() for a in mol.GetAtoms() if a.GetAtomicNum() > 0 and a.GetTotalNumHs() >= 1]


def _conjugated(atom) -> bool:
    """Átomo da parte conjugada (anel aromático, ligação dupla ou tripla): por onde a cadeia principal de um polímero
    conjugado costuma passar. Carbono sp3 (cadeia lateral alquílica, CH3) fica de fora."""
    return atom.GetIsAromatic() or any(b.GetBondTypeAsDouble() > 1 for b in atom.GetBonds())


def _ends_rank(mol: "Chem.Mol", dist, a: int, b: int) -> tuple[int, int]:
    """Quanto mais afastadas as pontas na molécula, melhor; no empate, as que ficam ao lado de um heteroátomo do anel
    (no tiofeno, no furano e no pirrol, as posições 2 e 5, por onde esses anéis costumam se ligar)."""
    def hetero_neighbor(i: int) -> int:
        atom = mol.GetAtomWithIdx(i)
        return int(any(n.GetAtomicNum() not in (1, 6) and n.GetIsAromatic() for n in atom.GetNeighbors()))
    return int(dist[a][b]), hetero_neighbor(a) + hetero_neighbor(b)


def suggest_ends(mol: "Chem.Mol") -> tuple[int, int] | None:
    """Pontas sugeridas para uma unidade sem wildcards (R7, G2): o par de átomos com H da parte conjugada mais afastado
    na molécula. É só uma sugestão para conferir na prévia de 2 unidades; ``None`` sem parte conjugada com 2 átomos."""
    require_rdkit()
    candidates = [i for i in selectable_atom_indices(mol) if _conjugated(mol.GetAtomWithIdx(i))]
    if len(candidates) < 2:
        return None
    dist = Chem.GetDistanceMatrix(mol)
    pairs = [(a, b) for k, a in enumerate(candidates) for b in candidates[k + 1:]]
    best = max(pairs, key=lambda ab: (_ends_rank(mol, dist, *ab), -ab[0], -ab[1]))
    return best


def ends_warning(mol: "Chem.Mol", tail_idx: int, head_idx: int) -> str | None:
    """Aviso quando as pontas escolhidas parecem erradas (R7, G2): uma delas fora da parte conjugada (cadeia lateral,
    CH3) havendo parte conjugada, ou as duas mais perto uma da outra que a sugestão (ex.: posições vizinhas no anel).
    Não bloqueia: há unidades em que a escolha é mesmo essa."""
    best = suggest_ends(mol)
    if best is None:
        return None
    if not all(_conjugated(mol.GetAtomWithIdx(i)) for i in (tail_idx, head_idx)):
        return ("Uma das pontas está fora da parte conjugada da unidade (anel ou ligação dupla), por exemplo numa "
                "cadeia lateral. Em polímeros conjugados a ligação costuma passar pela parte conjugada: confira na "
                "prévia de 2 unidades.")
    dist = Chem.GetDistanceMatrix(mol)
    if _ends_rank(mol, dist, tail_idx, head_idx) < _ends_rank(mol, dist, *best):
        return ("Estas pontas ficam mais perto uma da outra que as sugeridas (átomos "
                f"{best[0]} e {best[1]}). Em polímeros conjugados a ligação costuma atravessar a unidade de ponta a "
                "ponta (no tiofeno, posições 2 e 5): confira na prévia de 2 unidades.")
    return None


def build_template_from_selection(monomer: "Chem.Mol", tail_idx: int, head_idx: int) -> "Chem.Mol":
    """Substitui um H do átomo ``tail_idx`` por ``[*:1]`` e um H de ``head_idx`` por ``[*:2]``."""

    require_rdkit()
    n = monomer.GetNumAtoms()
    if any(a.GetAtomicNum() == 0 for a in monomer.GetAtoms()):
        raise StructureError(
            "O SMILES da unidade monomérica já contém wildcards. Use a opção 'SMILES com wildcards'.",
            code="ALREADY_HAS_WILDCARDS",
        )
    for idx in (tail_idx, head_idx):
        if not isinstance(idx, int) or idx < 0 or idx >= n:
            raise StructureError(f"Índice de átomo inválido: {idx}.", code="ATOM_INDEX")
    if tail_idx == head_idx:
        raise StructureError("Selecione dois átomos diferentes.", code="SAME_ATOM")

    rw = Chem.RWMol(monomer)
    for label, idx in ((TAIL_LABEL, tail_idx), (HEAD_LABEL, head_idx)):
        atom = rw.GetAtomWithIdx(idx)
        if atom.GetTotalNumHs() < 1:
            raise StructureError(
                f"O átomo {idx} ({atom.GetSymbol()}) não possui hidrogênio para ser substituído "
                "pelo ponto de conexão. Escolha um átomo com H.",
                code="NO_HYDROGEN",
            )
        if atom.GetNumExplicitHs() > 0:
            atom.SetNumExplicitHs(atom.GetNumExplicitHs() - 1)
        dummy = Chem.Atom(0)
        dummy.SetAtomMapNum(label)
        new_idx = rw.AddAtom(dummy)
        rw.AddBond(idx, new_idx, Chem.BondType.SINGLE)

    template = rw.GetMol()
    try:
        Chem.SanitizeMol(template)
    except Exception as exc:
        raise StructureError(
            "A unidade repetitiva gerada não passou na sanitização do RDKit.", code="SANITIZE_ERROR", detail=str(exc)
        ) from exc
    identify_wildcards(template)
    # Round-trip pelo SMILES, como no notebook (a unidade é sempre armazenada como texto).
    return parse_smiles(canonical_smiles(template))


def strip_wildcards(template: "Chem.Mol") -> tuple["Chem.Mol", dict[int, int]]:
    """Remove ``[*:1]``/``[*:2]`` e devolve (monômero, {rótulo: índice do átomo de conexão})."""

    require_rdkit()
    sites = identify_wildcards(template)
    dummy_indices = sorted(site.dummy_idx for site in sites.values())
    rw = Chem.RWMol(template)
    for idx in sorted(dummy_indices, reverse=True):
        rw.RemoveAtom(idx)
    monomer = rw.GetMol()
    Chem.SanitizeMol(monomer)

    def shifted(old: int) -> int:
        return old - sum(1 for d in dummy_indices if d < old)

    return monomer, {label: shifted(site.neighbor_idx) for label, site in sites.items()}


def smiles_with_atom_map(mol: "Chem.Mol") -> tuple[str, dict[int, int]]:
    """SMILES canônico + mapa {índice no ``mol`` → índice ao reler o SMILES}."""

    smiles = canonical_smiles(mol)
    props = mol.GetPropsAsDict(includePrivate=True, includeComputed=True)
    raw_order = props["_smilesAtomOutputOrder"]
    if isinstance(raw_order, str):  # versões antigas devolvem "[0,1,2,]"
        raw_order = json.loads(raw_order.replace(",]", "]"))
    order = [int(i) for i in raw_order]
    return smiles, {old: new for new, old in enumerate(order)}


@dataclass
class RepeatUnit:
    """Resultado da definição de uma unidade repetitiva."""

    input_smiles: str
    monomer_smiles: str  # SMILES (canônico) da unidade monomérica sem wildcards
    tail_atom_idx: int  # índice no monomer_smiles do átomo ligado a [*:1]
    head_atom_idx: int  # índice no monomer_smiles do átomo ligado a [*:2]
    template_smiles: str  # SMILES canônico com [*:1] e [*:2]
    bond_type: str
    source: str  # "atom_selection" | "wildcard_smiles"
    warnings: list[str] = field(default_factory=list)


def repeat_unit_from_selection(monomer_smiles: str, tail_idx: int, head_idx: int) -> RepeatUnit:
    """Caminho guiado: SMILES do monômero + dois índices de átomo (na ordem do SMILES informado)."""

    monomer = parse_smiles(monomer_smiles)
    template = build_template_from_selection(monomer, tail_idx, head_idx)
    sites = identify_wildcards(template)
    canon_monomer, index_map = smiles_with_atom_map(monomer)
    return RepeatUnit(
        input_smiles=monomer_smiles,
        monomer_smiles=canon_monomer,
        tail_atom_idx=index_map[tail_idx],
        head_atom_idx=index_map[head_idx],
        template_smiles=canonical_smiles(template),
        bond_type=sites[1].bond_type,
        source="atom_selection",
    )


def repeat_unit_from_wildcard_smiles(wildcard_smiles: str) -> RepeatUnit:
    """Caminho de importação: SMILES que já contém ``[*:1]`` e ``[*:2]`` (ex.: os exemplos de referência)."""

    template = parse_smiles(wildcard_smiles)
    template, warnings = normalize_unlabeled_wildcards(template)
    sites = identify_wildcards(template)
    monomer, neighbor_map = strip_wildcards(template)
    canon_monomer, index_map = smiles_with_atom_map(monomer)
    return RepeatUnit(
        input_smiles=wildcard_smiles,
        monomer_smiles=canon_monomer,
        tail_atom_idx=index_map[neighbor_map[1]],
        head_atom_idx=index_map[neighbor_map[2]],
        template_smiles=canonical_smiles(template),
        bond_type=sites[1].bond_type,
        source="wildcard_smiles",
        warnings=warnings,
    )
