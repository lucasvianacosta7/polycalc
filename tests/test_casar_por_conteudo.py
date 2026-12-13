"""Pedido 1616 (adendo 2), item 1: achar a otimização que gerou uma geometria pelo conteúdo, não pelo nome.

Tudo aqui é inventado: três átomos com coordenadas arbitrárias e saídas mínimas no formato do ORCA."""

from __future__ import annotations

import csv
import math

import pytest

from polycalc import cli
from polycalc.constants import BOHR_TO_ANGSTROM
from polycalc.pipeline import geometry_match as GM

ATOMS = [("O", 0.1234567, -0.2345678, 0.3456789), ("H", 1.0123456, 0.4567891, -0.5678912),
         ("H", -0.7891234, 0.8912345, 0.1122334)]


def xyz(atoms=ATOMS, decimals=8, comment="quadro inventado"):
    rows = [f"{s} {x:.{decimals}f} {y:.{decimals}f} {z:.{decimals}f}" for s, x, y, z in atoms]
    return "\n".join([str(len(atoms)), comment, *rows]) + "\n"


def orca_opt(atoms=ATOMS, *, angstrom=True, cycles=2):
    """Otimização mínima: alguns ciclos, a última geometria igual a ``atoms``."""
    parts = []
    for cycle in range(1, cycles + 1):
        shift = 0.0 if cycle == cycles else 0.05 * (cycles - cycle)
        parts.append(f"GEOMETRY OPTIMIZATION CYCLE {cycle}")
        if angstrom:
            parts += ["---------------------------------", "CARTESIAN COORDINATES (ANGSTROEM)",
                      "---------------------------------"]
            parts += [f"  {s}   {x + shift:12.6f}{y:12.6f}{z:12.6f}" for s, x, y, z in atoms]
        else:
            parts += ["----------------------------", "CARTESIAN COORDINATES (A.U.)", "----------------------------",
                      "  NO LB      ZA    FRAG     MASS         X           Y           Z"]
            parts += [f"   {i} {s}     1.0000    0     1.000 {(x + shift) / BOHR_TO_ANGSTROM:14.9f}"
                      f"{y / BOHR_TO_ANGSTROM:14.9f}{z / BOHR_TO_ANGSTROM:14.9f}"
                      for i, (s, x, y, z) in enumerate(atoms)]
        parts.append("")
    parts.append("THE OPTIMIZATION HAS CONVERGED")
    return "\n".join(parts) + "\n"


def moved(dx, atom=1):
    return [(s, x + dx if i == atom else x, y, z) for i, (s, x, y, z) in enumerate(ATOMS)]


# ---------------------------------------------------------------- leitura e comparação


def test_same_geometry_printed_with_different_precision_matches():
    a, b = GM.parse_xyz(xyz(decimals=8)), GM.parse_orca(orca_opt())
    assert a is not None and b is not None
    out = GM.compare(a, b)
    assert out["match"] and out["same_atoms"]
    assert out["max_deviation_A"] <= 5e-7 + 1e-12          # meia casa da saída com 6 decimais
    assert out["tolerance_A"] == GM.DEFAULT_TOLERANCE_A


def test_bohr_table_converted_with_the_single_constant():
    angs, bohr = GM.parse_orca(orca_opt()), GM.parse_orca(orca_opt(angstrom=False))
    assert bohr is not None and bohr.source == "ORCA (bohr)"
    assert GM.compare(angs, bohr)["match"]
    assert bohr.step_A == pytest.approx(1e-9 * BOHR_TO_ANGSTROM)


def test_last_geometry_of_the_optimization_is_used():
    geo = GM.parse_orca(orca_opt(cycles=3))
    assert geo is not None and geo.coords[0][0] == pytest.approx(ATOMS[0][1], abs=1e-6)


def test_shift_above_tolerance_does_not_match_and_order_matters():
    ref = GM.parse_xyz(xyz())
    assert not GM.compare(ref, GM.parse_xyz(xyz(moved(1e-3))))["match"]
    assert GM.compare(ref, GM.parse_xyz(xyz(moved(1e-3))), tol_A=2e-3)["match"]
    swapped = GM.compare(ref, GM.parse_xyz(xyz([ATOMS[1], ATOMS[0], ATOMS[2]])))
    assert not swapped["same_atoms"] and swapped["max_deviation_A"] is None and not swapped["match"]


def test_tolerance_never_below_printed_precision():
    coarse = GM.parse_xyz(xyz(decimals=3))
    fine = GM.parse_xyz(xyz(decimals=8))
    out = GM.compare(coarse, fine, tol_A=0.0)
    assert out["tolerance_A"] == pytest.approx((1e-3 + 1e-8) / 2) and out["match"]


