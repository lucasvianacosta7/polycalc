"""Ponta da cadeia escrita entre colchetes (``[Si]``, ``[N+]``) ou com ``n`` aromático: o H terminal não pode sumir.

Só moléculas genéricas.
"""

from __future__ import annotations

from collections import Counter

import pytest

from polycalc.chem import oligomer as O
from polycalc.chem.oligomer import build_oligomer
from polycalc.chem.repeat_unit import repeat_unit_from_selection, repeat_unit_from_wildcard_smiles
from polycalc.config import load_settings
from polycalc.db import Database
from polycalc.db.migrate import ensure_schema
from polycalc.pipeline import geometry, geometry_neighbor as GN
from polycalc.pipeline.geometry import GeometryError
from polycalc.services import structures as S
from polycalc.services.errors import ServiceError

Chem = pytest.importorskip("rdkit.Chem")

SILANE = "[*:1]CC[Si](C)(C)[*:2]"
N_PYRROLE = "[*:1]n1ccc([*:2])c1"

# unidade, a mesma molécula escrita à mão com N=1 e N=3
BRACKETED = [
    (SILANE, "CC[SiH](C)C", "CC[Si](C)(C)CC[Si](C)(C)CC[SiH](C)C"),
    ("[*:1][Si](C)(C)[*:2]", "C[SiH2]C", "C[SiH](C)[Si](C)(C)[SiH](C)C"),
    ("[*:1][SiH2]C[*:2]", "[SiH3]C", "[SiH3]C[SiH2]C[SiH2]C"),
    ("[*:1]CC[N](C)[*:2]", "CCNC", "CCN(C)CCN(C)CCNC"),
    ("[*:1]CC[NH][*:2]", "CCN", "CCNCCNCCN"),
    ("[*:1]C[N+](C)(C)[*:2]", "C[NH+](C)C", "C[N+](C)(C)C[N+](C)(C)C[NH+](C)C"),
    ("[*:1][13CH2]C[*:2]", "[13CH3]C", "[13CH3]C[13CH2]C[13CH2]C"),
    (N_PYRROLE, "c1cc[nH]c1", "[nH]1ccc(c1)n1ccc(c1)n1cccc1"),
    ("[*:1][n]1ccc([*:2])c1", "c1cc[nH]c1", "[nH]1ccc(c1)n1ccc(c1)n1cccc1"),
]

PLAIN = [
    ("[*:1]c1ccc([*:2])s1", "c1ccsc1", "c1ccsc1-c1ccc(s1)-c1cccs1"),
    ("[*:1]CC[*:2]", "CC", "CCCCCC"),
    ("[*:1]N(C)C[*:2]", "CNC", "CNCN(C)CN(C)C"),
    ("[*:1]c1ccc([*:2])[nH]1", "c1cc[nH]c1", "c1cc[nH]c1-c1ccc([nH]1)-c1ccc[nH]1"),
    ("[*:1]CS(=O)(=O)[*:2]", "C[SH](=O)=O", "CS(=O)(=O)CS(=O)(=O)C[SH](=O)=O"),
]


def _h_count(smiles: str) -> int:
    return sum(a.GetTotalNumHs() for a in Chem.MolFromSmiles(smiles).GetAtoms())


def _elements(smiles: str) -> Counter:
    return Counter(a.GetSymbol() for a in Chem.AddHs(Chem.MolFromSmiles(smiles)).GetAtoms())


@pytest.mark.parametrize("unit, one, three", BRACKETED + PLAIN)
def test_chain_ends_get_their_hydrogen(unit, one, three):
    for n, want in ((1, one), (3, three)):
        build = build_oligomer(unit, n)
        assert build.smiles == Chem.CanonSmiles(want)
        assert not any("desemparelhado" in w for w in build.warnings)
    assert repeat_unit_from_wildcard_smiles(unit).monomer_smiles == Chem.CanonSmiles(one)


@pytest.mark.parametrize("unit, one, three", BRACKETED + PLAIN)
def test_neighbor_builder_agrees_with_the_smiles(unit, one, three):
    for n, want in ((1, one), (3, three)):
        indexed = GN._build_indexed_oligomer(unit, n)
        assert Counter(a.GetSymbol() for a in indexed["mol"].GetAtoms()) == _elements(want)
        assert indexed["mol"].GetAtomWithIdx(indexed["h_head"]).GetSymbol() == "H"
        assert indexed["mol"].GetAtomWithIdx(indexed["h_tail"]).GetSymbol() == "H"


@pytest.mark.parametrize("unit", [SILANE, N_PYRROLE])
def test_3d_cut_and_extend_keep_the_end_hydrogens(unit):
    built = {n: build_oligomer(unit, n).smiles for n in (2, 3)}
    three = geometry.build_3d_units(unit, 3, n_conformers=5)
    assert Counter(line.split()[0] for line in three.xyz.splitlines()[2:]) == _elements(built[3])

    cut, _ = GN.cut_oligomer(unit, three.xyz, 3)
    assert cut.connectivity_ok is True
    assert Counter(line.split()[0] for line in cut.xyz.splitlines()[2:]) == _elements(built[2])

    longer, _ = GN.extend_oligomer(unit, cut.xyz, 2)
    assert longer.connectivity_ok is True
    assert Counter(line.split()[0] for line in longer.xyz.splitlines()[2:]) == _elements(built[3])


