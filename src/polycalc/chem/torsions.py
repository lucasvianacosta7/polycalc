"""Torções de uma geometria já pronta (XYZ): girar diedros escolhidos e tabela das torções entre anéis do esqueleto.

Girar: rotação rígida do lado menor da ligação central (b–c) de um diedro a–b–c–d até o ângulo pedido. A ligação não
pode estar num anel (só uma ponte do grafo separa a molécula em dois lados). O resultado é conferido com a medida de
diedro do PolyCalc (``geometry_check.dihedral_deg``, convenção do RDKit) e as ligações têm de ser as mesmas antes e
depois (um lado girado que encosta no outro forma ligação e é recusado).

Tabela: torções entre anéis, uma por ligação que liga dois sistemas de anéis diferentes (anéis fundidos são um sistema
só). As do esqueleto são as do caminho mais longo entre sistemas de anéis; as outras (anel pendurado no esqueleto) são
laterais. Cadeias sem anel (alquilas) não entram. Os quatro átomos de cada torção são os da ligação e, em cada ponta,
o vizinho no próprio anel de maior número atômico (empate: menor índice), como S–C–C–S num bitiofeno.

Ligações pelas distâncias, com os raios covalentes de ``chem.vibmode`` (fator 1,2). Índices internos começam em 0;
quem chama declara a base (0 ou 1) das entradas e das saídas.
"""

from __future__ import annotations

import hashlib
import math
from collections import deque
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np

from .geometry_check import dihedral_deg
from .vibmode import BOND_FACTOR, COVALENT_RADII, SYMBOLS

MAX_ATOMS = 10_000
MIN_DISTANCE = 0.5  # Å; átomos mais próximos que isso não são uma molécula
MAX_NEIGHBORS = 16  # ligações por átomo; com o teto, o total de ligações cresce como n, nunca n²
CHECK_TOL_DEG = 1e-3  # a medida depois da rotação tem de bater com o alvo (a conta é exata até ~1e-10)
CSV_COLUMNS = ("arquivo", "sha256_xyz", "base_indices", "parte", "atomo_a", "atomo_b", "atomo_c", "atomo_d",
               "elementos", "phi_graus", "abs_phi_graus", "desvio_do_plano_graus", "quadrante")


class TorsionError(ValueError):
    """Pedido recusado, com mensagem para quem chamou."""


def plural(k: int, one: str, many: str) -> str:
    return f"{k} {one if k == 1 else many}"


@dataclass
class Geometry:
    symbols: list[str]
    coords: np.ndarray
    title: str = ""
    sha256: str = ""
    adj: list[set[int]] = field(default_factory=list)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_xyz(data: bytes) -> Geometry:
    """XYZ de uma molécula: contagem, título e uma linha por átomo (símbolo e três coordenadas finitas). Um 2º
    quadro (trajetória) ou qualquer linha depois dos átomos é recusado, para a geometria lida não ser a errada."""
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    head = lines[0].split() if lines else []
    if not head or not head[0].isascii() or not head[0].isdigit() or len(head[0]) > 6:
        raise TorsionError("XYZ sem a contagem de átomos na 1ª linha.")
    n = int(head[0])
    if not 1 <= n <= MAX_ATOMS:
        raise TorsionError(f"XYZ com {plural(n, 'átomo', 'átomos')}: aceito de 1 a {MAX_ATOMS}.")
    if len(lines) < 2 + n:
        raise TorsionError(f"XYZ incompleto: a 1ª linha diz {plural(n, 'átomo', 'átomos')} e há "
                           f"{plural(max(0, len(lines) - 2), 'linha', 'linhas')} de átomo.")
    extra = next((k for k, line in enumerate(lines[2 + n:], start=3 + n) if line.strip()), None)
    if extra is not None:
        raise TorsionError(f"XYZ, linha {extra}: há texto depois da última linha de átomo (mais de um quadro, como "
                           "numa trajetória?). Grave só a geometria desejada.")
    symbols: list[str] = []
    coords: list[list[float]] = []
    for k, line in enumerate(lines[2:2 + n], start=3):
        parts = line.split()
        symbol = parts[0].capitalize() if parts else ""
        if symbol not in SYMBOLS:
            raise TorsionError(f"XYZ, linha {k}: elemento não reconhecido ({symbol[:10]!r}).")
        try:
            xyz = [float(v) for v in parts[1:4]]
        except ValueError:
            xyz = []
        if len(xyz) != 3 or not all(math.isfinite(v) for v in xyz):
            raise TorsionError(f"XYZ, linha {k}: faltam as três coordenadas (números finitos).")
        symbols.append(symbol)
        coords.append(xyz)
    geo = Geometry(symbols, np.asarray(coords, dtype=float), lines[1].strip(), sha256_bytes(data))
    geo.adj = bonds(geo.symbols, geo.coords)
    return geo


