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
from typing import Any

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


def _conjugated(atom: "Chem.Atom") -> bool:
    """Átomo da parte conjugada (anel aromático, ligação dupla ou tripla entre carbonos ou com nitrogênio): por onde a
    cadeia principal de um polímero conjugado costuma passar. Carbono sp3 (cadeia lateral alquílica, CH3) e o carbono
    de uma carbonila (C=O, C=S: aldeído, cetona), com o próprio O ou S, ficam de fora (Censor, #58 r1)."""
    if atom.GetIsAromatic():
        return True
    return atom.GetAtomicNum() not in (8, 16) and any(
        b.GetBondTypeAsDouble() > 1 and b.GetOtherAtom(atom).GetAtomicNum() not in (8, 16) for b in atom.GetBonds())


def _ring_systems(mol: "Chem.Mol") -> list[set[int]]:
    """Sistemas de anéis: anéis que dividem átomos viram um só (fluoreno, carbazol, EDOT, BDT)."""
    systems: list[set[int]] = []
    for ring in mol.GetRingInfo().AtomRings():
        merged = set(ring)
        for other in [s for s in systems if s & merged]:
            merged |= other
            systems.remove(other)
        systems.append(merged)
    return systems


def _main_part(mol: "Chem.Mol") -> set[int] | None:
    """A parte conjugada onde vale sugerir as pontas, ou ``None`` quando ela é ambígua (Venustas, #58 r1).

    - Um sistema de anéis conjugado e nada conjugado fora dele: esse sistema (tiofeno com hexila, fluoreno com metilas).
    - Nenhum anel conjugado: as ligações duplas ou triplas da cadeia (butadieno).
    - Mais de um sistema de anéis conjugado, ou anel e outro grupo conjugado (vinila), ou N, O ou S com H ligado ao
      anel (anilina, tiofenol): ``None``. Pela estrutura só não dá para saber qual é a cadeia principal e qual é a
      lateral (3-feniltiofeno e bitiofeno, BDT com tienilas, 9,9-difenilfluoreno, N-fenilcarbazol)."""
    conj = {a.GetIdx() for a in mol.GetAtoms() if _conjugated(a)}
    rings = [rs for rs in _ring_systems(mol) if rs & conj]
    loose = conj - set().union(*rings) if rings else conj
    hetero = [a.GetIdx() for a in mol.GetAtoms() if a.GetAtomicNum() in (7, 8, 16, 34) and a.GetTotalNumHs() >= 1
              and not a.IsInRing() and any(n.GetIdx() in conj for n in a.GetNeighbors())]
    if not rings:
        return conj or None
    if len(rings) > 1 or loose or hetero:
        return None
    return rings[0] & conj


def _alpha_pairs(mol: "Chem.Mol") -> set[frozenset[int]]:
    """Pares de posições ao lado do heteroátomo de um mesmo anel aromático de 5 membros (no tiofeno, no furano e no
    pirrol, as posições 2 e 5, por onde esses anéis costumam se ligar). Calculado uma vez por molécula (Custos, #58
    r2: antes, cada par varria todos os anéis)."""
    out: set[frozenset[int]] = set()
    for ring in mol.GetRingInfo().AtomRings():
        if len(ring) != 5:
            continue
        for h in ring:
            atom = mol.GetAtomWithIdx(h)
            if atom.GetAtomicNum() == 6 or not atom.GetIsAromatic():
                continue
            side = [n.GetIdx() for n in atom.GetNeighbors() if n.GetIdx() in ring]
            if len(side) == 2:
                out.add(frozenset(side))
    return out


class _Ranker:
    """Distâncias, simetria e pares α de uma molécula, calculados uma vez para todas as comparações de pontas."""

    def __init__(self, mol: "Chem.Mol"):
        self.mol = mol
        self.dist = Chem.GetDistanceMatrix(mol)
        self.sym = list(Chem.CanonicalRankAtoms(mol, breakTies=False))
        self.alpha = _alpha_pairs(mol)

    def rank(self, a: int, b: int) -> tuple[int, int, int, int]:
        return _ends_rank(self.mol, self.dist, self.sym, a, b, self.alpha)

    def best(self, candidates: list[int]) -> tuple[int, int] | None:
        if len(candidates) < 2:
            return None
        pairs = [(a, b) for k, a in enumerate(candidates) for b in candidates[k + 1:]]
        return max(pairs, key=lambda ab: (self.rank(*ab), -ab[0], -ab[1]))


