"""Mapa de fragmentos de um homo-oligômero (XYZ pronto): que átomos pertencem a cada unidade repetitiva.

Mapa oficial (regra do elo-ponte): a molécula é cortada nas pontes do grafo (ligações fora de anel) que separam
unidades inteiras. Uma ponte é candidata quando um dos lados tem a composição de k unidades + 1 H da ponta
(1 ≤ k < n). Cortadas as candidatas, cada pedaço tem de ter o grafo da string de referência (a unidade com ``[*:1]`` e
``[*:2]``): sem os dois wildcards no meio da cadeia, com um wildcard trocado por H nas pontas. Se a composição ou um
grafo não bater, a unidade "não casa" e o mapa oficial não sai (nunca um mapa aproximado).

Caminho alternativo (sistemas de anéis): cada sistema de anéis (anéis fundidos = um só) é um fragmento; os átomos
fora de anel vão para o sistema mais perto pelo grafo e, num empate, para o que vem antes no sentido de leitura da
cadeia. Uma unidade = k sistemas seguidos. O caminho só vale depois de uma conferência contra o mapa oficial num XYZ
em que os dois funcionam: ela diz se algum sentido de leitura dá exatamente as unidades do mapa oficial, quantos
sistemas cabem numa unidade e a assinatura (elementos sem H de cada sistema da unidade), e confere que o caminho,
só com esses dois dados, refaz o mapa oficial nesse XYZ. Ao usar o caminho, o sentido é o que repete a assinatura;
se os dois sentidos a repetem com mapas diferentes, o mapa não sai.

Ligações pelas distâncias, como em ``chem.torsions``. Índices internos começam em 0; quem chama declara a base.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any, Sequence

from ._rdkit import Chem, require_rdkit
from .connectivity import _skeleton
from .repeat_unit import identify_wildcards
from .structure import StructureError, canonical_smiles, parse_smiles
from .torsions import Geometry, _ring_systems, bridges

RULE_BRIDGE = ("elo-ponte: cortes nas pontes do grafo que separam k unidades inteiras (+1 H da ponta); cada pedaço "
               "com o grafo da unidade de referência")
RULE_RINGS = ("sistemas de anéis: átomo fora de anel no sistema mais perto pelo grafo (empate: o que vem antes no "
              "sentido de leitura); k sistemas seguidos por unidade, como na conferência citada")
AGREE = "concorda"
# Com 1 unidade a conferência não testa nenhuma junção; com 2, não há grupo do meio, que é o que map_by_rings compara
# nos alvos maiores. Uma conferência num XYZ menor concordaria sem conferir nada.
MIN_CONFER_UNITS = 3
DISAGREE = "discorda"


class FragmentError(ValueError):
    """O mapa não sai por este caminho; a mensagem diz por quê."""


@dataclass
class UnitReference:
    """A string de referência (unidade com ``[*:1]``/``[*:2]``) e os grafos que um pedaço pode ter."""

    smiles: str
    canonical: str
    composition: Counter
    internal: str  # sem os dois wildcards (unidade do meio)
    ends: frozenset[str]  # um wildcard trocado por H (unidade da ponta)
    single: str  # os dois trocados por H (n = 1)


@dataclass
class FragmentMap:
    rule: str
    fragments: list[list[int]]  # base 0, uma lista por unidade, na ordem da cadeia
    cuts: list[tuple[int, int]] = field(default_factory=list)
    ties: int = 0


def _unit_variant(template: "Chem.Mol", to_h: Sequence[int]) -> str:
    """Grafo da unidade com os wildcards ``to_h`` trocados por H e os outros removidos."""
    sites = identify_wildcards(template)
    rw = Chem.RWMol(Chem.AddHs(template))  # AddHs acrescenta os H no fim: os índices dos wildcards não mudam
    drop = []
    for label, site in sites.items():
        if label in to_h:
            atom = rw.GetAtomWithIdx(site.dummy_idx)
            atom.SetAtomicNum(1)
            atom.SetAtomMapNum(0)
        else:
            drop.append(site.dummy_idx)
    for idx in sorted(drop, reverse=True):
        rw.RemoveAtom(idx)
    return _skeleton(rw.GetMol())


def unit_reference(smiles: str) -> UnitReference:
    """Lê a unidade (exatamente um ``[*:1]`` e um ``[*:2]``); ``FragmentError`` com o motivo se não der."""
    require_rdkit()
    try:
        template = parse_smiles(smiles)
        identify_wildcards(template)
    except StructureError as exc:
        raise FragmentError(f"Unidade de referência: {exc}") from exc
    with_h = Chem.AddHs(template)
    composition = Counter(a.GetSymbol() for a in with_h.GetAtoms() if a.GetAtomicNum() > 0)
    return UnitReference(smiles=smiles.strip(), canonical=canonical_smiles(template), composition=composition,
                         internal=_unit_variant(template, ()),
                         ends=frozenset({_unit_variant(template, (1,)), _unit_variant(template, (2,))}),
                         single=_unit_variant(template, (1, 2)))


def _piece_key(geo: Geometry, atoms: Sequence[int]) -> str:
    local = {a: i for i, a in enumerate(atoms)}
    rw = Chem.RWMol()
    for a in atoms:
        rw.AddAtom(Chem.Atom(geo.symbols[a]))
    for a in atoms:
        for b in geo.adj[a]:
            if b in local and a < b:
                rw.AddBond(local[a], local[b], Chem.BondType.SINGLE)
    return _skeleton(rw.GetMol())


def _components(adj: Sequence[set[int]], cut: set[tuple[int, int]]) -> list[list[int]]:
    seen = [False] * len(adj)
    out = []
    for s in range(len(adj)):
        if seen[s]:
            continue
        seen[s] = True
        comp, stack = [s], [s]
        while stack:
            u = stack.pop()
            for v in adj[u]:
                if not seen[v] and (min(u, v), max(u, v)) not in cut:
                    seen[v] = True
                    comp.append(v)
                    stack.append(v)
        out.append(sorted(comp))
    return out


def _one_molecule(geo: Geometry) -> None:
    if len(_components(geo.adj, set())) != 1:
        raise FragmentError("O XYZ tem mais de uma molécula (pedaços sem ligação entre si).")


def _subtree_counts(geo: Geometry, elements: list[str]) -> tuple[list[int], list[list[int]]]:
    """Árvore de busca em profundidade (sem recursão): o pai de cada átomo e a composição da subárvore de cada um
    (contagem por elemento). Com ela, os dois lados de cada ponte saem em tempo linear."""
    n = len(geo.symbols)
    col = {e: i for i, e in enumerate(elements)}
    parent, order, seen = [-1] * n, [], [False] * n
    seen[0] = True
    stack = [0]
    while stack:
        u = stack.pop()
        order.append(u)
        for v in geo.adj[u]:
            if not seen[v]:
                seen[v], parent[v] = True, u
                stack.append(v)
    counts = [[0] * len(elements) for _ in range(n)]
    for u in range(n):
        counts[u][col[geo.symbols[u]]] = 1
    for u in reversed(order):
        if parent[u] >= 0:
            up = counts[parent[u]]
            for i, c in enumerate(counts[u]):
                up[i] += c
    return parent, counts


def _chain_order(adj: Sequence[set[int]], pieces: list[list[int]]) -> list[list[int]] | None:
    """Pedaços na ordem da cadeia (começa pela ponta que tem o menor átomo); ``None`` se não formam uma cadeia."""
    if len(pieces) == 1:
        return pieces
    owner = {a: k for k, piece in enumerate(pieces) for a in piece}
    near: list[set[int]] = [set() for _ in pieces]
    for k, piece in enumerate(pieces):
        for a in piece:
            near[k] |= {owner[b] for b in adj[a] if owner[b] != k}
    ends = [k for k, s in enumerate(near) if len(s) == 1]
    if len(ends) != 2 or any(len(s) not in (1, 2) for s in near):
        return None
    path, prev = [min(ends, key=lambda k: pieces[k][0])], -1
    while len(path) < len(pieces):
        nxt = [k for k in near[path[-1]] if k != prev]
        if not nxt:  # chegou à outra ponta antes de passar por todos: havia um ciclo à parte
            return None
        prev = path[-1]
        path.append(nxt[0])
    return [pieces[k] for k in path]


def map_by_unit(geo: Geometry, unit: UnitReference) -> FragmentMap:
    """Mapa oficial (elo-ponte). ``FragmentError`` quando a unidade não casa com o XYZ."""
    total = Counter(geo.symbols)
    size = sum(unit.composition.values())
    n_units = (len(geo.symbols) - 2) // size
    expected = Counter({e: c * n_units for e, c in unit.composition.items()})
    expected["H"] += 2
    if n_units < 1 or total != expected:
        raise FragmentError("A composição do XYZ não é n × unidade de referência + 2 H das pontas: a unidade não "
                            "casa com a estrutura.")
    _one_molecule(geo)
    elements = sorted(total)
    unit_vec = [unit.composition.get(e, 0) for e in elements]
    total_vec = [total[e] for e in elements]
    h_col = elements.index("H")
    parent, counts = _subtree_counts(geo, elements)
    ring_free = bridges(geo.adj)
    cuts: set[tuple[int, int]] = set()
    for v, p in enumerate(parent):
        bond = (min(p, v), max(p, v))
        if p < 0 or bond not in ring_free:
            continue
        for side in (counts[v], [t - s for t, s in zip(total_vec, counts[v])]):
            k, rest = divmod(sum(side) - 1, size)
            if rest == 0 and 1 <= k < n_units and side == [k * u + (i == h_col) for i, u in enumerate(unit_vec)]:
                cuts.add(bond)
                break
    pieces = _components(geo.adj, cuts)
    if len(pieces) != n_units:
        raise FragmentError(f"Os cortes nas pontes deram {len(pieces)} pedaços para {n_units} unidades: a unidade "
                            "não casa com a estrutura.")
    ordered = _chain_order(geo.adj, pieces)
    if ordered is None:
        raise FragmentError("Os pedaços não formam uma cadeia linear: a unidade não casa com a estrutura.")
    for k, piece in enumerate(ordered):
        key = _piece_key(geo, piece)
        if n_units == 1:
            ok = key == unit.single
        elif k in (0, n_units - 1):
            ok = key in unit.ends
        else:
            ok = key == unit.internal
        if not ok:
            raise FragmentError(f"O pedaço {k + 1} (de {n_units}) não tem o grafo da unidade de referência: a "
                                "unidade não casa com a estrutura.")
    return FragmentMap(RULE_BRIDGE, ordered, sorted(cuts))


@dataclass
class RingSystems:
    """Sistemas de anéis na ordem da cadeia: os átomos de cada um sem empate e, para cada átomo num empate de
    distância, as posições (na ordem da cadeia) dos sistemas empatados."""

    core: list[list[int]]
    ties: dict[int, set[int]]

    def fragments(self, reverse: bool = False) -> list[list[int]]:
        """Fragmentos lidos num sentido (``reverse``: da outra ponta); o empate vai para o que vem antes nele."""
        out = [list(atoms) for atoms in self.core]
        for atom, places in self.ties.items():
            out[max(places) if reverse else min(places)].append(atom)
        frags = [sorted(f) for f in out]
        return frags[::-1] if reverse else frags


def ring_systems(geo: Geometry) -> RingSystems:
    sys_of = _ring_systems(geo.adj, bridges(geo.adj))
    n_sys = max(sys_of, default=-1) + 1
    if n_sys == 0:
        raise FragmentError("O XYZ não tem anel: o caminho por sistemas de anéis não se aplica.")
    _one_molecule(geo)
    dist = [-1] * len(sys_of)
    owners: list[set[int]] = [set() for _ in sys_of]
    queue: deque[int] = deque()
    for a, s in enumerate(sys_of):
        if s >= 0:
            dist[a], owners[a] = 0, {s}
            queue.append(a)
    while queue:  # busca em largura a partir de todos os anéis: cada átomo guarda os sistemas à menor distância
        u = queue.popleft()
        for v in geo.adj[u]:
            if dist[v] < 0:  # o conjunto é compartilhado (sem cópia) e só trocado por um novo, nunca alterado no lugar
                dist[v], owners[v] = dist[u] + 1, owners[u]
                queue.append(v)
            elif dist[v] == dist[u] + 1 and not owners[u] <= owners[v]:
                owners[v] = owners[v] | owners[u]
    # Ordem da cadeia com cada átomo de empate provisoriamente no sistema de menor número (ele é vizinho dos dois).
    provisional: list[list[int]] = [[] for _ in range(n_sys)]
    for a, found in enumerate(owners):
        provisional[min(found)].append(a)
    ordered = _chain_order(geo.adj, provisional)
    if ordered is None:
        raise FragmentError("Os sistemas de anéis não formam uma cadeia linear (anel pendurado fora do esqueleto?): "
                            "o caminho por anéis não se aplica.")
    place = {min(owners[piece[0]]): k for k, piece in enumerate(ordered)}
    core: list[list[int]] = [[] for _ in range(n_sys)]
    ties: dict[int, set[int]] = {}
    for a in range(len(sys_of)):
        places = {place[s] for s in owners[a]}
        if len(places) == 1:
            core[places.pop()].append(a)
        else:
            ties[a] = places
    return RingSystems(core, ties)


def _heavy(geo: Geometry, atoms: Sequence[int]) -> str:
    counts = Counter(geo.symbols[a] for a in atoms if geo.symbols[a] != "H")
    return "".join(f"{e}{counts[e]}" for e in sorted(counts))


def _group(frags: list[list[int]], k: int) -> list[list[int]]:
    return [sorted(a for f in frags[i:i + k] for a in f) for i in range(0, len(frags), k)]


def confer(geo: Geometry, unit: UnitReference) -> dict[str, Any]:
    """Conferência do caminho por anéis contra o mapa oficial no mesmo XYZ (o oficial tem de sair).

    Concorda quando, num dos dois sentidos de leitura, grupos de k sistemas seguidos são exatamente as unidades do
    mapa oficial. ``atomos_divergentes`` (base 0): átomos fora do lugar no sentido com menos diferenças."""
    official = map_by_unit(geo, unit)
    if len(official.fragments) < MIN_CONFER_UNITS:
        n = len(official.fragments)
        raise FragmentError(f"Este XYZ tem {n} {'unidade' if n == 1 else 'unidades'}; a conferência pede "
                            f"pelo menos {MIN_CONFER_UNITS}, para que haja uma unidade do meio, entre duas junções, a "
                            "conferir.")
    rings = ring_systems(geo)
    # Os cortes oficiais são pontes (fora de anel) e os pedaços têm o mesmo grafo: cada unidade tem os mesmos anéis.
    n_units, n_sys = len(official.fragments), len(rings.core)
    per_unit = n_sys // n_units
    official_sets = {frozenset(f) for f in official.fragments}
    best: tuple[list[int], list[list[int]]] | None = None
    for reverse in (False, True):
        frags = rings.fragments(reverse)
        wrong = sorted(a for g in _group(frags, per_unit) if frozenset(g) not in official_sets for a in g)
        if best is None or len(wrong) < len(best[0]):
            best = (wrong, frags)
    assert best is not None
    wrong, frags = best
    signature = [_heavy(geo, f) for f in frags[:per_unit]]
    if wrong:
        reason = f"{len(wrong)} átomo(s) caem em outra unidade que no mapa oficial."
    else:
        # O mesmo XYZ lido pelo caminho alternativo, só com o que a conferência registra, tem de dar o mapa oficial.
        # O sentido que deu as unidades oficiais repete a assinatura; o mapa só não sai se o outro também a repetir.
        try:
            map_by_rings(geo, per_unit, signature)
            reason = ""
        except FragmentError as exc:
            reason = str(exc)
    agree = not reason
    return {"resultado": AGREE if agree else DISAGREE, "motivo": reason or None, "unidades": n_units,
            "sistemas_de_aneis": n_sys, "sistemas_por_unidade": per_unit if agree else None,
            "assinatura": signature if agree else None, "atomos_divergentes": wrong,
            "atomos_em_empate": len(rings.ties)}


def map_by_rings(geo: Geometry, per_unit: int, signature: Sequence[str]) -> FragmentMap:
    """Caminho alternativo: grupos de ``per_unit`` sistemas, no sentido de leitura em que cada grupo repete a
    assinatura conferida. As pontas podem trazer outro grupo terminal, então só os grupos do meio são comparados
    (todos, com até duas unidades)."""
    rings = ring_systems(geo)
    n_sys = len(rings.core)
    if per_unit < 1 or n_sys % per_unit:
        raise FragmentError(f"O XYZ tem {n_sys} sistemas de anéis, que não se dividem em grupos de {per_unit} (o "
                            "número por unidade achado na conferência).")
    maps: dict[frozenset[frozenset[int]], list[list[int]]] = {}
    for reverse in (False, True):
        frags = rings.fragments(reverse)
        groups = [frags[i:i + per_unit] for i in range(0, n_sys, per_unit)]
        checked = groups[1:-1] if len(groups) > 2 else groups
        if all([_heavy(geo, f) for f in g] == list(signature) for g in checked):
            units = [sorted(a for f in g for a in f) for g in groups]
            maps.setdefault(frozenset(frozenset(u) for u in units), units[::-1] if reverse else units)
    if not maps:
        raise FragmentError("Nenhum sentido de leitura repete a assinatura conferida: o caminho por anéis não serve "
                            "para este XYZ.")
    if len(maps) > 1:
        raise FragmentError("Os dois sentidos de leitura repetem a assinatura e dão mapas diferentes (um empate de "
                            "distância decide a unidade): o caminho por anéis não decide sozinho.")
    return FragmentMap(RULE_RINGS, next(iter(maps.values())), [], len(rings.ties))


def digest(payload: dict[str, Any]) -> str:
    """SHA-256 do JSON canônico (chaves ordenadas, sem espaços)."""
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
