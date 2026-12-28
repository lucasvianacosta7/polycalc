"""Construção de oligômeros a partir de um vizinho já otimizado: corte (``n+1 → n``) e extensão rígida (``n−1 → n``).

Permite derivar a geometria de partida de um tamanho ``n`` a partir de uma geometria já otimizada de ``n+1`` ou
``n−1`` sem perder a conformação da série:

- **Corte (``cut_oligomer``, ``n+1 → n``):** remove uma unidade terminal (``tail`` ou ``head``) e tampa a valência
  aberta com ``H`` (ou ``CH3``), sem mover nenhum átomo das unidades preservadas — todos os diedros inter-unidades
  restantes ficam idênticos aos da geometria-mãe.
- **Extensão rígida (``extend_oligomer``, ``n−1 → n``):** copia a geometria da unidade terminal já otimizada da
  geometria-mãe, alinha rigidamente na ponta livre e ajusta apenas o diedro da nova junção no quadrante pedido
  (``syn`` ou ``anti``) por rotação rígida em torno da ligação, sem relaxamento solto que possa inverter o quadrante
  e sem alterar os diedros inter-unidades já existentes.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..chem._rdkit import Chem, require_rdkit
from ..chem.geometry_check import (
    DEFAULT_NONBONDED_MIN_TOPO,
    _strip_skeleton_mol,
    _validate_coords,
    _xyz_to_connected_mol,
    dihedral_deg,
    min_nonbonded_distance,
)
from ..chem.oligomer import build_oligomer
from ..parsers.geometry import read_xyz_block
from . import geometry_store as G
from .geometry import (
    BOND_LENGTH_A,
    DIHEDRAL_TARGETS,
    MIN_ATOM_DISTANCE_A,
    GeometryError,
    GeometryResult,
    _check_identity,
    _expected_formula,
    _guard_valence,
    _reference_neighbor,
    _ring_label,
    add_end_hydrogens,
    bond_type_key,
    center_xyz_block,
)

VALID_ENDS = ("tail", "head")
VALID_CAPS = ("H", "CH3")
XH_BOND_LENGTH_A = {"C": 1.09, "N": 1.01, "O": 0.97, "S": 1.34, "Si": 1.48}
DEFAULT_XH_BOND_A = 1.09
XC_BOND_LENGTH_A = {"C": 1.50, "N": 1.46, "O": 1.42, "S": 1.81}
DEFAULT_XC_BOND_A = 1.50
CH_BOND_A = 1.09
TETRAHEDRAL_COS = -1.0 / 3.0  # cos(109.4712°)
TETRAHEDRAL_SIN = math.sqrt(1.0 - TETRAHEDRAL_COS ** 2)


def _format_xyz(symbols: list[str], coords: np.ndarray, title: str) -> str:
    body = "\n".join(f"{s:<2} {x:15.8f} {y:15.8f} {z:15.8f}" for s, (x, y, z) in zip(symbols, coords))
    return f"{len(symbols)}\n{title}\n{body}\n"


def _unit_vector(v: np.ndarray, what: str) -> np.ndarray:
    norm = float(np.linalg.norm(v))
    if norm < 1e-10:
        raise GeometryError(f"Vetor degenerado ({what}): átomos coincidentes na geometria-mãe.")
    return v / norm


def _rotation_align(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Matriz de rotação 3×3 (SO(3)) que leva o vetor unitário ``src`` exatamente para ``dst``."""
    a = _unit_vector(src, "alinhamento origem")
    b = _unit_vector(dst, "alinhamento destino")
    dot = float(np.clip(np.dot(a, b), -1.0, 1.0))
    if dot > 1.0 - 1e-10:
        return np.eye(3, dtype=float)
    if dot < -1.0 + 1e-10:
        ref = np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        axis = _unit_vector(np.cross(a, ref), "eixo antiparalelo")
        return _rodrigues(axis, math.pi)
    axis = _unit_vector(np.cross(a, b), "eixo de alinhamento")
    angle = math.acos(dot)
    return _rodrigues(axis, angle)


