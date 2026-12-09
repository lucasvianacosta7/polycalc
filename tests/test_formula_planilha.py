"""Planilhas exportadas não abrem texto como fórmula (injeção de fórmula em CSV/XLSX).

Nome, máquina, motivo ou comando vindo de fora que começa com = + - @, tabulação ou retorno ganha o prefixo '
no CSV; no XLSX a célula fica como texto, com o valor exato. Números (inclusive negativos) não mudam.

Só dados sintéticos: nomes e valores inventados.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pandas as pd
import pytest

from polycalc.chem.validation import validate_csv, write_report
from polycalc.files import spreadsheet_frame, spreadsheet_rows, spreadsheet_text
from polycalc.pipeline import inputs, service
from polycalc.pipeline.schema import default_config
from polycalc.services import estagio7

HOSTILE = '=HYPERLINK("http://exemplo.invalid","x")'


@pytest.mark.parametrize("value", ["-1.5", "+2", "1e-3", "-4E+2", ".5", "-.5", "-1,5", "abc", "", "a=b", 3, -2.5, None])
def test_numbers_and_plain_text_pass_unchanged(value):
    assert spreadsheet_text(value) == value


# "-\u0661\u0662": algarismos não latinos não contam como número, como no JS
@pytest.mark.parametrize("value", [HOSTILE, "+1+cmd", "-2+3", "@SOMA(A1)", "\tx", "\rx", "-", "-x", "=1",
                                   "-\u0661\u0662"])
def test_text_that_would_be_a_formula_gets_a_quote(value):
    assert spreadsheet_text(value) == "'" + value


def test_rows_and_frame_neutralize_keys_names_and_text_cells_only():
    # as chaves ficam iguais (o DictWriter confere com o fieldnames); o cabeçalho é protegido à parte
    assert spreadsheet_rows([{"=k": "@v", "n": -1.0, "t": "-1"}]) == [{"=k": "'@v", "n": -1.0, "t": "-1"}]
    frame = pd.DataFrame({"nome": [HOSTILE, "ok", None], "x": [-1.5, 2.0, None], "=c": [1, 2, 3],
                          "cat": pd.Categorical(["+a", "b", "b"])})
    out = spreadsheet_frame(frame)
    assert list(out.columns) == ["nome", "x", "'=c", "cat"]
    assert out["nome"].tolist()[:2] == ["'" + HOSTILE, "ok"] and pd.isna(out["nome"].iloc[2])
    assert out["cat"].tolist() == ["'+a", "b", "b"]
    assert out["x"].dtype == frame["x"].dtype and out["x"].tolist()[:2] == [-1.5, 2.0]
    assert frame["nome"].iloc[0] == HOSTILE  # o original não muda


def _export(tmp_path: Path, name: str):
    pytest.importorskip("rdkit")
    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.parsers.common import ParseResult
    from polycalc.services import calculations as C
    from polycalc.services import datasets as D
    from polycalc.services import structures as S

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        proj = S.create_project(s, {"name": "Formula", "code": "FX1"})
        mon = S.create_monomer(s, proj, name=name, smiles="[*:1]c1ccc([*:2])s1", variant="full")
        for olig in S.generate_oligomers(s, mon.templates[0], [1, 2]):
            pr = ParseResult(module="xtb")
            pr.add("hl_gap_eV", -0.5 * olig.n_units, "eV")  # negativo de propósito: número não ganha prefixo
            C.store_parse_result(s, settings, olig, pr, file_roles={}, parameters={},
                                 software={"name": "xtb", "version": "6.6.1"}, source_dir=None, copy_files=False,
                                 job_uid=None, mode="imported")
        ds = D.export_dataset(s, settings, proj.uid, "teste", {"mode": "oligomer", "modules": [{"module": "xtb"}]})
        return dict(ds.files)


def test_dataset_export_csv_and_xlsx_do_not_open_a_name_as_formula(tmp_path: Path):
    files = _export(tmp_path, HOSTILE)
    text = Path(files["csv"]).read_text(encoding="utf-8-sig")
    assert "'" + HOSTILE.replace('"', '""') in text
    rows = list(csv.DictReader(text.splitlines()))
    assert sorted(float(r["xtb_hl_gap_eV"]) for r in rows) == [-1.0, -0.5]
    assert not any(v.startswith(("=", "+", "@")) for r in rows for v in r.values())

    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.load_workbook(files["xlsx"])
    cells = [c for sheet in book.worksheets for row in sheet.iter_rows() for c in row]
    assert not [c.coordinate for c in cells if c.data_type == "f"]
    assert HOSTILE in [c.value for row in book["dataset"].iter_rows() for c in row]  # no XLSX, o valor exato


def test_calc_manifest_does_not_open_a_host_as_formula(tmp_path: Path):
    stage = tmp_path / "A_N1" / inputs.STAGE_DIRS["xtb"]
    stage.mkdir(parents=True)
    (stage / ".polycalc_host").write_text(HOSTILE + "\n")
    (stage / ".polycalc_os").write_text("@SistemaFicticio\n")
    path = service.write_calc_manifest(tmp_path, default_config(), {"A_N1": "x"})
    row = next(r for r in csv.DictReader(path.open(encoding="utf-8")) if r["etapa"] == "xtb")
    assert row["maquina"] == "'" + HOSTILE and row["sistema_operacional"] == "'@SistemaFicticio"


def test_stage0_report_and_stage7_tables_do_not_open_names_as_formula(tmp_path: Path):
    pytest.importorskip("rdkit")
    src = tmp_path / "smiles.csv"
    with open(src, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["mol_name", "smiles_F*"])
        w.writerow(["+Exemplo", "[*:1]c1ccc([*:2])s1"])
    out = write_report(validate_csv(src), tmp_path / "rel.csv")
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("# PolyCalc estágio 0")
    assert next(csv.DictReader(lines[1:]))["name"] == "'+Exemplo"

    path = estagio7.write_csv([{"estudo": "@fic", "lambda_nm": -1.5}], tmp_path / "e7.csv")
    assert path.read_text(encoding="utf-8").splitlines() == ["estudo,lambda_nm", "'@fic,-1.5"]
    path = estagio7.write_csv([{"=k": "+v", "n": 1}], tmp_path / "e7b.csv")  # coluna com nome hostil não quebra
    assert path.read_text(encoding="utf-8").splitlines() == ["'=k,n", "'+v,1"]


def test_stage0_report_first_line_is_one_cell_with_the_file_name_only(tmp_path: Path):
    pytest.importorskip("rdkit")
    src = tmp_path / "pasta_do_usuario" / "dados,=1+1.csv"
    src.parent.mkdir()
    src.write_text("mol_name,smiles_F*\nA,[*:1]c1ccc([*:2])s1\n", encoding="utf-8")
    out = write_report(validate_csv(src), tmp_path / "rel.csv")
    text = out.read_text(encoding="utf-8")
    first = next(csv.reader(text.splitlines()))
    assert len(first) == 1 and first[0].startswith("# PolyCalc estágio 0 — dados,=1+1.csv — sha256 ")
    assert "pasta_do_usuario" not in text and str(tmp_path) not in text
