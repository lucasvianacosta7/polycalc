"""Validação geométrica na construção 3D e pós-otimização de séries de oligômeros.

Reúne checagens baseadas apenas em topologia (SMILES) e coordenadas 3D (XYZ), sem alterar
geometrias nem descartar cálculos silenciosamente:

- Distância mínima não-ligada (``d_topo >= 3``) para evitar falsos positivos de ligações
  covalentes C–H e pares geminais na montagem 3D.
- Validação geométrica pós-otimização:
  * preservação do grafo molecular contra o SMILES de entrada;
  * planaridade de anéis aromáticos e sistemas fundidos (SVD);
  * contatos não-ligados curtos (``d_topo >= 4``, ex.: ``H···H < 1,8 Å``);
  * atravessamento de anel (*ring piercing*, interseção segmento–triângulo);
  * variação de comprimentos de ligação intra-anel contra o oligômero vizinho da série.
- Checagem de troca de quadrante de diedro inter-unidades (``syn`` ↔ ``anti``) quando o
  protocolo pediu um quadrante alvo na montagem.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ._rdkit import Chem, require_rdkit
from .connectivity import prune_nitro_oo_artifacts, smiles_skeleton, xyz_skeleton
from .validation import _ring_name
from ..parsers.geometry import read_xyz_block

DEFAULT_NONBONDED_MIN_TOPO = 3
DEFAULT_PLANARITY_MAX_A = 0.10
DEFAULT_RING_BOND_DELTA_A = 0.05
DEFAULT_SHORT_CONTACT_TOPO = 4
DEFAULT_SHORT_CONTACT_HH_A = 1.8
DEFAULT_SHORT_CONTACT_HEAVY_H_A = 1.5
DEFAULT_SHORT_CONTACT_HEAVY_HEAVY_A = 2.0
VALID_QUADRANTS = ("anti", "syn")


def _check_positive_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) <= 0:
        raise ValueError(f"{name} precisa ser um número positivo.")
    return float(value)


def _check_min_int(value: Any, name: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} precisa ser um inteiro >= {minimum}.")
    return int(value)


def _strip_skeleton_mol(mol: "Chem.Mol") -> "Chem.Mol":
    """Cópia do grafo molecular só com elementos e ligações simples (sem ordens, cargas ou aromaticidade)."""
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
    return rw.GetMol()


def _xyz_to_connected_mol(xyz: str, *, tolerate_nitro_oo: bool = True) -> "Chem.Mol | None":
    require_rdkit()
    from rdkit.Chem import rdDetermineBonds

    mol = Chem.MolFromXYZBlock(xyz)
    if mol is None:
        return None
    try:
        rdDetermineBonds.DetermineConnectivity(mol)
        if tolerate_nitro_oo:
            mol, _ = prune_nitro_oo_artifacts(mol)
        Chem.GetSymmSSSR(mol)
    except Exception:  # noqa: BLE001 - RDKit lança tipos variados em geometrias degeneradas
        return None
    return mol


def _map_smiles_to_xyz(smiles: str, xyz_mol: "Chem.Mol") -> tuple["Chem.Mol | None", list[int] | None]:
    """Mapeia índices de ``AddHs(MolFromSmiles(smiles))`` para os índices de ``xyz_mol``."""
    require_rdkit()
    ref = Chem.MolFromSmiles(smiles)
    if ref is None:
        return None, None
    ref = Chem.AddHs(ref)
    if ref.GetNumAtoms() != xyz_mol.GetNumAtoms() or ref.GetNumBonds() != xyz_mol.GetNumBonds():
        return ref, None
    ref_skel = _strip_skeleton_mol(ref)
    xyz_skel = _strip_skeleton_mol(xyz_mol)
    match = xyz_skel.GetSubstructMatch(ref_skel)
    if len(match) != ref.GetNumAtoms():
        return ref, None
    return ref, list(match)


def _validate_coords(coords: np.ndarray, expected_n: int | None = None) -> np.ndarray:
    pos = np.asarray(coords, dtype=float)
    if pos.ndim != 2 or pos.shape[1] != 3 or pos.shape[0] == 0:
        raise ValueError(f"Coordenadas 3D inválidas ou vazias: formato {pos.shape}.")
    if expected_n is not None and pos.shape[0] != expected_n:
        raise ValueError(f"Coordenadas com formato incompatível: esperado ({expected_n}, 3), obtido {pos.shape}.")
    if not np.all(np.isfinite(pos)):
        raise ValueError("Coordenadas 3D contêm valores não finitos (NaN/Inf).")
    return pos


def min_nonbonded_distance(
    mol: "Chem.Mol",
    coords: np.ndarray | None = None,
    *,
    min_topo_distance: int = DEFAULT_NONBONDED_MIN_TOPO,
) -> float | None:
    """Menor distância (Å) entre pares com ``d_topo >= min_topo_distance`` (exclui ligações covalentes e geminais).

    Devolve ``None`` quando a molécula não tem nenhum par com essa distância topológica.
    """
    require_rdkit()
    min_topo = _check_min_int(min_topo_distance, "min_topo_distance", minimum=1)
    n = mol.GetNumAtoms()
    if n < 2:
        return None
    if coords is None:
        conf = mol.GetConformer()
        raw_pos = np.array([list(conf.GetAtomPosition(i)) for i in range(n)], dtype=float)
    else:
        raw_pos = np.asarray(coords, dtype=float)
    pos = _validate_coords(raw_pos, expected_n=n)
    topo = Chem.GetDistanceMatrix(mol)
    mask = topo >= float(min_topo)
    np.fill_diagonal(mask, False)
    if not np.any(mask):
        return None
    dist = np.linalg.norm(pos[:, None, :] - pos[None, :, :], axis=-1)
    return float(dist[mask].min())


def dihedral_deg(coords: np.ndarray, a: int, b: int, c: int, d: int) -> float:
    """Ângulo diedro (em graus, no intervalo ``(-180, 180]``) com a mesma convenção do RDKit."""
    pos = np.asarray(coords, dtype=float)
    b0 = pos[a] - pos[b]
    b1 = pos[c] - pos[b]
    b2 = pos[d] - pos[c]
    norm_b1 = float(np.linalg.norm(b1))
    if norm_b1 < 1e-12:
        raise ValueError("Átomos centrais do diedro coincidem.")
    u1 = b1 / norm_b1
    v = b0 - float(np.dot(b0, u1)) * u1
    w = b2 - float(np.dot(b2, u1)) * u1
    if float(np.linalg.norm(v)) < 1e-12 or float(np.linalg.norm(w)) < 1e-12:
        raise ValueError("Átomos colineares no cálculo do diedro.")
    x = float(np.dot(v, w))
    y = float(np.dot(np.cross(u1, v), w))
    deg = math.degrees(math.atan2(y, x))
    return 180.0 if deg <= -180.0 else deg


def _plane_deviation(points: np.ndarray) -> tuple[float, float]:
    """Desvio máximo e RMS (Å) de um conjunto de pontos em relação ao seu plano médio (SVD)."""
    centered = points - points.mean(axis=0)
    _, _, vh = np.linalg.svd(centered, full_matrices=False)
    normal = vh[-1]
    dev = np.abs(centered @ normal)
    return float(dev.max()), float(np.sqrt(np.mean(dev ** 2)))


def _aromatic_ring_groups(mol: "Chem.Mol") -> list[dict[str, Any]]:
    """Anéis aromáticos individuais e componentes conexos (sistemas fundidos) de ``mol``."""
    info = mol.GetRingInfo()
    ar_rings = [tuple(r) for r in info.AtomRings() if len(r) >= 4 and all(mol.GetAtomWithIdx(i).GetIsAromatic() for i in r)]
    groups: list[dict[str, Any]] = [
        {"atoms": list(r), "label": _ring_name(mol, r), "fused": False, "n_rings": 1}
        for r in ar_rings
    ]
    # Componentes conexos de anéis aromáticos compartilhando >= 1 átomo (sistemas fundidos).
    visited: set[int] = set()
    for start in range(len(ar_rings)):
        if start in visited:
            continue
        stack = [start]
        comp: list[int] = []
        visited.add(start)
        while stack:
            idx = stack.pop()
            comp.append(idx)
            s_idx = set(ar_rings[idx])
            for other in range(len(ar_rings)):
                if other not in visited and s_idx.intersection(ar_rings[other]):
                    visited.add(other)
                    stack.append(other)
        if len(comp) >= 2:
            atoms = sorted({a for idx in comp for a in ar_rings[idx]})
            names = sorted({_ring_name(mol, ar_rings[idx]) for idx in comp})
            groups.append({
                "atoms": atoms,
                "label": "sistema fundido (" + "+".join(names) + ")",
                "fused": True,
                "n_rings": len(comp),
            })
    return groups


def _extract_ring_bonds(ref_mol: "Chem.Mol", ref_to_xyz: list[int], coords: np.ndarray) -> list[dict[str, Any]]:
    """Comprimentos das ligações intra-anel em ``coords`` rotulados por tipo de anel e par de elementos."""
    info = ref_mol.GetRingInfo()
    atom_rings = [tuple(r) for r in info.AtomRings()]
    out: list[dict[str, Any]] = []
    for bond in ref_mol.GetBonds():
        if not bond.IsInRing():
            continue
        u_ref, v_ref = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        containing = [r for r in atom_rings if u_ref in r and v_ref in r]
        if not containing:
            continue
        ring = min(containing, key=len)
        rname = _ring_name(ref_mol, ring)
        u_xyz, v_xyz = ref_to_xyz[u_ref], ref_to_xyz[v_ref]
        s1, s2 = sorted((ref_mol.GetAtomWithIdx(u_ref).GetSymbol(), ref_mol.GetAtomWithIdx(v_ref).GetSymbol()))
        ar_tag = "ar" if bond.GetIsAromatic() else "al"
        bond_class = f"{rname}|{ar_tag}|{s1}-{s2}"
        length = float(np.linalg.norm(coords[u_xyz] - coords[v_xyz]))
        out.append({
            "bond_class": bond_class,
            "ring": rname,
            "elements": [s1, s2],
            "aromatic": bool(bond.GetIsAromatic()),
            "atoms": [int(u_xyz), int(v_xyz)],
            "length_A": length,  # valor completo: a comparação entre vizinhos subtrai comprimentos
        })
    return out


def _segment_intersects_triangle(
    p0: np.ndarray, p1: np.ndarray, v0: np.ndarray, v1: np.ndarray, v2: np.ndarray
) -> bool:
    """Interseção estrita do segmento ``(p0, p1)`` com o triângulo ``(v0, v1, v2)`` (Möller–Trumbore)."""
    direction = p1 - p0
    e1 = v1 - v0
    e2 = v2 - v0
    normal = np.cross(e1, e2)
    norm_n = float(np.linalg.norm(normal))
    if norm_n < 1e-10:
        return False
    unit_n = normal / norm_n
    d0 = float(np.dot(p0 - v0, unit_n))
    d1 = float(np.dot(p1 - v0, unit_n))
    # Precisa cruzar o plano do triângulo de lados opostos (evita falsos positivos coplanares).
    if d0 * d1 >= 0 or (abs(d0) < 1e-3 and abs(d1) < 1e-3):
        return False
    pvec = np.cross(direction, e2)
    det = float(np.dot(e1, pvec))
    if abs(det) < 1e-10:
        return False
    inv_det = 1.0 / det
    tvec = p0 - v0
    u = float(np.dot(tvec, pvec)) * inv_det
    if u < -1e-6 or u > 1.0 + 1e-6:
        return False
    qvec = np.cross(tvec, e1)
    v = float(np.dot(direction, qvec)) * inv_det
    if v < -1e-6 or u + v > 1.0 + 1e-6:
        return False
    t = float(np.dot(e2, qvec)) * inv_det
    return 1e-3 < t < 1.0 - 1e-3


def check_ring_piercing(mol: "Chem.Mol", coords: np.ndarray) -> list[dict[str, Any]]:
    """Detecta ligações covalentes que atravessam o interior de um anel (``u, v not in ring``)."""
    if not mol.GetRingInfo().AtomRings():
        Chem.GetSymmSSSR(mol)
    rings = [tuple(r) for r in mol.GetRingInfo().AtomRings() if len(r) >= 3]
    if not rings:
        return []
    bonds = [(b.GetBeginAtomIdx(), b.GetEndAtomIdx()) for b in mol.GetBonds()]
    symbols = [a.GetSymbol() for a in mol.GetAtoms()]
    piercings: list[dict[str, Any]] = []
    for ring in rings:
        ring_set = set(ring)
        ring_pts = coords[list(ring)]
        r_min = ring_pts.min(axis=0) - 1e-3
        r_max = ring_pts.max(axis=0) + 1e-3
        center = ring_pts.mean(axis=0)
        k = len(ring)
        for u, v in bonds:
            if u in ring_set or v in ring_set:
                continue
            p0, p1 = coords[u], coords[v]
            if np.any(np.maximum(p0, p1) < r_min) or np.any(np.minimum(p0, p1) > r_max):
                continue
            hit = False
            for m in range(k):
                if _segment_intersects_triangle(p0, p1, center, ring_pts[m], ring_pts[(m + 1) % k]):
                    hit = True
                    break
            if hit:
                a, b = (int(u), int(v)) if u <= v else (int(v), int(u))
                piercings.append({
                    "ring_atoms": [int(i) for i in ring],
                    "bond_atoms": [a, b],
                    "bond_elements": [symbols[a], symbols[b]],
                })
    return piercings


def check_short_contacts(
    symbols: list[str],
    coords: np.ndarray,
    topo: np.ndarray,
    *,
    min_topo_distance: int = DEFAULT_SHORT_CONTACT_TOPO,
    hh_min_A: float = DEFAULT_SHORT_CONTACT_HH_A,
    heavy_h_min_A: float = DEFAULT_SHORT_CONTACT_HEAVY_H_A,
    heavy_heavy_min_A: float = DEFAULT_SHORT_CONTACT_HEAVY_HEAVY_A,
) -> list[dict[str, Any]]:
    """Contatos não-ligados curtos com ``d_topo >= min_topo_distance``."""
    min_topo = _check_min_int(min_topo_distance, "min_topo_distance", minimum=1)
    hh_thr = _check_positive_float(hh_min_A, "hh_min_A")
    xh_thr = _check_positive_float(heavy_h_min_A, "heavy_h_min_A")
    xx_thr = _check_positive_float(heavy_heavy_min_A, "heavy_heavy_min_A")
    n = len(symbols)
    if n < 2:
        return []
    dist = np.linalg.norm(coords[:, None, :] - coords[None, :, :], axis=-1)
    max_thr = max(hh_thr, xh_thr, xx_thr)
    contacts: list[dict[str, Any]] = []
    rows, cols = np.where(np.triu((topo >= float(min_topo)) & (dist < max_thr), k=1))
    for i, j in zip(rows.tolist(), cols.tolist()):
        si, sj = symbols[i], symbols[j]
        if si == "H" and sj == "H":
            thr = hh_thr
            kind = "H···H"
        elif si == "H" or sj == "H":
            thr = xh_thr
            kind = f"{si}···{sj}"
        else:
            thr = xx_thr
            kind = f"{si}···{sj}"
        d = float(dist[i, j])
        if d < thr:
            t_val = float(topo[i, j])
            contacts.append({
                "atoms": [i, j],
                "elements": [si, sj],
                "kind": kind,
                "distance_A": round(d, 3),
                "topo_distance": None if t_val > n else int(round(t_val)),
                "threshold_A": thr,
                "margin_A": round(d - thr, 3),  # folga até o mínimo; negativa = quanto falta
            })
    contacts.sort(key=lambda item: item["distance_A"])
    return contacts


def check_dihedral_quadrants(
    xyz: str,
    reference_dihedrals: list[dict[str, Any]],
    *,
    reference_xyz: str | None = None,
) -> dict[str, Any]:
    """Confere na geometria otimizada se algum diedro inter-unidades migrou para o quadrante oposto."""
    symbols, raw_coords = read_xyz_block(xyz)
    coords = _validate_coords(np.asarray(raw_coords, dtype=float), expected_n=len(symbols))
    warnings: list[str] = []
    if reference_xyz is not None:
        ref_symbols, ref_raw_coords = read_xyz_block(reference_xyz)
        _validate_coords(np.asarray(ref_raw_coords, dtype=float), expected_n=len(ref_symbols))
        if ref_symbols != symbols:
            warnings.append(
                "A ordem ou composição de átomos do XYZ otimizado difere da geometria de partida; "
                "checagem de quadrante de diedro inter-unidades não pôde ser aplicada."
            )
            return {
                "checked": False,
                "n_checked": 0,
                "n_switched": 0,
                "switched": [],
                "dihedrals": [],
                "warnings": warnings,
            }
    measured: list[dict[str, Any]] = []
    switched: list[dict[str, Any]] = []
    n_atoms = len(symbols)
    for row in reference_dihedrals or []:
        if not isinstance(row, dict):
            continue
        atoms = row.get("atoms")
        if not isinstance(atoms, (list, tuple)) or len(atoms) != 4:
            continue
        if any(isinstance(i, bool) or not isinstance(i, int) or i < 0 or i >= n_atoms for i in atoms) or len(set(atoms)) != 4:
            continue
        a, b, c, d = (int(i) for i in atoms)
        try:
            opt_deg = dihedral_deg(coords, a, b, c, d)
        except ValueError:
            continue
        quadrant = "anti" if abs(opt_deg) > 90.0 else "syn"
        target_raw = row.get("target")
        target = str(target_raw).lower() if target_raw else None
        if target not in VALID_QUADRANTS:
            target = None
        is_switched = bool(target is not None and quadrant != target)
        entry = {
            "atoms": [a, b, c, d],
            "bond_type": row.get("bond_type"),
            "target": target,
            "start_deg": row.get("final_deg", row.get("start_deg")),
            "opt_deg": round(opt_deg, 1),
            "folded_deg": round(min(abs(opt_deg), 180.0 - abs(opt_deg)), 1),
            "quadrant": quadrant,
            "quadrant_ok": None if target is None else (not is_switched),
            "switched": is_switched,
        }
        measured.append(entry)
        if is_switched:
            switched.append(entry)
            btype = f" ({entry['bond_type']})" if entry.get("bond_type") else ""
            warnings.append(
                f"Diedro inter-unidades {entry['atoms']}{btype} migrou do quadrante alvo '{target}' "
                f"para '{quadrant}' na geometria otimizada ({entry['opt_deg']:.1f}°)."
            )
    return {
        "checked": bool(measured),
        "n_checked": len(measured),
        "n_switched": len(switched),
        "switched": switched,
        "dihedrals": measured,
        "warnings": warnings,
    }


def check_optimized_geometry(
    xyz: str,
    smiles: str | None = None,
    *,
    reference_dihedrals: list[dict[str, Any]] | None = None,
    reference_xyz: str | None = None,
    planarity_max_A: float = DEFAULT_PLANARITY_MAX_A,
    hh_min_A: float = DEFAULT_SHORT_CONTACT_HH_A,
    heavy_h_min_A: float = DEFAULT_SHORT_CONTACT_HEAVY_H_A,
    heavy_heavy_min_A: float = DEFAULT_SHORT_CONTACT_HEAVY_HEAVY_A,
    short_contact_min_topo: int = DEFAULT_SHORT_CONTACT_TOPO,
) -> dict[str, Any]:
    """Validação geométrica completa de uma geometria otimizada (XYZ) contra o SMILES e diedros alvo."""
    require_rdkit()
    plan_thr = _check_positive_float(planarity_max_A, "planarity_max_A")
    symbols, raw_coords = read_xyz_block(xyz)
    coords = _validate_coords(np.asarray(raw_coords, dtype=float), expected_n=len(symbols))
    warnings: list[str] = []

    graph_preserved: bool | None = None
    nitro_oo_tolerated = False
    if smiles:
        want = smiles_skeleton(smiles)
        got_strict = xyz_skeleton(xyz, tolerate_nitro_oo=False)
        if want is not None and got_strict is not None:
            if want == got_strict:
                graph_preserved = True
            else:
                got_tol = xyz_skeleton(xyz, tolerate_nitro_oo=True)
                if got_tol == want:
                    graph_preserved = True
                    nitro_oo_tolerated = True
                else:
                    graph_preserved = False
        if graph_preserved is False:
            warnings.append("O grafo molecular da geometria otimizada difere do SMILES de entrada (ligação formada ou rompida).")

    xyz_mol = _xyz_to_connected_mol(xyz, tolerate_nitro_oo=nitro_oo_tolerated or not bool(smiles))
    ref_mol: "Chem.Mol | None" = None
    ref_to_xyz: list[int] | None = None
    if smiles and xyz_mol is not None:
        ref_mol, ref_to_xyz = _map_smiles_to_xyz(smiles, xyz_mol)

    # Planaridade de anéis aromáticos e sistemas fundidos
    ring_planarity: list[dict[str, Any]] = []
    nonplanar_rings: list[dict[str, Any]] = []
    ring_bonds: list[dict[str, Any]] = []
    if ref_mol is not None and ref_to_xyz is not None:
        for grp in _aromatic_ring_groups(ref_mol):
            xyz_atoms = [ref_to_xyz[i] for i in grp["atoms"]]
            max_dev, rms_dev = _plane_deviation(coords[xyz_atoms])
            ok = max_dev <= plan_thr
            rec = {
                "label": grp["label"],
                "fused": grp["fused"],
                "n_rings": grp["n_rings"],
                "atoms": xyz_atoms,
                "max_out_of_plane_A": round(max_dev, 4),
                "rms_out_of_plane_A": round(rms_dev, 4),
                "threshold_A": plan_thr,
                "margin_A": round(plan_thr - max_dev, 4),  # folga até o limite; negativa = quanto passou
                "ok": ok,
            }
            ring_planarity.append(rec)
            if not ok:
                nonplanar_rings.append(rec)
                warnings.append(
                    f"Perda de planaridade em {grp['label']}: desvio máximo {max_dev:.3f} Å "
                    f"(limite {plan_thr:.2f} Å)."
                )
        ring_bonds = _extract_ring_bonds(ref_mol, ref_to_xyz, coords)

    # Contatos não-ligados curtos (d_topo >= short_contact_min_topo)
    topo: np.ndarray | None = None
    if ref_mol is not None and ref_to_xyz is not None:
        ref_topo = Chem.GetDistanceMatrix(ref_mol)
        n = len(symbols)
        topo = np.zeros((n, n), dtype=float)
        idx = np.asarray(ref_to_xyz, dtype=int)
        topo[np.ix_(idx, idx)] = ref_topo
    elif xyz_mol is not None:
        topo = Chem.GetDistanceMatrix(xyz_mol)

    short_contacts = (
        check_short_contacts(
            symbols,
            coords,
            topo,
            min_topo_distance=short_contact_min_topo,
            hh_min_A=hh_min_A,
            heavy_h_min_A=heavy_h_min_A,
            heavy_heavy_min_A=heavy_heavy_min_A,
        )
        if topo is not None
        else []
    )
    for sc in short_contacts:
        t_txt = f"d_topo={sc['topo_distance']}" if sc["topo_distance"] is not None else "fragmentos separados"
        warnings.append(
            f"Contato não-ligado curto {sc['kind']} (átomos {sc['atoms']}, {t_txt}): "
            f"{sc['distance_A']:.2f} Å < {sc['threshold_A']:.2f} Å."
        )

    # Atravessamento de anel (ring piercing): usa o grafo do SMILES mapeado quando disponível (evita ligações espúrias)
    # e cai no grafo inferido do XYZ caso contrário.
    if ref_mol is not None and ref_to_xyz is not None:
        ref_coords = coords[np.asarray(ref_to_xyz, dtype=int)]
        raw_piercings = check_ring_piercing(ref_mol, ref_coords)
        ring_piercings = [
            {
                "ring_atoms": [int(ref_to_xyz[i]) for i in rp["ring_atoms"]],
                "bond_atoms": [int(ref_to_xyz[i]) for i in rp["bond_atoms"]],
                "bond_elements": rp["bond_elements"],
            }
            for rp in raw_piercings
        ]
    else:
        ring_piercings = check_ring_piercing(xyz_mol, coords) if xyz_mol is not None else []
    for rp in ring_piercings:
        warnings.append(
            f"Atravessamento de anel (ring piercing): ligação {rp['bond_elements'][0]}–{rp['bond_elements'][1]} "
            f"{rp['bond_atoms']} cruza o anel {rp['ring_atoms']}."
        )

    # Troca de quadrante de diedro inter-unidades
    dihedral_check: dict[str, Any] = (
        check_dihedral_quadrants(xyz, reference_dihedrals, reference_xyz=reference_xyz)
        if reference_dihedrals
        else {"checked": False, "n_checked": 0, "n_switched": 0, "switched": [], "dihedrals": [], "warnings": []}
    )
    warnings.extend(dihedral_check["warnings"])

    ok = (
        graph_preserved is not False
        and not nonplanar_rings
        and not short_contacts
        and not ring_piercings
        and not dihedral_check["switched"]
    )
    return {
        "ok": ok,
        "graph_preserved": graph_preserved,
        "nitro_oo_tolerated": nitro_oo_tolerated,
        "ring_planarity": ring_planarity,
        "nonplanar_rings": nonplanar_rings,
        "short_contacts": short_contacts,
        "ring_piercings": ring_piercings,
        "dihedrals": dihedral_check,
        "ring_bonds": ring_bonds,
        "warnings": warnings,
    }


def compare_series_ring_bonds(
    items: list[dict[str, Any]],
    *,
    max_delta_A: float = DEFAULT_RING_BOND_DELTA_A,
) -> list[dict[str, Any]]:
    """Compara comprimentos de ligação intra-anel entre oligômeros vizinhos da série.

    Cada item em ``items`` deve trazer ``{"n_units": int, "ring_bonds": list[dict]}`` (e ``"label"`` opcional).
    Sinaliza qualquer ligação intra-anel cujo comprimento difira mais que ``max_delta_A`` da ligação mais próxima
    da mesma classe no oligômero vizinho.
    """
    thr = _check_positive_float(max_delta_A, "max_delta_A")
    ordered = sorted((it for it in items if it.get("ring_bonds")), key=lambda it: int(it["n_units"]))
    alerts: list[dict[str, Any]] = []
    for prev, curr in zip(ordered, ordered[1:]):
        n_a, n_b = int(prev["n_units"]), int(curr["n_units"])
        if n_b <= n_a:
            continue
        by_class_a: dict[str, list[dict[str, Any]]] = {}
        by_class_b: dict[str, list[dict[str, Any]]] = {}
        for b in prev["ring_bonds"]:
            by_class_a.setdefault(b["bond_class"], []).append(b)
        for b in curr["ring_bonds"]:
            by_class_b.setdefault(b["bond_class"], []).append(b)
        for bclass in sorted(set(by_class_a) & set(by_class_b)):
            ga, gb = by_class_a[bclass], by_class_b[bclass]
            vals_a = [b["length_A"] for b in ga]
            vals_b = [b["length_A"] for b in gb]
            worst: dict[str, Any] | None = None
            for side_n, side_label, group, other_vals, other_n in (
                (n_b, curr.get("label") or f"N={n_b}", gb, vals_a, n_a),
                (n_a, prev.get("label") or f"N={n_a}", ga, vals_b, n_b),
            ):
                for bond in group:
                    nearest = min(other_vals, key=lambda v: abs(v - bond["length_A"]))
                    delta = abs(bond["length_A"] - nearest)
                    if delta > thr and (worst is None or delta > worst["delta_A"]):
                        worst = {
                            "pair_n": [n_a, n_b],
                            "suspect_n": side_n,
                            "suspect_label": side_label,
                            "neighbor_n": other_n,
                            "bond_class": bclass,
                            "ring": bond["ring"],
                            "elements": bond["elements"],
                            "atoms": bond["atoms"],
                            "length_A": round(bond["length_A"], 4),
                            "neighbor_length_A": round(nearest, 4),
                            "delta_A": round(delta, 4),
                            "threshold_A": thr,
                            "margin_A": round(thr - delta, 4),  # negativa: quanto a variação passou do limite
                            "message": (
                                f"Variação de ligação intra-anel ({bond['ring']} {'-'.join(bond['elements'])}) "
                                f"entre N={n_a} e N={n_b}: {side_label} tem {bond['length_A']:.3f} Å "
                                f"vs {nearest:.3f} Å em N={other_n} (Δ = {delta:.3f} Å > {thr:.2f} Å)."
                            ),
                        }
            if worst is not None:
                alerts.append(worst)
    return alerts


def validate_series_geometries(
    entries: list[dict[str, Any]],
    *,
    planarity_max_A: float = DEFAULT_PLANARITY_MAX_A,
    ring_bond_delta_A: float = DEFAULT_RING_BOND_DELTA_A,
    hh_min_A: float = DEFAULT_SHORT_CONTACT_HH_A,
    heavy_h_min_A: float = DEFAULT_SHORT_CONTACT_HEAVY_H_A,
    heavy_heavy_min_A: float = DEFAULT_SHORT_CONTACT_HEAVY_HEAVY_A,
    short_contact_min_topo: int = DEFAULT_SHORT_CONTACT_TOPO,
) -> dict[str, Any]:
    """Valida uma série de geometrias otimizadas (checagens individuais + comparação intra-anel entre vizinhos)."""
    per_oligomer: list[dict[str, Any]] = []
    warnings: list[str] = []
    for item in sorted(entries, key=lambda e: int(e["n_units"])):
        n = int(item["n_units"])
        label = str(item.get("label") or f"N={n}")
        report = check_optimized_geometry(
            item["xyz"],
            item.get("smiles"),
            reference_dihedrals=item.get("reference_dihedrals"),
            reference_xyz=item.get("reference_xyz"),
            planarity_max_A=planarity_max_A,
            hh_min_A=hh_min_A,
            heavy_h_min_A=heavy_h_min_A,
            heavy_heavy_min_A=heavy_heavy_min_A,
            short_contact_min_topo=short_contact_min_topo,
        )
        per_oligomer.append({"n_units": n, "label": label, **report})
        warnings.extend(f"{label}: {w}" for w in report["warnings"])
    bond_deltas = compare_series_ring_bonds(per_oligomer, max_delta_A=ring_bond_delta_A)
    warnings.extend(a["message"] for a in bond_deltas)
    ok = all(item["ok"] for item in per_oligomer) and not bond_deltas
    return {
        "ok": ok,
        "oligomers": per_oligomer,
        "neighbor_bond_deltas": bond_deltas,
        "warnings": warnings,
    }