def _rodrigues(axis: np.ndarray, angle_rad: float) -> np.ndarray:
    """Matriz de rotação 3×3 pela fórmula de Rodrigues em torno do vetor unitário ``axis``."""
    k = _unit_vector(axis, "eixo Rodrigues")
    kx, ky, kz = float(k[0]), float(k[1]), float(k[2])
    skew = np.array([[0.0, -kz, ky], [kz, 0.0, -kx], [-ky, kx, 0.0]], dtype=float)
    return np.eye(3, dtype=float) + math.sin(angle_rad) * skew + (1.0 - math.cos(angle_rad)) * (skew @ skew)


def _build_indexed_oligomer(template: str, n_units: int) -> dict[str, Any]:
    """Monta o grafo de um oligômero de ``n_units`` unidades preservando a partição exata por unidade."""
    require_rdkit()
    if isinstance(n_units, bool) or not isinstance(n_units, int) or n_units < 1:
        raise GeometryError("O número de unidades N precisa ser um inteiro >= 1.")
    if not isinstance(template, str) or not template.strip():
        raise GeometryError("SMILES inválido para a unidade repetitiva.")
    unit = Chem.MolFromSmiles(template.replace("[*:1]", "[Fr]").replace("[*:2]", "[Cs]"))
    if unit is None:
        raise GeometryError("SMILES inválido para a unidade repetitiva.")
    unit = Chem.AddHs(unit)
    fr = next((a for a in unit.GetAtoms() if a.GetSymbol() == "Fr"), None)
    cs = next((a for a in unit.GetAtoms() if a.GetSymbol() == "Cs"), None)
    if fr is None or cs is None:
        raise GeometryError("A unidade precisa dos dois pontos de conexão [*:1] e [*:2].")
    if len(fr.GetNeighbors()) != 1 or len(cs.GetNeighbors()) != 1:
        raise GeometryError("Cada ponto de conexão [*:1]/[*:2] deve ter exatamente um vizinho.")
    head_u = fr.GetNeighbors()[0].GetIdx()
    tail_u = cs.GetNeighbors()[0].GetIdx()
    bt_head = unit.GetBondBetweenAtoms(fr.GetIdx(), head_u).GetBondType()
    bt_tail = unit.GetBondBetweenAtoms(cs.GetIdx(), tail_u).GetBondType()
    if bt_head != bt_tail:
        raise GeometryError("As ligações de [*:1] e [*:2] têm tipos diferentes.")
    bond_key = bond_type_key(_ring_label(unit, tail_u), _ring_label(unit, head_u))

    n_unit_atoms = unit.GetNumAtoms()
    bare = Chem.Mol(unit)
    bare.RemoveAllConformers()
    combined = Chem.Mol(bare)
    for _ in range(n_units - 1):
        combined = Chem.CombineMols(combined, bare)

    wildcards = sorted((u * n_unit_atoms + w for u in range(n_units) for w in (fr.GetIdx(), cs.GetIdx())), reverse=True)
    removed_before = lambda idx: sum(1 for w in wildcards if w < idx)  # noqa: E731

    editable = Chem.RWMol(combined)
    for u in range(n_units - 1):
        editable.AddBond(tail_u + u * n_unit_atoms, head_u + (u + 1) * n_unit_atoms, bt_head)
    add_end_hydrogens(editable, template, n_units, head_u, tail_u + (n_units - 1) * n_unit_atoms)
    for w in wildcards:
        editable.RemoveAtom(w)
    mol = editable.GetMol()
    try:
        Chem.SanitizeMol(mol)
    except Exception as exc:
        raise GeometryError(f"Oligômero N={n_units} inválido para a unidade informada: {exc}") from exc

    n_before_caps = mol.GetNumAtoms()
    mol = Chem.AddHs(mol)

    unit_atoms: list[list[int]] = []
    heads: list[int] = []
    tails: list[int] = []
    fr_idx, cs_idx = fr.GetIdx(), cs.GetIdx()
    for u in range(n_units):
        base = u * n_unit_atoms
        atoms_u = [base + i - removed_before(base + i) for i in range(n_unit_atoms) if i not in (fr_idx, cs_idx)]
        unit_atoms.append(atoms_u)
        heads.append(base + head_u - removed_before(base + head_u))
        tails.append(base + tail_u - removed_before(base + tail_u))

    # Os dois H adicionados por AddHs ficam nos índices >= n_before_caps, ligados a heads[0] e tails[-1].
    added_hs = list(range(n_before_caps, mol.GetNumAtoms()))
    h_head = next((h for h in added_hs if any(nb.GetIdx() == heads[0] for nb in mol.GetAtomWithIdx(h).GetNeighbors())), None)
    h_tail = next(
        (h for h in added_hs if h != h_head and any(nb.GetIdx() == tails[-1] for nb in mol.GetAtomWithIdx(h).GetNeighbors())),
        None,
    )
    if h_head is None or h_tail is None:
        raise GeometryError("Não foi possível identificar os hidrogênios terminais da cadeia.")

    links = [(tails[u], heads[u + 1]) for u in range(n_units - 1)]
    dihedral_quads: list[dict[str, Any]] = []
    for b, c in links:
        a, d = _reference_neighbor(mol, b, c), _reference_neighbor(mol, c, b)
        if a is not None and d is not None:
            dihedral_quads.append({"atoms": [int(a), int(b), int(c), int(d)], "bond_type": bond_key})

    return {
        "mol": mol,
        "unit_atoms": unit_atoms,
        "heads": heads,
        "tails": tails,
        "h_head": int(h_head),
        "h_tail": int(h_tail),
        "links": links,
        "bond_key": bond_key,
        "dihedral_quads": dihedral_quads,
    }