def write_xyz(symbols: Sequence[str], coords: np.ndarray, title: str) -> str:
    rows = [f"{s:<2} {x:16.10f} {y:16.10f} {z:16.10f}" for s, (x, y, z) in zip(symbols, coords)]
    return "\n".join([str(len(symbols)), title.replace("\n", " "), *rows]) + "\n"


def bonds(symbols: Sequence[str], coords: np.ndarray) -> list[set[int]]:
    """Ligações pelas distâncias (mesmos raios e fator do caráter dos modos); uma linha por vez, sem matriz n × n.
    Átomos sobrepostos (< ``MIN_DISTANCE``) ou com mais de ``MAX_NEIGHBORS`` ligações são recusados: sem isso, um
    XYZ forjado com todos os átomos no mesmo ponto daria n²/2 ligações (memória e tempo ao quadrado)."""
    radii = np.array([COVALENT_RADII.get(s, 1.5) for s in symbols])
    adj: list[set[int]] = [set() for _ in symbols]
    for a in range(len(symbols) - 1):
        dist = np.linalg.norm(coords[a + 1:] - coords[a], axis=1)
        close = np.nonzero(dist < MIN_DISTANCE)[0]
        if close.size:
            gap = f"{MIN_DISTANCE:g}".replace(".", ",")
            raise TorsionError(f"XYZ, linhas {a + 3} e {a + 4 + int(close[0])}: átomos sobrepostos (a menos de "
                               f"{gap} Å um do outro).")
        hits = [a + 1 + int(b) for b in np.nonzero(dist <= BOND_FACTOR * (radii[a] + radii[a + 1:]))[0]]
        if len(adj[a]) + len(hits) > MAX_NEIGHBORS:
            raise _crowded(a)
        for b in hits:
            if len(adj[b]) >= MAX_NEIGHBORS:
                raise _crowded(b)
            adj[a].add(b)
            adj[b].add(a)
    return adj


def _crowded(atom: int) -> TorsionError:
    return TorsionError(f"XYZ, linha {atom + 3}: átomo com mais de {MAX_NEIGHBORS} ligações pela distância; isso não "
                        "parece uma molécula.")


def bond_set(adj: Sequence[set[int]]) -> set[tuple[int, int]]:
    return {(a, b) for a, near in enumerate(adj) for b in near if a < b}


def bridges(adj: Sequence[set[int]]) -> set[tuple[int, int]]:
    """Ligações fora de anel (pontes do grafo), por Tarjan sem recursão."""
    n = len(adj)
    disc, low = [-1] * n, [0] * n
    out: set[tuple[int, int]] = set()
    t = 0
    for s in range(n):
        if disc[s] >= 0:
            continue
        disc[s] = low[s] = t
        t += 1
        stack = [(s, -1, iter(sorted(adj[s])))]
        while stack:
            v, parent, it = stack[-1]
            for w in it:
                if w == parent:
                    continue
                if disc[w] < 0:
                    disc[w] = low[w] = t
                    t += 1
                    stack.append((w, v, iter(sorted(adj[w]))))
                    break
                low[v] = min(low[v], disc[w])
            else:
                stack.pop()
                if stack:
                    u = stack[-1][0]
                    low[u] = min(low[u], low[v])
                    if low[v] > disc[u]:
                        out.add((min(u, v), max(u, v)))
    return out


