"""Pacote executado de volta por .zip (sprint leigo R1, item 4): extração segura e pasta certa (dados sintéticos)."""

from __future__ import annotations

import io
import stat
import zipfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from polycalc.files import UnsafeArchive, safe_extract_zip
from polycalc.pipeline import service as P
from polycalc.pipeline.schema import default_config
from polycalc.services.errors import ServiceError


def _zip(path: Path, items: dict[str, bytes], *, symlink: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in items.items():
            zf.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return path


def test_extracts_inside_the_folder(tmp_path):
    archive = _zip(tmp_path / "a.zip", {"pac/M_N1/01_xtb/xtb.out": b"ok", "pac/run.sh": b"#!/bin/bash\n"})
    assert safe_extract_zip(archive, tmp_path / "out", max_bytes=10_000, max_files=10) == 2
    assert (tmp_path / "out" / "pac" / "M_N1" / "01_xtb" / "xtb.out").read_bytes() == b"ok"


@pytest.mark.parametrize("name", ["../fora.txt", "pac/../../fora.txt", "/abs/fora.txt", "C:/fora.txt", "pac\\..\\..\\fora.txt"])
def test_refuses_paths_outside(tmp_path, name):
    archive = _zip(tmp_path / "a.zip", {name: b"x"})
    with pytest.raises(UnsafeArchive):
        safe_extract_zip(archive, tmp_path / "out", max_bytes=10_000, max_files=10)
    assert not (tmp_path / "fora.txt").exists()


def test_refuses_symlink_and_limits(tmp_path):
    with pytest.raises(UnsafeArchive):
        safe_extract_zip(_zip(tmp_path / "l.zip", {}, symlink="pac/link"), tmp_path / "o1", max_bytes=10_000, max_files=10)
    big = _zip(tmp_path / "b.zip", {"pac/grande.bin": b"0" * 50_000})       # comprime bem: conta o que foi escrito
    with pytest.raises(UnsafeArchive, match="descompactado"):
        safe_extract_zip(big, tmp_path / "o2", max_bytes=10_000, max_files=10)
    many = _zip(tmp_path / "m.zip", {f"pac/{i}.txt": b"x" for i in range(5)})
    with pytest.raises(UnsafeArchive, match="itens"):
        safe_extract_zip(many, tmp_path / "o3", max_bytes=10_000, max_files=3)


@pytest.fixture()
def fake_pipeline(tmp_path, monkeypatch):
    """Pipeline sintético com uma pasta de oligômero; import_results é trocado para devolver a pasta recebida."""
    @contextmanager
    def session():
        yield None

    monkeypatch.setattr(P, "get_pipeline", lambda s, uid: SimpleNamespace(
        molecule_dirs={"Poli_N1": "OLI-1"}, config=default_config(), package_dir=str(tmp_path / "home" / "pipelines" / uid)))
    seen: dict = {}
    monkeypatch.setattr(P, "import_results", lambda db, settings, uid, root: seen.setdefault("root", root) and {"imported": []})
    return SimpleNamespace(db=SimpleNamespace(session=session), settings=SimpleNamespace(home=tmp_path / "home"), seen=seen)


def test_zip_from_download_finds_the_package_folder(fake_pipeline, tmp_path):
    data = _zip(tmp_path / "r.zip", {"polycalc_PIPE-X/Poli_N1/01_xtb/xtb.out": b"ok",
                                        "polycalc_PIPE-X/Poli_N1/01_xtb/.polycalc_status": b"completed\n"}).read_bytes()
    P.import_results_zip(fake_pipeline.db, fake_pipeline.settings, "PIPE-X", io.BytesIO(data))
    root = fake_pipeline.seen["root"]
    assert root.name == "polycalc_PIPE-X" and (root / "Poli_N1").is_dir()
    assert not list(root.parents[1].glob("envio.zip"))                          # o .zip enviado não fica guardado


@pytest.mark.parametrize("package_dir", ["", "/"])
def test_zip_without_a_package_name_goes_to_a_folder_of_its_own(fake_pipeline, tmp_path, monkeypatch, package_dir):
    """Censor (#69, B4): sem nome de pacote (vazio ou raiz), a extração vai para <retorno>/conteudo, nunca para a
    própria pasta de retorno (onde fica o envio.zip)."""
    monkeypatch.setattr(P, "get_pipeline", lambda s, uid: SimpleNamespace(
        molecule_dirs={"Poli_N1": "OLI-1"}, config=default_config(), package_dir=package_dir))
    data = _zip(tmp_path / "s.zip", {"Poli_N1/01_xtb/xtb.out": b"ok",
                                     "Poli_N1/01_xtb/.polycalc_status": b"completed\n"}).read_bytes()
    P.import_results_zip(fake_pipeline.db, fake_pipeline.settings, "PIPE-X", io.BytesIO(data))
    root = fake_pipeline.seen["root"]
    assert root.name == "conteudo" and (root / "Poli_N1").is_dir()
    assert root.parent.parent == fake_pipeline.settings.home / "pipelines" / "retornos"


def test_zip_of_another_calculation_or_broken_is_refused(fake_pipeline, tmp_path):
    other = _zip(tmp_path / "o.zip", {"pac/Outro_N1/x.out": b"ok"}).read_bytes()
    with pytest.raises(ServiceError, match="não tem as pastas deste cálculo"):
        P.import_results_zip(fake_pipeline.db, fake_pipeline.settings, "PIPE-X", io.BytesIO(other))
    with pytest.raises(ServiceError, match="não é um .zip válido"):
        P.import_results_zip(fake_pipeline.db, fake_pipeline.settings, "PIPE-X", io.BytesIO(b"isto nao e zip"))
    assert not any((fake_pipeline.settings.home / "pipelines" / "retornos").iterdir())    # nada sobra das recusas


def test_zip_without_results_is_refused_and_status_kept(fake_pipeline, tmp_path):
    """O pacote que volta sem ter rodado (só a geometria inicial pronta) não vira "Concluído"."""
    data = _zip(tmp_path / "v.zip", {"pac/Poli_N1/00_ff/.polycalc_status": b"completed\n",
                                     "pac/Poli_N1/01_xtb/xtb.inp": b"x"}).read_bytes()
    with pytest.raises(ServiceError, match="ainda não tem resultados"):
        P.import_results_zip(fake_pipeline.db, fake_pipeline.settings, "PIPE-X", io.BytesIO(data))
    assert "root" not in fake_pipeline.seen
    assert not any((fake_pipeline.settings.home / "pipelines" / "retornos").iterdir())


def test_disk_errors_become_a_message_and_clean_up(fake_pipeline, tmp_path, monkeypatch):
    """Erro do sistema de arquivos (aqui: arquivo e pasta com o mesmo nome no .zip) vira mensagem e não deixa sobra."""
    conflict = tmp_path / "c.zip"
    with zipfile.ZipFile(conflict, "w") as zf:
        zf.writestr("pac/Poli_N1", b"arquivo")
        zf.writestr("pac/Poli_N1/01_xtb/xtb.out", b"ok")
    with pytest.raises(ServiceError, match="Nada foi importado"):
        P.import_results_zip(fake_pipeline.db, fake_pipeline.settings, "PIPE-X", io.BytesIO(conflict.read_bytes()))
    assert not any((fake_pipeline.settings.home / "pipelines" / "retornos").iterdir())


def test_route_receives_the_zip_as_a_file(settings, monkeypatch, tmp_path):
    """A tela envia o .zip por formulário (multipart); a rota repassa o arquivo e devolve o resultado da importação."""
    from fastapi.testclient import TestClient

    from polycalc.api import create_app
    from polycalc.db import Database
    from polycalc.runners import InlineRunner

    from .conftest import login

    got: dict = {}

    def fake(db, st, uid, upload):
        got["uid"], got["data"] = uid, upload.read()
        return {"imported": ["RUN-1"]}

    monkeypatch.setattr(P, "import_results_zip", fake)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        r = c.post("/api/pipeline/PIPE-X/import-zip", files={"file": ("resultado.zip", b"PK-sintetico", "application/zip")})
    assert r.status_code == 200, r.text
    assert r.json() == {"imported": ["RUN-1"]} and got == {"uid": "PIPE-X", "data": b"PK-sintetico"}
