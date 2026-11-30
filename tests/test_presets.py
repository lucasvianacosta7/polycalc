"""Pacote de padrões de um laboratório, fora do repositório git.

O ponto central: com o arquivo ``presets.json`` instalado em ``<home>/presets/`` (ou apontado por
``POLYCALC_PRESETS_FILE``), os valores científicos são IDÊNTICOS ao snapshot ``POLYCALC_PRESETS_GOLDEN``
(gerado da versão de origem dos padrões); sem ele, nada do laboratório aparece.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from polycalc import presets
from polycalc.pipeline import schema

from .conftest import HAS_LAB_PRESETS, PRESETS_FILE, PRESETS_GOLDEN

ROOT = Path(__file__).resolve().parents[1]

# Padrões e snapshot ficam FORA do git (POLYCALC_PRESETS_FILE / POLYCALC_PRESETS_GOLDEN); sem eles o módulo é pulado.
pytestmark = pytest.mark.skipif(not (HAS_LAB_PRESETS and PRESETS_GOLDEN and PRESETS_GOLDEN.is_file()),
                                reason="padrões do laboratório fora do git: defina POLYCALC_PRESETS_FILE")
GOLDEN = json.loads(PRESETS_GOLDEN.read_text(encoding="utf-8")) if pytestmark.args[0] is False else {}
REPO_PRESETS = PRESETS_FILE
_DOC = json.loads(REPO_PRESETS.read_text(encoding="utf-8")) if REPO_PRESETS and REPO_PRESETS.is_file() else {}
# Marcadores do laboratório: os textos de proveniência e o nome que o próprio pacote traz (nada fica escrito aqui).
LAB_MARKERS = tuple(sorted({f["source"] for f in _DOC.get("params", {}).values() if f.get("source")}
                           | {_DOC.get("name") or "", (_DOC.get("functionals") or {}).get("group") or ""} - {""}))


def _json(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


@pytest.fixture(autouse=True)
def _restore_repo_presets():
    yield
    presets.apply(json.loads(REPO_PRESETS.read_text(encoding="utf-8")))


def _current() -> dict:
    return {"DEFAULT_BASIS": schema.DEFAULT_BASIS, "STAGES": _json(schema.STAGES), "FUNCTIONALS": _json(schema.FUNCTIONALS),
            "schema": _json(schema.schema()), "default_config": _json(schema.default_config())}


def test_neutral_defaults_carry_no_lab_content():
    presets.reset()
    dump = json.dumps(_current(), ensure_ascii=False)
    found = [m for m in LAB_MARKERS if m in dump]
    assert not found, f"padrões neutros com conteúdo do laboratório: {found}"
    assert schema.DEFAULT_BASIS is None
    lab_group = (_DOC.get("functionals") or {}).get("group")
    assert lab_group and all(o.get("group") != lab_group for o in schema.FUNCTIONALS)


def test_neutral_source_files_carry_no_lab_content():
    for rel in ("src/polycalc/pipeline/schema.py", "src/polycalc/pipeline/catalogs/orca-6.1.json"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not [m for m in LAB_MARKERS if m in text], rel
    assert "recommended" not in json.loads((ROOT / "src/polycalc/pipeline/catalogs/orca-6.1.json").read_text())


def test_repo_presets_reproduce_golden_values_identically():
    presets.reset()
    presets.apply(json.loads(REPO_PRESETS.read_text(encoding="utf-8")))
    current = _current()
    for key in ("DEFAULT_BASIS", "STAGES", "FUNCTIONALS", "schema", "default_config"):
        assert current[key] == _json(GOLDEN[key]), key


def test_presets_change_validation_like_before():
    presets.reset()
    _, errors, _ = schema.validate_config({"stages": {}})
    assert any("funcional" in e for e in errors)  # neutro: funcional é obrigatório
    presets.apply(json.loads(REPO_PRESETS.read_text(encoding="utf-8")))
    cfg, errors, _ = schema.validate_config({"stages": {}})
    assert not errors and cfg["stages"]["dft"]["params"]["functional"] == _json(GOLDEN["default_config"])["stages"]["dft"]["params"]["functional"]


def test_valid_package_in_home_is_applied_and_identical(tmp_path):
    home = tmp_path / "home"
    (home / "presets").mkdir(parents=True)
    (home / "presets" / presets.FILENAME).write_bytes(REPO_PRESETS.read_bytes())
    presets.reset()
    st = presets.load(home)
    assert st["active"] and st["origin"] == "home" and st["name"] == _DOC["name"]
    assert _current()["STAGES"] == _json(GOLDEN["STAGES"])


def test_malformed_package_in_home_is_refused_and_neutral_is_used(tmp_path):
    home = tmp_path / "home"
    (home / "presets").mkdir(parents=True)
    (home / "presets" / presets.FILENAME).write_text("{json invalido", encoding="utf-8")
    st = presets.load(home, repo_root=ROOT)
    assert not st["active"] and "JSON válido" in st["message"]
    assert schema.DEFAULT_BASIS is None  # falha fechada: não cai para arquivo de desenvolvimento


def test_unknown_parameter_invalidates_the_whole_package():
    doc = json.loads(REPO_PRESETS.read_text(encoding="utf-8"))
    doc["params"]["dft.nao_existe"] = {"default": 1}
    with pytest.raises(presets.PresetsError):
        presets.apply(doc)
    doc = json.loads(REPO_PRESETS.read_text(encoding="utf-8"))
    doc["params"]["dft.nprocs"]["show_if"] = {}
    with pytest.raises(presets.PresetsError):
        presets.apply(doc)


def test_install_validates_before_copying_and_sets_restrictive_permissions(tmp_path):
    src = tmp_path / "entrega" / presets.FILENAME
    src.parent.mkdir()
    src.write_text('{"format": "errado"}', encoding="utf-8")
    home = tmp_path / "home"
    with pytest.raises(presets.PresetsError):
        presets.install(src, home)
    assert not (home / "presets" / presets.FILENAME).exists()

    src.write_bytes(REPO_PRESETS.read_bytes())
    out = presets.install(src, home)
    dest = home / "presets" / presets.FILENAME
    assert out["name"] == _DOC["name"] and dest.read_bytes() == src.read_bytes()
    if os.name != "nt":
        assert stat.S_IMODE(dest.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(dest.stat().st_mode) == 0o600


def test_cli_presets_install_refuses_invalid_and_reports_status(tmp_path, monkeypatch, capsys):
    from polycalc import cli

    monkeypatch.setenv("POLYCALC_HOME", str(tmp_path / "home"))
    src = tmp_path / presets.FILENAME
    src.write_text('{"format": "invalido"}', encoding="utf-8")
    assert cli.main(["presets", "install", str(src)]) == 1
    assert "Recusado" in capsys.readouterr().err
    assert not (tmp_path / "home" / "presets" / presets.FILENAME).exists()
    assert cli.main(["presets", "status"]) == 0


def test_install_writes_exactly_the_validated_bytes(tmp_path, monkeypatch):
    """revisão de segurança B1: o arquivo de origem trocado depois da validação não chega ao destino."""
    src = tmp_path / "entrega" / presets.FILENAME
    src.parent.mkdir()
    data = REPO_PRESETS.read_bytes()
    src.write_bytes(data)
    real_validate = presets.validate

    def validate_then_swap(doc):
        real_validate(doc)
        src.write_bytes(data + b"\n ")  # troca depois de lido

    monkeypatch.setattr(presets, "validate", validate_then_swap)
    presets.install(src, tmp_path / "home")
    assert (tmp_path / "home" / "presets" / presets.FILENAME).read_bytes() == data


@pytest.mark.parametrize("value", ["a b", "x\n#SBATCH --account=outra", "$(rm)", "a" * 65, ["lista"]])
def test_option_values_from_package_are_restricted(value):
    """revisão de segurança B4: valor de opção do pacote segue as regras de um valor de diretiva do escalonador."""
    doc = json.loads(REPO_PRESETS.read_text(encoding="utf-8"))
    doc["params"]["xtb.vipea_method"]["options"][0]["value"] = value
    with pytest.raises(presets.PresetsError):
        presets.apply(doc)
