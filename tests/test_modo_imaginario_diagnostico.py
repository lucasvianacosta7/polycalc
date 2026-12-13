"""Diagnóstico da reotimização deslocada (pedido 2026-12-07 1445, itens 2 a 4).

- Item 2: RMSD partida deslocada × fim da reotimização (e de cada uma com a geometria de antes), com aviso quando a
  otimização praticamente não andou ou voltou para a de antes; limiar no pacote de padrões.
- Item 3: faixa "indefinida" em torno de 90° para os diedros entre anéis da troca de geometria; limiar no pacote de
  padrões, padrão neutro 0 (sem faixa, como antes).
- Item 4: na energia da troca, o critério de energia do otimizador (lido das saídas do xtb) vale como faixa de empate
  quando é maior que a tolerância.

Moléculas, energias e limiares são fictícios; nenhum programa de química roda.
"""

from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path
from warnings import catch_warnings, simplefilter

import pytest

from polycalc.constants import HARTREE_TO_KCAL_MOL
from polycalc.pipeline import gates, inputs
from polycalc.pipeline.schema import default_config
from polycalc.pipeline.swap_guard import (DIHEDRAL_BAND_MAX_DEG, DISPLACED_FILE, DISPLACED_RMSD_MAX_A,
                                          DISPLACED_RMSD_MIN_A, SWAP_GUARD_PY, displaced_rmsd_min, swap_dihedral_band)

from .conftest import requires_bash
from .test_portao_freq import _package, _param, biphenyl_like, toluene_like
from .test_troca_geometria import Geometry, _energy, _xyz, twisted_biphenyl

EH_KCAL = HARTREE_TO_KCAL_MOL



def _econv(value_eh: float) -> str:
    """Linha do quadro de parâmetros do otimizador do xtb, no formato que ele imprime."""
    return f"          :   energy convergence         {value_eh:.7E} Eh   :\n"


def _guard(tmp_path: Path, old: Geometry, new: Geometry, *, e_old: float = -10.0, e_new: float = -10.0,
           tol: float = 0.0, band: float | None = None, conv_old: float | None = None,
           conv_new: float | None = None) -> tuple[int, dict]:
    (tmp_path / "old.xyz").write_text(_xyz(old))
    (tmp_path / "new.xyz").write_text(_xyz(new))
    (tmp_path / "old.out").write_text("ficticio\n" + ("" if conv_old is None else _econv(conv_old)) + _energy(e_old))
    (tmp_path / "new.out").write_text("ficticio\n" + ("" if conv_new is None else _econv(conv_new)) + _energy(e_new))
    args = [str(tmp_path / f) for f in ("old.xyz", "old.out", "new.xyz", "new.out")] + [f"{tol:g}"]
    if band is not None:
        args.append(f"{band:g}")
    out = subprocess.run([sys.executable, "-", *args], input=SWAP_GUARD_PY, capture_output=True, text=True,
                         timeout=60)
    assert not out.stderr, out.stderr
    return out.returncode, dict(line.split("=", 1) for line in out.stdout.splitlines())


# --------------------------------------------------------------------------- item 3: faixa indefinida perto de 90°


@pytest.mark.parametrize("band", [None, 0.0, 4.9])
def test_without_a_band_crossing_90_degrees_is_still_a_flip(tmp_path, band):
    """Padrão neutro (sem o 6º argumento, ou 0) e faixa menor que a distância a 90°: o comportamento de antes."""
    code, rec = _guard(tmp_path, twisted_biphenyl(85.0), twisted_biphenyl(95.0), band=band)
    assert code == 1 and rec["dihedrals"] == "fail", rec
    assert rec["dihedrals_detail"].startswith("1-10: syn -> anti (85.0 -> 95.0 graus)")
    assert "dihedrals_undefined" not in rec
    assert rec["dihedral_band_deg"] == ("0" if band is None else f"{band:g}")


@pytest.mark.parametrize("before, after, says", [(85.0, 95.0, "indefinido -> indefinido"),
                                                 (30.0, 95.0, "syn -> indefinido"),
                                                 (88.0, 150.0, "indefinido -> anti"),
                                                 (-85.0, -95.0, "indefinido -> indefinido")])
