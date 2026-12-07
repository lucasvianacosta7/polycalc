"""Grandezas calculadas fora do PolyCalc: leitura e validação do CSV local (dados sintéticos)."""

from __future__ import annotations

from types import SimpleNamespace

from polycalc.services import external

HEADER = "estudo,polimero,variante,n,metodo,grandeza,valor,unidade,fonte,sha256,nota\n"
SHA = "a" * 64


def _write(tmp_path, body: str) -> None:
    (tmp_path / external.FILE_NAME).write_text(HEADER + body, encoding="utf-8")


def test_no_file_means_no_rows(tmp_path):
    assert external.read(tmp_path) == ([], [])
    assert external.read(None) == ([], [])


def test_valid_rows_are_filtered_by_study_and_sorted(tmp_path):
    _write(tmp_path, "\n".join([
        f"EST-A,Poli,truncated,2,Metodo X,IP,\"7,5\",eV,res/a.csv,{SHA},",
        f"EST-A,Poli,truncated,1,Metodo X,IP,8.0,eV,res/a.csv,{SHA},nota",
        "EST-B,Outro,,1,Metodo Y,EA,-1.0,eV,res/b.csv,,",
    ]) + "\n")
    project = SimpleNamespace(code="EST-A", uid="PRJ-1")
    out = external.for_project(tmp_path, project)
    assert out["errors"] == []
    assert [(r["n_units"], r["value"]) for r in out["rows"]] == [(1, 8.0), (2, 7.5)]
    assert out["rows"][0]["note"] == "nota" and out["rows"][1]["sha256"] == SHA


def test_bad_rows_are_reported_not_shown(tmp_path):
    _write(tmp_path, "\n".join([
        "EST-A,Poli,,x,M,IP,1.0,eV,f.csv,,",
        "EST-A,Poli,,1,M,IP,nan,eV,f.csv,,",
        "EST-A,Poli,,1,M,IP,1.0,eV,f.csv,123,",
        "EST-A,Poli,,1,M,IP,1.0,eV,,,",
    ]) + "\n")
    rows, errors = external.read(tmp_path)
    assert rows == []
    assert len(errors) == 4 and errors[0].startswith("linha 2")


def test_missing_columns(tmp_path):
    (tmp_path / external.FILE_NAME).write_text("estudo,valor\nA,1\n", encoding="utf-8")
    rows, errors = external.read(tmp_path)
    assert rows == [] and "faltam as colunas" in errors[0]
