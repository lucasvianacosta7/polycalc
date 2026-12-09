"""Comparação entre padrões conformacionais do mesmo oligômero (``estudo tabela-torcoes --comparar``).

Só moléculas genéricas (tertiofeno gerado aqui pelo RDKit) com ângulos escolhidos à mão; nenhum programa de química
roda e nenhum valor vem de cálculo.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from rdkit import Chem
from rdkit.Chem import AllChem

from polycalc import presets
from polycalc.chem import conformer_patterns as CP
from polycalc.chem import torsions as T
from polycalc.cli import main as cli_main

TERTIOFENO = "c1ccc(s1)-c1ccc(s1)-c1cccs1"


def _base_geometry() -> T.Geometry:
    mol = Chem.AddHs(Chem.MolFromSmiles(TERTIOFENO))
    assert AllChem.EmbedMolecule(mol, randomSeed=11) == 0
    conf = mol.GetConformer()
    rows = [f"{a.GetSymbol()} {conf.GetAtomPosition(i).x:.6f} {conf.GetAtomPosition(i).y:.6f} "
            f"{conf.GetAtomPosition(i).z:.6f}" for i, a in enumerate(mol.GetAtoms())]
    return T.read_xyz(("\n".join([str(mol.GetNumAtoms()), "sintetica", *rows]) + "\n").encode())


GEO = _base_geometry()
FIRST, SECOND = [tuple(t["atomos"]) for t in T.inter_ring_torsions(GEO) if t["parte"] == "esqueleto"]


def _pattern(phi1: float, phi2: float) -> str:
    coords, _ = T.rotate_dihedrals(GEO, [T.Request(FIRST, phi1), T.Request(SECOND, phi2)])
    return T.write_xyz(GEO.symbols, coords, "sintetica")


def _geo(phi1: float, phi2: float) -> T.Geometry:
    return T.read_xyz(_pattern(phi1, phi2).encode())


def _b1(atoms: tuple[int, ...]) -> str:
    return ",".join(str(i + 1) for i in atoms)


# --------------------------------------------------------------------------- módulo


def test_two_changed_torsions_warn_one_does_not():
    ref = _geo(150.0, 150.0)
    both = CP.compare(ref, _geo(30.0, 40.0))
    assert both["aviso"] and len(both["mudaram"]) == 2
    one = CP.compare(ref, _geo(30.0, 150.0))
    assert not one["aviso"] and [r["atomos"] for r in one["mudaram"]] == [list(FIRST)]
    assert all(r["troca_de_quadrante"] for r in one["mudaram"])


def test_chosen_torsion_is_the_only_allowed_change():
    ref = _geo(150.0, 150.0)
    check = CP.PatternCheck(chosen=FIRST)
    assert not CP.compare(ref, _geo(30.0, 150.0), check)["aviso"]
    other = CP.compare(ref, _geo(150.0, 40.0), check)
    assert other["aviso"] and [r["atomos"] for r in other["mudaram"]] == [list(SECOND)]
    # a escolhida é reconhecida pela ligação central, mesmo com outros átomos de ponta
    flipped = CP.PatternCheck(chosen=(FIRST[3], FIRST[2], FIRST[1], FIRST[0]))
    assert not CP.compare(ref, _geo(30.0, 150.0), flipped)["aviso"]


@pytest.mark.parametrize("before,after,delta", [(178.0, -178.0, 4.0), (-179.0, 179.0, -2.0), (2.0, -2.0, -4.0)])
def test_near_planar_sign_flip_is_the_same_geometry(before, after, delta):
    result = CP.compare(_geo(150.0, before), _geo(30.0, after), CP.PatternCheck(chosen=FIRST))
    row = next(r for r in result["torcoes"] if tuple(r["atomos"]) == SECOND)
    assert row["delta_graus"] == pytest.approx(delta, abs=1e-6)
    assert not row["troca_de_sinal"] and not row["mudou"] and not result["aviso"]


def test_sign_flip_outside_the_band_counts_even_below_the_threshold():
    ref, other = _geo(150.0, 12.0), _geo(150.0, -12.0)
    row = next(r for r in CP.compare(ref, other)["torcoes"] if tuple(r["atomos"]) == SECOND)
    assert row["delta_graus"] == pytest.approx(-24.0, abs=1e-6) and not row["acima_do_limiar"]
    assert row["troca_de_sinal"] and row["mudou"]
    wide = CP.compare(ref, other, CP.PatternCheck(band_deg=15.0))
    assert not any(r["mudou"] for r in wide["torcoes"])


def test_threshold_is_strict_and_circular():
    ref, other = _geo(150.0, -170.0), _geo(150.0, 160.0)
    row = next(r for r in CP.compare(ref, other)["torcoes"] if tuple(r["atomos"]) == SECOND)
    assert row["delta_graus"] == pytest.approx(-30.0, abs=1e-6)
    assert not row["acima_do_limiar"] and row["troca_de_sinal"] and row["mudou"]   # fora da faixa, o lado conta
    same_side, moved = _geo(150.0, 100.0), _geo(150.0, 130.0)
    row = next(r for r in CP.compare(same_side, moved)["torcoes"] if tuple(r["atomos"]) == SECOND)
    assert row["delta_graus"] == pytest.approx(30.0, abs=1e-6) and not row["mudou"]
    strict = CP.compare(same_side, moved, CP.PatternCheck(threshold_deg=29.0))
    assert [r["mudou"] for r in strict["torcoes"]] == [False, True]


def test_warning_text_names_the_changed_torsions_in_the_requested_base():
    ref = _geo(150.0, 150.0)
    result = CP.compare(ref, _geo(30.0, 40.0), CP.PatternCheck(chosen=FIRST))
    text = CP.warning_text("anti.xyz", "syn.xyz", result, 1, True)
    assert text and text.startswith("syn.xyz × anti.xyz: além da torção escolhida, 1 outra torção mudou:")
    assert T.label(SECOND, 1) in text and T.label(FIRST, 1) not in text
    assert "Δφ = " in text and "refaça a geometria de partida mudando só a torção escolhida" in text
    assert CP.warning_text("a", "b", CP.compare(ref, ref), 0, False) is None


def test_unchanged_chosen_torsion_warns_and_texts_fit_the_case():
    ref = _geo(150.0, 150.0)
    still = CP.compare(ref, _geo(150.0, 150.0), CP.PatternCheck(chosen=FIRST))
    assert still["aviso"] and still["mudaram"] == [] and still["escolhida_mudou"] is False
    text = CP.warning_text("a.xyz", "b.xyz", still, 0, True)
    assert text == ("b.xyz × a.xyz: a torção escolhida não mudou entre os padrões, então o par não mede o custo dela; "
                    "refaça a geometria de partida mudando a torção escolhida.")
    moved = CP.compare(ref, _geo(30.0, 150.0), CP.PatternCheck(chosen=FIRST))
    assert not moved["aviso"] and moved["escolhida_mudou"] is True
    assert CP.compare(ref, _geo(30.0, 150.0))["escolhida_mudou"] is None
    other = CP.compare(ref, _geo(150.0, 40.0), CP.PatternCheck(chosen=FIRST))   # só a outra mexeu
    assert other["aviso"] and other["escolhida_mudou"] is False and len(other["mudaram"]) == 1
    text = CP.warning_text("a.xyz", "b.xyz", other, 1, True)
    assert text and text.startswith(f"b.xyz × a.xyz: a torção escolhida não mudou, e outra mudou: {T.label(SECOND, 1)} (")
    assert text.endswith("Os dois padrões não medem o custo da torção escolhida; refaça a geometria de partida "
                         "mudando só a torção escolhida.")
    assert "além da torção escolhida" not in text
    both = CP.warning_text("a.xyz", "b.xyz", CP.compare(ref, _geo(30.0, 40.0)), 0, False)
    assert both and both.endswith("refaça a geometria de partida mudando só uma torção.")
    assert "escolhida" not in both


def test_refusals_write_atoms_in_the_requested_base():
    ref = _geo(150.0, 150.0)
    with pytest.raises(T.TorsionError) as exc:
        CP.compare(ref, ref, CP.PatternCheck(chosen=(0, 1, 2, 3)), 1)
    assert "A torção escolhida (1-2-3-4) não é" in str(exc.value) and "base" not in str(exc.value)


def test_different_atoms_or_torsion_lists_are_refused():
    ref = _geo(150.0, 150.0)
    other = T.read_xyz(_pattern(150.0, 150.0).replace("\nS ", "\nSe ", 1).encode())
    with pytest.raises(T.TorsionError, match="mesmo oligômero"):
        CP.compare(ref, other)
    coords = ref.coords.copy()
    b, c = SECOND[1], SECOND[2]
    side = sorted(T._side(ref.adj, c, (b, c)))
    coords[side] += 10.0 * (coords[c] - coords[b]) / float(((coords[c] - coords[b]) ** 2).sum() ** 0.5)
    broken = T.read_xyz(T.write_xyz(ref.symbols, coords, "sintetica").encode())
    with pytest.raises(T.TorsionError, match=r"mesma lista de torções entre anéis \(2 × 1;"):
        CP.compare(ref, broken)
    lo, hi = sorted((b, c))
    with pytest.raises(T.TorsionError, match=rf"ligações só numa delas: {lo + 1}-{hi + 1}\)"):
        CP.compare(ref, broken, base=1)


def test_chosen_must_be_a_skeleton_torsion():
    ring = (0, 1, 2, 3)
    with pytest.raises(T.TorsionError, match="não é uma torção entre anéis"):
        CP.compare(GEO, GEO, CP.PatternCheck(chosen=ring))


# --------------------------------------------------------------------------- pacote de padrões


def _doc(tp: object) -> dict:
    return {"format": presets.FORMAT, "torsion_patterns": tp}


def test_presets_accept_only_sane_torsion_patterns():
    presets.validate(_doc({"threshold_deg": 20, "band_deg": 0}))
    presets.validate(_doc({"band_deg": 45.0}))
    for bad in ({"threshold_deg": 0}, {"threshold_deg": 180.5}, {"band_deg": -1}, {"band_deg": 46},
                {"threshold_deg": True}, {"threshold_deg": "20"}, {"threshold_deg": math.nan},
                {"threshold_deg": math.inf}, {"outro": 1}, [], None,
                {"threshold_deg": 10 ** 400}, {"band_deg": -(10 ** 400)}):
        with pytest.raises(presets.PresetsError, match="torsion_patterns"):
            presets.validate(_doc(bad))


def test_torsion_patterns_read_without_applying(tmp_path, monkeypatch):
    monkeypatch.delenv("POLYCALC_PRESETS_FILE", raising=False)
    home = tmp_path / "home"
    assert presets.torsion_patterns(home) == (presets.TORSION_PATTERNS_NEUTRAL, "generico", None)
    assert not home.exists()
    before = presets.status()
    pack = tmp_path / "p.json"
    pack.write_text(json.dumps(_doc({"threshold_deg": 12.5})), encoding="utf-8")
    monkeypatch.setenv("POLYCALC_PRESETS_FILE", str(pack))
    values, origin, note = presets.torsion_patterns(home)
    assert values == {"threshold_deg": 12.5, "band_deg": presets.TORSION_PATTERNS_NEUTRAL["band_deg"]}
    assert (origin, note) == ("pacote", None) and presets.status() == before
    pack.write_text(json.dumps(_doc({"threshold_deg": -3})), encoding="utf-8")
    values, origin, note = presets.torsion_patterns(home)
    assert values == presets.TORSION_PATTERNS_NEUTRAL and origin == "generico"
    assert note and note.startswith("Pacote de padrões recusado:")


def test_huge_integer_in_the_pack_falls_back_without_crashing(tmp_path, monkeypatch):
    monkeypatch.delenv("POLYCALC_PRESETS_FILE", raising=False)
    pack = tmp_path / "p.json"
    for key in ("threshold_deg", "band_deg"):
        pack.write_text(json.dumps(_doc({key: 10 ** 400})), encoding="utf-8")
        monkeypatch.setenv("POLYCALC_PRESETS_FILE", str(pack))
        values, origin, note = presets.torsion_patterns(tmp_path / "home")
        assert values == presets.TORSION_PATTERNS_NEUTRAL and origin == "generico"
        assert note and note.startswith("Pacote de padrões recusado:")


@pytest.mark.parametrize("delta,limiar,acima", [
    (30.0, 30.0, False), (-30.0, 30.0, False), (30.0 + 2e-9, 30.0, False), (-30.0 - 2e-9, 30.0, False),
    (30.001, 30.0, True), (-30.001, 30.0, True), (29.999, 30.0, False), (180.0, 179.99, True),
])
def test_threshold_rule_without_rdkit(delta, limiar, acima):
    assert CP.above_threshold(delta, limiar) is acima


def test_module_defaults_are_the_presets_neutral_ones():
    assert CP.PatternCheck().threshold_deg == presets.TORSION_PATTERNS_NEUTRAL["threshold_deg"]
    assert CP.PatternCheck().band_deg == presets.TORSION_PATTERNS_NEUTRAL["band_deg"]


# --------------------------------------------------------------------------- CLI


@pytest.fixture
def no_pack(tmp_path, monkeypatch):
    """Sem pacote de padrões: nem POLYCALC_PRESETS_FILE nem cópia local no clone."""
    monkeypatch.delenv("POLYCALC_PRESETS_FILE", raising=False)
    monkeypatch.setattr("polycalc.services.updates.source_root", lambda: tmp_path / "clone")
    return tmp_path / "home"


def _files(tmp_path: Path, *patterns: tuple[float, float]) -> list[str]:
    out = []
    for k, (a, b) in enumerate(patterns):
        p = tmp_path / f"padrao{k}.xyz"
        p.write_text(_pattern(a, b), encoding="utf-8")
        out.append(str(p))
    return out


def _run(home: Path, *args: str) -> int:
    return cli_main(["estudo", "--home", str(home), "tabela-torcoes", *args])


def test_cli_warns_with_code_4_and_keeps_the_csv(tmp_path, capsys, no_pack):
    files = _files(tmp_path, (150.0, 150.0), (30.0, 40.0))
    assert _run(no_pack, *files, "--base", "1") == 0
    plain = capsys.readouterr().out
    assert _run(no_pack, *files, "--base", "1", "--comparar") == 4
    cap = capsys.readouterr()
    assert cap.out == plain
    assert "AVISO: padrao1.xyz × padrao0.xyz: mais de uma torção mudou:" in cap.err
    assert "limiar 30.00°, faixa plana 5.00° (padrões genéricos)" in cap.err
    assert not no_pack.exists()


def test_cli_one_change_with_chosen_is_clean(tmp_path, capsys, no_pack):
    files = _files(tmp_path, (150.0, 178.0), (30.0, -178.0), (150.0, 100.0))
    code = _run(no_pack, *files, "--base", "1", "--comparar", "--escolhida", _b1(FIRST), "--json")
    doc = json.loads(capsys.readouterr().out)
    # padrao1: só a escolhida mudou (+178° → -178° na outra não conta); padrao2: a outra mudou e a escolhida não
    assert code == 4 and doc["ok"] is True
    first, second = doc["comparacoes"]
    assert first["aviso"] is False and first["texto_aviso"] is None
    assert [t["escolhida"] for t in first["torcoes"]] == [True, False]
    assert first["torcoes"][0]["atomos"] == [i + 1 for i in FIRST]
    assert second["aviso"] is True and T.label(SECOND, 1) in second["texto_aviso"]
    assert doc["criterio_comparacao"] == {"limiar_graus": 30.0, "faixa_plana_graus": 5.0, "origem": "generico",
                                          "nota": None}


def test_cli_criteria_from_the_local_pack_and_from_options(tmp_path, capsys, no_pack):
    (no_pack / "presets").mkdir(parents=True)
    (no_pack / "presets" / "presets.json").write_text(json.dumps(_doc({"threshold_deg": 150.0, "band_deg": 0.0})),
                                                       encoding="utf-8")
    files = _files(tmp_path, (150.0, 150.0), (30.0, 40.0))
    assert _run(no_pack, *files, "--base", "1", "--comparar", "--json") == 0   # Δφ ≈ 120°, sem troca de lado
    assert json.loads(capsys.readouterr().out)["criterio_comparacao"]["origem"] == "pacote"
    assert _run(no_pack, *files, "--base", "1", "--comparar", "--limiar", "30", "--json") == 4
    crit = json.loads(capsys.readouterr().out)["criterio_comparacao"]
    assert crit == {"limiar_graus": 30.0, "faixa_plana_graus": 0.0, "origem": "opcao", "nota": None}


@pytest.mark.parametrize("extra,trecho", [
    ((), "pelo menos dois XYZ"),
    (("--escolhida", "1,2,3"), "--escolhida ilegível"),
    (("--escolhida", "0,1,2,3"), "o primeiro átomo é o 1"),
    (("--limiar", "0"), "--limiar precisa ser maior que 0 e no máximo 180 graus."),
    (("--faixa-plana", "nan"), "--faixa-plana precisa estar entre 0 e 45 graus"),
])
def test_cli_refuses_bad_options(tmp_path, capsys, no_pack, extra, trecho):
    files = _files(tmp_path, (150.0, 150.0), (30.0, 40.0))
    args = files[:1] if not extra else files
    assert _run(no_pack, *args, "--base", "1", "--comparar", *extra) == 1
    assert trecho in capsys.readouterr().err


@pytest.mark.parametrize("patterns,extra,nota", [
    (((150.0, 150.0), (150.0, 150.0)), (), "nenhuma torção mudou."),
    (((150.0, 150.0), (30.0, 150.0)), (), "no máximo uma torção mudou em cada padrão."),
    (((150.0, 150.0), (30.0, 150.0)), ("--escolhida", _b1(FIRST)), "só a torção escolhida mudou."),
])
def test_cli_clean_note_says_what_changed(tmp_path, capsys, no_pack, patterns, extra, nota):
    files = _files(tmp_path, *patterns)
    assert _run(no_pack, *files, "--base", "1", "--comparar", *extra) == 0
    assert f"Padrões comparados com padrao0.xyz: {nota}" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [("--escolhida", "9,9,9,9"), ("--limiar", "-5"), ("--faixa-plana", "3")])
def test_cli_refuses_pattern_options_without_comparar(tmp_path, capsys, no_pack, extra):
    files = _files(tmp_path, (150.0, 150.0), (30.0, 40.0))
    assert _run(no_pack, *files, "--base", "1", *extra) == 1
    assert f"{extra[0]} só vale com --comparar" in capsys.readouterr().err


def test_cli_refuses_a_chosen_torsion_off_the_skeleton_and_other_oligomers(tmp_path, capsys, no_pack):
    files = _files(tmp_path, (150.0, 150.0), (30.0, 40.0))
    assert _run(no_pack, *files, "--base", "1", "--comparar", "--escolhida", "1,2,3,4") == 1
    err = capsys.readouterr().err
    assert "A torção escolhida (1-2-3-4) não é uma torção entre anéis" in err and "base 0" not in err
    other = tmp_path / "outro.xyz"
    other.write_text(_pattern(150.0, 150.0).replace("\nS ", "\nSe ", 1), encoding="utf-8")
    assert _run(no_pack, files[0], str(other), "--base", "1", "--comparar") == 1
    assert "outro.xyz × padrao0.xyz: As duas geometrias não são o mesmo oligômero" in capsys.readouterr().err
