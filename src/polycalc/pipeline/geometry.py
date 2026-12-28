"""Geometria 3D a partir do SMILES do oligômero + pré-otimização por campo de força.

- Construção por unidades (E15-S01): a unidade é embutida com semente fixa, fica
  a conformação de maior distância entre as pontas de ligação e as unidades são empilhadas ao longo desse eixo,
  as ímpares giradas 180° (alternância sindiotática). A pré-otimização parte dessas coordenadas.
- Construção do oligômero inteiro (``builder="whole"``): embedding RDKit ETKDGv3 com todos os hidrogênios
  explícitos (extremidades capeadas com H, exatamente como o oligômero de ``chem.oligomer``).
- Todo XYZ sai com o centro de massa na origem e os eixos principais de inércia nos eixos (E15-S02): o
  quadrupolo depende da origem e da orientação.
- UFF / MMFF94 / MMFF94s: RDKit.
- GAFF: Open Babel (``openbabel.pybel``), minimizando os conformeros gerados pelo RDKit.

Devolve o conformero de menor energia e um relatório para o manifesto.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any, cast

from ..chem._rdkit import Chem, require_rdkit
from ..chem.geometry_check import DEFAULT_NONBONDED_MIN_TOPO, min_nonbonded_distance
from ..chem.valence import ValenceError, check_valence
from ..parsers.geometry import atomic_mass, read_xyz_block, strip_charge

BOND_LENGTH_A = 1.46  # ligação entre unidades
UNIT_CONFORMERS = 50
MIN_NONBONDED_TOPO_DISTANCE = DEFAULT_NONBONDED_MIN_TOPO  # exclui ligações covalentes (d_topo=1) e pares geminais (d_topo=2)
MIN_ATOM_DISTANCE_A = 1.2  # abaixo disso dois átomos não ligados (d_topo >= 3) estão sobrepostos


class GeometryError(RuntimeError):
    pass


class FreeValenceError(GeometryError, ValenceError):
    """A geometria gerada tem átomo com valência livre: não pode virar pacote de cálculo."""


class UnitConformerSwitchError(GeometryError):
    """O confôrmero da unidade usado na série não serviu neste N e a troca não foi autorizada."""


@dataclass
class GeometryResult:
    xyz: str
    method: str
    energy: float | None
    energy_unit: str
    n_conformers_requested: int
    n_conformers_embedded: int
    converged: bool
    formula: str
    n_atoms: int
    seed: int
    warnings: list[str] = field(default_factory=list)
    builder: str = "whole"
    unit_head_tail_A: float | None = None  # distância entre as pontas de ligação da unidade escolhida
    end_to_end_before_A: float | None = None  # primeira a última ponta de ligação, antes da pré-otimização
    end_to_end_after_A: float | None = None
    valence: dict | None = None  # resultado da guarda de valência (chem/valence.py) sobre o XYZ final
    method_used: str | None = None  # campo de força que de fato rodou (MMFF94s sem parâmetro → UFF)
    unit_conformer_id: int | None = None  # confôrmero da unidade usado (o mesmo em toda a série)
    unit_conformer_requested: int | None = None  # confôrmero da série pedido antes de montar este N
    unit_conformer_switched: bool = False  # True quando este N precisou trocar o confôrmero da série
    dihedral_mode: str | None = None  # anti | syn | tabela | none
    dihedrals: list = field(default_factory=list)  # um por ligação entre unidades: átomos, alvo, partida e final
    min_nonbonded_distance_A: float | None = None  # menor distância (Å) entre pares com d_topo >= 3
    connectivity_ok: bool | None = None  # grafo do XYZ igual ao do SMILES do oligômero (portão A)
    electrons_even: bool | None = None
    # Unidade embutida que gerou a série (símbolos, coordenadas em precisão total, confôrmero): é o que se guarda para
    # reconstruir a mesma geometria sem novo embedding. Fica fora do relatório (é grande e vai para o arquivo do estudo).
    unit: dict | None = None
    source: str = "gerada"  # gerada | reconstruida (unidade salva) | reutilizada (XYZ salvo) | girada (só o diedro)

    def report(self) -> dict:
        data = asdict(self)
        data.pop("xyz")
        data.pop("unit")
        return data


REPORT_FIELDS = {f for f in GeometryResult.__dataclass_fields__ if f not in ("xyz", "unit")}


def from_saved(xyz: str, report: dict, smiles: str | None, title: str = "", *, charge: int = 0) -> GeometryResult:
    """Geometria de partida guardada (do próprio estudo ou importada): nada é regerado, mas a guarda de valência e o
    portão A rodam de novo sobre o XYZ, como em qualquer geometria que vira pacote."""
    fields = {k: v for k, v in (report or {}).items() if k in REPORT_FIELDS}
    fields.setdefault("method", "salva")
    for key, default in (("energy", None), ("energy_unit", "kcal/mol"), ("n_conformers_requested", 0),
                         ("n_conformers_embedded", 0), ("converged", True), ("formula", ""), ("n_atoms", 0), ("seed", 0)):
        fields.setdefault(key, default)
    fields["warnings"] = []
    fields["valence"] = fields["connectivity_ok"] = fields["electrons_even"] = None
    result = GeometryResult(xyz=xyz, **fields)
    result.source = "reutilizada"
    result = _guard_valence(result, title, _expected_formula(smiles))
    return _check_identity(result, smiles, charge=charge)


def build_3d(smiles: str, method: str = "MMFF94", n_conformers: int = 10, max_iters: int = 2000,
             seed: int = 42, title: str = "", *, template: str | None = None, n_units: int | None = None,
             builder: str = "whole", dihedral: str = "none", dihedral_table: dict | None = None,
             unit_conformer: int | None = None, fallback_uff: bool = False,
             unit_coords: dict | None = None, allow_conformer_switch: bool = False,
             charge: int = 0) -> GeometryResult:
    if builder == "units" and template and n_units and method != "GAFF":
        result = build_3d_units(template, int(n_units), method, int(n_conformers), int(max_iters), int(seed), title,
                                dihedral=dihedral, dihedral_table=dihedral_table, unit_conformer=unit_conformer,
                                fallback_uff=fallback_uff, unit_coords=unit_coords,
                                allow_conformer_switch=allow_conformer_switch)
    else:
        result = _build_3d_whole(smiles, method, n_conformers, max_iters, seed, title, fallback_uff=fallback_uff)
        result.xyz = center_xyz_block(result.xyz)
        if builder == "units":
            result.warnings.append("Construção por unidades não disponível para este caso (GAFF ou sem modelo da unidade); "
                                   "usado o oligômero inteiro.")
    result = _guard_valence(result, title, _expected_formula(smiles))
    return _check_identity(result, smiles, charge=charge)


def rotate_between_units(parent: GeometryResult, pattern: str, smiles: str | None, template: str, n_units: int,
                         title: str = "", *, charge: int = 0) -> GeometryResult:
    """A outra conformação a partir da geometria pronta ``parent``: cada diedro entre unidades é girado até o ângulo de
    ``pattern`` (``DIHEDRAL_TARGETS``) e nada mais muda. Ligações, ângulos e a geometria de cada unidade ficam os mesmos,
    porque a rotação é rígida e não há campo de força depois. Recusa se a rotação encostar átomos.

    Os átomos de cada diedro vêm do modelo da unidade (``template``) com ``n_units``, nunca do registro de ``parent``,
    que pode ter sido importado: registro ou XYZ que não bata com o modelo é recusado."""
    import numpy as np

    from ..chem import torsions as T
    from .geometry_neighbor import _build_indexed_oligomer

    target = DIHEDRAL_TARGETS[pattern]
    way_out = "Desligue a opção «Girar só o diedro na segunda conformação» para construir esta conformação do zero."
    try:
        geo = T.read_xyz(parent.xyz.encode("utf-8"))
        model = _build_indexed_oligomer(template, n_units)
        rows, mol = model["dihedral_quads"], model["mol"]
        if len(rows) != n_units - 1:
            raise GeometryError("nem toda ligação entre unidades tem um diedro definido.")
        saved = parent.dihedrals if isinstance(parent.dihedrals, list) else []
        if [row.get("atoms") if isinstance(row, dict) else None for row in saved] != [row["atoms"] for row in rows]:
            raise GeometryError(f"os diedros entre unidades registrados na geometria de partida não são os {n_units - 1} "
                                "desta unidade.")
        bonds = {(min(pair), max(pair)) for pair in ((b.GetBeginAtomIdx(), b.GetEndAtomIdx()) for b in mol.GetBonds())}
        if list(geo.symbols) != [a.GetSymbol() for a in mol.GetAtoms()] or T.bond_set(geo.adj) != bonds:
            raise GeometryError("os átomos ou as ligações da geometria de partida não são os desta unidade, na mesma ordem.")
        requests = [T.Request(cast(tuple[int, int, int, int], tuple(row["atoms"])), target) for row in rows]
        text, turned = T.rotated_xyz(geo, requests, title or geo.title)
    except (T.TorsionError, GeometryError) as exc:
        raise GeometryError(f"Não consegui girar só o diedro: {exc} {way_out}") from exc
    xyz = center_xyz_block(text)
    _, coords = read_xyz_block(xyz)
    closest = min_nonbonded_distance(_bond_graph(geo.symbols, T.bond_set(geo.adj)), np.asarray(coords),
                                     min_topo_distance=MIN_NONBONDED_TOPO_DISTANCE)
    if closest is not None and closest < MIN_ATOM_DISTANCE_A:
        raise GeometryError(f"Girar só o diedro para {target:g}° deixaria átomos não ligados a {closest:.2f} Å (mínimo "
                            f"{MIN_ATOM_DISTANCE_A:g} Å). {way_out}")
    dihedrals = []
    for row, done in zip(rows, turned):
        final = float(done["depois_graus"])
        dihedrals.append({"atoms": list(row["atoms"]), "bond_type": row["bond_type"], "target": pattern,
                          "start_deg": round(float(done["antes_graus"]), 1), "final_deg": round(final, 1),
                          "folded_deg": round(min(abs(final), 180 - abs(final)), 1),
                          "quadrant_ok": (abs(final) > 90) == (pattern == "anti")})
    result = replace(
        parent, xyz=xyz, energy=None, warnings=[f"Na geometria que foi girada: {w}" for w in parent.warnings],
        end_to_end_before_A=None, end_to_end_after_A=None, dihedral_mode=pattern, dihedrals=dihedrals,
        min_nonbonded_distance_A=None if closest is None else round(closest, 3), unit=None, source="girada")
    try:
        return _check_identity(_guard_valence(result, title, _expected_formula(smiles)), smiles, charge=charge)
    except GeometryError as exc:  # a de partida já passou por aqui: foi o giro. Só este N cai, não o pacote inteiro
        raise GeometryError(f"Não consegui girar só o diedro: {exc} {way_out}") from exc


def _bond_graph(symbols: list[str], bonded: set[tuple[int, int]]) -> Any:
    """Molécula só com átomos e ligações simples, na ordem do XYZ: serve para contar quantas ligações separam dois átomos."""
    require_rdkit()
    mol = Chem.RWMol()
    for symbol in symbols:
        mol.AddAtom(Chem.Atom(symbol))
    for a, b in sorted(bonded):
        mol.AddBond(a, b, Chem.BondType.SINGLE)
    return mol


def _check_identity(result: GeometryResult, smiles: str | None, *, charge: int = 0) -> GeometryResult:
    """Portão A: o grafo do XYZ é o do SMILES do oligômero e a paridade de elétrons corresponde à carga."""
    from ..chem.connectivity import electron_count, smiles_skeleton, xyz_skeleton

    if smiles:
        want, got = smiles_skeleton(smiles), xyz_skeleton(result.xyz)
        result.connectivity_ok = None if want is None or got is None else want == got
        if result.connectivity_ok is False:
            result.warnings.append("A conectividade do XYZ difere da do SMILES do oligômero (ligação formada ou rompida).")
    electrons = electron_count(result.xyz, charge)
    result.electrons_even = None if electrons is None else electrons % 2 == 0
    if result.electrons_even is False:
        result.warnings.append(f"Número ímpar de elétrons ({electrons}) com carga {int(charge)}: não é camada fechada.")
    return result


def _expected_formula(smiles: str | None) -> str | None:
    """Fórmula do oligômero pelo SMILES (H implícitos incluídos): caminho independente do construtor do XYZ."""
    mol = Chem.MolFromSmiles(smiles) if smiles else None
    if mol is None:
        return None
    from rdkit.Chem import rdMolDescriptors

    return strip_charge(rdMolDescriptors.CalcMolFormula(mol))


def _guard_valence(result: GeometryResult, label: str = "", expected: str | None = None) -> GeometryResult:
    """Toda geometria que sai daqui passa pela guarda: com valência livre, não há XYZ nem pacote.

    ``expected``: fórmula do oligômero vinda do SMILES. Com ela a guarda também recusa XYZ com átomo a menos que os
    vizinhos não denunciam (um H faltando num carbono sp3) e sabe dizer se o problema é átomo faltando ou ligação rompida.
    """
    report = check_valence(result.xyz)
    prefix = f"{label}: " if label else ""
    if not report.ok:
        detail = ""
        if expected and expected == report.formula:
            detail = (f" Os átomos estão todos presentes ({expected}): a pré-otimização deixou ligações rompidas "
                      "(geometria distorcida).")
        elif expected:
            detail = f" A fórmula do oligômero é {expected}: há átomos a menos ou a mais no XYZ."
        raise FreeValenceError(prefix + report.message() + detail)
    if expected and expected != report.formula:
        raise FreeValenceError(f"{prefix}Geometria com valência livre: o XYZ tem fórmula {report.formula}, mas o "
                               f"oligômero é {expected}. Há átomos a menos ou a mais.")
    result.valence = report.as_dict()
    return result


def _build_3d_whole(smiles: str, method: str, n_conformers: int, max_iters: int, seed: int,
                    title: str, *, fallback_uff: bool = False) -> GeometryResult:
    require_rdkit()
    from rdkit.Chem import AllChem, rdMolDescriptors

    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise GeometryError("SMILES inválido para geração 3D.")
    if any(atom.GetAtomicNum() == 0 for atom in mol.GetAtoms()):
        raise GeometryError("O SMILES ainda tem pontos de conexão ([*]): a geometria precisa do oligômero já "
                            "terminado em H, não da unidade repetitiva.")
    mol = Chem.AddHs(mol)
    params = AllChem.ETKDGv3()
    params.randomSeed = int(seed)
    params.pruneRmsThresh = 0.1
    conf_ids = list(AllChem.EmbedMultipleConfs(mol, numConfs=int(n_conformers), params=params))
    warnings: list[str] = []
    if not conf_ids:
        params.useRandomCoords = True
        conf_ids = list(AllChem.EmbedMultipleConfs(mol, numConfs=int(n_conformers), params=params))
        warnings.append("Embedding padrão falhou; usadas coordenadas iniciais aleatórias.")
    if not conf_ids:
        raise GeometryError("O RDKit não conseguiu gerar coordenadas 3D para esta estrutura.")

    energies: list[tuple[int, float, bool]] = []
    unit = "kcal/mol"
    requested = method
    if method in ("MMFF94", "MMFF94s") and fallback_uff and not AllChem.MMFFHasAllMoleculeParams(mol):
        warnings.append(f"{method} sem parâmetros para todos os átomos; usado UFF (reserva).")
        method = "UFF"
    if method == "UFF":
        if not AllChem.UFFHasAllMoleculeParams(mol):
            raise GeometryError("UFF não tem parâmetros para todos os átomos desta estrutura.")
        for cid, (not_conv, energy) in zip(conf_ids, AllChem.UFFOptimizeMoleculeConfs(mol, maxIters=int(max_iters))):
            energies.append((cid, energy, not_conv == 0))
    elif method in ("MMFF94", "MMFF94s"):
        if not AllChem.MMFFHasAllMoleculeParams(mol):
            raise GeometryError(f"{method} não tem parâmetros para todos os átomos desta estrutura; tente UFF.")
        results = AllChem.MMFFOptimizeMoleculeConfs(mol, maxIters=int(max_iters), mmffVariant=method)
        for cid, (not_conv, energy) in zip(conf_ids, results):
            energies.append((cid, energy, not_conv == 0))
    elif method == "GAFF":
        return _gaff(mol, conf_ids, int(max_iters), int(n_conformers), int(seed), warnings, title)
    else:
        raise GeometryError(f"Campo de força '{method}' ainda não disponível.")

    best_id, best_energy, converged = min(energies, key=lambda item: item[1])
    if not converged:
        warnings.append("A minimização do melhor conformero atingiu o limite de iterações.")
    import numpy as np

    best_conf = mol.GetConformer(best_id)
    best_pos = np.array([list(best_conf.GetAtomPosition(i)) for i in range(mol.GetNumAtoms())], dtype=float)
    min_nb = min_nonbonded_distance(mol, best_pos, min_topo_distance=MIN_NONBONDED_TOPO_DISTANCE)
    if min_nb is not None and min_nb < MIN_ATOM_DISTANCE_A:
        warnings.append(
            f"Contato muito curto entre átomos não ligados (d_topo ≥ {MIN_NONBONDED_TOPO_DISTANCE}): "
            f"{min_nb:.2f} Å (< {MIN_ATOM_DISTANCE_A:.2f} Å). Confira a geometria antes de calcular."
        )
    xyz = Chem.MolToXYZBlock(mol, confId=best_id)
    if title:
        lines = xyz.splitlines()
        lines[1] = title
        xyz = "\n".join(lines) + "\n"
    return GeometryResult(
        xyz=xyz, method=requested, energy=float(best_energy), energy_unit=unit,
        n_conformers_requested=int(n_conformers), n_conformers_embedded=len(conf_ids), converged=converged,
        formula=rdMolDescriptors.CalcMolFormula(mol), n_atoms=mol.GetNumAtoms(), seed=int(seed), warnings=warnings,
        method_used=method, min_nonbonded_distance_A=None if min_nb is None else round(min_nb, 3),
    )


def _gaff(mol, conf_ids, max_iters, n_conformers, seed, warnings, title) -> GeometryResult:
    try:
        from openbabel import pybel
    except ImportError as exc:
        raise GeometryError("GAFF requer o Open Babel: conda install -c conda-forge openbabel") from exc
    from rdkit.Chem import rdMolDescriptors

    ff = pybel._forcefields.get("gaff")
    if ff is None:
        raise GeometryError("Esta instalação do Open Babel não tem o campo de força GAFF.")
    best = None
    for cid in conf_ids:
        ob = pybel.readstring("mol", Chem.MolToMolBlock(mol, confId=cid))
        if not ff.Setup(ob.OBMol):
            raise GeometryError("O GAFF (Open Babel) não conseguiu tipar os átomos desta estrutura.")
        ff.ConjugateGradients(max_iters)
        ff.GetCoordinates(ob.OBMol)
        energy = ff.Energy()
        if best is None or energy < best[0]:
            best = (energy, ob)
    energy, ob = cast(tuple, best)
    xyz = ob.write("xyz")
    if title:
        lines = xyz.splitlines()
        lines[1] = title
        xyz = "\n".join(lines) + "\n"
    return GeometryResult(
        xyz=xyz, method="GAFF", energy=float(energy), energy_unit="kJ/mol (Open Babel)",
        n_conformers_requested=n_conformers, n_conformers_embedded=len(conf_ids), converged=True,
        formula=rdMolDescriptors.CalcMolFormula(mol), n_atoms=mol.GetNumAtoms(), seed=seed, warnings=warnings,
    )


# --------------------------------------------------------------------------- #
# Origem e orientação padronizadas (E15-S02)
# --------------------------------------------------------------------------- #

def center_xyz_block(xyz: str) -> str:
    """Translada para o centro de massa e alinha os eixos principais de inércia aos eixos (menor momento em x)."""
    import numpy as np

    symbols, coords = read_xyz_block(xyz)
    title = xyz.splitlines()[1]
    pos = np.array(coords, float)
    mass = np.array([atomic_mass(s) for s in symbols])
    pos -= (pos * mass[:, None]).sum(0) / mass.sum()
    inertia = sum(m * (np.dot(c, c) * np.eye(3) - np.outer(c, c)) for m, c in zip(mass, pos))
    _, vectors = np.linalg.eigh(inertia)  # colunas em ordem crescente de momento
    if np.linalg.det(vectors) < 0:
        vectors[:, 2] *= -1
    pos = pos @ vectors
    pos[np.abs(pos) < 5e-9] = 0.0
    body = "\n".join(f"{s:<2} {x:15.8f} {y:15.8f} {z:15.8f}" for s, (x, y, z) in zip(symbols, pos))
    return f"{len(symbols)}\n{title}\n{body}\n"


# --------------------------------------------------------------------------- #
# Construção por unidades (E15-S01)
# --------------------------------------------------------------------------- #

DIHEDRAL_TARGETS = {"anti": 165.0, "syn": 15.0}  # fora do plano exato: partida plana pode prender o otimizador numa sela


def bond_type_key(ring_a: str, ring_b: str) -> str:
    """Chave da tabela de ligações: os dois anéis em ordem alfabética (a ligação não tem sentido)."""
    return "|".join(sorted((ring_a, ring_b)))


def _ring_label(mol, idx: int) -> str:
    from ..chem.validation import _ring_name

    info = mol.GetRingInfo()
    rings = [r for r in info.AtomRings() if idx in r]
    if not rings:
        return "fora de anel"
    ring = min(rings, key=len)
    if any(info.NumAtomRings(i) > 1 for i in ring):
        return "fundido:" + "+".join(sorted({_ring_name(mol, r) for r in info.AtomRings() if set(ring).intersection(r)}))
    return _ring_name(mol, ring)


def _reference_neighbor(mol, atom_idx: int, partner: int) -> int | None:
    """Vizinho de referência do diedro: no anel, o heteroátomo de maior Z (S antes de N, de O); empate, o menor índice."""
    atom = mol.GetAtomWithIdx(atom_idx)
    ring_nbs = [nb for nb in atom.GetNeighbors() if nb.GetIdx() != partner and nb.GetAtomicNum() > 1
                and mol.GetRingInfo().NumAtomRings(nb.GetIdx()) and mol.GetRingInfo().AreAtomsInSameRing(nb.GetIdx(), atom_idx)]
    if not ring_nbs:
        ring_nbs = [nb for nb in atom.GetNeighbors() if nb.GetIdx() != partner and nb.GetAtomicNum() > 1]
    if not ring_nbs:
        return None
    return min(ring_nbs, key=lambda nb: (-nb.GetAtomicNum(), nb.GetIdx())).GetIdx()


def add_end_hydrogens(editable, template: str, n_units: int, first_head: int, last_tail: int) -> None:
    """Marca nas duas pontas os H que o ``AddHs`` não poria (átomo entre colchetes, ``n`` aromático)."""
    from ..chem.repeat_unit import end_hydrogens
    from ..chem.structure import StructureError, parse_smiles

    try:
        end_hs = end_hydrogens(parse_smiles(template), n_units)
    except StructureError as exc:
        raise GeometryError(str(exc)) from exc
    for idx, count in ((first_head, end_hs[1]), (last_tail, end_hs[2])):
        atom = editable.GetAtomWithIdx(idx)
        atom.SetNumExplicitHs(atom.GetNumExplicitHs() + count)


def build_3d_units(template: str, n_units: int, method: str = "UFF", n_conformers: int = UNIT_CONFORMERS,
                   max_iters: int = 2000, seed: int = 42, title: str = "", *, dihedral: str = "none",
                   dihedral_table: dict | None = None, unit_conformer: int | None = None,
                   fallback_uff: bool = False, unit_coords: dict | None = None,
                   allow_conformer_switch: bool = False) -> GeometryResult:
    """Oligômero de ``n_units`` unidades a partir do SMILES com wildcards ``[*:1]``/``[*:2]`` da unidade.

    ``dihedral``: ``none`` mantém o diedro que o empilhamento der (comportamento antigo); ``anti``/``syn`` fixa todo
    diedro entre unidades em 165°/15° antes da pré-otimização; ``tabela`` usa ``dihedral_table`` (tipo de ligação →
    anti/syn, ver :func:`bond_type_key`) e ``anti`` para o que não estiver na tabela. O diedro é medido entre os
    vizinhos de referência (heteroátomo de maior Z do anel de cada lado). A pré-otimização é livre, sem restrição;
    o portão B confere se o diedro final ficou no mesmo quadrante (anti > 90°, syn < 90°).

    ``unit_conformer``: confôrmero da unidade a tentar primeiro (o mesmo da série inteira, Ajuste 2).

    ``unit_coords``: unidade já embutida (``{"symbols", "coords", "conformer_id"}``, como em ``GeometryResult.unit``).
    Com ela não há embedding: a série parte exatamente dessas coordenadas. A semente fixa só repete o embedding na mesma
    plataforma (binários de arm64 e x86_64 podem cair em confôrmeros diferentes), então é a unidade salva que garante
    a mesma partida em outra máquina.
    """
    require_rdkit()
    import numpy as np
    from rdkit.Chem import AllChem, rdMolDescriptors, rdMolTransforms

    if dihedral not in ("none", "anti", "syn", "tabela"):
        raise GeometryError(f"Modo de diedro desconhecido: {dihedral}.")
    unit = Chem.MolFromSmiles(template.replace("[*:1]", "[Fr]").replace("[*:2]", "[Cs]"))
    if unit is None:
        raise GeometryError("SMILES inválido para a construção por unidades.")
    unit = Chem.AddHs(unit)
    fr = next((a for a in unit.GetAtoms() if a.GetSymbol() == "Fr"), None)
    cs = next((a for a in unit.GetAtoms() if a.GetSymbol() == "Cs"), None)
    if fr is None or cs is None:
        raise GeometryError("A unidade precisa dos dois pontos de conexão [*:1] e [*:2].")
    head, tail = fr.GetNeighbors()[0].GetIdx(), cs.GetNeighbors()[0].GetIdx()
    bond_type = unit.GetBondBetweenAtoms(fr.GetIdx(), head).GetBondType()
    bond_key = bond_type_key(_ring_label(unit, tail), _ring_label(unit, head))
    if dihedral == "tabela":
        choice = str((dihedral_table or {}).get(bond_key) or "anti").lower()
        if choice not in DIHEDRAL_TARGETS:
            raise GeometryError(f"Tabela de ligações: '{choice}' para {bond_key}; use anti ou syn.")
    else:
        choice = dihedral

    warnings: list[str] = []
    if dihedral == "tabela" and bond_key not in (dihedral_table or {}):
        warnings.append(f"Ligação {bond_key} fora da tabela de ligações; usado anti.")
    saved_conformer: int | None = None
    if unit_coords is not None:
        conf_ids = [_set_saved_unit(unit, unit_coords)]
        saved_conformer = unit_coords.get("conformer_id")
    else:
        params = AllChem.ETKDGv3()
        params.randomSeed = int(seed)
        conf_ids = list(AllChem.EmbedMultipleConfs(unit, numConfs=int(n_conformers), params=params))
        if not conf_ids:
            params.useRandomCoords = True
            conf_ids = list(AllChem.EmbedMultipleConfs(unit, numConfs=int(n_conformers), params=params))
            warnings.append("Embedding da unidade falhou; usadas coordenadas iniciais aleatórias.")
        if not conf_ids:
            raise GeometryError("O RDKit não conseguiu gerar coordenadas 3D para a unidade.")

    def span(cid: int) -> float:
        conf = unit.GetConformer(cid)
        return float(np.linalg.norm(np.array(conf.GetAtomPosition(head)) - np.array(conf.GetAtomPosition(tail))))

    ranked = sorted(conf_ids, key=lambda c: -span(c))  # a mais esticada primeiro; empate: a de menor índice, como no notebook
    if unit_conformer is not None and unit_conformer in ranked:
        ranked.remove(unit_conformer)
        ranked.insert(0, unit_conformer)
    n_atoms = unit.GetNumAtoms()
    bare = Chem.Mol(unit)
    bare.RemoveAllConformers()  # CombineMols carregaria os 50 conformeros da unidade
    combined = Chem.Mol(bare)
    for _ in range(n_units - 1):
        combined = Chem.CombineMols(combined, bare)
    wildcards = sorted((i * n_atoms + w for i in range(n_units) for w in (fr.GetIdx(), cs.GetIdx())), reverse=True)
    removed_before = lambda idx: sum(1 for w in wildcards if w < idx)  # noqa: E731
    first_head, last_tail = head, tail + (n_units - 1) * n_atoms
    links = [(tail + i * n_atoms - removed_before(tail + i * n_atoms),
              head + (i + 1) * n_atoms - removed_before(head + (i + 1) * n_atoms)) for i in range(n_units - 1)]
    def attempt(cid: int) -> dict:
        conf = unit.GetConformer(cid)
        base = np.array([list(conf.GetAtomPosition(i)) for i in range(n_atoms)])
        base -= base[head]  # ponta de ligação [*:1] na origem
        growth = base[tail].copy()
        axis = growth / np.linalg.norm(growth)
        step = axis * (np.linalg.norm(growth) + BOND_LENGTH_A)
        positions = np.zeros((n_atoms * n_units, 3))
        for i in range(n_units):
            block = base.copy()
            if i % 2:  # giro de 180° em torno do eixo de crescimento: v' = 2(v·k)k − v
                block = 2 * (block @ axis)[:, None] * axis[None] - block
            positions[i * n_atoms:(i + 1) * n_atoms] = block + i * step
        editable = Chem.RWMol(combined)
        for i in range(n_units - 1):
            editable.AddBond(tail + i * n_atoms, head + (i + 1) * n_atoms, bond_type)
        conformer = Chem.Conformer(n_atoms * n_units)
        for i, xyz in enumerate(positions):
            conformer.SetAtomPosition(i, [float(v) for v in xyz])
        editable.AddConformer(conformer, assignId=True)
        before = float(np.linalg.norm(positions[first_head] - positions[last_tail]))
        add_end_hydrogens(editable, template, n_units, first_head, last_tail)
        for idx in wildcards:
            editable.RemoveAtom(idx)
        mol = editable.GetMol()
        try:
            Chem.SanitizeMol(mol)
        except Exception as exc:  # RDKit lança tipos variados
            raise GeometryError(f"A unidade montada não é uma molécula válida: {exc}") from exc
        mol = Chem.AddHs(mol, addCoords=True)  # H das duas pontas da cadeia principal
        dihedrals = []
        for b, c in links:
            a, d = _reference_neighbor(mol, b, c), _reference_neighbor(mol, c, b)
            if a is None or d is None:
                continue
            row: dict[str, Any] = {"atoms": [a, b, c, d], "bond_type": bond_key,
                                   "target": choice if choice in DIHEDRAL_TARGETS else None}
            conf3d = mol.GetConformer()
            if choice in DIHEDRAL_TARGETS:
                rdMolTransforms.SetDihedralDeg(conf3d, a, b, c, d, DIHEDRAL_TARGETS[choice])
            row["start_deg"] = round(float(rdMolTransforms.GetDihedralDeg(conf3d, a, b, c, d)), 1)
            dihedrals.append(row)
        energy, converged = None, True
        use_ff = method
        if method in ("MMFF94", "MMFF94s") and fallback_uff and not AllChem.MMFFHasAllMoleculeParams(mol):
            use_ff = "UFF"  # MMFF94s sem parâmetro para algum átomo: UFF como reserva (registrado no manifesto)
        if use_ff == "UFF":
            if not AllChem.UFFHasAllMoleculeParams(mol):
                raise GeometryError("UFF não tem parâmetros para todos os átomos desta estrutura.")
            converged = AllChem.UFFOptimizeMolecule(mol, maxIters=int(max_iters)) == 0
            energy = AllChem.UFFGetMoleculeForceField(mol).CalcEnergy()
        elif use_ff in ("MMFF94", "MMFF94s"):
            if not AllChem.MMFFHasAllMoleculeParams(mol):
                raise GeometryError(f"{use_ff} não tem parâmetros para todos os átomos desta estrutura; tente UFF.")
            converged = AllChem.MMFFOptimizeMolecule(mol, maxIters=int(max_iters), mmffVariant=use_ff) == 0
            energy = AllChem.MMFFGetMoleculeForceField(
                mol, AllChem.MMFFGetMoleculeProperties(mol, mmffVariant=use_ff)).CalcEnergy()
        elif use_ff != "none":
            raise GeometryError(f"Campo de força '{use_ff}' ainda não disponível.")
        quadrant_ok = True
        for row in dihedrals:
            final = float(rdMolTransforms.GetDihedralDeg(mol.GetConformer(), *row["atoms"]))
            row["final_deg"] = round(final, 1)
            row["folded_deg"] = round(min(abs(final), 180 - abs(final)), 1)  # 0–90°: desvio do plano
            if row["target"]:
                row["quadrant_ok"] = (abs(final) > 90) == (row["target"] == "anti")
                quadrant_ok = quadrant_ok and bool(row["quadrant_ok"])
        final_pos = np.array([list(mol.GetConformer().GetAtomPosition(i)) for i in range(mol.GetNumAtoms())])
        a_end, b_end = first_head - removed_before(first_head), last_tail - removed_before(last_tail)
        min_nb = min_nonbonded_distance(mol, final_pos, min_topo_distance=MIN_NONBONDED_TOPO_DISTANCE)
        min_nb_rank = float("inf") if min_nb is None else min_nb
        after = float(np.linalg.norm(final_pos[a_end] - final_pos[b_end]))
        intact = check_valence(Chem.MolToXYZBlock(mol)).ok  # nenhuma ligação rompida pela pré-otimização
        return {"mol": mol, "energy": energy, "converged": converged, "before": before, "after": after, "ff": use_ff,
                "min_dist": min_nb, "min_dist_rank": min_nb_rank, "intact": intact, "dihedrals": dihedrals,
                "quadrant_ok": quadrant_ok,
                "ok": intact and (min_nb is None or min_nb >= MIN_ATOM_DISTANCE_A) and after >= 0.9 * before and quadrant_ok}

    # Portão B: a mais esticada que saia íntegra (sem ligação rompida), sem átomos não-ligados sobrepostos (d_topo >= 3),
    # sem encurtar a cadeia em mais de 10% e com os diedros no quadrante pedido.
    chosen = None
    for rank, cid in enumerate(ranked):
        tried = attempt(cid)
        tried["rank"], tried["cid"] = rank, cid
        if tried["ok"]:
            chosen = tried
            break
        if chosen is None or (tried["intact"], tried["quadrant_ok"], tried["min_dist_rank"], tried["after"]) > (
                chosen["intact"], chosen["quadrant_ok"], chosen["min_dist_rank"], chosen["after"]):
            chosen = tried  # nenhuma serviu até agora: guarda a menos ruim (íntegra antes de tudo)
    chosen = cast(dict, chosen)  # ranked nunca é vazia (sem conformação, GeometryError acima)
    conformer_id = int(saved_conformer if saved_conformer is not None else chosen["cid"])
    requested_conformer = int(unit_conformer) if unit_conformer is not None else None
    switched = requested_conformer is not None and conformer_id != requested_conformer
    if switched and not allow_conformer_switch:
        prefix = f"{title}: " if title else ""
        raise UnitConformerSwitchError(
            f"{prefix}O confôrmero {requested_conformer} da unidade (o da série) não serviu em N={n_units} "
            f"(seria trocado pelo confôrmero {conformer_id}). Geração interrompida para manter a unidade fixa na série; "
            "para permitir a troca explicitamente, defina allow_unit_conformer_switch=true na configuração do pipeline "
            "(ou --permitir-troca-conformero na CLI)."
        )
    dist_info = (f"distância mínima não-ligada {chosen['min_dist']:.2f} Å"
                 if chosen["min_dist"] is not None else "sem pares não-ligados")
    if not chosen["ok"] and unit_coords is not None:
        warnings.append("A unidade salva não deu uma cadeia íntegra, sem átomos sobrepostos, sem encurtar mais de 10% e com "
                        f"os diedros no quadrante pedido neste N ({dist_info}). "
                        "Confira a geometria antes de calcular.")
    elif not chosen["ok"]:
        warnings.append("Nenhuma das conformações da unidade deu uma cadeia íntegra, sem átomos sobrepostos, sem encurtar mais de "
                        f"10% e com os diedros no quadrante pedido; usada a menos ruim ({dist_info}). "
                        "Confira a geometria antes de calcular.")
        if switched:
            warnings.append(f"O confôrmero {requested_conformer} da unidade (o da série) não serviu neste N; usado o {conformer_id}.")
    elif switched:
        warnings.append(f"O confôrmero {requested_conformer} da unidade (o da série) não serviu neste N; usado o {conformer_id}.")
    elif chosen["rank"]:
        warnings.append(f"A conformação mais esticada da unidade dava átomos sobrepostos ou encurtava a cadeia; usada a "
                        f"nº {chosen['rank'] + 1} em esticamento.")
    mol, energy, converged = chosen["mol"], chosen["energy"], chosen["converged"]
    ends_before, ends_after, best = chosen["before"], chosen["after"], chosen["cid"]
    if chosen["ff"] != method:
        warnings.append(f"{method} sem parâmetros para todos os átomos; usado UFF (reserva).")
    unit_label = "kcal/mol"
    if not converged:
        warnings.append("A minimização atingiu o limite de iterações.")

    xyz = Chem.MolToXYZBlock(mol)
    lines = xyz.splitlines()
    lines[1] = title or f"PolyCalc {method} unidades N={n_units}"
    xyz = center_xyz_block("\n".join(lines) + "\n")
    best_conf = unit.GetConformer(best)
    unit_record = {"symbols": [a.GetSymbol() for a in unit.GetAtoms()],
                   "coords": [[float(v) for v in best_conf.GetAtomPosition(i)] for i in range(n_atoms)],
                   "conformer_id": conformer_id}
    return GeometryResult(
        xyz=xyz, method=method, energy=None if energy is None else float(energy), energy_unit=unit_label,
        n_conformers_requested=int(n_conformers), n_conformers_embedded=len(conf_ids), converged=converged,
        formula=rdMolDescriptors.CalcMolFormula(mol), n_atoms=mol.GetNumAtoms(), seed=int(seed), warnings=warnings,
        builder="units", unit_head_tail_A=span(best), end_to_end_before_A=ends_before, end_to_end_after_A=ends_after,
        method_used=chosen["ff"], unit_conformer_id=conformer_id, unit_conformer_requested=requested_conformer,
        unit_conformer_switched=switched, dihedral_mode=dihedral,
        dihedrals=chosen["dihedrals"],
        min_nonbonded_distance_A=None if chosen["min_dist"] is None else round(chosen["min_dist"], 3),
        unit=unit_record, source="reconstruida" if unit_coords is not None else "gerada",
    )


def _set_saved_unit(unit, saved: dict) -> int:
    """Põe as coordenadas salvas da unidade como o único confôrmero; recusa se os átomos não forem os mesmos."""
    symbols = [a.GetSymbol() for a in unit.GetAtoms()]
    coords = saved.get("coords") or []
    if list(saved.get("symbols") or []) != symbols or len(coords) != len(symbols):
        raise GeometryError("A unidade salva não corresponde a esta unidade (átomos diferentes ou em outra ordem). "
                            "Gere a geometria de novo ou importe a unidade certa.")
    conformer = Chem.Conformer(len(symbols))
    for i, xyz in enumerate(coords):
        conformer.SetAtomPosition(i, [float(v) for v in xyz])
    unit.RemoveAllConformers()
    return int(unit.AddConformer(conformer, assignId=True))
