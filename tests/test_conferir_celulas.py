"""Geometria de cada célula (sistema × nível × método) conferida contra a referência declarada do nível.

Tudo aqui é inventado: geometrias com elementos fictícios (``X``, ``Y``), nomes de sistema, nível e método
fictícios (``S1``, ``N1``, ``M1``), tolerâncias e marcas arbitrárias, sem método, base ou sistema real."""

from __future__ import annotations

import csv
import json
import math

import pytest

from polycalc import cli
from polycalc.constants import BOHR_TO_ANGSTROM
from polycalc.pipeline import cell_reference as CR

ATOMS = [("X", 0.0, 0.0, 0.0), ("Y", 1.234567, 0.0, 0.0), ("Y", -0.5, 0.987654, 0.0)]
TOL = 1.0e-4


def shifted(dx):
    return [(s, x + dx, y, z) for s, x, y, z in ATOMS]


def xyz(atoms=ATOMS, decimals=8):
    rows = [f"{s} {x:.{decimals}f} {y:.{decimals}f} {z:.{decimals}f}" for s, x, y, z in atoms]
    return f"{len(atoms)}\ngeometria fictícia\n" + "\n".join(rows) + "\n"


def orca(atoms=ATOMS, bohr=False):
    if bohr:
        table = ["CARTESIAN COORDINATES (A.U.)", "----------------------------",
                 "  NO LB      ZA    FRAG     MASS         X           Y           Z",
                 *(f"   {k} {s}     1.0000    0     1.000   {x / BOHR_TO_ANGSTROM:12.6f} "
                   f"{y / BOHR_TO_ANGSTROM:12.6f} {z / BOHR_TO_ANGSTROM:12.6f}" for k, (s, x, y, z) in enumerate(atoms))]
    else:
        table = ["CARTESIAN COORDINATES (ANGSTROEM)", "---------------------------------",
                 *(f"  {s:<2} {x:12.6f} {y:12.6f} {z:12.6f}" for s, x, y, z in atoms)]
    return "\n".join(["* O   R   C   A *", "", *table, "", "****ORCA TERMINATED NORMALLY****"]) + "\n"


def manifest(cells, levels=None, tol=TOL):
    data = {"niveis": {"N1": {"referencia": "refs/N1.xyz"}} if levels is None else levels, "celulas": cells}
    if tol is not None:
        data["tol_A"] = tol
    return data


def cell(outputs, mark=None, system="S1", level="N1", method="M1"):
    entry = {"sistema": system, "nivel": level, "metodo": method, "saidas": outputs}
    if mark is not None:
        entry["marca"] = mark
    return entry


def only(result):
    assert len(result["rows"]) == 1
    return result["rows"][0]


def write(tmp_path, mapping):
    for name, text in mapping.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


@pytest.fixture
def run(tmp_path):
    """Grava os arquivos (caminho relativo → texto) e o manifesto; confere as células."""
    def go(data, mapping, tol_A=None):
        write(tmp_path, mapping)
        m = tmp_path / "manifesto.json"
        m.write_text(json.dumps(data))
        return CR.check_cells(m, tol_A)
    return go


REF = {"refs/N1.xyz": xyz()}


# --------------------------------------------------------------------------- aceita


def test_all_match_accepts_with_mark_reference_and_deviation(run):
    row = only(run(manifest([cell(["a/s.out", "b/s.out"], mark="estável")]),
                   {**REF, "a/s.out": orca(), "b/s.out": orca(shifted(2e-6))}))
    assert row["estado"] == CR.ACCEPTED and row["motivo"] == ""
    assert row["marca"] == "estável"
    assert row["referencia"] == "refs/N1.xyz" and len(row["referencia_sha256"]) == 64
    assert row["desvio_max_A"] == pytest.approx(2e-6, abs=1e-9)
    assert row["desvio_entre_copias_A"] == pytest.approx(2e-6, abs=1e-9)
    assert row["tolerancia_A"] == TOL


def test_numeric_and_boolean_marks_pass_through(run):
    res = run(manifest([cell(["a.out"], mark=1.5, method="M1"), cell(["a.out"], mark=True, method="M2")]),
              {**REF, "a.out": orca()})
    assert [r["marca"] for r in res["rows"]] == [1.5, True]
    assert res[CR.ACCEPTED] == 2 and res[CR.FLAGGED] == 0


