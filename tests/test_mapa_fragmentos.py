"""Mapa de fragmentos de um oligômero (XYZ pronto): regra oficial (elo-ponte), caminho por sistemas de anéis e a
conferência obrigatória entre os dois.

Unidades pequenas e genéricas (tiofeno, bitiofeno, fenileno-vinileno, etileno...). O oligômero é montado aqui unidade
por unidade, com cada átomo marcado com a sua unidade: essa marcação é o gabarito, feito sem o código testado.
Coordenadas do RDKit; nenhum programa de química roda.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest
from rdkit import Chem
from rdkit.Chem import AllChem

from polycalc.chem import fragments as F
from polycalc.chem import torsions as T
from polycalc.cli import main as cli_main

TIOFENO = "[*:1]c1ccc([*:2])s1"
BITIOFENO = "[*:1]c1ccc(-c2ccc([*:2])s2)s1"
FENILENO_VINILENO = "[*:1]c1ccc(/C=C/c2ccc([*:2])cc2)cc1"
METILTIOFENO = "[*:1]c1sc([*:2])cc1C"
ETILENO = "[*:1]CC[*:2]"
TIOFENO_24 = "[*:1]c1cc([*:2])cs1"  # mesma composição do TIOFENO, outro grafo
FENILENO_METILENO = "[*:1]c1ccc(C[*:2])cc1"  # o CH2 fica a igual distância de dois anéis
FENILENO_OXIETILENO = "[*:1]c1ccc(OCC[*:2])cc1"  # o último CH2 fica mais perto do anel seguinte
FENILENO_OXIMETILENO = "[*:1]c1ccc(OC[*:2])cc1"  # o CH2 de cada junção fica mais perto do anel seguinte
FENIL_PENDENTE = "[*:1]c1ccc([*:2])c(-c2ccccc2)c1"  # anel pendurado fora do esqueleto


def _oligo(unit: str, n: int, *, cap: str | None = None, reverse: bool = False) -> tuple[str, list[set[int]]]:
    """XYZ do oligômero de ``n`` unidades ([*:2] de uma liga no [*:1] da seguinte) e o gabarito: os átomos (base 0) de
    cada unidade. Pontas com H; ``cap="C"`` põe metila nas pontas (o C da ponta fica na unidade da ponta)."""
    tpl = Chem.MolFromSmiles(unit)
    size = tpl.GetNumAtoms()
    combo = tpl
    for _ in range(n - 1):
        combo = Chem.CombineMols(combo, tpl)
    rw = Chem.RWMol(combo)
    for atom in rw.GetAtoms():
        atom.SetIntProp("u", atom.GetIdx() // size)

    def dummy(k: int, label: int) -> int:
        return next(a.GetIdx() for a in rw.GetAtoms() if a.GetAtomicNum() == 0 and a.GetAtomMapNum() == label
                    and a.GetIntProp("u") == k)

    drop = []
    for k in range(n - 1):
        head, tail = dummy(k, 2), dummy(k + 1, 1)
        a = rw.GetAtomWithIdx(head).GetNeighbors()[0].GetIdx()
        b = rw.GetAtomWithIdx(tail).GetNeighbors()[0].GetIdx()
        rw.AddBond(a, b, rw.GetBondBetweenAtoms(head, a).GetBondType())
        drop += [head, tail]
    for end in (dummy(0, 1), dummy(n - 1, 2)):
        if cap is None:
            drop.append(end)
        else:
            rw.GetAtomWithIdx(end).SetAtomicNum(6)
            rw.GetAtomWithIdx(end).SetAtomMapNum(0)
    for idx in sorted(drop, reverse=True):
        rw.RemoveAtom(idx)
    mol = rw.GetMol()
    Chem.SanitizeMol(mol)
    mol = Chem.AddHs(mol)
    assert AllChem.EmbedMolecule(mol, randomSeed=11) == 0
    conf = mol.GetConformer()
    unit_of = [a.GetIntProp("u") if a.HasProp("u") else a.GetNeighbors()[0].GetIntProp("u") for a in mol.GetAtoms()]
    order = list(range(mol.GetNumAtoms()))
    if reverse:
        order.reverse()
    rows = []
    truth: list[set[int]] = [set() for _ in range(n)]
    for pos, i in enumerate(order):
        p = conf.GetAtomPosition(i)
        rows.append(f"{mol.GetAtomWithIdx(i).GetSymbol()} {p.x:.6f} {p.y:.6f} {p.z:.6f}")
        truth[unit_of[i]].add(pos)
    return "\n".join([str(len(rows)), "sintetica", *rows]) + "\n", truth


def _geo(text: str) -> T.Geometry:
    return T.read_xyz(text.encode("utf-8"))


def _sets(fragments: list[list[int]], base: int = 0) -> set[frozenset[int]]:
    return {frozenset(a - base for a in f) for f in fragments}


def _write(folder: Path, name: str, text: str) -> Path:
    p = folder / name
    p.write_text(text, encoding="utf-8")
    return p


def _cli(*args: str) -> int:
    return cli_main(["estudo", *args])


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# Mapa oficial (elo-ponte)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("unit,n", [(TIOFENO, 1), (TIOFENO, 2), (TIOFENO, 5), (BITIOFENO, 3), (FENILENO_VINILENO, 3),
                                    (METILTIOFENO, 4), (ETILENO, 4), (FENILENO_METILENO, 3), (FENIL_PENDENTE, 3)])
def test_mapa_oficial_reproduz_o_gabarito(unit: str, n: int) -> None:
    text, truth = _oligo(unit, n)
    found = F.map_by_unit(_geo(text), F.unit_reference(unit))
    assert _sets(found.fragments) == {frozenset(t) for t in truth}
    assert len(found.cuts) == n - 1
    assert found.rule == F.RULE_BRIDGE


def test_mapa_oficial_na_ordem_da_cadeia_e_com_atomos_renumerados() -> None:
    for reverse in (False, True):
        text, truth = _oligo(BITIOFENO, 4, reverse=reverse)
        found = F.map_by_unit(_geo(text), F.unit_reference(BITIOFENO))
        assert 0 in found.fragments[0]  # começa pela ponta que tem o menor átomo
        position = {frozenset(t): k for k, t in enumerate(truth)}
        steps = [position[frozenset(f)] for f in found.fragments]
        assert steps in ([0, 1, 2, 3], [3, 2, 1, 0])


def test_unidade_com_outra_composicao_nao_casa() -> None:
    text, _ = _oligo(TIOFENO, 3)
    with pytest.raises(F.FragmentError, match="composição"):
        F.map_by_unit(_geo(text), F.unit_reference("[*:1]c1ccc([*:2])o1"))


def test_mesma_composicao_com_outro_grafo_nao_casa() -> None:
    text, _ = _oligo(TIOFENO_24, 3)
    with pytest.raises(F.FragmentError, match="grafo da unidade"):
        F.map_by_unit(_geo(text), F.unit_reference(TIOFENO))


def test_pontas_com_metila_nao_casam_com_o_mapa_oficial() -> None:
    text, _ = _oligo(TIOFENO, 3, cap="C")
    with pytest.raises(F.FragmentError, match="composição"):
        F.map_by_unit(_geo(text), F.unit_reference(TIOFENO))


def test_duas_moleculas_no_xyz_sao_recusadas() -> None:
    dimer, _ = _oligo(TIOFENO, 2)
    ring = Chem.AddHs(Chem.MolFromSmiles("c1ccsc1"))
    assert AllChem.EmbedMolecule(ring, randomSeed=11) == 0
    conf = ring.GetConformer()
    alpha_h = {h.GetIdx() for a in ring.GetAtoms() if a.GetSymbol() == "C"
               and any(nb.GetSymbol() == "S" for nb in a.GetNeighbors())
               for h in a.GetNeighbors() if h.GetSymbol() == "H"}
    extra = [f"{a.GetSymbol()} {conf.GetAtomPosition(a.GetIdx()).x + 60:.6f} {conf.GetAtomPosition(a.GetIdx()).y:.6f} "
             f"{conf.GetAtomPosition(a.GetIdx()).z:.6f}" for a in ring.GetAtoms() if a.GetIdx() not in alpha_h]
    lines = dimer.splitlines()
    text = "\n".join([str(int(lines[0]) + len(extra)), lines[1], *lines[2:], *extra]) + "\n"
    with pytest.raises(F.FragmentError, match="mais de uma molécula"):
        F.map_by_unit(_geo(text), F.unit_reference(TIOFENO))


def _xyz_smiles(smiles: str) -> str:
    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    assert AllChem.EmbedMolecule(mol, randomSeed=11) == 0
    conf = mol.GetConformer()
    rows = [f"{a.GetSymbol()} {conf.GetAtomPosition(a.GetIdx()).x:.6f} {conf.GetAtomPosition(a.GetIdx()).y:.6f} "
            f"{conf.GetAtomPosition(a.GetIdx()).z:.6f}" for a in mol.GetAtoms()]
    return "\n".join([str(len(rows)), "sintetica", *rows]) + "\n"


@pytest.mark.parametrize("smiles,where", [
    ("COC", "pedaço 1 (de 1)"),  # n = 1: o éter não é o álcool da unidade
    ("CCOCOCCCO", "pedaço 2 (de 3)"),  # pontas certas, meio -CH2-O-CH2- no lugar de -CH2-CH2-O-
    ("COCCCOCOC", "pedaço 1 (de 3)"),  # meio certo, pontas erradas
])
def test_cada_pedaco_e_conferido_contra_o_grafo_da_unidade(smiles: str, where: str) -> None:
    unit = F.unit_reference("[*:1]CCO[*:2]")
    with pytest.raises(F.FragmentError, match=where.replace("(", r"\(").replace(")", r"\)")):
        F.map_by_unit(_geo(_xyz_smiles(smiles)), unit)
    F.map_by_unit(_geo(_xyz_smiles("CCOCCOCCO")), unit)  # a cadeia certa, com a mesma composição, sai


def test_cadeia_de_pedacos_com_ciclo_nao_e_linear() -> None:
    # Pedaços 0 e 4 nas pontas, 1-2-3 num triângulo: duas pontas, mas não é uma cadeia.
    adj = [{1}, {0, 2, 3}, {1, 3}, {1, 2, 4}, {3}]
    assert F._chain_order(adj, [[0], [1], [2], [3], [4]]) is None
    assert F._chain_order([{1}, {0, 2}, {1}], [[0], [1], [2]]) == [[0], [1], [2]]


def test_unidade_de_referencia_invalida() -> None:
    with pytest.raises(F.FragmentError, match="Unidade de referência"):
        F.unit_reference("c1ccsc1")


# --------------------------------------------------------------------------- #
# Caminho por sistemas de anéis e conferência
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("unit,per_unit,signature", [(TIOFENO, 1, ["C4S1"]), (BITIOFENO, 2, ["C4S1", "C4S1"]),
                                                     (FENILENO_VINILENO, 2, ["C7", "C7"]), (METILTIOFENO, 1, ["C5S1"])])
def test_conferencia_concorda_e_o_caminho_por_aneis_refaz_o_gabarito(unit: str, per_unit: int,
                                                                     signature: list[str]) -> None:
    text, truth = _oligo(unit, 4)
    geo = _geo(text)
    found = F.confer(geo, F.unit_reference(unit))
    assert found["resultado"] == F.AGREE and found["motivo"] is None
    assert found["sistemas_por_unidade"] == per_unit and found["assinatura"] == signature
    assert found["atomos_divergentes"] == [] and found["atomos_em_empate"] == 0
    by_rings = F.map_by_rings(geo, per_unit, signature)
    assert _sets(by_rings.fragments) == {frozenset(t) for t in truth}
    assert by_rings.rule == F.RULE_RINGS


@pytest.mark.parametrize("reverse", [False, True])
def test_caminho_por_aneis_com_pontas_diferentes(reverse: bool) -> None:
    """O caso para o qual o caminho existe: a unidade não casa (pontas com metila), mas os anéis separam as unidades."""
    text, truth = _oligo(TIOFENO, 4, cap="C", reverse=reverse)
    found = F.map_by_rings(_geo(text), 1, ["C4S1"])
    assert _sets(found.fragments) == {frozenset(t) for t in truth}
    assert 0 in found.fragments[0]


def test_conferencia_discorda_quando_um_atomo_fica_perto_do_anel_seguinte() -> None:
    text, truth = _oligo(FENILENO_OXIETILENO, 3)
    found = F.confer(_geo(text), F.unit_reference(FENILENO_OXIETILENO))
    assert found["resultado"] == F.DISAGREE
    assert found["sistemas_por_unidade"] is None and found["assinatura"] is None
    assert found["atomos_divergentes"] and "outra unidade" in found["motivo"]


@pytest.mark.parametrize("reverse", [False, True])
def test_conferencia_discorda_quando_um_empate_decide_a_unidade(reverse: bool) -> None:
    text, _ = _oligo(FENILENO_METILENO, 3, reverse=reverse)
    found = F.confer(_geo(text), F.unit_reference(FENILENO_METILENO))
    # Um dos sentidos de leitura dá as unidades oficiais, mas o caminho sozinho não sabe qual sentido usar.
    assert found["atomos_divergentes"] == [] and found["atomos_em_empate"] == 6
    assert found["resultado"] == F.DISAGREE and "não decide sozinho" in found["motivo"]


@pytest.mark.parametrize("reverse", [False, True])
def test_empate_resolvido_pelo_sentido_que_repete_a_assinatura(reverse: bool) -> None:
    """Dímero: só um sentido de leitura dá dois grupos C7 (no outro, o CH2 do meio vai para a ponta com a metila)."""
    text, truth = _oligo(FENILENO_METILENO, 2, reverse=reverse)
    geo = _geo(text)
    by_rings = F.map_by_rings(geo, 1, ["C7"])
    assert _sets(by_rings.fragments) == {frozenset(t) for t in truth}
    assert 0 in by_rings.fragments[0] and by_rings.ties == 3


@pytest.mark.parametrize("unit", [FENILENO_OXIMETILENO, FENILENO_METILENO, TIOFENO])
@pytest.mark.parametrize("n", [1, 2])
def test_conferencia_com_menos_de_tres_unidades_e_recusada(unit: str, n: int) -> None:
    """Com 1 unidade não há junção; com 2, não há unidade do meio. Nos dois casos ela concordaria sem conferir nada
    (a O–CH2 concorda no monômero e discorda no trímero; a com CH2 concorda no dímero e discorda no trímero)."""
    text, _ = _oligo(unit, n)
    with pytest.raises(F.FragmentError, match=f"tem {n} unidades?; a conferência pede pelo menos 3"):
        F.confer(_geo(text), F.unit_reference(unit))


def test_conferencia_discorda_quando_o_ch2_da_juncao_vai_para_a_unidade_seguinte() -> None:
    text, _ = _oligo(FENILENO_OXIMETILENO, 3)
    found = F.confer(_geo(text), F.unit_reference(FENILENO_OXIMETILENO))
    assert found["resultado"] == F.DISAGREE and found["atomos_divergentes"]


def test_duas_moleculas_no_caminho_por_aneis_sao_recusadas() -> None:
    capped, _ = _oligo(TIOFENO, 3, cap="C")
    ring = _xyz_smiles("c1ccccc1").splitlines()[2:]
    far = [f"{r.split()[0]} {float(r.split()[1]) + 60:.6f} {r.split()[2]} {r.split()[3]}" for r in ring]
    lines = capped.splitlines()
    text = "\n".join([str(int(lines[0]) + len(far)), lines[1], *lines[2:], *far]) + "\n"
    with pytest.raises(F.FragmentError, match="mais de uma molécula"):
        F.map_by_rings(_geo(text), 1, ["C4S1"])


def test_assinatura_que_nao_se_repete_e_recusada() -> None:
    text, _ = _oligo(TIOFENO, 3)
    with pytest.raises(F.FragmentError, match="Nenhum sentido"):
        F.map_by_rings(_geo(text), 1, ["C4O1"])
    with pytest.raises(F.FragmentError, match="não se dividem"):
        F.map_by_rings(_geo(text), 2, ["C4S1", "C4S1"])


def test_sem_anel_ou_com_anel_pendurado_o_caminho_por_aneis_nao_se_aplica() -> None:
    text, _ = _oligo(ETILENO, 3)
    with pytest.raises(F.FragmentError, match="não tem anel"):
        F.confer(_geo(text), F.unit_reference(ETILENO))
    text, _ = _oligo(FENIL_PENDENTE, 3)
    with pytest.raises(F.FragmentError, match="cadeia linear"):
        F.confer(_geo(text), F.unit_reference(FENIL_PENDENTE))


def test_conferencia_precisa_do_mapa_oficial() -> None:
    text, _ = _oligo(TIOFENO, 3, cap="C")
    with pytest.raises(F.FragmentError, match="composição"):
        F.confer(_geo(text), F.unit_reference(TIOFENO))


# --------------------------------------------------------------------------- #
# Linha de comando
# --------------------------------------------------------------------------- #

def _conferencia(tmp_path: Path, unit: str = TIOFENO, name: str = "conf.json") -> Path:
    text, _ = _oligo(unit, 3)
    xyz = _write(tmp_path, f"ref_{name}.xyz", text)
    out = tmp_path / name
    _cli("conferir-mapa-aneis", str(xyz), "--unidade", unit, "--base", "1", "--saida", str(out))
    return out


@pytest.mark.parametrize("base", [0, 1])
def test_cli_mapa_oficial_grava_regra_hashes_e_indices_na_base(tmp_path: Path, base: int,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    text, truth = _oligo(BITIOFENO, 3)
    xyz = _write(tmp_path, "o.xyz", text)
    out = tmp_path / "mapa.json"
    code = _cli("mapa-fragmentos", str(xyz), "--unidade", BITIOFENO, "--base", str(base), "--saida", str(out))
    assert code == 0
    doc = _load(out)
    assert doc["comando"] == "estudo mapa-fragmentos" and doc["regra"] == F.RULE_BRIDGE
    assert doc["base_indices"] == base and doc["n_unidades"] == 3
    assert doc["entrada"] == {"arquivo": "o.xyz", "sha256": hashlib.sha256(text.encode()).hexdigest()}
    assert _sets([f["atomos"] for f in doc["fragmentos"]], base) == {frozenset(t) for t in truth}
    assert [f["unidade"] for f in doc["fragmentos"]] == [1, 2, 3]
    assert len(doc["pontes_cortadas"]) == 2 and min(min(p) for p in doc["pontes_cortadas"]) >= base
    assert "conferencia" not in doc
    stored = doc.pop("sha256_mapa")
    assert stored == F.digest(doc)
    assert f"Mapa: 3 unidades pela regra oficial (elo-ponte) em {out}" in capsys.readouterr().out


def test_cli_unidade_que_nao_casa_recusa_e_aponta_o_caminho_alternativo(tmp_path: Path,
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    text, _ = _oligo(TIOFENO, 3, cap="C")
    xyz = _write(tmp_path, "o.xyz", text)
    out = tmp_path / "mapa.json"
    assert _cli("mapa-fragmentos", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida", str(out)) == 1
    assert "--por-aneis --conferencia" in capsys.readouterr().err
    assert not out.exists()


def test_cli_conferencia_e_mapa_por_aneis(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    conf = _conferencia(tmp_path)
    record = _load(conf)
    assert record["resultado"] == "concorda" and record["comando"] == "estudo conferir-mapa-aneis"
    assert record["sistemas_por_unidade"] == 1 and record["assinatura"] == ["C4S1"]
    assert record["unidade"]["smiles"] == TIOFENO and record["regra_oficial"] == F.RULE_BRIDGE
    stored = record.pop("sha256_conferencia")
    assert stored == F.digest(record)
    capsys.readouterr()

    text, truth = _oligo(TIOFENO, 4, cap="C")
    xyz = _write(tmp_path, "metilas.xyz", text)
    out = tmp_path / "mapa.json"
    code = _cli("mapa-fragmentos", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida", str(out), "--por-aneis",
                "--conferencia", str(conf))
    assert code == 0
    doc = _load(out)
    assert doc["regra"] == F.RULE_RINGS and "composição" in doc["mapa_oficial"]
    assert doc["conferencia"]["sha256_conferencia"] == stored and doc["conferencia"]["arquivo"] == "conf.json"
    assert doc["conferencia"]["entrada_sha256"] == record["entrada"]["sha256"]
    assert _sets([f["atomos"] for f in doc["fragmentos"]], 1) == {frozenset(t) for t in truth}
    assert "pontes_cortadas" not in doc and doc["atomos_em_empate"] == 0
    stored_map = doc.pop("sha256_mapa")
    assert stored_map == F.digest(doc)
    assert f"Mapa: 4 unidades pelo caminho por sistemas de anéis em {out}" in capsys.readouterr().out


def test_cli_com_por_aneis_o_mapa_oficial_ainda_vem_primeiro(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    conf = _conferencia(tmp_path)
    capsys.readouterr()
    text, _ = _oligo(TIOFENO, 3)
    xyz = _write(tmp_path, "o.xyz", text)
    out = tmp_path / "mapa.json"
    assert _cli("mapa-fragmentos", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida", str(out), "--por-aneis",
                "--conferencia", str(conf)) == 0
    assert _load(out)["regra"] == F.RULE_BRIDGE
    assert "não foi usado" in capsys.readouterr().out


def test_cli_conferencia_que_discorda_fica_gravada_e_nao_serve(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text, _ = _oligo(FENILENO_OXIETILENO, 3)
    xyz = _write(tmp_path, "o.xyz", text)
    conf = tmp_path / "conf.json"
    code = _cli("conferir-mapa-aneis", str(xyz), "--unidade", FENILENO_OXIETILENO, "--base", "1", "--saida", str(conf))
    assert code == 4
    record = _load(conf)
    assert record["resultado"] == "discorda" and record["motivo"]
    assert min(record["atomos_divergentes"]) >= 1
    assert "Motivo:" in capsys.readouterr().out
    capped, _ = _oligo(FENILENO_OXIETILENO, 3, cap="C")
    xyz2 = _write(tmp_path, "metilas.xyz", capped)
    out = tmp_path / "mapa.json"
    assert _cli("mapa-fragmentos", str(xyz2), "--unidade", FENILENO_OXIETILENO, "--base", "1", "--saida", str(out),
                "--por-aneis", "--conferencia", str(conf)) == 1
    assert "discordou" in capsys.readouterr().err and not out.exists()


def test_cli_conferencia_alterada_ou_de_outra_unidade_e_recusada(tmp_path: Path,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    conf = _conferencia(tmp_path)
    text, _ = _oligo(TIOFENO, 3, cap="C")
    xyz = _write(tmp_path, "metilas.xyz", text)
    out = tmp_path / "mapa.json"
    run = ["mapa-fragmentos", str(xyz), "--base", "1", "--saida", str(out), "--por-aneis", "--conferencia", str(conf)]

    record = _load(conf)
    record["assinatura"] = ["C4O1"]
    conf.write_text(json.dumps(record), encoding="utf-8")
    capsys.readouterr()
    assert _cli(*run, "--unidade", TIOFENO) == 1
    assert "SHA-256 não confere" in capsys.readouterr().err

    other = _conferencia(tmp_path, BITIOFENO, "outra.json")
    run[-1] = str(other)
    capsys.readouterr()
    assert _cli(*run, "--unidade", TIOFENO) == 1
    assert "outra unidade" in capsys.readouterr().err

    conf.write_text(json.dumps({"comando": "estudo girar-diedros"}), encoding="utf-8")
    run[-1] = str(conf)
    assert _cli(*run, "--unidade", TIOFENO) == 1
    assert "não é uma conferência" in capsys.readouterr().err

    for broken in ("{", "[" * 500_000, '{"comando": ' + "9" * 5000 + "}"):  # truncado, aninhado demais, inteiro enorme
        conf.write_text(broken, encoding="utf-8")
        assert _cli(*run, "--unidade", TIOFENO) == 1
        assert "Conferência ilegível (conf.json): não é um JSON." in capsys.readouterr().err
    assert not out.exists()


def test_cli_conferencia_sem_os_dados_do_agrupamento_e_recusada(tmp_path: Path,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    conf = _conferencia(tmp_path)
    text, _ = _oligo(TIOFENO, 3, cap="C")
    xyz = _write(tmp_path, "metilas.xyz", text)
    for per_unit, signature in [(True, ["C4S1"]), (0, []), (1, "C4S1"), (2, ["C4S1"]), (1, [1])]:
        record = _load(conf)
        record.pop("sha256_conferencia")
        record["sistemas_por_unidade"], record["assinatura"] = per_unit, signature
        record["sha256_conferencia"] = F.digest(record)
        forged = _write(tmp_path, "forjada.json", json.dumps(record))
        capsys.readouterr()
        assert _cli("mapa-fragmentos", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida",
                    str(tmp_path / "mapa.json"), "--por-aneis", "--conferencia", str(forged)) == 1
        assert "número de sistemas por unidade" in capsys.readouterr().err
    for units in (2, 1, True, "3", None):  # conferência forjada num XYZ pequeno demais (hash recalculado)
        record = _load(conf)
        record.pop("sha256_conferencia")
        record["unidades"] = units
        record["sha256_conferencia"] = F.digest(record)
        forged = _write(tmp_path, "forjada.json", json.dumps(record))
        capsys.readouterr()
        assert _cli("mapa-fragmentos", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida",
                    str(tmp_path / "mapa.json"), "--por-aneis", "--conferencia", str(forged)) == 1
        assert f"pelo menos {F.MIN_CONFER_UNITS} unidades: refaça a conferência." in capsys.readouterr().err
    assert not (tmp_path / "mapa.json").exists()


def test_cli_opcoes_do_caminho_alternativo_andam_juntas(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text, _ = _oligo(TIOFENO, 3)
    xyz = _write(tmp_path, "o.xyz", text)
    out = str(tmp_path / "mapa.json")
    assert _cli("mapa-fragmentos", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida", out, "--por-aneis") == 1
    assert "pede --conferencia" in capsys.readouterr().err
    assert _cli("mapa-fragmentos", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida", out,
                "--conferencia", str(xyz)) == 1
    assert "só vale com --por-aneis" in capsys.readouterr().err


def test_cli_conferencia_recusada_sem_mapa_oficial_nao_grava(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text, _ = _oligo(TIOFENO, 3, cap="C")
    xyz = _write(tmp_path, "metilas.xyz", text)
    conf = tmp_path / "conf.json"
    assert _cli("conferir-mapa-aneis", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida", str(conf)) == 1
    assert "composição" in capsys.readouterr().err
    assert not conf.exists()


def test_cli_conferencia_num_monomero_e_recusada_e_nao_grava(tmp_path: Path,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    text, _ = _oligo(FENILENO_OXIMETILENO, 1)
    xyz = _write(tmp_path, "mono.xyz", text)
    conf = tmp_path / "conf.json"
    assert _cli("conferir-mapa-aneis", str(xyz), "--unidade", FENILENO_OXIMETILENO, "--base", "1",
                "--saida", str(conf)) == 1
    err = capsys.readouterr().err
    assert "Este XYZ tem 1 unidade; a conferência pede pelo menos 3" in err
    assert "de pelo menos 3 unidades" in err
    assert not conf.exists()


def test_cli_nao_sobrescreve_nem_grava_em_cima_da_entrada(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text, _ = _oligo(TIOFENO, 3)
    xyz = _write(tmp_path, "o.xyz", text)
    out = tmp_path / "mapa.json"
    run = ["mapa-fragmentos", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida"]
    assert _cli(*run, str(out)) == 0
    assert _cli(*run, str(out)) == 1
    assert "--sobrescrever" in capsys.readouterr().err
    assert _cli(*run, str(out), "--sobrescrever") == 0
    assert _cli(*run, str(xyz), "--sobrescrever") == 1
    assert xyz.read_text(encoding="utf-8") == text


def test_cli_mapa_nao_grava_em_cima_da_conferencia(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    conf = _conferencia(tmp_path)
    saved = conf.read_bytes()
    text, _ = _oligo(TIOFENO, 3, cap="C")
    xyz = _write(tmp_path, "metilas.xyz", text)
    os.link(conf, tmp_path / "elo.json")
    targets = [conf, tmp_path / "elo.json"]
    if (tmp_path / "CONF.JSON").exists():  # sistema de arquivos que não diferencia maiúsculas
        targets.append(tmp_path / "CONF.JSON")
    for target in targets:
        capsys.readouterr()
        assert _cli("mapa-fragmentos", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida", str(target),
                    "--por-aneis", "--conferencia", str(conf), "--sobrescrever") == 1
        assert "O mapa cairia em cima do arquivo de entrada" in capsys.readouterr().err
        assert conf.read_bytes() == saved


def test_cli_textos_no_singular_quando_e_um(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text, _ = _oligo(BITIOFENO, 1)
    xyz = _write(tmp_path, "o.xyz", text)
    out = tmp_path / "mapa.json"
    assert _cli("mapa-fragmentos", str(xyz), "--unidade", BITIOFENO, "--base", "1", "--saida", str(out)) == 0
    assert f"Mapa: 1 unidade pela regra oficial (elo-ponte) em {out}" in capsys.readouterr().out
    _conferencia(tmp_path)
    assert "3 unidades, 1 sistema de anéis por unidade; assinatura C4S1." in capsys.readouterr().out
    _conferencia(tmp_path, BITIOFENO, "bi.json")
    assert "3 unidades, 2 sistemas de anéis por unidade;" in capsys.readouterr().out


def test_cli_unidade_invalida_e_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text, _ = _oligo(TIOFENO, 3)
    xyz = _write(tmp_path, "o.xyz", text)
    assert _cli("mapa-fragmentos", str(xyz), "--unidade", "c1ccsc1", "--base", "1", "--saida",
                str(tmp_path / "m.json"), "--json") == 1
    err = json.loads(capsys.readouterr().err)
    assert err["ok"] is False and "Unidade de referência" in err["erro"]
    assert _cli("mapa-fragmentos", str(xyz), "--unidade", TIOFENO, "--base", "1", "--saida",
                str(tmp_path / "m.json"), "--json") == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True and doc["n_unidades"] == 3


def test_cli_nao_abre_o_banco(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import polycalc.config

    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("abriu o banco")

    monkeypatch.setattr(polycalc.config, "load_settings", boom)
    conf = _conferencia(tmp_path)
    assert _load(conf)["resultado"] == "concorda"
