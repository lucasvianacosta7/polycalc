"""R7 (M7): o λmax tem duas leituras. O resumo e a Convergência com N usam a transição mais forte entre todos os
estados; as colunas ``*_in_window`` dos descritores e do CSV usam só a janela de parsers/spectra.py. Nenhuma definição
nem nome de coluna muda: a faixa fica escrita no dicionário do XLSX, na aba "sobre", na aba Espectros e em Dados."""

from __future__ import annotations

import json
from pathlib import Path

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
            xlsx, csv, sobre_json = ds.files["xlsx"], ds.files["csv"], ds.files["sobre"]
    assert built["report"].get("window_note", False) == any(c.endswith("_in_window") for c in data.columns)
    sobre = pd.read_excel(xlsx, sheet_name="sobre")
    # Nexus (M7, opção a): o arquivo irmão <nome>.sobre.json traz as mesmas linhas da aba "sobre", na mesma ordem.
    assert Path(sobre_json) == Path(csv).with_suffix(".sobre.json")
    assert json.loads(Path(sobre_json).read_text(encoding="utf-8")) == sobre.astype(str).to_dict(orient="records")
    return sobre, pd.read_csv(csv)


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
    assert f"usam só os estados entre {LO} e {HI} nm. O λmax do resumo (aba Resultados) usa todos os estados" in data
    # Venustas (#61 r1): "na janela", "descritores" e "do CSV" confundiam; o CSV do resumo usa todos os estados
    assert "“na janela” dos descritores e do CSV" not in spectra and "O λmax do resumo (também no CSV baixado dele)" in spectra


def test_every_spectrum_column_in_the_dictionary_has_a_description():
    """Venustas (#61 r1): toda coluna de resumo de espectro terminada em _in_window diz a faixa, também as duas que não
    estão no registro dos módulos; o número do 1º estado permitido diz o limiar."""
    from polycalc.parsers.spectra import SUMMARY_UNITS

    for module in ("stda", "tddft"):
        for key in [k for k in SUMMARY_UNITS if k.endswith("_in_window")]:
            label = D._output_label(module, key)
            assert label and f"{LO}–{HI} nm" in label, (module, key)
        assert D._output_label(module, "first_allowed_state") == "Número do estado da 1ª transição com f ≥ 0,01"
    assert D._output_label("stda", "n_states_in_window") == f"Número de estados na janela {LO}–{HI} nm"
    assert D._output_label("xtb", "first_allowed_state") is None, "só nos módulos de espectro"
    assert f"{LO}–{HI} nm" in D._output_label("stda", "coluna_futura_in_window"), "coluna nova na janela também diz a faixa"


def test_dictionary_describes_every_window_column_with_the_range(tmp_path):
    """Exportação real (sem trocar build_dataset): toda coluna *_in_window do dicionário diz a faixa. Estados fictícios."""
    from polycalc.config import load_settings
    from polycalc.db.migrate import ensure_schema
    from polycalc.parsers.common import ParseResult
    from polycalc.parsers.spectra import SUMMARY_UNITS, summarize_states
    from polycalc.services import calculations as C
    from polycalc.services import structures as S

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    states = [{"state": 1, "energy_eV": 6.0, "wavelength_nm": 206.6, "oscillator_strength": 0.9},
              {"state": 2, "energy_eV": 3.0, "wavelength_nm": 413.3, "oscillator_strength": 0.1}]
    with db.session() as s:
        proj = S.create_project(s, {"name": "Sintético", "code": "SI1"})
        mon = S.create_monomer(s, proj, name="Exemplo", smiles="[*:1]c1ccc([*:2])s1", variant="full")
        olig = S.generate_oligomers(s, mon.templates[0], [1])[0]
        pr = ParseResult(module="stda")
        for key, value in summarize_states(states).items():
            pr.add(key, value, SUMMARY_UNITS[key])
        C.store_parse_result(s, settings, olig, pr, file_roles={}, parameters={}, software={"name": "stda", "version": "0"},
                             source_dir=None, copy_files=False, job_uid=None, mode="imported")
        ds = D.export_dataset(s, settings, proj.uid, "t", {"mode": "oligomer", "modules": [{"module": "stda"}]})
        xlsx = ds.files["xlsx"]
    cols = pd.read_excel(xlsx, sheet_name="colunas")
    assert list(cols.columns)[:7] == ["column", "kind", "module", "key", "unit", "n_units", "conformer_scope"]
    window = cols[cols["column"].str.endswith("_in_window")]
    assert len(window) == 5 and all(f"{LO}–{HI} nm" in str(d) for d in window["description"])
    assert set(window["description"]) >= {f"Número de estados na janela {LO}–{HI} nm",
                                          f"Número do estado da transição mais intensa na janela {LO}–{HI} nm"}