def test_bohr_output_matches_angstrom_reference_with_the_single_constant(run):
    row = only(run(manifest([cell(["a.out"])]), {**REF, "a.out": orca(bohr=True)}))
    assert row["estado"] == CR.ACCEPTED
    assert row["desvio_max_A"] < 1e-5


def test_orca_output_as_reference(run):
    row = only(run(manifest([cell(["a.out"])], levels={"N1": {"referencia": "refs/opt.out"}}),
                   {"refs/opt.out": orca(), "a.out": orca(shifted(1e-6))}))
    assert row["estado"] == CR.ACCEPTED


def test_same_file_listed_twice_is_not_a_second_copy(run):
    row = only(run(manifest([cell(["a.out", "./a.out"])]), {**REF, "a.out": orca()}))
    assert row["estado"] == CR.ACCEPTED and row["saidas"] == ["a.out"]
    assert row["desvio_entre_copias_A"] is None


def test_reference_is_read_once_for_many_cells(run, monkeypatch):
    calls = []
    real = CR.GM.read_geometry
    monkeypatch.setattr(CR.GM, "read_geometry", lambda p, root=None: calls.append(p) or real(p, root))
    run(manifest([cell(["a.out"], system=f"S{k}") for k in range(5)]), {**REF, "a.out": orca()})
    assert len(calls) == 2


# --------------------------------------------------------------------------- falha fechada


def test_level_without_declared_reference_is_flagged_without_mark(run):
    row = only(run(manifest([cell(["a.out"], mark="estável", level="N2")]), {**REF, "a.out": orca()}))
    assert row["estado"] == CR.FLAGGED and row["marca"] is None
    assert "nível «N2» sem referência declarada" in row["motivo"]
    assert row["referencia"] is None and row["desvio_max_A"] is None


def test_reference_declared_as_null_is_flagged(run):
    row = only(run(manifest([cell(["a.out"], mark="x")], levels={"N1": {"referencia": None}}), {"a.out": orca()}))
    assert row["estado"] == CR.FLAGGED and "sem referência declarada" in row["motivo"]


def test_missing_or_unreadable_reference_is_flagged(run):
    row = only(run(manifest([cell(["a.out"], mark="x")], levels={"N1": {"referencia": "refs/nada.xyz"}}),
                   {"a.out": orca()}))
    assert row["estado"] == CR.FLAGGED
    assert "referência «refs/nada.xyz» ilegível: arquivo não encontrado" in row["motivo"]
    row = only(run(manifest([cell(["a.out"])], levels={"N1": {"referencia": "refs/ruim.xyz"}}),
                   {"refs/ruim.xyz": "não é xyz\n", "a.out": orca()}))
    assert "XYZ ilegível" in row["motivo"]


def test_reference_that_disagrees_flags_with_deviation(run):
    row = only(run(manifest([cell(["a.out"], mark="estável")]), {**REF, "a.out": orca(shifted(1e-2))}))
    assert row["estado"] == CR.FLAGGED and row["marca"] is None
    assert row["desvio_max_A"] == pytest.approx(1e-2, abs=1e-9)
    assert "saída «a.out» discorda da referência: desvio 1.00e-02 Å > 1.00e-04 Å" in row["motivo"]


def test_tolerance_is_configurable_command_line_and_per_level(run):
    data = manifest([cell(["a.out"])])
    files = {**REF, "a.out": orca(shifted(1e-3))}
    assert only(run(data, files))["estado"] == CR.FLAGGED
    assert only(run(data, files, tol_A=2e-3))["estado"] == CR.ACCEPTED        # --tol-A troca o geral
    data["niveis"]["N1"]["tol_A"] = 2e-3
    assert only(run(data, files, tol_A=1e-4))["estado"] == CR.ACCEPTED      # o do nível vale mais


def test_copies_that_disagree_with_each_other_are_flagged_even_within_reference(run):
    # cada cópia está a 0,6 tol da referência, mas as duas ficam a 1,2 tol uma da outra
    row = only(run(manifest([cell(["a.out", "b.out"], mark="estável")]),
                   {**REF, "a.out": orca(shifted(0.6 * TOL)), "b.out": orca(shifted(-0.6 * TOL))}))
    assert row["estado"] == CR.FLAGGED and row["marca"] is None
    assert "saída «a.out» discorda" not in row["motivo"]
    assert "cópias «a.out» e «b.out» discordam entre si: desvio 1.20e-04 Å > 1.00e-04 Å" in row["motivo"]
    assert row["desvio_entre_copias_A"] == pytest.approx(1.2e-4, abs=1e-9)