def side(adj: Sequence[set[int]], start: int, cut: tuple[int, int]) -> set[int]:
    """Átomos alcançados a partir de ``start`` sem passar pela ligação ``cut``."""
    seen, stack = {start}, [start]
    while stack:
        u = stack.pop()
        for v in adj[u]:
            if v not in seen and {u, v} != set(cut):
                seen.add(v)
                stack.append(v)
    return seen


def wrap(deg: float) -> float:
    """Ângulo em (-180, 180]."""
    out = math.fmod(deg, 360.0)
    if out <= -180.0:
        out += 360.0
    elif out > 180.0:
        out -= 360.0
    return out


# Censor (#98 r1): ``side`` e ``wrap`` são usados fora daqui (sensibilidade à partida, padrões, varredura); os nomes
# antigos ficam como apelidos para quem já os usa.
_side = side
_wrap = wrap


def _rotate(coords: np.ndarray, atoms: Iterable[int], origin: np.ndarray, axis: np.ndarray, deg: float) -> None:
    """Rotação rígida (Rodrigues) dos átomos em torno do eixo que passa por ``origin``."""
    k = axis / np.linalg.norm(axis)
    theta = math.radians(deg)
    idx = sorted(atoms)
    v = coords[idx] - origin
    cos, sin = math.cos(theta), math.sin(theta)
    coords[idx] = origin + v * cos + np.cross(k, v) * sin + np.outer(v @ k, k) * (1.0 - cos)


@dataclass(frozen=True)
class Request:
    atoms: tuple[int, int, int, int]  # base 0
    target_deg: float


def label(atoms: Iterable[int], base: int = 0) -> str:
    """Átomos como quem pediu escreve (``a-b-c-d`` na base dele)."""
    return "-".join(str(i + base) for i in atoms)


def measure(coords: np.ndarray, atoms: Sequence[int], base: int = 0) -> float:
    """Diedro pela medida do PolyCalc (``geometry_check.dihedral_deg``); átomos alinhados viram recusa."""
    try:
        return dihedral_deg(coords, *atoms)
    except ValueError as exc:
        raise TorsionError(f"Diedro {label(atoms, base)} sem medida: {exc}") from exc


def check_requests(geo: Geometry, requests: Sequence[Request], base: int = 0) -> None:
    """Cada pedido: índices na molécula, quatro átomos diferentes ligados em cadeia, alvo finito, ligação central fora
    de anel e uma vez só."""
    if not requests:
        raise TorsionError("Diga ao menos um diedro a girar.")
    n = len(geo.symbols)
    ring_free = bridges(geo.adj)
    seen_bonds: set[tuple[int, int]] = set()
    for req in requests:
        a, b, c, d = req.atoms
        if any(not 0 <= i < n for i in req.atoms):
            raise TorsionError(f"Diedro {label(req.atoms, base)}: índice fora da molécula ({n} átomos).")
        if len(set(req.atoms)) != 4:
            raise TorsionError(f"Diedro {label(req.atoms, base)}: os quatro átomos precisam ser diferentes.")
        if b not in geo.adj[a] or c not in geo.adj[b] or d not in geo.adj[c]:
            raise TorsionError(f"Diedro {label(req.atoms, base)}: os átomos não formam a cadeia ligada a–b–c–d.")
        if not math.isfinite(req.target_deg):
            raise TorsionError(f"Diedro {label(req.atoms, base)}: o ângulo-alvo precisa ser um número finito.")
        bond = (min(b, c), max(b, c))
        if bond not in ring_free:
            raise TorsionError(f"Diedro {label(req.atoms, base)}: a ligação central está num anel; girar romperia o anel.")
        if bond in seen_bonds:
            raise TorsionError(f"Diedro {label(req.atoms, base)}: a mesma ligação central aparece duas vezes.")
        seen_bonds.add(bond)