def test_a_torsion_inside_the_band_is_undefined_and_does_not_reject(tmp_path, before, after, says):
    code, rec = _guard(tmp_path, twisted_biphenyl(before), twisted_biphenyl(after), band=10.0)
    assert code == 0 and rec["verdict"] == "accept" and rec["dihedrals"] == "ok", rec
    assert rec["dihedrals_undefined"].startswith(f"1-10: {says} ("), "o lado indefinido fica no registro"
    assert "dihedrals_detail" not in rec


@pytest.mark.parametrize("before, after", [(79.5, 100.5), (79.5, 99.5), (80.5, 100.5)])
def test_just_outside_the_band_the_torsion_has_a_side(tmp_path, before, after):
    """Meio grau fora da faixa já tem lado: syn → anti reprova; meio grau dentro fica indefinido."""
    code, rec = _guard(tmp_path, twisted_biphenyl(before), twisted_biphenyl(after), band=10.0)
    outside = abs(before - 90.0) > 10.0 and abs(after - 90.0) > 10.0
    assert code == (1 if outside else 0) and ("dihedrals_detail" in rec) == outside, rec
    assert ("dihedrals_undefined" in rec) != outside


def test_a_real_flip_rejects_with_any_band(tmp_path):
    code, rec = _guard(tmp_path, twisted_biphenyl(0.0), twisted_biphenyl(180.0), band=45.0)
    assert code == 1 and rec["dihedrals"] == "fail" and "dihedrals_undefined" not in rec


def test_band_reaches_run_sh_clamped_with_a_neutral_default():
    prm = {**default_config()["stages"]["xtb"]["params"], "hessian_max_n": 4}
    assert swap_dihedral_band(prm) == 0.0, "padrão neutro: sem faixa"
    for value, expected in ((7.5, 7.5), (-3, 0.0), ("abc", 0.0), ("", 0.0), (float("nan"), 0.0), (None, 0.0),
                            (90, DIHEDRAL_BAND_MAX_DEG)):
        assert swap_dihedral_band({"swap_dihedral_band_deg": value}) == expected
    body = inputs.xtb_stage_script({**prm, "swap_energy_tol_kcal": 0.25, "swap_dihedral_band_deg": 7.5})
    assert "geometria_anterior/xtb.out xtbopt.xyz xtb.out 0.25 7.5 > .polycalc_swap" in body
    param = _param("xtb", "swap_dihedral_band_deg")
    assert param["default"] == 0.0 and param["advanced"] and (param["min"], param["max"]) == (0, DIHEDRAL_BAND_MAX_DEG)


def test_gate_warns_about_an_undefined_torsion_of_an_accepted_swap(tmp_path):
    (tmp_path / ".polycalc_swap").write_text("connectivity=ok\ndihedrals=ok\ndihedral_band_deg=7.5\n"
                                             "dihedrals_undefined=1-10: syn -> indefinido (30.0 -> 85.0 graus)\n"
                                             "energy=ok\nverdict=accept\n")
    checks: dict = {}
    failures: list[str] = []
    warnings: list[str] = []
    gates.geometry_swap(tmp_path, checks, failures, warnings)
    assert not failures and warnings == [
        "Torção entre anéis a menos de 7,5° de 90° antes ou depois da reotimização: lado indefinido, não contou como "
        "troca. Ligação (átomos) e ângulos: 1-10: syn → indefinido (30,0 → 85,0 graus)."]


# --------------------------------------------------------------------------- item 4: empate pelo critério do otimizador


def test_the_optimizer_energy_criterion_is_the_tie_band(tmp_path):
    conv = 5e-6  # Eh
    code, rec = _guard(tmp_path, toluene_like(), toluene_like(), e_new=-10.0 + 0.2 * conv, conv_old=conv, conv_new=conv)
    assert code == 0 and rec["energy"] == "ok", "subida dentro do critério do otimizador é empate"
    assert float(rec["econv_kcal"]) == pytest.approx(conv * EH_KCAL, rel=1e-5)
    assert float(rec["tie_kcal"]) == pytest.approx(conv * EH_KCAL, rel=1e-5) and rec["tol_kcal"] == "0"
    code, rec = _guard(tmp_path, toluene_like(), toluene_like(), e_new=-10.0 + 2 * conv, conv_old=conv, conv_new=conv)
    assert code == 1 and rec["energy"] == "fail"
    assert rec["failed"] == ("energia: a nova é 0.0063 kcal/mol mais alta, com faixa de empate 0.00313755 kcal/mol (o "
                             "critério de energia do otimizador)")


