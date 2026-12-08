"""R7 (G2): o passo 1 aceitava ligar o polímero pela cadeia lateral e dizia "Pronto". O servidor sugere as pontas (as
mais afastadas na parte conjugada; no empate, as vizinhas de um heteroátomo do anel) e avisa quando as escolhidas ficam
fora da parte conjugada ou mais perto que a sugestão. Moléculas genéricas de livro-texto; nenhum dado de pesquisa."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("rdkit")

from polycalc.chem.repeat_unit import ends_warning, suggest_ends  # noqa: E402
from polycalc.chem.structure import parse_smiles  # noqa: E402


@pytest.fixture()
def api(settings):
    from fastapi.testclient import TestClient

    from polycalc.api import create_app
    from polycalc.db import Database
    from polycalc.runners import InlineRunner

    from .conftest import login

    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        yield c


def _neighbors(mol, idx):
    return sorted(n.GetSymbol() for n in mol.GetAtomWithIdx(idx).GetNeighbors())


@pytest.mark.parametrize("smiles", ["c1ccsc1", "c1ccoc1", "c1cc[nH]c1", "CCCCCCc1ccsc1", "C1COc2cscc2O1"])
def test_five_membered_heteroaromatic_rings_are_suggested_at_the_two_positions_next_to_the_heteroatom(smiles):
    mol = parse_smiles(smiles)
    a, b = suggest_ends(mol)
    hetero = {"S", "O", "N"}
    assert all(hetero & set(_neighbors(mol, i)) for i in (a, b)), "posições 2 e 5 (vizinhas do heteroátomo)"
    assert all(mol.GetAtomWithIdx(i).GetIsAromatic() for i in (a, b)), "nunca na cadeia lateral"


def test_benzene_is_suggested_para_and_a_saturated_unit_gets_no_suggestion():
    mol = parse_smiles("c1ccccc1")
    a, b = suggest_ends(mol)
    from rdkit import Chem

    assert Chem.GetDistanceMatrix(mol)[a][b] == 3
    assert suggest_ends(parse_smiles("CCCC")) is None, "sem parte conjugada: nada a sugerir"


def test_warning_for_a_side_chain_end_and_for_neighbouring_ring_positions():
    mol = parse_smiles("CCCCCCc1ccsc1")  # 3-hexiltiofeno (genérico)
    a, b = suggest_ends(mol)
    assert ends_warning(mol, a, b) is None and ends_warning(mol, b, a) is None, "a sugestão (em qualquer ordem) não avisa"
    side = ends_warning(mol, 0, a)
    assert side and "fora de anel e de ligação dupla ou tripla" in side and "prévia de 2 unidades" in side
    ring = [i for i in range(mol.GetNumAtoms()) if mol.GetAtomWithIdx(i).GetIsAromatic()
            and mol.GetAtomWithIdx(i).GetTotalNumHs() and i not in (a, b)]
    close = ends_warning(mol, ring[0], a if mol.GetBondBetweenAtoms(ring[0], a) else b)
    # Venustas (#58 r2): sem números no aviso (o par do anel podia não ser o do botão); com sugestão, não ensina a trocar
    assert close and close.startswith("Neste anel, a ligação costuma passar por outras posições.") and not re.search(r"átomos \d", close)
    assert "Para trocar" not in side
    assert ends_warning(parse_smiles("CCCC"), 0, 3) is None, "sem parte conjugada, sem aviso"


def test_preview_api_returns_the_suggestion_the_warning_and_the_two_unit_preview(api):
    pv = api.post("/api/structures/preview", json={"smiles": "c1ccsc1"}).json()
    sug = pv["suggested_ends"]
    assert set(sug) == {"tail", "head"} and {sug["tail"], sug["head"]} <= set(pv["selectable_atoms"])
    ok = api.post("/api/structures/preview", json={"smiles": "c1ccsc1", "tail_idx": sug["tail"], "head_idx": sug["head"]}).json()
    assert ok["ends_warning"] is None and ok["dimer"]["smiles"] and ok["dimer_depiction"]["svg"]
    other = next(i for i in pv["selectable_atoms"] if i not in (sug["tail"], sug["head"]))
    bad = api.post("/api/structures/preview", json={"smiles": "c1ccsc1", "tail_idx": other, "head_idx": sug["head"]}).json()
    assert bad["ends_warning"] and bad["dimer_depiction"]["svg"], "avisa, mas não bloqueia: a prévia sai"
    wild = api.post("/api/structures/preview", json={"smiles": "[*:1]c1ccc([*:2])s1"}).json()
    assert "suggested_ends" not in wild and wild["dimer_depiction"]["svg"]
    amb = api.post("/api/structures/preview", json={"smiles": "c1ccc(s1)-c1cccs1"}).json()  # bitiofeno: ambíguo
    assert amb["suggested_ends"] is None and amb["ends_ambiguous"] is True and pv["ends_ambiguous"] is False
