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

from dataclasses import asdict, dataclass, field
from typing import cast

from ..chem._rdkit import Chem, require_rdkit
from ..chem.valence import ValenceError, check_valence
from ..parsers.geometry import atomic_mass, read_xyz_block, strip_charge

BOND_LENGTH_A = 1.46  # ligação entre unidades
UNIT_CONFORMERS = 50
MIN_ATOM_DISTANCE_A = 0.9  # abaixo disso dois átomos estão sobrepostos (a menor ligação, C–H, tem ~1,09 Å)


class GeometryError(RuntimeError):
    pass


class FreeValenceError(GeometryError, ValenceError):
    """A geometria gerada tem átomo com valência livre: não pode virar pacote de cálculo."""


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

    def report(self) -> dict:
        data = asdict(self)
        data.pop("xyz")
        return data


def build_3d(smiles: str, method: str = "MMFF94", n_conformers: int = 10, max_iters: int = 2000,
             seed: int = 42, title: str = "", *, template: str | None = None, n_units: int | None = None,
             builder: str = "whole") -> GeometryResult:
    if builder == "units" and template and n_units and method != "GAFF":
        result = build_3d_units(template, int(n_units), method, int(n_conformers), int(max_iters), int(seed), title)
    else:
        result = _build_3d_whole(smiles, method, n_conformers, max_iters, seed, title)
        result.xyz = center_xyz_block(result.xyz)
        if builder == "units":
            result.warnings.append("Construção por unidades não disponível para este caso (GAFF ou sem modelo da unidade); "
                                   "usado o oligômero inteiro.")
    return _guard_valence(result, title, _expected_formula(smiles))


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
                    title: str) -> GeometryResult:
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
    xyz = Chem.MolToXYZBlock(mol, confId=best_id)
    if title:
        lines = xyz.splitlines()
        lines[1] = title
        xyz = "\n".join(lines) + "\n"
    return GeometryResult(
        xyz=xyz, method=method, energy=float(best_energy), energy_unit=unit,
        n_conformers_requested=int(n_conformers), n_conformers_embedded=len(conf_ids), converged=converged,
        formula=rdMolDescriptors.CalcMolFormula(mol), n_atoms=mol.GetNumAtoms(), seed=int(seed), warnings=warnings,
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

def build_3d_units(template: str, n_units: int, method: str = "UFF", n_conformers: int = UNIT_CONFORMERS,
                   max_iters: int = 2000, seed: int = 42, title: str = "") -> GeometryResult:
    """Oligômero de ``n_units`` unidades a partir do SMILES com wildcards ``[*:1]``/``[*:2]`` da unidade."""
    require_rdkit()
    import numpy as np
    from rdkit.Chem import AllChem, rdMolDescriptors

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

    warnings: list[str] = []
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
    n_atoms = unit.GetNumAtoms()
    bare = Chem.Mol(unit)
    bare.RemoveAllConformers()  # CombineMols carregaria os 50 conformeros da unidade
    combined = Chem.Mol(bare)
    for _ in range(n_units - 1):
        combined = Chem.CombineMols(combined, bare)
    wildcards = sorted((i * n_atoms + w for i in range(n_units) for w in (fr.GetIdx(), cs.GetIdx())), reverse=True)
    removed_before = lambda idx: sum(1 for w in wildcards if w < idx)  # noqa: E731
    first_head, last_tail = head, tail + (n_units - 1) * n_atoms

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
        for idx in wildcards:
            editable.RemoveAtom(idx)
        mol = editable.GetMol()
        try:
            Chem.SanitizeMol(mol)
        except Exception as exc:  # RDKit lança tipos variados
            raise GeometryError(f"A unidade montada não é uma molécula válida: {exc}") from exc
        mol = Chem.AddHs(mol, addCoords=True)  # H das duas pontas da cadeia principal
        energy, converged = None, True
        if method == "UFF":
            if not AllChem.UFFHasAllMoleculeParams(mol):
                raise GeometryError("UFF não tem parâmetros para todos os átomos desta estrutura.")
            converged = AllChem.UFFOptimizeMolecule(mol, maxIters=int(max_iters)) == 0
            energy = AllChem.UFFGetMoleculeForceField(mol).CalcEnergy()
        elif method in ("MMFF94", "MMFF94s"):
            if not AllChem.MMFFHasAllMoleculeParams(mol):
                raise GeometryError(f"{method} não tem parâmetros para todos os átomos desta estrutura; tente UFF.")
            converged = AllChem.MMFFOptimizeMolecule(mol, maxIters=int(max_iters), mmffVariant=method) == 0
            energy = AllChem.MMFFGetMoleculeForceField(
                mol, AllChem.MMFFGetMoleculeProperties(mol, mmffVariant=method)).CalcEnergy()
        elif method != "none":
            raise GeometryError(f"Campo de força '{method}' ainda não disponível.")
        final = np.array([list(mol.GetConformer().GetAtomPosition(i)) for i in range(mol.GetNumAtoms())])
        a, b = first_head - removed_before(first_head), last_tail - removed_before(last_tail)
        dist = np.linalg.norm(final[:, None] - final[None], axis=-1) + np.eye(len(final)) * 99
        after = float(np.linalg.norm(final[a] - final[b]))
        intact = check_valence(Chem.MolToXYZBlock(mol)).ok  # nenhuma ligação rompida pela pré-otimização
        return {"mol": mol, "energy": energy, "converged": converged, "before": before, "after": after,
                "min_dist": float(dist.min()), "intact": intact,
                "ok": intact and dist.min() >= MIN_ATOM_DISTANCE_A and after >= 0.9 * before}

    # A mais esticada que saia íntegra (sem ligação rompida), sem átomos sobrepostos e sem encurtar a cadeia em mais
    # de 10% na pré-otimização.
    chosen = None
    for rank, cid in enumerate(ranked):
        tried = attempt(cid)
        tried["rank"], tried["cid"] = rank, cid
        if tried["ok"]:
            chosen = tried
            break
        if chosen is None or (tried["intact"], tried["min_dist"], tried["after"]) > (
                chosen["intact"], chosen["min_dist"], chosen["after"]):
            chosen = tried  # nenhuma serviu até agora: guarda a menos ruim (íntegra antes de tudo)
    chosen = cast(dict, chosen)  # ranked nunca é vazia (sem conformação, GeometryError acima)
    if not chosen["ok"]:
        warnings.append("Nenhuma das conformações da unidade deu uma cadeia íntegra, sem átomos sobrepostos e sem encurtar mais de "
                        f"10% na pré-otimização; usada a menos ruim (distância mínima {chosen['min_dist']:.2f} Å). "
                        "Confira a geometria antes de calcular.")
    elif chosen["rank"]:
        warnings.append(f"A conformação mais esticada da unidade dava átomos sobrepostos ou encurtava a cadeia; usada a "
                        f"nº {chosen['rank'] + 1} em esticamento.")
    mol, energy, converged = chosen["mol"], chosen["energy"], chosen["converged"]
    ends_before, ends_after, best = chosen["before"], chosen["after"], chosen["cid"]
    unit_label = "kcal/mol"
    if not converged:
        warnings.append("A minimização atingiu o limite de iterações.")

    xyz = Chem.MolToXYZBlock(mol)
    lines = xyz.splitlines()
    lines[1] = title or f"PolyCalc {method} unidades N={n_units}"
    xyz = center_xyz_block("\n".join(lines) + "\n")
    return GeometryResult(
        xyz=xyz, method=method, energy=None if energy is None else float(energy), energy_unit=unit_label,
        n_conformers_requested=int(n_conformers), n_conformers_embedded=len(conf_ids), converged=converged,
        formula=rdMolDescriptors.CalcMolFormula(mol), n_atoms=mol.GetNumAtoms(), seed=int(seed), warnings=warnings,
        builder="units", unit_head_tail_A=span(best), end_to_end_before_A=ends_before, end_to_end_after_A=ends_after,
    )