def test_integer_tokens_are_exact_and_do_not_loosen_tolerance():
    hand = GM.parse_xyz("2\n\nH 0 0 0\nH 0 0 0.74000\n")
    assert hand is not None and hand.step_A == pytest.approx(1e-5)
    other = GM.parse_xyz("2\n\nH 0.1 0 0\nH 0 0 0.74000\n")
    assert not GM.compare(hand, other)["match"]


@pytest.mark.parametrize("bad", [True, math.nan, math.inf, -1e-6, 2.0, "1e-5", None])
def test_invalid_tolerance_is_refused(bad):
    with pytest.raises(GM.GeometryMatchError):
        GM.check_tolerance(bad)


def test_find_sources_sorted_by_deviation():
    ref = GM.parse_xyz(xyz())
    cands = [("longe", GM.parse_xyz(xyz(moved(4e-6)))), ("perto", GM.parse_xyz(xyz(moved(1e-6)))),
             ("fora", GM.parse_xyz(xyz(moved(1e-2))))]
    assert [f["label"] for f in GM.find_sources(ref, cands)] == ["perto", "longe"]


# ---------------------------------------------------------------- busca numa pasta


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "saidas"
    (root / "lote_b" / "sub").mkdir(parents=True)
    (root / "lote_a").mkdir()
    # o nome não diz nada: a otimização certa está num arquivo de nome qualquer
    (root / "lote_b" / "sub" / "zz_qualquer.out").write_text(orca_opt(angstrom=False))
    (root / "lote_a" / "otimizacao.out").write_text(orca_opt(moved(0.02)))            # nome sugestivo, outra geometria
    (root / "lote_a" / "ordem.xyz").write_text(xyz([ATOMS[2], ATOMS[1], ATOMS[0]]))
    (root / "lote_a" / "lixo.xyz").write_text("isto não é xyz\n")
    (root / "lote_a" / "notas.txt").write_text(xyz())                               # extensão fora da busca
    (root / "atalho.out").symlink_to(root / "lote_b" / "sub" / "zz_qualquer.out")
    target = tmp_path / "alvo.xyz"
    target.write_text(xyz())
    return target, root


def test_scan_finds_the_producer_by_content_only(folder):
    target, root = folder
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file() and not p.is_symlink()}
    out = GM.scan_folder(target, root)
    by = {r["arquivo"]: r for r in out["rows"]}
    assert by["lote_b/sub/zz_qualquer.out"]["resultado"] == GM.MATCH
    assert by["lote_b/sub/zz_qualquer.out"]["tipo"] == "otimização do ORCA"
    assert by["lote_a/otimizacao.out"]["resultado"] == GM.NO_MATCH
    assert by["lote_a/ordem.xyz"]["resultado"] == GM.OTHER_MOLECULE
    assert by["lote_a/lixo.xyz"]["resultado"] == GM.UNREAD
    assert by["atalho.out"]["resultado"] == GM.UNREAD and "symlink" in by["atalho.out"]["motivo"]
    assert "lote_a/notas.txt" not in by
    assert (out[GM.MATCH], out[GM.NO_MATCH], out[GM.OTHER_MOLECULE], out[GM.UNREAD]) == (1, 1, 1, 2)
    assert out["rows"][0]["arquivo"] == "lote_b/sub/zz_qualquer.out"
    assert out["alvo_sha256"] == GM.parse_xyz(xyz()).sha256
    assert before == {p: p.read_bytes() for p in root.rglob("*") if p.is_file() and not p.is_symlink()}


def test_report_goes_outside_the_folder(folder, tmp_path):
    target, root = folder
    out = GM.scan_folder(target, root)
    with pytest.raises(GM.GeometryMatchError):
        GM.write_report(out, root / "relatorio.csv")
    path = GM.write_report(out, tmp_path / "relatorio.csv")
    rows = list(csv.reader(path.read_text(encoding="utf-8-sig").splitlines()))
    assert list(GM.REPORT_COLUMNS) in rows
    first = rows[rows.index(list(GM.REPORT_COLUMNS)) + 1]
    assert first[0] == "lote_b/sub/zz_qualquer.out" and first[2] == GM.MATCH
    assert not (root / "relatorio.csv").exists()