def test_entries_with_the_same_triple_are_copies_and_marks_must_agree(run):
    files = {**REF, "a.out": orca(), "b.out": orca()}
    row = only(run(manifest([cell(["a.out"], mark="estável"), cell(["b.out"], mark="instável")]), files))
    assert row["estado"] == CR.FLAGGED and row["saidas"] == ["a.out", "b.out"]
    assert 'cópias com marcas diferentes ("estável" × "instável")' in row["motivo"]
    row = only(run(manifest([cell(["a.out"], mark="estável"), cell(["b.out"], mark="estável")]), files))
    assert row["estado"] == CR.ACCEPTED and row["marca"] == "estável"


def test_number_and_boolean_marks_are_different_marks(run):
    row = only(run(manifest([cell(["a.out"], mark=1), cell(["a.out"], mark=True)]), {**REF, "a.out": orca()}))
    assert row["estado"] == CR.FLAGGED and "1 × true" in row["motivo"]


def test_other_atoms_or_order_is_flagged(run):
    swapped = [ATOMS[1], ATOMS[0], ATOMS[2]]
    row = only(run(manifest([cell(["a.out"])]), {**REF, "a.out": orca(swapped)}))
    assert row["estado"] == CR.FLAGGED and "outros átomos ou outra ordem" in row["motivo"]
    assert row["desvio_max_A"] is None


def test_coarse_print_is_flagged_not_accepted(run):
    coarse = "3\nimpressa com passo de 1 Å\nX 0. 0. 0.\nY 1. 0. 0.\nY -1. 1. 0.\n"
    row = only(run(manifest([cell(["a.out"])], tol=0.5), {"refs/N1.xyz": coarse, "a.out": orca()}))
    assert row["estado"] == CR.FLAGGED and "precisão insuficiente" in row["motivo"]


def test_misleading_folder_names_do_not_decide(run):
    # a pasta com o nome do nível traz outra geometria; a de nome qualquer traz a certa
    res = run(manifest([cell(["N1/a.out"], method="M1"), cell(["outra_coisa/a.out"], method="M2")]),
              {**REF, "N1/a.out": orca(shifted(5e-2)), "outra_coisa/a.out": orca()})
    assert [r["estado"] for r in res["rows"]] == [CR.FLAGGED, CR.ACCEPTED]


def test_cell_without_outputs_and_unreadable_output_are_flagged(run, tmp_path):
    res = run(manifest([cell([], method="M1"), cell(["nada.out"], method="M2"), cell(["ruim.out"], method="M3")]),
              {**REF, "ruim.out": "sem geometria\n"})
    reasons = [r["motivo"] for r in res["rows"]]
    assert reasons[0] == "célula sem saídas"
    assert reasons[1] == "saída «nada.out» ilegível: arquivo não encontrado"
    assert reasons[2] == "saída «ruim.out» ilegível: sem CARTESIAN COORDINATES legíveis"
    assert res[CR.FLAGGED] == 3


def test_symlinked_output_is_not_read(run, tmp_path):
    write(tmp_path, {"real.out": orca()})
    (tmp_path / "atalho.out").symlink_to(tmp_path / "real.out")
    row = only(run(manifest([cell(["atalho.out"])]), REF))
    assert row["estado"] == CR.FLAGGED and "atalho (symlink)" in row["motivo"]


def test_too_many_copies_are_not_checked(run, monkeypatch):
    monkeypatch.setattr(CR, "MAX_COPIES", 2)
    row = only(run(manifest([cell(["a.out", "b.out", "c.out"])]),
                   {**REF, "a.out": orca(), "b.out": orca(), "c.out": orca()}))
    assert row["estado"] == CR.FLAGGED and "mais de 2 cópias" in row["motivo"]


def test_all_reasons_are_listed_together(run):
    row = only(run(manifest([cell(["a.out", "b.out"], mark="x", level="N9")]),
                   {"a.out": orca(), "b.out": orca(shifted(1.0e-2))}))
    assert row["motivo"].startswith("nível «N9» sem referência declarada; cópias «a.out» e «b.out» discordam")


# --------------------------------------------------------------------------- manifesto inválido