def rotate_dihedrals(geo: Geometry, requests: Sequence[Request], base: int = 0) -> tuple[np.ndarray, list[dict]]:
    """Gira cada diedro até o alvo, na ordem pedida, movendo o lado menor da ligação central. Devolve as coordenadas
    novas e, por diedro, a ligação, o ângulo antes, o alvo e quantos átomos se moveram (índices base 0)."""
    check_requests(geo, requests, base)
    n = len(geo.symbols)
    coords = geo.coords.copy()
    done: list[dict] = []
    for req in requests:
        a, b, c, d = req.atoms
        before = measure(coords, req.atoms, base)
        side_c = _side(geo.adj, c, (b, c))
        # Lado menor; empate: o lado de c (o de d). Girar o lado de c por θ soma θ ao diedro; o de b, subtrai.
        moving, sign = (side_c, 1.0) if 2 * len(side_c) <= n else (set(range(n)) - side_c, -1.0)
        delta = _wrap(req.target_deg - before)
        _rotate(coords, moving, coords[b].copy(), coords[c] - coords[b], sign * delta)
        done.append({"atomos": list(req.atoms), "ligacao": [b, c], "antes_graus": before,
                     "alvo_graus": _wrap(req.target_deg), "atomos_movidos": len(moving)})
    return coords, done


def rotated_xyz(geo: Geometry, requests: Sequence[Request], title: str, base: int = 0) -> tuple[str, list[dict]]:
    """XYZ girado, conferido no próprio texto gravado: cada diedro relido tem de bater com o alvo (``CHECK_TOL_DEG``)
    e as ligações têm de ser as mesmas da entrada. Acrescenta ``depois_graus`` (medido no texto) a cada linha."""
    coords, done = rotate_dihedrals(geo, requests, base)
    text = write_xyz(geo.symbols, coords, title)
    back = read_xyz(text.encode("utf-8"))
    for row in done:
        after = measure(back.coords, row["atomos"], base)
        row["depois_graus"] = after
        if abs(_wrap(after - row["alvo_graus"])) > CHECK_TOL_DEG:
            raise TorsionError(f"Diedro {label(row['atomos'], base)}: depois de todas as rotações a medida dá {after:.3f}°, "
                               f"não {row['alvo_graus']:.3f}° (outro diedro pedido move os mesmos átomos; peça um "
                               "por vez).")
    changed = sorted(bond_set(back.adj) ^ bond_set(geo.adj))
    if changed:
        raise TorsionError("A rotação mudaria as ligações (átomos que encostam ou se afastam demais): "
                           + ", ".join(label(pair, base) for pair in changed[:5]) + ". Escolha outro ângulo.")
    return text, done


# --------------------------------------------------------------------------- tabela das torções entre anéis

def _ring_systems(adj: Sequence[set[int]], ring_free: set[tuple[int, int]]) -> list[int]:
    """Sistema de anéis de cada átomo (-1 = fora de anel); numerados pela ordem do menor átomo."""
    sys_of = [-1] * len(adj)
    count = 0
    for s in range(len(adj)):
        if sys_of[s] >= 0 or not any((min(s, v), max(s, v)) not in ring_free for v in adj[s]):
            continue
        sys_of[s] = count
        stack = [s]
        while stack:
            u = stack.pop()
            for v in adj[u]:
                if sys_of[v] < 0 and (min(u, v), max(u, v)) not in ring_free:
                    sys_of[v] = count
                    stack.append(v)
        count += 1
    return sys_of


def _farthest(graph: dict[int, list[int]], start: int) -> tuple[int, dict[int, int | None]]:
    prev: dict[int, int | None] = {start: None}
    dist = {start: 0}
    queue = deque([start])
    while queue:
        u = queue.popleft()
        for v in graph[u]:
            if v not in dist:
                dist[v], prev[v] = dist[u] + 1, u
                queue.append(v)
    best = min(dist, key=lambda k: (-dist[k], k))
    return best, prev


def _skeleton_path(graph: dict[int, list[int]], component: set[int]) -> list[int]:
    """Caminho mais longo entre sistemas de anéis (a árvore tem um diâmetro; empate: menores números)."""
    end, _ = _farthest(graph, min(component))
    other, prev = _farthest(graph, end)
    path = [other]
    while prev[path[-1]] is not None:
        path.append(prev[path[-1]])  # type: ignore[arg-type]
    return path if path[0] <= path[-1] else path[::-1]