def test_scan_refuses_bad_input(tmp_path, folder):
    target, root = folder
    with pytest.raises(GM.GeometryMatchError):
        GM.scan_folder(target, tmp_path / "nao_existe")
    with pytest.raises(GM.GeometryMatchError):
        GM.scan_folder(tmp_path / "nao_existe.xyz", root)
    link = tmp_path / "pasta_atalho"
    link.symlink_to(root, target_is_directory=True)
    with pytest.raises(GM.GeometryMatchError):
        GM.scan_folder(target, link)
    with pytest.raises(GM.GeometryMatchError):
        GM.scan_folder(target, root, tol_A=math.nan)


# ---------------------------------------------------------------- linha de comando


def test_cli_exit_codes(folder, tmp_path, capsys):
    target, root = folder
    assert cli.main(["casar-geometria", str(target), str(root)]) == 0
    printed = capsys.readouterr().out
    assert "CASA" in printed and "zz_qualquer.out" in printed and "Nada foi alterado" in printed
    (root / "lote_b" / "sub" / "zz_qualquer.out").unlink()
    assert cli.main(["casar-geometria", str(target), str(root)]) == 1
    assert cli.main(["casar-geometria", str(target), str(root), "--tol-A", "5"]) == 2
    assert cli.main(["casar-geometria", str(target), str(root), "--saida", str(root / "r.csv")]) == 2
    assert not (root / "r.csv").exists()


# ---------------------------------------------------------------- entradas grosseiras ou fora da faixa (Custos r1)


@pytest.mark.parametrize("coarse_text", ["2\n\nC 0.e+00 0.e+00 0.e+00\nH 1.e+00 0.e+00 0.e+00\n",
                                         "2\n\nC 0.0e+2 0.0e+2 0.0e+2\nH 0.1e+2 0.0e+2 0.0e+2\n",
                                         "2\n\nC 0.0 0.0 0.0\nH 1.0 0.0 0.0\n"])
def test_coarse_printing_never_matches(coarse_text):
    fine = GM.parse_xyz("2\n\nC 0.00000000 0.00000000 0.00000000\nH 1.40000000 0.00000000 0.00000000\n")
    coarse = GM.parse_xyz(coarse_text)
    assert fine is not None and coarse is not None
    out = GM.compare(fine, coarse, tol_A=1e-5)
    assert not out["match"] and GM.find_sources(fine, [("grosseiro", coarse)]) == []


def test_coarse_within_rounding_is_undecided_and_beyond_rounding_is_no_match():
    fine = GM.parse_xyz("2\n\nC 0.00000000 0.00000000 0.00000000\nH 1.40000000 0.00000000 0.00000000\n")
    near = GM.parse_xyz("2\n\nC 0.e+00 0.e+00 0.e+00\nH 1.e+00 0.e+00 0.e+00\n")      # desvio 0,4 ≤ arred. 0,5
    far = GM.parse_xyz("2\n\nC 0.e+00 0.e+00 0.e+00\nH 3.e+00 0.e+00 0.e+00\n")       # desvio 1,6 > arred. 0,5
    out = GM.compare(fine, near, tol_A=1e-5)
    assert out["coarse"] and not out["match"]
    assert out["tolerance_A"] == pytest.approx(0.5) == out["rounding_A"]   # informa a tolerância efetiva, a que decidiu
    out = GM.compare(fine, far, tol_A=1e-5)
    assert not out["coarse"] and not out["match"]


def test_rounding_floor_up_to_the_cap_still_decides():
    a = GM.parse_xyz(xyz(decimals=3))
    out = GM.compare(a, a, tol_A=0.0)
    assert not out["coarse"] and out["match"] and out["rounding_A"] <= GM.MAX_ROUNDING_A


@pytest.mark.parametrize("token", ["1.0e400", "1.0e9999", "1e400", "-2.5e309"])
def test_exponent_out_of_range_is_not_a_number(token):
    assert GM.parse_xyz(f"1\n\nO {token} 0.0 0.0\n") is None


def test_scan_survives_odd_files_and_flags_coarse(folder):
    target, root = folder
    (root / "lote_a" / "expoente.xyz").write_text("1\n\nO 1.0e400 0.0 0.0\n")
    coarse = [(s, round(x), round(y), round(z)) for s, x, y, z in ATOMS]
    (root / "lote_a" / "grosseiro.xyz").write_text(
        "\n".join(["3", "", *(f"{s} {x}.e+00 {y}.e+00 {z}.e+00" for s, x, y, z in coarse)]) + "\n")
    out = GM.scan_folder(target, root)
    by = {r["arquivo"]: r for r in out["rows"]}
    assert by["lote_a/expoente.xyz"]["resultado"] == GM.UNREAD
    assert by["lote_a/grosseiro.xyz"]["resultado"] == GM.COARSE
    assert "poucas casas" in by["lote_a/grosseiro.xyz"]["motivo"]
    assert by["lote_a/grosseiro.xyz"]["tolerancia_A"] > GM.MAX_ROUNDING_A    # a efetiva, não a pedida (1e-5)
    assert out[GM.COARSE] == 1 and out[GM.MATCH] == 1