def test_the_wider_of_tolerance_and_criterion_wins(tmp_path):
    conv = 5e-6
    code, rec = _guard(tmp_path, toluene_like(), toluene_like(), e_new=-9.99, tol=6.2, conv_new=conv)
    assert code == 1 and rec["failed"].endswith("com tolerância 6.2 kcal/mol"), "a tolerância maior manda"
    assert rec["tie_kcal"] == "6.2"
    code, rec = _guard(tmp_path, toluene_like(), toluene_like(), e_new=-10.0 + 0.5 * conv, conv_old=conv)
    assert code == 0 and float(rec["tie_kcal"]) > 0, "basta o critério de uma das saídas"
    code, rec = _guard(tmp_path, toluene_like(), toluene_like(), e_new=-10.0 + 0.5 * conv, conv_old=conv / 10,
                       conv_new=conv)
    assert code == 0 and float(rec["econv_kcal"]) == pytest.approx(conv * EH_KCAL, rel=1e-5), "o maior dos dois"


def test_without_the_criterion_the_tolerance_alone_decides(tmp_path):
    code, rec = _guard(tmp_path, toluene_like(), toluene_like(), e_new=-9.9999999)
    assert code == 1 and "econv_kcal" not in rec and rec["tie_kcal"] == "0"
    assert rec["failed"].endswith("com tolerância 0 kcal/mol")


def test_a_huge_criterion_is_capped(tmp_path):
    code, rec = _guard(tmp_path, toluene_like(), toluene_like(), e_new=-9.0, conv_new=1.0)
    assert code == 1 and rec["tie_kcal"] == "100", "um critério forjado não abre a troca para qualquer energia"


# --------------------------------------------------------------------------- item 2: RMSD partida × fim


def _moved(geom: Geometry, dx: float, atoms: range | tuple[int, ...] = (6,)) -> Geometry:
    syms, xyz = geom
    return syms, [(x + dx, y, z) if i in atoms else (x, y, z) for i, (x, y, z) in enumerate(xyz)]


def _rigid(geom: Geometry) -> Geometry:
    """A mesma geometria girada 30° em torno de z e transladada: o RMSD alinhado é zero."""
    syms, xyz = geom
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    return syms, [(x * c - y * s + 3.0, x * s + y * c - 1.0, z + 2.0) for x, y, z in xyz]


def _stage(tmp_path: Path, before: Geometry | None, start: Geometry | None, end: Geometry | None,
           limit: str | None = None) -> Path:
    stage = tmp_path / "01_xtb"
    for rel, geom in (("hess/xtbopt.xyz", before), ("hess/xtbhess.xyz", start), ("hess2/xtbopt.xyz", end)):
        if geom is not None:
            (stage / rel).parent.mkdir(parents=True, exist_ok=True)
            (stage / rel).write_text(_xyz(geom))
    stage.mkdir(exist_ok=True)
    if limit is not None:
        (stage / DISPLACED_FILE).write_text(limit)
    return stage


def _displaced(stage: Path) -> tuple[dict | None, list[str]]:
    checks: dict = {}
    warnings: list[str] = []
    gates.displaced_reopt(stage, checks, warnings)
    return checks.get("displaced_reopt"), warnings


def test_an_optimization_that_did_not_move_is_flagged(tmp_path):
    before = toluene_like()
    start = _moved(before, 0.3)
    record, warnings = _displaced(_stage(tmp_path, before, start, _rigid(_moved(start, 0.004)), "rmsd_min_A=0.01\n"))
    assert record["rmsd_start_end_A"] == pytest.approx(0.004 / math.sqrt(15), abs=2e-4), "depois do alinhamento"
    assert record["rmsd_before_start_A"] > 0.05 and record["rmsd_min_A"] == 0.01
    shown = f"{record['rmsd_start_end_A']:.4f}".replace(".", ",")
    assert warnings == [f"A reotimização deslocada praticamente não andou: RMSD partida × fim {shown} Å, abaixo de "
                        "0,0100 Å. Provavelmente a superfície é plana no nível do critério do otimizador; "
                        "confira a saída do hess2."]


