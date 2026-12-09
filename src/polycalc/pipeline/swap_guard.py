"""Guardas da troca de geometria depois de uma reotimização deslocada (xTB com --ohess).

Quando a hessiana acha um modo imaginário, o xtb grava a geometria deslocada ao longo dele; o run.sh reotimiza a
partir dela. A geometria nova só substitui a anterior se as três conferências passarem:

1. **Conectividade**: o mesmo grafo de ligações, na mesma ordem de átomos. Ligação = distância até ``BOND_FACTOR`` ×
   a soma dos raios covalentes (o fator padrão do RDKit, o mesmo do portão C).
2. **Diedros entre anéis**: cada ligação simples entre dois anéis (ligação fora de anel com as duas pontas em anel)
   continua do mesmo lado, ``syn`` (|φ| ≤ 90°) ou ``anti`` (|φ| > 90°), a mesma convenção de
   ``chem.geometry_check``. Passar de 179° para −179° não é troca: os dois são ``anti``. O diedro usa, de cada lado, o
   vizinho de menor índice dentro do anel, o mesmo nas duas geometrias. Não há faixa em torno de 90°: um diedro quase
   perpendicular que passa de 89° a 91° conta como troca de lado (recusa segura, que só pede a decisão à mão).
3. **Energia**: a última ``TOTAL ENERGY`` da saída nova não passa a da anterior por mais que a tolerância (kcal/mol,
   parâmetro da etapa; padrão neutro 0).

Se uma falhar (ou não der para conferir), a troca não acontece: a etapa volta para a geometria anterior e para,
esperando a decisão do pesquisador. Elemento fora da tabela de raios (metais de transição, por exemplo) cai em "não
deu para conferir": a troca é sempre recusada. O script roda no computador de cálculo, só com a biblioteca padrão
(escrito para Python 3.6 ou mais novo, chamado com ``python3 -I``), e grava ``chave=valor`` em UTF-8
(``.polycalc_swap``) seja qual for o locale; sai com 0 quando a troca vale.
"""

from __future__ import annotations

import math

SWAP_FILE = ".polycalc_swap"
SWAP_LOG = "polycalc_swap.log"
OLD_DIR = "geometria_anterior"      # a geometria de antes da reotimização, com as saídas dela
REJECTED_DIR = "troca_recusada"     # a geometria nova recusada, para conferir
ENERGY_TOL_MAX_KCAL = 100.0  # teto do que chega ao run.sh (acima disso é engano de digitação, não tolerância)