@pytest.mark.parametrize("unit, symbol", [
    ("[*:1][CH]C[*:2]", "C"),  # falta um H nos colchetes
    ("[*:1]C[Si](C)[*:2]", "Si"),  # falta um vizinho
    ("[*:1]C[Pt](Cl)[*:2]", "Pt"),  # metal: não há valência usual
])
def test_doubtful_valence_stops_with_the_reason(unit, symbol):
    for n in (1, 2):
        build = build_oligomer(unit, n)
        assert build.status == "failed" and build.smiles is None
        assert f"no {symbol} ligado a" in build.message and f"N={n}" in build.message
    with pytest.raises(GeometryError, match=f"no {symbol} ligado a"):
        geometry.build_3d_units(unit, 2, n_conformers=1)
    with pytest.raises(GeometryError, match=f"no {symbol} ligado a"):
        GN._build_indexed_oligomer(unit, 2)
    assert any(f"no {symbol} ligado a" in w for w in repeat_unit_from_wildcard_smiles(unit).warnings)


def test_atom_that_loses_both_links_stops_only_when_the_leftover_is_another_molecule():
    # Com N=1 o S perde as duas ligações: SO2 e H2SO2 são moléculas possíveis. Com N=2 só há uma leitura.
    assert build_oligomer("[*:1][S](=O)(=O)[*:2]", 1).status == "failed"
    assert _h_count(build_oligomer("[*:1][S](=O)(=O)[*:2]", 2).smiles) == 2
    assert build_oligomer("[*:1][Sn](C)(C)[*:2]", 1).smiles == Chem.CanonSmiles("C[SnH2]C")


def test_selection_of_a_bracketed_atom_gives_back_the_same_monomer():
    unit = repeat_unit_from_selection("CC[SiH](C)C", 0, 2)
    assert build_oligomer(unit.template_smiles, 1).smiles == Chem.CanonSmiles("CC[SiH](C)C")
    pyrrole = repeat_unit_from_selection("c1cc[nH]c1", 3, 1)
    assert build_oligomer(pyrrole.template_smiles, 1).smiles == "c1cc[nH]c1"


@pytest.mark.parametrize("unit", [
    "[*:1][C@](F)(Cl)C[*:2]", "F[C@](Cl)([*:1])C[*:2]", "F[C@](Cl)(C[*:2])[*:1]", "[*:1]C[C@@](F)(Cl)[*:2]",
    "[*:2][C@](F)(Cl)C[*:1]", "[*:1]C[C@H](F)[*:2]", "F[C@@H]([*:1])C[*:2]", "[*:1]C[Si@](F)(Cl)[*:2]",
])
def test_every_unit_keeps_the_configuration_of_the_repeat_unit(unit):
    def piece(tail: str, head: str) -> str:
        return unit.replace("[*:1]", tail).replace("[*:2]", head)

    for n in (1, 2, 3):
        pieces = [piece("[H]" if i == 0 else f"[*:{10 + i}]", "[H]" if i == n - 1 else f"[*:{11 + i}]")
                  for i in range(n)]
        joined = Chem.molzip(Chem.MolFromSmiles(".".join(pieces)))
        assert build_oligomer(unit, n).smiles == Chem.CanonSmiles(Chem.MolToSmiles(joined))


@pytest.fixture()
def session(tmp_path):
    settings = load_settings(tmp_path / "data")
    ensure_schema(settings)
    db = Database(settings.db_url)
    with db.session() as s:
        yield s


def _template(s, unit: str):
    project = S.create_project(s, {"name": "Teste"})
    return S.create_monomer(s, project, name="unidade", smiles=unit).templates[0]


def test_saved_oligomer_without_the_hydrogen_is_not_reused(session):
    template = _template(session, SILANE)
    [saved] = S.generate_oligomers(session, template, [2])
    saved.generator = f"{O.GENERATOR_ID}@1.0"
    assert S.generate_oligomers(session, template, [2]) == [saved]  # mesma molécula: reaproveita

    saved.smiles = "CC[Si](C)(C)CC[Si](C)C"  # como a versão 1.0 salvava
    with pytest.raises(ServiceError, match="N=2 .*versão antiga.*outro nome"):
        S.generate_oligomers(session, template, [2])
    assert saved.smiles == "CC[Si](C)(C)CC[Si](C)C"


def test_failure_saved_by_the_old_version_is_tried_again(session):
    template = _template(session, N_PYRROLE)
    [saved] = S.generate_oligomers(session, template, [2])
    saved.smiles, saved.status, saved.generator = None, "failed", f"{O.GENERATOR_ID}@1.0"
    session.flush()
    [again] = S.generate_oligomers(session, template, [2])
    assert again.status == "ok" and _h_count(again.smiles) == 8
    assert template.oligomers == [again]