def _ends_rank(mol: "Chem.Mol", dist: Any, sym: list[int], a: int, b: int,
               alpha: set[frozenset[int]]) -> tuple[int, int, int, int]:
    """Ordem das pontas: as duas posições 2 e 5 de um anel aromático de 5 membros com heteroátomo; depois, quanto mais
    afastadas na molécula (em ligações), melhor; no empate, as que ficam ao lado de um heteroátomo do anel e, por fim,
    as equivalentes por simetria (fluoreno e carbazol: 2 e 7), para a sugestão não depender da ordem do SMILES."""
    def hetero_neighbor(i: int) -> int:
        atom = mol.GetAtomWithIdx(i)
        return int(any(n.GetAtomicNum() not in (1, 6) and n.GetIsAromatic() for n in atom.GetNeighbors()))
    return (int(frozenset((a, b)) in alpha), int(dist[a][b]), hetero_neighbor(a) + hetero_neighbor(b),
            int(sym[a] == sym[b]))


def suggest_ends(mol: "Chem.Mol") -> tuple[int, int] | None:
    """Pontas sugeridas para uma unidade sem wildcards (R7, G2): na parte conjugada principal (``_main_part``), o par
    de átomos com H mais bem colocado (``_ends_rank``). É só uma sugestão para conferir na prévia de 2 unidades;
    ``None`` quando a parte principal é ambígua ou não tem 2 átomos com H."""
    require_rdkit()
    main = _main_part(mol)
    if main is None:
        return None
    candidates = [i for i in selectable_atom_indices(mol) if i in main]
    return _Ranker(mol).best(candidates) if len(candidates) >= 2 else None


def ends_ambiguous(mol: "Chem.Mol") -> bool:
    """A unidade tem mais de um anel ou grupo conjugado ligado: o PolyCalc não sugere pontas (a tela diz por quê)."""
    require_rdkit()
    return _main_part(mol) is None and any(_conjugated(a) for a in mol.GetAtoms())


def _end_ok(mol: "Chem.Mol", idx: int) -> bool:
    """Ponta na parte conjugada, ou N, O ou S ligado a ela (polianilina, PPS): nenhuma das duas é cadeia lateral."""
    atom = mol.GetAtomWithIdx(idx)
    return _conjugated(atom) or (atom.GetAtomicNum() in (7, 8, 16, 34)
                                 and any(_conjugated(n) for n in atom.GetNeighbors()))


def ends_warning(mol: "Chem.Mol", tail_idx: int, head_idx: int) -> str | None:
    """Aviso quando as pontas escolhidas parecem erradas (R7, G2): uma delas fora de anel e de ligação múltipla
    (cadeia lateral, CH3), ou as duas no mesmo anel em posições piores que as melhores desse anel (ex.: vizinhas).
    Pontas em anéis diferentes não são comparadas (carbazol 3,6). Unidade ambígua (sem sugestão): só o aviso da cadeia
    lateral, sem comparar posições. Não bloqueia: há unidades em que a escolha é mesmo essa."""
    if not any(_conjugated(a) for a in mol.GetAtoms()):
        return None
    suggested = suggest_ends(mol)
    if not all(_end_ok(mol, i) for i in (tail_idx, head_idx)):
        # Venustas (#58 r2): sem sugestão não há botão no aviso; o texto diz como trocar.
        how = "" if suggested else " Para trocar, clique na ponta marcada para desmarcar e escolha outro átomo."
        return ("Uma das pontas está fora de anel e de ligação dupla ou tripla. Se ela for o fim de uma cadeia "
                "lateral, o polímero sai errado. Confira na prévia de 2 unidades." + how)
    if suggested is None:
        return None
    selectable = set(selectable_atom_indices(mol))
    ranker = _Ranker(mol)
    for ring in mol.GetRingInfo().AtomRings():
        if tail_idx not in ring or head_idx not in ring:
            continue
        best = ranker.best([i for i in ring if i in selectable])
        if best and ranker.rank(tail_idx, head_idx) < ranker.rank(*best):
            # Venustas (#58 r2): sem números; o par do anel podia não ser o do botão (fluoreno, carbazol).
            return ("Neste anel, a ligação costuma passar por outras posições. Sua escolha pode estar certa: confira "
                    "na prévia de 2 unidades se a cadeia continua pelos átomos que você quer.")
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