def test_data_note_only_when_the_study_has_a_spectrum():
    """Venustas (#61 r1) e Censor (O1): a nota do λmax em Dados aparecia em qualquer estudo, até sem cálculo."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    import pytest

    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    root = Path(__file__).resolve().parent
    out = subprocess.run([node, str(root / "js" / "ux2_nav.mjs"), str(root.parent / "src" / "polycalc" / "web")],
                         capture_output=True, text=True, check=True, timeout=120)
    result = json.loads(out.stdout)
    assert result["dataNote"] == {"sem": False, "com": True}
    # Nexus (M7, opção c): ao lado de "CSV · XLSX", o aviso, só quando o XLSX daquele dataset levou a faixa.
    assert result["xlsxNote"] == {"sem": False, "com": True, "antigo": False, "semRelatorio": False, "semConfig": True,
                                  "configVazia": False}
    assert set(result["xlsxRow"].values()) == {True}, "Censor (#61 r3): a lista não quebra sem config ou sem relatório"
    # Nexus (M7, opção a): link "Sobre (JSON)" só quando o dataset tem o arquivo; os antigos não têm.
    assert result["sobreLink"] == {"com": "/api/datasets/DS-SINT1/download/sobre", "antigo": None, "semArquivos": None}


def test_sobre_json_is_served_next_to_csv_and_xlsx(settings, monkeypatch):
    """Nexus (M7, opção a): a rota de download entrega o .sobre.json como JSON; dataset antigo, sem ele, dá 404."""
    from polycalc.db.models import Dataset

    from .conftest import login

    data = pd.DataFrame({"name": ["P"], "stda_strongest_wavelength_nm_in_window": [400.0]})
    built = {"data": data, "columns": pd.DataFrame([{"column": c, "description": "x"} for c in data.columns]),
             "provenance": pd.DataFrame([{"run_uid": "RUN-1"}]), "audit": pd.DataFrame(),
             "report": {"warnings": [], "cleaning": {}}}
    monkeypatch.setattr(D, "build_dataset", lambda s, uid, config: built)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"}, watch_interval=0)
    with TestClient(app) as client:
        login(client)
        with app.state.db.session() as s:
            project = create_project(s, {"name": "Estudo sintético"})
            s.flush()
            ds = D.export_dataset(s, settings, project.uid, "t", {})
            uid, listed = ds.uid, D.dataset_dict(ds)["files"]
            old = Dataset(project_id=project.id, name="antigo", config={}, files={k: ds.files[k] for k in ("csv", "xlsx")})
            s.add(old)
            s.flush()
            old_uid = old.uid
        assert listed["sobre"].endswith(".sobre.json") and "/" not in listed["sobre"]
        r = client.get(f"/api/datasets/{uid}/download/sobre")
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
        rows = {row["campo"]: row["valor"] for row in r.json()}
        assert rows["dataset_uid"] == uid and rows["lambda_max"] == D.window_note()
        assert client.get(f"/api/datasets/{uid}/download/csv").headers["content-type"].startswith("text/csv")
        assert client.get(f"/api/datasets/{old_uid}/download/sobre").status_code == 404
        assert client.get(f"/api/datasets/{old_uid}/download/xlsx").status_code == 200


def test_failed_export_leaves_no_sobre_json(settings, monkeypatch):
    """Escrita atômica (NFR-CONF-3): se o XLSX falha, nenhum dos três arquivos (nem *.tmp) fica na pasta."""
    import pytest

    from polycalc.services.errors import ServiceError

    data = pd.DataFrame({"name": ["P"]})
    built = {"data": data, "columns": pd.DataFrame([{"column": "name", "description": "x"}]),
             "provenance": pd.DataFrame([{"run_uid": "RUN-1"}]), "audit": pd.DataFrame(),
             "report": {"warnings": [], "cleaning": {}}}
    monkeypatch.setattr(D, "build_dataset", lambda s, uid, config: built)

    def broken(*args, **kwargs):
        raise OSError("disco cheio (simulado)")

    monkeypatch.setattr(D.pd, "ExcelWriter", broken)
    db = Database(settings.db_url)
    from polycalc.db.migrate import ensure_schema

    ensure_schema(settings, db.engine)
    with db.session() as s:
        project = create_project(s, {"name": "Estudo sintético"})
        s.flush()
        with pytest.raises(ServiceError):
            D.export_dataset(s, settings, project.uid, "t", {})
    assert [p for p in settings.exports_dir.rglob("*") if p.is_file()] == []
