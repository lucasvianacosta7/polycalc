"""R7 (M7): o λmax tem duas leituras. O resumo e a Convergência com N usam a transição mais forte entre todos os
estados; as colunas ``*_in_window`` dos descritores e do CSV usam só a janela de parsers/spectra.py. Nenhuma definição
nem nome de coluna muda: a faixa fica escrita no dicionário do XLSX, na aba "sobre", na aba Espectros e em Dados."""

from __future__ import annotations

import pandas as pd
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.db import Database
from polycalc.modules import MODULES
from polycalc.parsers.spectra import DEFAULT_SETTINGS
from polycalc.runners import InlineRunner
from polycalc.services import datasets as D
from polycalc.services.structures import create_project

LO, HI = int(DEFAULT_SETTINGS.wavelength_min_nm), int(DEFAULT_SETTINGS.wavelength_max_nm)


def test_window_note_and_column_descriptions_follow_the_descriptor_window():
    note = D.window_note()
    assert f"entre {LO} e {HI} nm" in note and "todos os estados" in note
    for module in ("stda", "tddft"):
        label = D._output_label(module, "strongest_wavelength_nm_in_window")
        assert label and f"{LO}–{HI} nm" in label
    assert D._output_label("stda", "nao_existe") is None and D._output_label("nao_existe", "x") is None
    assert {o.key for o in MODULES["stda"].outputs} >= {"strongest_wavelength_nm_in_window", "first_allowed_wavelength_nm"}


def _export(settings, monkeypatch, data: pd.DataFrame):
    built = {"data": data, "columns": pd.DataFrame([{"column": c, "description": "x"} for c in data.columns]),
             "provenance": pd.DataFrame([{"run_uid": "RUN-1"}]), "audit": pd.DataFrame(),
             "report": {"warnings": [], "cleaning": {}}}
    monkeypatch.setattr(D, "build_dataset", lambda s, uid, config: built)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"}, watch_interval=0)
    with TestClient(app):
        with app.state.db.session() as s:
            project = create_project(s, {"name": "Estudo sintético"})
            s.flush()
            ds = D.export_dataset(s, settings, project.uid, "t", {})
            xlsx, csv = ds.files["xlsx"], ds.files["csv"]
    return pd.read_excel(xlsx, sheet_name="sobre"), pd.read_csv(csv)


def test_export_writes_the_window_note_only_when_there_are_window_columns(settings, monkeypatch):
    sobre, csv = _export(settings, monkeypatch, pd.DataFrame({"name": ["P"], "stda_strongest_wavelength_nm_in_window": [400.0]}))
    rows = dict(zip(sobre["campo"], sobre["valor"]))
    assert rows["lambda_max"] == D.window_note()
    assert list(csv.columns) == ["name", "stda_strongest_wavelength_nm_in_window"], "o CSV não muda de colunas"
    sobre, _ = _export(settings, monkeypatch, pd.DataFrame({"name": ["P"], "xtb_HOMO_eV": [-5.0]}))
    assert "lambda_max" not in set(sobre["campo"])


def test_screens_say_which_lambda_max_each_place_uses():
    from pathlib import Path

    assets = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web" / "assets"
    spectra = (assets / "analysis.js").read_text(encoding="utf-8")
    data = (assets / "app.js").read_text(encoding="utf-8")
    assert "Descritores e CSV usam a janela de 250–1200 nm." not in spectra   # dizia a faixa sem dizer que difere
    assert f"usam só {LO}–{HI} nm e podem dar outro número" in spectra
    assert f"usam só os estados entre {LO} e {HI} nm. O λmax do resumo usa todos os estados" in data