def end_hydrogens(template: "Chem.Mol", n_units: int) -> dict[int, int]:
    """Quantos H explícitos cada ponta da cadeia precisa no lugar do wildcard: ``{rótulo: H}``.

    O RDKit completa sozinho os H de um átomo escrito sem colchetes (``0`` aqui). Num átomo entre colchetes
    (``[Si]``, ``[N+]``) ou num heteroátomo aromático (``n``) ele não completa, e a ponta sairia sem o H. Esses recebem
    a ordem da ligação cortada, o que devolve a valência que o átomo tem dentro da cadeia.

    Só vale quando não há dúvida: a valência na cadeia é uma das usuais do elemento e a do átomo já cortado não é.
    Fora disso (metal, átomo com vizinho faltando, enxofre que ficaria com valência 4) levanta ``StructureError``.
    """

    sites = identify_wildcards(template)
    same_atom = n_units == 1 and sites[1].neighbor_idx == sites[2].neighbor_idx
    out: dict[int, int] = {}
    for label, site in sites.items():
        atom = template.GetAtomWithIdx(site.neighbor_idx)
        if not atom.GetNoImplicit() and not (atom.GetIsAromatic() and atom.GetAtomicNum() != 6):
            out[label] = 0
            continue
        order = template.GetBondBetweenAtoms(site.dummy_idx, site.neighbor_idx).GetBondTypeAsDouble()
        valence = atom.GetTotalValence()
        usual = _usual_valences(atom)
        if valence not in usual or valence - order * (2 if same_atom else 1) in usual or not order.is_integer():
            raise StructureError(
                f"Não dá para saber quantos hidrogênios pôr no {atom.GetSymbol()} ligado a [*:{label}] na ponta da "
                f"cadeia (N={n_units}): ele tem valência {valence} na unidade repetitiva. Confira as ligações e os "
                "hidrogênios escritos nos colchetes desse átomo. Se estiverem certos, ponha [*:1] e [*:2] em outra "
                "ligação, para a ponta não cair nele.",
                code="END_VALENCE",
            )
        out[label] = int(order)
    return out


def _usual_valences(atom: "Chem.Atom") -> tuple[int, ...]:
    """Valências usuais do elemento; com carga, as do elemento isoeletrônico (N⁺ como C, B⁻ como C)."""

    z = atom.GetAtomicNum() - atom.GetFormalCharge()
    if z in (6, 14, 32, 50):  # Sn(II) também está na lista do RDKit, mas numa cadeia covalente o Sn é tetravalente
        return (4,)
    if z < 1 or z > 118:
        return ()
    return tuple(v for v in Chem.GetPeriodicTable().GetValenceList(z) if v > 0)


def cap_wildcard(rw: "Chem.RWMol", dummy_idx: int, neighbor_idx: int, n_hydrogens: int) -> bool:
    """Põe os H da ponta. ``True``: o próprio wildcard virou o H e não deve ser removido (mantém a quiralidade)."""

    if n_hydrogens == 1:
        dummy = rw.GetAtomWithIdx(dummy_idx)
        dummy.SetAtomicNum(1)
        dummy.SetAtomMapNum(0)
        return True
    atom = rw.GetAtomWithIdx(neighbor_idx)
    atom.SetNumExplicitHs(atom.GetNumExplicitHs() + n_hydrogens)
    return False


def remove_end_hydrogens(mol: "Chem.Mol") -> "Chem.Mol":
    """Devolve à forma implícita os H que ``cap_wildcard`` pôs como átomos (inclusive os de ``[H]/N=C``)."""

    params = Chem.RemoveHsParameters()
    params.removeDefiningBondStereo = True
    return Chem.RemoveHs(mol, params)


def strip_wildcards(
    template: "Chem.Mol", hydrogens: dict[int, int] | None = None
) -> tuple["Chem.Mol", dict[int, int]]:
    """Troca ``[*:1]``/``[*:2]`` por H e devolve (monômero, {rótulo: índice do átomo de conexão}).

    ``hydrogens``: H explícitos de cada ponta; sem ele vale :func:`end_hydrogens`, que recusa o caso duvidoso.
    """

    require_rdkit()
    if hydrogens is None:
        hydrogens = end_hydrogens(template, 1)
    sites = identify_wildcards(template)
    dummy_indices = sorted(site.dummy_idx for site in sites.values())
    rw = Chem.RWMol(template)
    kept = {s.dummy_idx for label, s in sites.items()
            if cap_wildcard(rw, s.dummy_idx, s.neighbor_idx, hydrogens[label])}
    for idx in sorted(set(dummy_indices) - kept, reverse=True):
        rw.RemoveAtom(idx)
    monomer = rw.GetMol()
    Chem.SanitizeMol(monomer)
    if kept:
        monomer = remove_end_hydrogens(monomer)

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
    try:
        monomer, neighbor_map = strip_wildcards(template)
    except StructureError as exc:
        if exc.code != "END_VALENCE":
            raise
        template = parse_smiles(canonical_smiles(template))  # como a unidade é salva, sem os colchetes supérfluos
        try:
            monomer, neighbor_map = strip_wildcards(template)
        except StructureError as doubt:
            # A unidade ainda pode servir com N maior; se não servir, a montagem para com o mesmo motivo.
            monomer, neighbor_map = strip_wildcards(template, {TAIL_LABEL: 0, HEAD_LABEL: 0})
            warnings = [*warnings, str(doubt)]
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