@pytest.mark.parametrize("data, message", [
    (manifest([cell(["a.out"])], tol=None), "Sem tolerância para o(s) nível(is) N1"),
    (manifest([cell(["a.out"])], tol=-1), "Tolerância inválida"),
    (manifest([cell(["a.out"])], tol=True), "Tolerância inválida"),
    (manifest([]), "ao menos uma célula"),
    ({**manifest([cell(["a.out"])]), "extra": 1}, "campo(s) desconhecido(s) extra"),
    (manifest([{**cell(["a.out"]), "saida": "a.out"}]), "célula 1: campo(s) desconhecido(s) saida"),
    (manifest([cell(["a.out"], system="")]), "«sistema» precisa ser um texto"),
    (manifest([cell("a.out")]), "«saidas» precisa ser uma lista"),
    (manifest([cell(["a.out"], mark=[1])]), "«marca» precisa ser texto"),
    (manifest([cell(["a.out"])], levels={"N1": "refs/N1.xyz"}), "precisa ser um objeto com «referencia»"),
    ([1, 2], "objeto JSON"),
])
def test_invalid_manifest_is_refused(tmp_path, data, message):
    m = tmp_path / "manifesto.json"
    m.write_text(json.dumps(data))
    with pytest.raises(CR.CellReferenceError, match=message.replace("(", r"\(").replace(")", r"\)")):
        CR.check_cells(m)


def test_non_finite_mark_and_unreadable_manifest_are_refused(tmp_path):
    m = tmp_path / "manifesto.json"
    m.write_text(json.dumps(manifest([cell(["a.out"], mark=math.inf)])))
    with pytest.raises(CR.CellReferenceError, match="finita"):
        CR.check_cells(m)
    m.write_text("{não é json")
    with pytest.raises(CR.CellReferenceError, match="JSON legível"):
        CR.check_cells(m)
    with pytest.raises(CR.CellReferenceError, match="não encontrado"):
        CR.check_cells(tmp_path / "nada.json")


# --------------------------------------------------------------------------- relatório e linha de comando


def test_report_has_one_row_per_cell_and_neutralizes_formulas(run, tmp_path):
    res = run(manifest([cell(["a.out"], mark="=1+1", method="M1"), cell(["a.out"], level="N2", method="M2")]),
              {**REF, "a.out": orca()})
    out = CR.write_report(res, tmp_path / "rel.csv")
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert [r["estado"] for r in rows] == [CR.ACCEPTED, CR.FLAGGED]
    assert rows[0]["marca"] == "'=1+1" and rows[0]["referencia"] == "refs/N1.xyz"
    assert rows[1]["marca"] == "" and "sem referência declarada" in rows[1]["motivo"]
    assert list(rows[0]) == list(CR.REPORT_COLUMNS)


def test_report_does_not_overwrite_an_input(run, tmp_path):
    res = run(manifest([cell(["a.out"])]), {**REF, "a.out": orca()})
    for target in ("manifesto.json", "a.out", "refs/N1.xyz"):
        with pytest.raises(CR.CellReferenceError, match="sobrescrever"):
            CR.write_report(res, tmp_path / target)


def test_cli_exit_codes_and_text(run, tmp_path, capsys):
    m = tmp_path / "manifesto.json"
    run(manifest([cell(["a.out"], mark="estável")]), {**REF, "a.out": orca()})
    assert cli.main(["conferir-celulas", str(m), "--saida", str(tmp_path / "rel.csv")]) == 0
    text = capsys.readouterr().out
    assert "ACEITA      S1 × N1 × M1" in text and "marca estável" in text and "1 aceita(s), 0 sinalizada(s)" in text

    run(manifest([cell(["a.out"], mark="estável")]), {**REF, "a.out": orca(shifted(1e-2))})
    assert cli.main(["conferir-celulas", str(m)]) == 1
    text = capsys.readouterr().out
    assert "SINALIZADA  S1 × N1 × M1 (sem marca): saída «a.out» discorda da referência" in text
    assert cli.main(["conferir-celulas", str(m), "--tol-A", "0.05"]) == 0

    m.write_text(json.dumps(manifest([cell(["a.out"])], tol=None)))
    assert cli.main(["conferir-celulas", str(m)]) == 2
    assert "Não há valor padrão" in capsys.readouterr().err


# --------------------------------------------------------------------------- rodada 2 (pareceres do PR #112)