def _map_parent_xyz(template: str, parent_xyz: str, parent_n: int) -> dict[str, Any]:
    """Mapeia o ``parent_xyz`` (independentemente da ordem de átomos) para as unidades do oligômero ``parent_n``."""
    require_rdkit()
    try:
        symbols, raw_coords = read_xyz_block(parent_xyz)
    except (ValueError, IndexError) as exc:
        raise GeometryError(f"XYZ da geometria-mãe ilegível: {exc}") from exc
    coords = _validate_coords(np.asarray(raw_coords, dtype=float), expected_n=len(symbols))

    indexed = _build_indexed_oligomer(template, parent_n)
    ref_mol = indexed["mol"]
    xyz_mol = _xyz_to_connected_mol(parent_xyz)
    if xyz_mol is None:
        raise GeometryError("Não foi possível ler a conectividade do XYZ da geometria-mãe.")
    if ref_mol.GetNumAtoms() != xyz_mol.GetNumAtoms() or ref_mol.GetNumBonds() != xyz_mol.GetNumBonds():
        raise GeometryError(
            f"A geometria-mãe ({xyz_mol.GetNumAtoms()} átomos, {xyz_mol.GetNumBonds()} ligações) não corresponde "
            f"ao oligômero N={parent_n} da unidade ({ref_mol.GetNumAtoms()} átomos, {ref_mol.GetNumBonds()} ligações)."
        )
    match = _strip_skeleton_mol(xyz_mol).GetSubstructMatch(_strip_skeleton_mol(ref_mol))
    if len(match) != ref_mol.GetNumAtoms():
        raise GeometryError(f"O grafo molecular da geometria-mãe não corresponde ao oligômero N={parent_n} da unidade.")

    ref_to_xyz = list(match)
    ordered_coords = coords[np.asarray(ref_to_xyz, dtype=int)]
    ordered_symbols = [symbols[i] for i in ref_to_xyz]
    return {
        **indexed,
        "symbols": ordered_symbols,
        "coords": ordered_coords,
        "parent_sha256": G.xyz_sha256(parent_xyz),
    }