def test_an_optimization_that_went_back_is_flagged(tmp_path):
    before = toluene_like()
    record, warnings = _displaced(_stage(tmp_path, before, _moved(before, 0.3), _rigid(before)))
    assert record["rmsd_before_end_A"] == pytest.approx(0.0, abs=1e-6) and record["rmsd_start_end_A"] > 0.05
    assert record["rmsd_min_A"] == DISPLACED_RMSD_MIN_A, "pacote sem o registro do limiar: vale o padrão"
    assert len(warnings) == 1 and warnings[0].startswith("A reotimização deslocada voltou para a geometria de antes")


def test_not_moved_wins_when_it_also_went_back(tmp_path):
    """Partida quase igual à de antes e fim igual aos dois: um aviso só, o de "não andou" (o "voltou" é o senão)."""
    before = toluene_like()
    record, warnings = _displaced(_stage(tmp_path, before, _moved(before, 0.002), _rigid(_moved(before, 0.002))))
    assert record["rmsd_start_end_A"] < 0.01 and record["rmsd_before_end_A"] < 0.01
    assert len(warnings) == 1 and "não andou" in warnings[0]


def test_an_optimization_that_moved_away_has_values_and_no_warning(tmp_path):
    before = toluene_like()
    record, warnings = _displaced(_stage(tmp_path, before, _moved(before, 0.3), _moved(before, -0.3)))
    assert warnings == [] and min(record["rmsd_start_end_A"], record["rmsd_before_end_A"]) > 0.05


@pytest.mark.parametrize("limit", ["rmsd_min_A=0\n", "rmsd_min_A=0.0001\n"])
def test_the_threshold_from_the_package_decides(tmp_path, limit):
    before = toluene_like()
    record, warnings = _displaced(_stage(tmp_path, before, _moved(before, 0.3), _moved(before, 0.3 + 0.004), limit))
    assert warnings == [] and record["rmsd_start_end_A"] > 0


@pytest.mark.parametrize("text, expected", [("rmsd_min_A=0.05", 0.05), ("rmsd_min_A=abc", DISPLACED_RMSD_MIN_A),
                                            ("rmsd_min_A=nan", DISPLACED_RMSD_MIN_A), ("rmsd_min_A=-1", 0.0),
                                            ("rmsd_min_A=1e9", DISPLACED_RMSD_MAX_A), ("", DISPLACED_RMSD_MIN_A)])
def test_threshold_record_is_read_strictly(tmp_path, text, expected):
    (tmp_path / DISPLACED_FILE).write_text(text)
    assert gates.read_displaced_min(tmp_path) == expected


def test_threshold_reaches_run_sh_clamped():
    prm = {**default_config()["stages"]["xtb"]["params"], "hessian_max_n": 4}
    assert displaced_rmsd_min(prm) == DISPLACED_RMSD_MIN_A == 0.01
    for value, expected in ((0, 0.0), (0.05, 0.05), (-1, 0.0), ("abc", DISPLACED_RMSD_MIN_A), (None, 0.01), (5, 1.0)):
        assert displaced_rmsd_min({"displaced_rmsd_min_A": value}) == expected
    body = inputs.xtb_stage_script({**prm, "displaced_rmsd_min_A": 0.05})
    assert f"echo rmsd_min_A=0.05 > {DISPLACED_FILE}" in body and f"rm -f .polycalc_hessian {DISPLACED_FILE}" in body
    param = _param("xtb", "displaced_rmsd_min_A")
    assert param["default"] == DISPLACED_RMSD_MIN_A and param["advanced"] and param["max"] == DISPLACED_RMSD_MAX_A


