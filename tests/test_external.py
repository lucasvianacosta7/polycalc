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


def test_refusals_only_of_this_study(tmp_path):
    """Recusa de outro estudo não aparece; a sub-aba recebe as recusas do estudo mesmo sem nenhuma linha válida."""
    _write(tmp_path, "\n".join(["EST-A,Poli,,x,M,IP,1.0,eV,f.csv,,", "EST-B,Outro,,x,M,IP,1.0,eV,f.csv,,"]) + "\n")
    out = external.for_project(tmp_path, SimpleNamespace(code="EST-A", uid="PRJ-1"))
    assert out["rows"] == [] and len(out["errors"]) == 1 and out["errors"][0].startswith("linha 2")
    (tmp_path / external.FILE_NAME).write_text("estudo,valor\nA,1\n", encoding="utf-8")
    assert "faltam as colunas" in external.for_project(tmp_path, SimpleNamespace(code="Z", uid="Y"))["errors"][0]


def test_missing_columns(tmp_path):
    (tmp_path / external.FILE_NAME).write_text("estudo,valor\nA,1\n", encoding="utf-8")
    rows, errors = external.read(tmp_path)
    assert rows == [] and "faltam as colunas" in errors[0]


CURVE_HEADER = "estudo,polimero,curva,comprimento_nm,intensidade,fonte,sha256,nota\n"


def test_curves_grouped_sorted_and_filtered(tmp_path):
    (tmp_path / external.CURVES_FILE).write_text(CURVE_HEADER + "\n".join([
        f"EST-A,Poli,Solução,410,0.5,c.csv,{SHA},",
        f"EST-A,Poli,Solução,400,\"0,2\",c.csv,{SHA},",
        "EST-A,Poli,Filme,400,0.1,c.csv,,ilustrativo",
        "EST-A,Poli,Filme,x,0.1,c.csv,,",
        "EST-B,Outro,Solução,400,1,c.csv,,",
    ]) + "\n", encoding="utf-8")
    out = external.curves_for_project(tmp_path, SimpleNamespace(code="EST-A", uid="PRJ-1"))
    assert [c["label"] for c in out["curves"]] == ["Filme", "Solução"]
    sol = out["curves"][1]
    assert sol["wavelength_nm"] == [400.0, 410.0] and sol["intensity"] == [0.2, 0.5] and sol["sha256"] == SHA
    assert out["curves"][0]["note"] == "ilustrativo" and len(out["errors"]) == 1


def test_curves_without_file(tmp_path):
    assert external.curves_for_project(tmp_path, SimpleNamespace(code="A", uid="B")) == {"curves": [], "errors": []}


def test_broken_csv_is_a_refusal_not_a_crash(tmp_path):
    """Campo acima do limite do módulo csv: a leitura para com aviso (antes a rota respondia 500)."""
    big = "x" * 200_000
    _write(tmp_path, f"EST-A,Poli,,1,M,IP,1.0,eV,f.csv,,{big}\n")
    out = external.for_project(tmp_path, SimpleNamespace(code="EST-A", uid="PRJ-1"))
    assert out["rows"] == [] and any("não deu para ler" in e for e in out["errors"])
    (tmp_path / external.CURVES_FILE).write_text(CURVE_HEADER + f"EST-A,Poli,Filme,400,1,c.csv,,{big}\n", encoding="utf-8")
    assert any("não deu para ler" in e for e in external.curves_for_project(tmp_path, SimpleNamespace(code="EST-A", uid="P"))["errors"])
