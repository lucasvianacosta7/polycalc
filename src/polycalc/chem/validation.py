"""Estágio 0 do pipeline de produção: o CSV de SMILES congelado passa por aqui antes de qualquer cálculo.

Para cada polímero (colunas ``mol_name``, ``smiles_F*`` e, opcional, ``smiles_T*``):

- o RDKit lê a unidade; ela tem exatamente um ``[*:1]`` e um ``[*:2]``, carga total 0 e nenhum radical;
- cada ponta de ligação está num carbono aromático; a tabela traz o tipo de anel de cada ponta e a posição da
  ponta em relação à ligação do anel com o resto da unidade (2,5 num tiofeno e para num benzeno são o usual;
  orto/meta e 2,3 ficam marcados para revisão contra os monômeros da síntese);
- a unidade truncada é a completa com a regra de truncamento (alquil → CH3, alcóxi → OCH3, éster → COOCH3,
  N-alquil → N-CH3, alquiltio → SCH3): se o CSV traz ``smiles_T*``, ela tem de bater com a regra.

O SHA-256 do arquivo vai para o relatório e para o manifesto. Nada aqui grava em banco nem altera o CSV.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..files import spreadsheet_rows, write_spreadsheet_header
from ._rdkit import Chem, require_rdkit
from .capping import cap_side_chains

FULL_COLUMNS = ("smiles_F*", "smiles_F", "smiles")
TRUNC_COLUMNS = ("smiles_T*", "smiles_T")
NAME_COLUMNS = ("mol_name", "name", "nome")

# Distância, dentro do anel, entre a ponta e o átomo do anel que liga ao resto da unidade: o que é usual num
# esqueleto conjugado linear. Outros valores não são erro, mas pedem revisão.
USUAL_RING_DISTANCE = {5: (2,), 6: (3,)}


@dataclass
class AttachmentSite:
    label: int  # 1 ou 2
    element: str
    aromatic: bool
    ring: str  # descrição do anel (ex.: "tiofeno", "benzeno", "anel fundido 5+6 (S, N)")
    fused: bool
    ring_distance: int | None  # passos no anel até o átomo que liga ao resto (None em anel fundido)
    review: str | None = None


@dataclass
class UnitCheck:
    name: str
    smiles_full: str
    smiles_truncated: str | None
    truncated_by_rule: str | None
    ok: bool
    errors: list[str] = field(default_factory=list)
    review: list[str] = field(default_factory=list)
    sites: list[AttachmentSite] = field(default_factory=list)
    formula_full: str | None = None
    formula_truncated: str | None = None
    removed_chains: list[str] = field(default_factory=list)

    def row(self) -> dict:
        out = {k: v for k, v in asdict(self).items() if k not in ("sites", "errors", "review", "removed_chains")}
        for site in self.sites:
            p = f"ponta{site.label}_"
            out.update({p + "elemento": site.element, p + "aromatico": site.aromatic, p + "anel": site.ring,
                        p + "fundido": site.fused, p + "distancia_no_anel": site.ring_distance})
        out["cadeias_removidas"] = "; ".join(self.removed_chains)
        out["erros"] = " | ".join(self.errors)
        out["revisar"] = " | ".join(self.review)
        return out


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ring_name(mol: "Chem.Mol", ring: tuple[int, ...]) -> str:
    atoms = [mol.GetAtomWithIdx(i) for i in ring]
    hetero = sorted(a.GetSymbol() for a in atoms if a.GetAtomicNum() != 6)
    size = len(ring)
    aromatic = all(a.GetIsAromatic() for a in atoms)
    names = {(5, ("S",)): "tiofeno", (5, ("O",)): "furano", (5, ("Se",)): "selenofeno", (5, ("N",)): "pirrol",
             (5, ("N", "S")): "tiazol", (5, ("N", "N", "S")): "tiadiazol", (6, ()): "benzeno",
             (6, ("N",)): "piridina", (6, ("N", "N")): "pirazina/pirimidina"}
    base = names.get((size, tuple(hetero)))
    if base and aromatic:
        return base
    return f"anel de {size}{' aromático' if aromatic else ''}" + (f" ({', '.join(hetero)})" if hetero else "")


def _site(mol: "Chem.Mol", label: int, atom_idx: int, other_atom: int | None) -> AttachmentSite:
    atom = mol.GetAtomWithIdx(atom_idx)
    info = mol.GetRingInfo()
    rings = [r for r in info.AtomRings() if atom_idx in r]
    site = AttachmentSite(label=label, element=atom.GetSymbol(), aromatic=atom.GetIsAromatic(), ring="fora de anel",
                          fused=False, ring_distance=None)
    if not rings:
        site.review = "ponta fora de anel"
        return site
    ring = min(rings, key=len)
    ring_set = set(ring)
    # Anel fundido: algum átomo do anel pertence a outro anel.
    fused = any(info.NumAtomRings(i) > 1 for i in ring)
    site.fused = fused
    site.ring = _ring_name(mol, ring) if not fused else "sistema fundido: " + ", ".join(
        sorted({_ring_name(mol, r) for r in info.AtomRings() if ring_set.intersection(r)}))
    if fused or other_atom is None or other_atom in ring_set:
        return site
    # Por onde a cadeia principal sai do anel: o último átomo do anel no caminho mais curto até a outra ponta.
    path = list(Chem.GetShortestPath(mol, atom_idx, other_atom))
    exit_atom = atom_idx
    for idx in path:
        if idx in ring_set:
            exit_atom = idx
        else:
            break
    if exit_atom == atom_idx:
        return site
    order = list(ring)
    d = abs(order.index(atom_idx) - order.index(exit_atom))
    site.ring_distance = min(d, len(order) - d)
    usual = USUAL_RING_DISTANCE.get(len(ring))
    if usual and site.ring_distance not in usual:
        where = {(6, 1): "orto", (6, 2): "meta", (5, 1): "vizinha (2,3)"}.get((len(ring), site.ring_distance), "incomum")
        site.review = (f"ponta em posição {where} no {site.ring} em relação à cadeia principal: confira contra o "
                       "monômero da síntese")
    return site


def check_unit(name: str, smiles_full: str, smiles_truncated: str | None = None) -> UnitCheck:
    """Testes do estágio 0 para uma unidade (e a truncada, quando dada)."""
    require_rdkit()
    from rdkit.Chem import rdMolDescriptors

    check = UnitCheck(name=name, smiles_full=smiles_full, smiles_truncated=smiles_truncated, truncated_by_rule=None, ok=True)
    mol = Chem.MolFromSmiles(smiles_full)
    if mol is None:
        check.ok = False
        check.errors.append("o RDKit não leu o SMILES da unidade completa")
        return check
    wild = {a.GetAtomMapNum(): a for a in mol.GetAtoms() if a.GetAtomicNum() == 0}
    if sorted(wild) != [1, 2] or sum(1 for a in mol.GetAtoms() if a.GetAtomicNum() == 0) != 2:
        check.errors.append("a unidade precisa de exatamente um [*:1] e um [*:2]")
    charge = sum(a.GetFormalCharge() for a in mol.GetAtoms())
    if charge:
        check.errors.append(f"carga total {charge:+d} (o esperado é 0)")
    elif any(a.GetFormalCharge() != 0 for a in mol.GetAtoms()):
        check.review.append("átomos com carga formal (soma 0): declarar carga e multiplicidade ao gerar o pacote")
    radicals = sum(a.GetNumRadicalElectrons() for a in mol.GetAtoms())
    if radicals:
        check.errors.append(f"{radicals} elétron(s) desemparelhado(s) na unidade")
    anchors = {label: w.GetNeighbors()[0].GetIdx() for label, w in wild.items() if len(w.GetNeighbors()) == 1}
    for label in (1, 2):
        if label not in anchors:
            continue
        site = _site(mol, label, anchors[label], anchors.get(3 - label))
        check.sites.append(site)
        if not (site.element == "C" and site.aromatic):
            check.errors.append(f"ponta [*:{label}] não está num carbono aromático ({site.element}, {site.ring})")
        if site.review:
            check.review.append(f"[*:{label}] {site.review}")
    check.formula_full = rdMolDescriptors.CalcMolFormula(mol)
    try:
        capped = cap_side_chains(smiles_full, "CH3")
        check.truncated_by_rule = capped.smiles
        check.removed_chains = capped.removed_chains
        tmol = Chem.MolFromSmiles(capped.smiles)
        check.formula_truncated = rdMolDescriptors.CalcMolFormula(tmol) if tmol is not None else None
    except Exception as exc:  # noqa: BLE001 - RDKit e capping lançam tipos variados
        check.errors.append(f"não consegui aplicar a regra de truncamento: {exc}")
    if smiles_truncated:
        given = Chem.MolFromSmiles(smiles_truncated)
        if given is None:
            check.errors.append("o RDKit não leu o SMILES da unidade truncada")
        elif check.truncated_by_rule and Chem.MolToSmiles(given) != Chem.MolToSmiles(Chem.MolFromSmiles(check.truncated_by_rule)):
            check.errors.append("a unidade truncada do CSV difere da regra (alquil→CH3, alcóxi→OCH3, éster→COOCH3, "
                                "N-alquil→N-CH3, alquiltio→SCH3)")
    check.ok = not check.errors
    return check


def _pick(row: dict, columns: tuple[str, ...]) -> str | None:
    for col in columns:
        if row.get(col):
            return row[col].strip()
    return None


def validate_csv(path: str | Path) -> dict:
    """Valida o CSV inteiro: devolve o SHA-256, uma linha por polímero e os totais."""
    path = Path(path)
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    checks = []
    names: set[str] = set()
    for i, row in enumerate(rows, start=2):
        name = _pick(row, NAME_COLUMNS) or f"linha {i}"
        full = _pick(row, FULL_COLUMNS)
        if not full:
            checks.append(UnitCheck(name=name, smiles_full="", smiles_truncated=None, truncated_by_rule=None, ok=False,
                                    errors=["sem SMILES da unidade completa"]))
            continue
        check = check_unit(name, full, _pick(row, TRUNC_COLUMNS))
        if name in names:
            check.errors.append("nome repetido no CSV")
            check.ok = False
        names.add(name)
        checks.append(check)
    return {"file": str(path), "sha256": sha256_file(path), "n": len(checks),
            "n_ok": sum(c.ok for c in checks), "n_review": sum(bool(c.review) for c in checks), "checks": checks}


def write_report(result: dict, out: str | Path) -> Path:
    out = Path(out)
    rows = [c.row() for c in result["checks"]]
    keys: list[str] = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(out, "w", newline="", encoding="utf-8") as fh:
        # Só o nome do arquivo (o caminho traz a pasta do usuário) e numa célula só: um nome com vírgula, como
        # "dados,=1+1.csv", não abre uma segunda célula com fórmula.
        name = Path(result["file"]).name
        csv.writer(fh).writerow([f"# PolyCalc estágio 0 — {name} — sha256 {result['sha256']}"])
        writer = csv.DictWriter(fh, fieldnames=keys)
        write_spreadsheet_header(writer)
        writer.writerows(spreadsheet_rows(rows))  # nome e SMILES vêm do CSV do usuário: nada vira fórmula
    return out