def test_scan_does_not_enter_symlinked_subfolder(tmp_path):
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "copia.xyz").write_text(xyz())
    root = tmp_path / "saidas"
    root.mkdir()
    (root / "sub_atalho").symlink_to(outside, target_is_directory=True)
    target = tmp_path / "alvo.xyz"
    target.write_text(xyz())
    out = GM.scan_folder(target, root)
    assert out["rows"] == [] and out[GM.MATCH] == 0


def test_characterization_gives_no_answer_for_coarse_input(tmp_path):
    from polycalc.pipeline.characterization import _same_geometry

    fine = tmp_path / "a.xyz"
    fine.write_text(xyz())
    coarse = tmp_path / "b.xyz"
    coarse.write_text("3\n\n" + "".join(f"{s} {round(x)}.e+00 {round(y)}.e+00 {round(z)}.e+00\n"
                                         for s, x, y, z in ATOMS))
    matches, _ = _same_geometry(tmp_path, fine, coarse, same_bytes=False)
    assert matches is None


# ---------------------------------------------------------------- Censor r1 (C2, C3, O1)


def test_scan_cut_at_file_cap_says_so_and_cli_exits_2(tmp_path, monkeypatch, capsys):
    root = tmp_path / "saidas"
    root.mkdir()
    for i in range(1, 5):
        (root / f"a{i}.xyz").write_text(xyz(moved(0.1 * i)))
    (root / "a5.xyz").write_text(xyz())                       # o produtor fica depois do teto
    target = tmp_path / "alvo.xyz"
    target.write_text(xyz())
    monkeypatch.setattr(GM, "MAX_FILES", 3)
    out = GM.scan_folder(target, root)
    assert out["truncado"] is True and len(out["rows"]) == 3 and out[GM.MATCH] == 0
    assert cli.main(["casar-geometria", str(target), str(root)]) == 2
    assert "não é completo" in capsys.readouterr().err
    monkeypatch.setattr(GM, "MAX_FILES", 5)                   # exatamente no teto: a busca é completa
    out = GM.scan_folder(target, root)
    assert out["truncado"] is False and out[GM.MATCH] == 1


def test_coarse_uses_the_effective_tolerance():
    fine = GM.parse_xyz("2\n\nC 0.00000000 0.00000000 0.00000000\nH 1.40000000 0.00000000 0.00000000\n")
    two = GM.parse_xyz("2\n\nC 0.00 0.00 0.00\nH 1.43 0.00 0.00\n")          # passo 0,01 Å; desvio 0,03 Å
    assert fine is not None and two is not None
    out = GM.compare(fine, two, tol_A=0.05)                    # cabe em max(0,05; 0,005): sem decisão
    assert out["coarse"] and not out["match"]
    out = GM.compare(fine, two, tol_A=0.02)                    # acima de max(0,02; 0,005): não casa
    assert not out["coarse"] and not out["match"]


def test_scan_skips_the_target_inside_the_folder(tmp_path):
    root = tmp_path / "saidas"
    root.mkdir()
    target = root / "alvo.xyz"
    target.write_text(xyz())
    (root / "copia.xyz").write_text(xyz(decimals=6))
    out = GM.scan_folder(target, root)
    assert [r["arquivo"] for r in out["rows"]] == ["copia.xyz"] and out[GM.MATCH] == 1


def test_report_that_is_a_symlink_is_refused(folder, tmp_path):
    target, root = folder
    out = GM.scan_folder(target, root)
    real = tmp_path / "real.csv"
    real.write_text("intacto\n")
    link = tmp_path / "rel.csv"
    link.symlink_to(real)
    with pytest.raises(GM.GeometryMatchError):
        GM.write_report(out, link)
    assert real.read_text() == "intacto\n"


def test_file_above_size_cap_is_not_read(folder, monkeypatch):
    target, root = folder
    monkeypatch.setattr(GM, "MAX_OUT_BYTES", 10)
    by = {r["arquivo"]: r for r in GM.scan_folder(target, root)["rows"]}
    row = by["lote_b/sub/zz_qualquer.out"]
    assert row["resultado"] == GM.UNREAD and "maior que" in row["motivo"]