def test_missing_start_or_end_means_no_record(tmp_path):
    before = toluene_like()
    assert _displaced(_stage(tmp_path / "a", before, None, before)) == (None, [])
    assert _displaced(_stage(tmp_path / "b", before, _moved(before, 0.3), None)) == (None, [])
    record, warnings = _displaced(_stage(tmp_path / "c", None, _moved(before, 0.3), _moved(before, 0.3)))
    assert record["rmsd_before_end_A"] is None and record["rmsd_start_end_A"] == pytest.approx(0.0, abs=1e-6)
    assert len(warnings) == 1, "sem a geometria de antes, ainda dá para dizer que não andou"


def test_unreadable_or_different_molecules_have_no_value(tmp_path):
    before = toluene_like()
    stage = _stage(tmp_path, before, _moved(before, 0.3), biphenyl_like())
    record, warnings = _displaced(stage)
    assert record["rmsd_start_end_A"] is None and warnings == [], "outra molécula: sem RMSD"
    (stage / "hess2" / "xtbopt.xyz").write_text("3\nquebrado\nC 0 0\n")
    assert _displaced(stage)[0]["rmsd_start_end_A"] is None
    syms, xyz = before
    for bad in (float("nan"), 1e200):  # nan: o SVD não converge; 1e200: o RMSD estoura para inf
        (stage / "hess2" / "xtbopt.xyz").write_text(_xyz((syms, [(bad, *xyz[0][1:])] + xyz[1:])))
        with catch_warnings():
            simplefilter("ignore", RuntimeWarning)  # o numpy avisa do estouro; conta o resultado
            record, said = _displaced(stage)
        assert record["rmsd_start_end_A"] is None and said == [], f"coordenada {bad} não vira número"


def test_links_and_huge_files_from_a_package_are_not_read(tmp_path):
    before = toluene_like()
    stage = _stage(tmp_path, before, None, before)
    outside = tmp_path / "fora.xyz"
    outside.write_text(_xyz(before))
    (stage / "hess" / "xtbhess.xyz").symlink_to(outside)
    assert _displaced(stage) == (None, []), "atalho dentro da etapa"
    (stage / "hess" / "xtbhess.xyz").unlink()
    (stage / "hess" / "xtbhess.xyz").write_text(_xyz(before) + " " * gates.DISPLACED_MAX_BYTES)
    assert _displaced(stage) == (None, []), "arquivo grande demais"
    (stage / "hess" / "xtbhess.xyz").write_text(_xyz(before))
    real = tmp_path / "hess2_real"
    (stage / "hess2").rename(real)
    (stage / "hess2").symlink_to(real, target_is_directory=True)
    assert _displaced(stage) == (None, []), "pasta trocada por atalho"


def test_remote_fetch_brings_the_displaced_start():
    from polycalc.pipeline import environment as env

    assert "hess/xtbhess.xyz" in env.FETCH_PATTERNS["summary"]


@requires_bash
def test_run_sh_records_the_threshold_and_the_gate_compares(tmp_path):
    """xtb de mentira: a reotimização copia a partida, então ela "não andou"; o aviso não reprova a etapa."""
    root, stdout = _package(tmp_path, [-45.0], [-3.0], tol=None, maxn=None, env={"FAKE_E_NEW": "-10.1"},
                            extra={"displaced_rmsd_min_A": 0.02})
    stage = root / "A_N1" / "01_xtb"
    assert (stage / ".polycalc_hessian").read_text().strip() == "reoptimized", stdout
    assert (stage / DISPLACED_FILE).read_text() == "rmsd_min_A=0.02\n"
    gate = gates.gate_xtb(stage, {}, {})
    assert gate["passed"], gate
    assert gate["checks"]["displaced_reopt"]["rmsd_min_A"] == 0.02
    assert any(w.startswith("A reotimização deslocada praticamente não andou") for w in gate["warnings"])


@requires_bash
def test_no_imaginary_mode_means_no_threshold_record(tmp_path):
    root, stdout = _package(tmp_path, [50.0], None, tol=None, maxn=None)
    stage = root / "A_N1" / "01_xtb"
    assert (stage / ".polycalc_hessian").read_text().strip() == "ok", stdout
    assert not (stage / DISPLACED_FILE).exists()
    assert "displaced_reopt" not in gates.gate_xtb(stage, {}, {})["checks"]