def _ring_neighbor(geo: Geometry, atom: int, other: int, sys_of: list[int]) -> int:
    choices = [v for v in geo.adj[atom] if v != other and sys_of[v] == sys_of[atom]]
    return min(choices, key=lambda v: (-(SYMBOLS.index(geo.symbols[v]) + 1), v))


def inter_ring_torsions(geo: Geometry, *, include_lateral: bool = False) -> list[dict]:
    """Torções entre anéis (base 0), as do esqueleto na ordem do caminho e, se pedido, as laterais depois."""
    ring_free = bridges(geo.adj)
    sys_of = _ring_systems(geo.adj, ring_free)
    links: dict[tuple[int, int], tuple[int, int]] = {}
    graph: dict[int, list[int]] = {}
    for u, v in sorted(ring_free):
        su, sv = sys_of[u], sys_of[v]
        if su >= 0 and sv >= 0:
            links[(su, sv)], links[(sv, su)] = (u, v), (v, u)
            graph.setdefault(su, []).append(sv)
            graph.setdefault(sv, []).append(su)
    for near in graph.values():
        near.sort()
    skeleton: list[tuple[int, int]] = []
    seen: set[int] = set()
    for start in sorted(graph):
        if start in seen:
            continue
        component, stack = {start}, [start]
        while stack:
            for v in graph[stack.pop()]:
                if v not in component:
                    component.add(v)
                    stack.append(v)
        seen |= component
        path = _skeleton_path(graph, component)
        skeleton += [links[(path[i], path[i + 1])] for i in range(len(path) - 1)]
    on_path = {(min(b, c), max(b, c)) for b, c in skeleton}
    lateral = [(u, v) for (su, sv), (u, v) in sorted(links.items()) if su < sv and (min(u, v), max(u, v)) not in on_path]
    rows = []
    for part, pairs in (("esqueleto", skeleton), ("lateral", sorted(lateral) if include_lateral else [])):
        for b, c in pairs:
            a, d = _ring_neighbor(geo, b, c, sys_of), _ring_neighbor(geo, c, b, sys_of)
            phi = measure(geo.coords, (a, b, c, d))
            rows.append({"parte": part, "atomos": [a, b, c, d], "phi_graus": phi})
    return rows


def describe(phi: float) -> dict:
    """|φ|, desvio do plano (distância ao plano syn ou anti mais próximo) e quadrante (syn até 90°, anti acima)."""
    mag = abs(phi)
    return {"abs_phi_graus": mag, "desvio_do_plano_graus": min(mag, 180.0 - mag), "quadrante": "anti" if mag > 90.0 else "syn"}


def fmt_deg(value: float) -> str:
    """Duas casas, sem "-0.00" e sem "-180.00" (a convenção é (-180, 180])."""
    text = f"{value:.2f}"
    return {"-0.00": "0.00", "-180.00": "180.00"}.get(text, text)


def round_deg(value: float, places: int = 6) -> float:
    """Arredonda um ângulo para o JSON sem sair de (-180, 180] e sem -0.0."""
    r = round(value, places) + 0.0
    return 180.0 if r == -180.0 else r


def table_rows(name: str, geo: Geometry, base: int, *, include_lateral: bool = False) -> list[dict]:
    """Linhas do CSV (colunas ``CSV_COLUMNS``) de um XYZ, com índices na base pedida e ângulos com 2 casas."""
    rows = []
    for t in inter_ring_torsions(geo, include_lateral=include_lateral):
        a, b, c, d = t["atomos"]
        phi = float(fmt_deg(t["phi_graus"]))  # |φ| e quadrante do valor impresso, para a linha não se contradizer
        info = describe(phi)
        rows.append({"arquivo": name, "sha256_xyz": geo.sha256, "base_indices": base, "parte": t["parte"],
                     "atomo_a": a + base, "atomo_b": b + base, "atomo_c": c + base, "atomo_d": d + base,
                     "elementos": "-".join(geo.symbols[i] for i in (a, b, c, d)),
                     "phi_graus": fmt_deg(phi), "abs_phi_graus": fmt_deg(info["abs_phi_graus"]),
                     "desvio_do_plano_graus": fmt_deg(info["desvio_do_plano_graus"]), "quadrante": info["quadrante"]})
    return rows