def swap_energy_tol(prm: dict) -> float:
    """Tolerância de energia da troca (kcal/mol), do pacote de padrões; sem ela, 0 (a nova não pode subir nada)."""
    try:
        tol = float(prm.get("swap_energy_tol_kcal") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return min(max(0.0, tol), ENERGY_TOL_MAX_KCAL) if math.isfinite(tol) else 0.0


SWAP_GUARD_PY = r'''import math, re, sys
# Raios covalentes (Å): Cordero et al., Dalton Trans. 2008, 2832 (C sp3)
R = {"H": 0.31, "Li": 1.28, "Be": 0.96, "B": 0.84, "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57, "Na": 1.66,
     "Mg": 1.41, "Al": 1.21, "Si": 1.11, "P": 1.07, "S": 1.05, "Cl": 1.02, "K": 2.03, "Ca": 1.76, "Zn": 1.22,
     "Ga": 1.22, "Ge": 1.20, "As": 1.19, "Se": 1.20, "Br": 1.20, "Sn": 1.39, "Sb": 1.39, "Te": 1.38, "I": 1.39}
BOND_FACTOR = 1.3
EH_KCAL = 627.509474


def emit(line):
    # UTF-8 seja qual for o locale (Python 3.6 com LANG=C usaria ASCII e perderia o motivo com acento)
    sys.stdout.buffer.write((line + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def read_xyz(path):
    lines = open(path).read().splitlines()
    n = int(lines[0].split()[0])
    el, xyz = [], []
    for line in lines[2:2 + n]:
        parts = line.split()
        el.append(parts[0].capitalize())
        xyz.append([float(v) for v in parts[1:4]])
    if len(el) != n or any(len(p) != 3 for p in xyz):
        raise ValueError("XYZ incompleto")
    return el, xyz


def bonds(el, xyz):
    out = set()
    for i in range(len(el)):
        for j in range(i + 1, len(el)):
            d = math.sqrt(sum((xyz[i][k] - xyz[j][k]) ** 2 for k in range(3)))  # sem math.dist: Python 3.6 no cluster
            if d <= BOND_FACTOR * (R[el[i]] + R[el[j]]):
                out.add((i, j))
    return out


def ring_free_bonds(n, adj):
    """Ligações que não estão em anel (pontes do grafo), por Tarjan sem recursão."""
    disc, low, t, out = [-1] * n, [0] * n, 0, set()
    for s in range(n):
        if disc[s] >= 0:
            continue
        disc[s] = low[s] = t
        t += 1
        stack = [(s, -1, iter(adj[s]))]
        while stack:
            v, parent, it = stack[-1]
            for w in it:
                if w == parent:
                    continue
                if disc[w] < 0:
                    disc[w] = low[w] = t
                    t += 1
                    stack.append((w, v, iter(adj[w])))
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


def dihedral(p, a, b, c, d):
    b0 = [p[a][k] - p[b][k] for k in range(3)]
    b1 = [p[c][k] - p[b][k] for k in range(3)]
    b2 = [p[d][k] - p[c][k] for k in range(3)]
    nb = math.sqrt(sum(v * v for v in b1))
    u = [v / nb for v in b1]
    v0 = [b0[k] - sum(b0[i] * u[i] for i in range(3)) * u[k] for k in range(3)]
    w0 = [b2[k] - sum(b2[i] * u[i] for i in range(3)) * u[k] for k in range(3)]
    x = sum(v0[k] * w0[k] for k in range(3))
    cr = [u[1] * v0[2] - u[2] * v0[1], u[2] * v0[0] - u[0] * v0[2], u[0] * v0[1] - u[1] * v0[0]]
    return math.degrees(math.atan2(sum(cr[k] * w0[k] for k in range(3)), x))


def side(deg):
    return "anti" if abs(deg) > 90.0 else "syn"


def energy(path):
    found = re.findall(r"TOTAL ENERGY\s+(-?\d+\.\d+)\s+Eh", open(path, errors="replace").read())
    return float(found[-1]) if found else None


def pair(i, j):
    return "%d-%d" % (i + 1, j + 1)


def main(old_xyz, old_out, new_xyz, new_out, tol):
    out, failed = {}, []
    try:
        el0, x0 = read_xyz(old_xyz)
        el1, x1 = read_xyz(new_xyz)
        if el0 != el1:
            raise ValueError("os átomos mudaram de ordem ou de elemento")
        b0, b1 = bonds(el0, x0), bonds(el1, x1)
    except (OSError, ValueError, IndexError, KeyError) as exc:
        out["connectivity"] = out["dihedrals"] = "unavailable"
        failed.append("conectividade e diedros: não deu para conferir (%s)" % (exc if not isinstance(exc, KeyError)
                                                                               else "elemento sem raio na tabela"))
    else:
        formed, broken = sorted(b1 - b0), sorted(b0 - b1)
        out["connectivity"] = "fail" if formed or broken else "ok"
        if formed or broken:
            text = "; ".join(s for s in ("formada " + ", ".join(pair(*b) for b in formed[:5]) if formed else "",
                                         "rompida " + ", ".join(pair(*b) for b in broken[:5]) if broken else "") if s)
            out["connectivity_detail"] = text
            failed.append("conectividade (ligação %s)" % text)
        adj = [[] for _ in el0]
        for i, j in sorted(b0):
            adj[i].append(j)
            adj[j].append(i)
        free = ring_free_bonds(len(el0), adj)
        ring_nb = [sorted(w for w in adj[v] if (min(v, w), max(v, w)) not in free) for v in range(len(el0))]
        flips, checked = [], 0
        for a, b in sorted(free):
            if not ring_nb[a] or not ring_nb[b]:
                continue
            c, d = ring_nb[a][0], ring_nb[b][0]
            try:
                before, after = dihedral(x0, c, a, b, d), dihedral(x1, c, a, b, d)
            except ZeroDivisionError:
                continue
            checked += 1
            if side(before) != side(after):
                flips.append("%s: %s -> %s (%.1f -> %.1f graus)" % (pair(a, b), side(before), side(after),
                                                                     before, after))
        out["dihedrals_checked"] = str(checked)
        out["dihedrals"] = "fail" if flips else "ok"
        if flips:
            out["dihedrals_detail"] = "; ".join(flips[:5])
            failed.append("diedro entre anéis trocou de lado (%s)" % "; ".join(flips[:5]))
    out["tol_kcal"] = "%g" % tol
    try:
        e0, e1 = energy(old_out), energy(new_out)
    except OSError:
        e0 = e1 = None
    if e0 is None or e1 is None:
        out["energy"] = "unavailable"
        failed.append("energia: não achei a TOTAL ENERGY nas duas saídas")
    else:
        delta = (e1 - e0) * EH_KCAL
        out.update(old_energy_Eh=repr(e0), new_energy_Eh=repr(e1), delta_kcal="%.4f" % delta)
        too_high = delta > tol
        out["energy"] = "fail" if too_high else "ok"
        if too_high:
            failed.append("energia: a nova é %.4f kcal/mol mais alta, com tolerância %g kcal/mol" % (delta, tol))
    out["verdict"] = "reject" if failed else "accept"
    if failed:
        out["failed"] = "; ".join(failed)
    for key, value in out.items():
        emit("%s=%s" % (key, str(value).replace("\n", " ")))
    return 1 if failed else 0


try:
    code = main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5]))
except Exception as exc:  # qualquer surpresa recusa a troca, com o motivo
    emit("verdict=reject")
    emit("failed=não deu para conferir (%s: %s)" % (type(exc).__name__, str(exc).replace("\n", " ")))
    code = 1
sys.exit(code)
'''