def test_max_deviation_is_the_largest_not_the_last(run):
    # contra a referência: 0,3 / 0,5 / 0,2 tol (o maior no meio); entre cópias: 0,8 / 0,5 / 0,3 tol (o maior antes)
    row = only(run(manifest([cell(["a.out", "b.out", "c.out"])]),
                   {**REF, "a.out": orca(shifted(-0.3 * TOL)), "b.out": orca(shifted(0.5 * TOL)),
                    "c.out": orca(shifted(0.2 * TOL))}))
    assert row["estado"] == CR.ACCEPTED
    assert row["desvio_max_A"] == pytest.approx(0.5 * TOL, abs=1e-9)
    assert row["desvio_entre_copias_A"] == pytest.approx(0.8 * TOL, abs=1e-9)


@pytest.mark.parametrize("text", ["[" * 100000, '{"tol_A": ' + "1" * 5000 + "}", "{não é json"])
def test_malformed_json_is_an_invalid_manifest_exit_2(tmp_path, capsys, text):
    m = tmp_path / "manifesto.json"
    m.write_text(text)
    with pytest.raises(CR.CellReferenceError, match="JSON legível"):
        CR.check_cells(m)
    assert cli.main(["conferir-celulas", str(m)]) == 2
    assert "Traceback" not in capsys.readouterr().err


def test_repeated_key_is_refused(tmp_path):
    m = tmp_path / "manifesto.json"
    m.write_text('{"tol_A": 1e-4, "niveis": {"N1": {"referencia": "a.xyz"}, "N1": {"referencia": "b.xyz"}}, '
                 '"celulas": [{"sistema": "S1", "nivel": "N1", "metodo": "M1", "saidas": ["a.out"]}]}')
    with pytest.raises(CR.CellReferenceError, match="«N1» repetida"):
        CR.check_cells(m)


@pytest.mark.parametrize("other", [{}, {"marca": None}])
def test_mark_in_only_part_of_the_entries_is_flagged(run, other):
    entry = cell(["b.out"])
    entry.update(other)
    row = only(run(manifest([cell(["a.out"], mark="estável"), entry]), {**REF, "a.out": orca(), "b.out": orca()}))
    assert row["estado"] == CR.FLAGGED and row["marca"] is None
    assert "marca declarada em 1 de 2 entradas da célula" in row["motivo"]


def test_undeclared_level_without_general_tolerance_flags_the_cell(run, tmp_path, capsys):
    data = manifest([cell(["a.out"], mark="x", level="N2"), cell(["a.out"], method="M2")], tol=None)
    data["niveis"]["N1"]["tol_A"] = TOL
    res = run(data, {**REF, "a.out": orca()})
    flagged, accepted = res["rows"]
    assert flagged["estado"] == CR.FLAGGED and flagged["tolerancia_A"] is None
    assert flagged["motivo"] == "nível «N2» sem referência declarada"
    assert accepted["estado"] == CR.ACCEPTED
    assert cli.main(["conferir-celulas", str(tmp_path / "manifesto.json")]) == 1
    assert "tolerância —" in capsys.readouterr().out


def test_symlinked_manifest_and_report_are_refused(run, tmp_path):
    res = run(manifest([cell(["a.out"])]), {**REF, "a.out": orca()})
    (tmp_path / "atalho.json").symlink_to(tmp_path / "manifesto.json")
    with pytest.raises(CR.CellReferenceError, match="atalho"):
        CR.check_cells(tmp_path / "atalho.json")
    (tmp_path / "rel_real.csv").write_text("")
    (tmp_path / "rel.csv").symlink_to(tmp_path / "rel_real.csv")
    with pytest.raises(CR.CellReferenceError, match="atalho"):
        CR.write_report(res, tmp_path / "rel.csv")
    assert (tmp_path / "rel_real.csv").read_text() == ""


def test_cell_cap_and_non_printable_names_and_paths_are_refused(tmp_path, monkeypatch):
    m = tmp_path / "manifesto.json"
    monkeypatch.setattr(CR, "MAX_CELLS", 2)
    m.write_text(json.dumps(manifest([cell(["a.out"], method=f"M{k}") for k in range(3)])))
    with pytest.raises(CR.CellReferenceError, match="Mais de 2 células"):
        CR.check_cells(m)
    m.write_text(json.dumps(manifest([cell(["a.out"], system="S\x1b[31m1")])))
    with pytest.raises(CR.CellReferenceError, match="«sistema» precisa ser um texto"):
        CR.check_cells(m)
    m.write_text(json.dumps(manifest([cell(["o\x1b[31m.out"])])))
    with pytest.raises(CR.CellReferenceError, match="«saidas» precisa ser o caminho"):
        CR.check_cells(m)