def _measure_dihedrals(
    coords: np.ndarray, quads: list[dict[str, Any]], *, targets: list[str | None] | None = None
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, q in enumerate(quads):
        a, b, c, d = q["atoms"]
        deg = dihedral_deg(coords, a, b, c, d)
        target = targets[idx] if targets and idx < len(targets) else None
        row: dict[str, Any] = {
            "atoms": [a, b, c, d],
            "bond_type": q["bond_type"],
            "target": target,
            "start_deg": round(deg, 1),
            "final_deg": round(deg, 1),
            "folded_deg": round(min(abs(deg), 180.0 - abs(deg)), 1),
        }
        if target in DIHEDRAL_TARGETS:
            row["quadrant_ok"] = (abs(deg) > 90.0) == (target == "anti")
        rows.append(row)
    return rows


def _place_methyl_cap(anchor_pos: np.ndarray, bond_dir: np.ndarray, anchor_sym: str, existing: np.ndarray) -> tuple[list[str], np.ndarray]:
    """Posiciona um grupo ``-CH3`` ao longo de ``bond_dir`` maximizando distância dos H aos átomos existentes."""
    u = _unit_vector(bond_dir, "direção da tampa CH3")
    c_len = XC_BOND_LENGTH_A.get(anchor_sym, DEFAULT_XC_BOND_A)
    c_pos = anchor_pos + c_len * u
    ref = np.array([1.0, 0.0, 0.0]) if abs(u[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    e1 = _unit_vector(np.cross(u, ref), "base ortogonal CH3")
    e2 = np.cross(u, e1)

    best_hs: np.ndarray | None = None
    best_clear = -1.0
    for deg in (0.0, 20.0, 40.0, 60.0, 80.0, 100.0):
        alpha = math.radians(deg)
        hs = np.array([
            c_pos + CH_BOND_A * (
                (-TETRAHEDRAL_COS) * u
                + TETRAHEDRAL_SIN * (math.cos(alpha + 2.0 * math.pi * k / 3.0) * e1
                                     + math.sin(alpha + 2.0 * math.pi * k / 3.0) * e2)
            )
            for k in range(3)
        ], dtype=float)
        clear = float(np.linalg.norm(hs[:, None, :] - existing[None, :, :], axis=-1).min())
        if clear > best_clear:
            best_clear = clear
            best_hs = hs
    assert best_hs is not None
    return ["C", "H", "H", "H"], np.vstack([c_pos[None, :], best_hs])


def _expected_smiles_with_cap(template: str, n_units: int, *, end: str, cap: str) -> str | None:
    if cap == "H":
        return build_oligomer(template, n_units).smiles
    # Para tampa CH3 numa ponta e H na outra, monta via RDKit.
    indexed = _build_indexed_oligomer(template, n_units)
    mol = Chem.RWMol(indexed["mol"])
    h_idx = indexed["h_tail"] if end == "tail" else indexed["h_head"]
    anchor = indexed["tails"][-1] if end == "tail" else indexed["heads"][0]
    mol.RemoveAtom(h_idx)
    if h_idx < anchor:
        anchor -= 1
    c_idx = mol.AddAtom(Chem.Atom(6))
    mol.AddBond(anchor, c_idx, Chem.BondType.SINGLE)
    out = mol.GetMol()
    Chem.SanitizeMol(out)
    return Chem.MolToSmiles(Chem.RemoveHs(out), canonical=True, isomericSmiles=True)


def cut_oligomer(
    template: str,
    parent_xyz: str,
    parent_n: int,
    *,
    end: str = "tail",
    cap: str = "H",
    charge: int = 0,
    title: str = "",
) -> tuple[GeometryResult, dict[str, Any]]:
    """Corta uma unidade terminal de um oligômero ``parent_n`` (``n+1 → n``) preservando todos os diedros restantes."""
    if end not in VALID_ENDS:
        raise GeometryError(f"Ponta inválida para corte: '{end}' (use 'tail' ou 'head').")
    if cap not in VALID_CAPS:
        raise GeometryError(f"Tampa terminal inválida: '{cap}' (use 'H' ou 'CH3').")
    if isinstance(parent_n, bool) or not isinstance(parent_n, int) or parent_n < 2:
        raise GeometryError("O corte n+1 → n exige geometria-mãe com N >= 2.")

    mapped = _map_parent_xyz(template, parent_xyz, parent_n)
    target_n = parent_n - 1
    coords: np.ndarray = mapped["coords"]
    symbols: list[str] = mapped["symbols"]
    unit_atoms: list[list[int]] = mapped["unit_atoms"]
    heads: list[int] = mapped["heads"]
    tails: list[int] = mapped["tails"]

    if end == "tail":
        kept_units = unit_atoms[:target_n]
        kept_cap_idx = mapped["h_head"]
        anchor_old = tails[target_n - 1]
        removed_neighbor = heads[target_n]
    else:
        kept_units = unit_atoms[1:]
        kept_cap_idx = mapped["h_tail"]
        anchor_old = heads[1]
        removed_neighbor = tails[0]

    kept_indices = [idx for u in kept_units for idx in u]
    old_to_new = {old: new for new, old in enumerate(kept_indices)}
    # Preserva exatamente as coordenadas das unidades restantes e do H terminal da outra ponta.
    new_symbols = [symbols[i] for i in kept_indices] + [symbols[kept_cap_idx]]
    new_coords_list = [coords[i] for i in kept_indices] + [coords[kept_cap_idx]]
    existing_arr = np.asarray(new_coords_list, dtype=float)

    bond_dir = _unit_vector(coords[removed_neighbor] - coords[anchor_old], "ligação cortada")
    anchor_sym = symbols[anchor_old]
    if cap == "H":
        xh = XH_BOND_LENGTH_A.get(anchor_sym, DEFAULT_XH_BOND_A)
        cap_pos = coords[anchor_old] + xh * bond_dir
        new_symbols.append("H")
        new_coords = np.vstack([existing_arr, cap_pos[None, :]])
    else:
        cap_syms, cap_pts = _place_methyl_cap(coords[anchor_old], bond_dir, anchor_sym, existing_arr)
        new_symbols.extend(cap_syms)
        new_coords = np.vstack([existing_arr, cap_pts])

    # Quads dos diedros inter-unidades preservados, remapeados para os novos índices.
    kept_quads = [
        {"atoms": [old_to_new[a] for a in q["atoms"]], "bond_type": q["bond_type"]}
        for q in mapped["dihedral_quads"]
        if all(a in old_to_new for a in q["atoms"])
    ]
    dihedrals = _measure_dihedrals(new_coords, kept_quads)

    # Distância mínima não-ligada (d_topo >= 3) sobre a nova molécula.
    raw_xyz = _format_xyz(new_symbols, new_coords, title or f"PolyCalc corte N={parent_n}->{target_n}")
    centered_xyz = center_xyz_block(raw_xyz)
    new_mol = _xyz_to_connected_mol(centered_xyz)
    min_nb = min_nonbonded_distance(new_mol, min_topo_distance=DEFAULT_NONBONDED_MIN_TOPO) if new_mol is not None else None
    warnings: list[str] = []
    if min_nb is not None and min_nb < MIN_ATOM_DISTANCE_A:
        warnings.append(
            f"Contato curto entre átomos não ligados (d_topo ≥ {DEFAULT_NONBONDED_MIN_TOPO}): "
            f"{min_nb:.2f} Å (< {MIN_ATOM_DISTANCE_A:.2f} Å)."
        )

    expected_smiles = _expected_smiles_with_cap(template, target_n, end=end, cap=cap)
    formula = _expected_formula(expected_smiles) or ""
    result = GeometryResult(
        xyz=centered_xyz,
        method="corte",
        energy=None,
        energy_unit="kcal/mol",
        n_conformers_requested=0,
        n_conformers_embedded=0,
        converged=True,
        formula=formula,
        n_atoms=len(new_symbols),
        seed=0,
        warnings=warnings,
        builder="neighbor_cut",
        method_used="corte",
        dihedral_mode="preservado",
        dihedrals=dihedrals,
        min_nonbonded_distance_A=None if min_nb is None else round(min_nb, 3),
        source="corte",
    )
    result = _guard_valence(result, title, _expected_formula(expected_smiles))
    result = _check_identity(result, expected_smiles, charge=charge)
    meta = {
        "origem": "corte",
        "parent_n_units": int(parent_n),
        "target_n_units": int(target_n),
        "parent_sha256": mapped["parent_sha256"],
        "end": end,
        "cap": cap,
    }
    return result, meta


def extend_oligomer(
    template: str,
    parent_xyz: str,
    parent_n: int,
    *,
    dihedral: str = "anti",
    dihedral_deg_target: float | None = None,
    end: str = "tail",
    charge: int = 0,
    title: str = "",
) -> tuple[GeometryResult, dict[str, Any]]:
    """Estende rigidamente um oligômero ``parent_n`` (``n−1 → n``) preservando diedros existentes e acertando o quadrante."""
    if end not in VALID_ENDS:
        raise GeometryError(f"Ponta inválida para extensão: '{end}' (use 'tail' ou 'head').")
    mode = str(dihedral or "").lower()
    if mode not in DIHEDRAL_TARGETS:
        raise GeometryError(f"Quadrante alvo inválido para extensão: '{dihedral}' (use 'anti' ou 'syn').")
    if isinstance(parent_n, bool) or not isinstance(parent_n, int) or parent_n < 1:
        raise GeometryError("A extensão n−1 → n exige geometria-mãe com N >= 1.")
    if dihedral_deg_target is not None:
        if (isinstance(dihedral_deg_target, bool) or not isinstance(dihedral_deg_target, (int, float))
                or not math.isfinite(float(dihedral_deg_target)) or abs(float(dihedral_deg_target)) > 180.0):
            raise GeometryError("dihedral_deg_target precisa ser um ângulo finito entre -180° e 180°.")
        target_abs = abs(float(dihedral_deg_target))
        if (target_abs > 90.0) != (mode == "anti"):
            raise GeometryError(f"Ângulo alvo {dihedral_deg_target}° incompatível com o quadrante '{mode}'.")
    else:
        target_abs = DIHEDRAL_TARGETS[mode]

    mapped = _map_parent_xyz(template, parent_xyz, parent_n)
    target_n = parent_n + 1
    target_idx = _build_indexed_oligomer(template, target_n)
    coords: np.ndarray = mapped["coords"]
    unit_atoms: list[list[int]] = mapped["unit_atoms"]
    heads: list[int] = mapped["heads"]
    tails: list[int] = mapped["tails"]
    h_head: int = mapped["h_head"]
    h_tail: int = mapped["h_tail"]

    # Comprimento da nova ligação inter-unidades: usa a ligação inter-unidades da própria mãe (ou 1,46 Å se N=1).
    if parent_n >= 2:
        b_ref, c_ref = mapped["links"][-1 if end == "tail" else 0]
        bond_len = float(np.linalg.norm(coords[c_ref] - coords[b_ref]))
    else:
        bond_len = BOND_LENGTH_A

    # Monta coordenadas na exata ordenação de target_idx["mol"].
    target_mol = target_idx["mol"]
    target_coords = np.zeros((target_mol.GetNumAtoms(), 3), dtype=float)
    target_symbols = [a.GetSymbol() for a in target_mol.GetAtoms()]

    if end == "tail":
        # Copia unidades 0..parent_n-1 e h_head intactos (nenhum diedro existente se move!).
        for u in range(parent_n):
            for old_i, new_i in zip(unit_atoms[u], target_idx["unit_atoms"][u]):
                target_coords[new_i] = coords[old_i]
        target_coords[target_idx["h_head"]] = coords[h_head]

        # Posiciona cópia rígida da última unidade da mãe (u_src = parent_n - 1) na ponta tail.
        u_src = parent_n - 1
        src_atoms = unit_atoms[u_src]
        src_head = heads[u_src]
        anchor_pos = coords[tails[u_src]]
        d_out = _unit_vector(coords[h_tail] - anchor_pos, "saída da ponta tail")
        new_head_pos = anchor_pos + bond_len * d_out
        in_partner = coords[tails[u_src - 1]] if parent_n >= 2 else coords[h_head]
        v_in = _unit_vector(in_partner - coords[src_head], "entrada da unidade modelo")
        rot = _rotation_align(v_in, -d_out)

        new_block_indices = list(target_idx["unit_atoms"][parent_n]) + [target_idx["h_tail"]]
        src_block_pts = np.vstack([coords[src_atoms], coords[h_tail][None, :]])
        aligned = (src_block_pts - coords[src_head]) @ rot.T + new_head_pos
        for idx_new, pt in zip(new_block_indices, aligned):
            target_coords[idx_new] = pt

        pivot = new_head_pos
        rot_axis = d_out
        new_quad_idx = len(target_idx["dihedral_quads"]) - 1
    else:
        # Copia unidades 0..parent_n-1 para slots 1..parent_n e h_tail intactos.
        for u in range(parent_n):
            for old_i, new_i in zip(unit_atoms[u], target_idx["unit_atoms"][u + 1]):
                target_coords[new_i] = coords[old_i]
        target_coords[target_idx["h_tail"]] = coords[h_tail]

        # Posiciona cópia rígida da primeira unidade da mãe (u_src = 0) antes da unidade 0.
        u_src = 0
        src_atoms = unit_atoms[u_src]
        src_tail = tails[u_src]
        anchor_pos = coords[heads[u_src]]
        d_out = _unit_vector(coords[h_head] - anchor_pos, "saída da ponta head")
        new_tail_pos = anchor_pos + bond_len * d_out
        in_partner = coords[heads[1]] if parent_n >= 2 else coords[h_tail]
        v_in = _unit_vector(in_partner - coords[src_tail], "entrada da unidade modelo")
        rot = _rotation_align(v_in, -d_out)

        new_block_indices = list(target_idx["unit_atoms"][0]) + [target_idx["h_head"]]
        src_block_pts = np.vstack([coords[src_atoms], coords[h_head][None, :]])
        aligned = (src_block_pts - coords[src_tail]) @ rot.T + new_tail_pos
        for idx_new, pt in zip(new_block_indices, aligned):
            target_coords[idx_new] = pt

        pivot = new_tail_pos
        rot_axis = d_out
        new_quad_idx = 0

    # Ajusta apenas a nova unidade por rotação rígida em torno da nova ligação para acertar o quadrante pedido,
    # escolhendo entre +target_abs e -target_abs o sinal de maior distância mínima não-ligada (d_topo >= 3).
    if target_idx["dihedral_quads"]:
        qa, qb, qc, qd = target_idx["dihedral_quads"][new_quad_idx]["atoms"]
        base_pts = target_coords[new_block_indices].copy()
        curr_deg = dihedral_deg(target_coords, qa, qb, qc, qd)

        best_coords: np.ndarray | None = None
        best_clear = -1.0
        for signed_target in (target_abs, -target_abs):
            cand = target_coords.copy()
            delta_rad = math.radians(signed_target - curr_deg)
            r_mat = _rodrigues(rot_axis, delta_rad)
            cand[new_block_indices] = (base_pts - pivot) @ r_mat.T + pivot
            # Verifica o sinal da rotação (caso a orientação do eixo b->c seja oposta a rot_axis).
            got = dihedral_deg(cand, qa, qb, qc, qd)
            err = abs(((got - signed_target + 180.0) % 360.0) - 180.0)
            if err > 1e-2:
                r_mat = _rodrigues(rot_axis, -delta_rad)
                cand[new_block_indices] = (base_pts - pivot) @ r_mat.T + pivot
            clear = min_nonbonded_distance(target_mol, cand, min_topo_distance=DEFAULT_NONBONDED_MIN_TOPO)
            score = float("inf") if clear is None else clear
            if best_coords is None or score > best_clear:
                best_clear = score
                best_coords = cand
        assert best_coords is not None
        target_coords = best_coords

    targets_list: list[str | None] = [None] * len(target_idx["dihedral_quads"])
    if targets_list:
        targets_list[new_quad_idx] = mode
    dihedrals = _measure_dihedrals(target_coords, target_idx["dihedral_quads"], targets=targets_list)

    min_nb = min_nonbonded_distance(target_mol, target_coords, min_topo_distance=DEFAULT_NONBONDED_MIN_TOPO)
    warnings: list[str] = []
    if min_nb is not None and min_nb < MIN_ATOM_DISTANCE_A:
        warnings.append(
            f"Contato curto entre átomos não ligados (d_topo ≥ {DEFAULT_NONBONDED_MIN_TOPO}): "
            f"{min_nb:.2f} Å (< {MIN_ATOM_DISTANCE_A:.2f} Å). Confira a geometria antes de otimizar."
        )

    raw_xyz = _format_xyz(target_symbols, target_coords, title or f"PolyCalc extensao N={parent_n}->{target_n} ({mode})")
    centered_xyz = center_xyz_block(raw_xyz)
    expected_smiles = build_oligomer(template, target_n).smiles
    formula = _expected_formula(expected_smiles) or ""
    result = GeometryResult(
        xyz=centered_xyz,
        method="extensao",
        energy=None,
        energy_unit="kcal/mol",
        n_conformers_requested=0,
        n_conformers_embedded=0,
        converged=True,
        formula=formula,
        n_atoms=len(target_symbols),
        seed=0,
        warnings=warnings,
        builder="neighbor_extend",
        method_used="extensao",
        dihedral_mode=mode,
        dihedrals=dihedrals,
        min_nonbonded_distance_A=None if min_nb is None else round(min_nb, 3),
        source="extensao",
    )
    result = _guard_valence(result, title, _expected_formula(expected_smiles))
    result = _check_identity(result, expected_smiles, charge=charge)
    meta = {
        "origem": "extensao",
        "parent_n_units": int(parent_n),
        "target_n_units": int(target_n),
        "parent_sha256": mapped["parent_sha256"],
        "dihedral_target": mode,
        "end": end,
    }
    return result, meta
