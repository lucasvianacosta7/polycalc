"""Modo pacote: diagnóstico, "Tentar de novo" e liberação leem a pasta do pacote que voltou (pedido do Nexus, 20h35).

O pacote roda fora do PolyCalc e volta em .zip, de outra pasta ou na própria pasta original. A última pasta importada
fica guardada (``pipeline_runs.returned_dir``) e só vale se o caminho é absoluto e resolvido, ainda é pasta e nenhum
link dentro dela leva para fora; senão vale a pasta original e a tela avisa. Banco antigo ganha a coluna vazia.

Moléculas, frequências e motivos são fictícios; nenhum programa de química roda.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import zipfile
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from polycalc.db import Database, PipelineRun
from polycalc.db.migrate import SCRIPT_LOCATION, ensure_schema, head_revision
from polycalc.pipeline import diagnose as D
from polycalc.pipeline import gates, inputs, service

from . import test_watcher
from .conftest import make_symlink
from .test_portao_freq import _gate_file
from .test_watcher import remote_pipeline

world = test_watcher.world  # fixture do cluster falso

REASON = "Protocolo fictício: imaginária pequena mantida depois de uma tentativa de reotimização."
SOURCES = {"original": "package", "folder": "folder", "zip": "zip"}


def _package(world) -> tuple[str, Path, str]:
    _, uid = remote_pipeline(world)
    with world["db"].session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        pipe.mode = "package"
        root, mol = Path(pipe.package_dir), next(iter(pipe.molecule_dirs))
    return uid, root, mol


def _ran(root: Path, mol: str, case: str) -> None:
    """O run.sh rodou "lá fora": o xTB falhou reprovado no portão (``reject``) ou sem o arquivo de resultado."""
    stage = root / mol / inputs.STAGE_DIRS["xtb"]
    stage.mkdir(parents=True, exist_ok=True)
    (stage / ".polycalc_status").write_text("failed\n")
    if case == "reject":
        _gate_file(stage, "reject", "hess/g98.out", values="-45.1234")
        (stage / "polycalc_freq.log").write_text("POLYCALC_FREQ_REJECT: 1 modo(s) imaginário(s) além de 5 cm-1 (-45.1234)\n")
    else:
        (stage / inputs.NO_RESULT_LOG).write_text("POLYCALC_NO_RESULT: o job terminou sem o arquivo de resultado.\n")
    (root / ".polycalc_status").write_text("completed\n")


def _bring_back(world, uid: str, root: Path, mol: str, source: str, case: str, tmp_path: Path) -> Path:
    """Importa o pacote rodado e devolve a pasta que voltou (a original fica intocada nos outros casos)."""
    db, settings = world["db"], world["settings"]
    if source == "original":
        _ran(root, mol, case)
        service.import_results(db, settings, uid, root, announce=False)
        return root
    copy = tmp_path / "voltou" / root.name
    shutil.copytree(root, copy)
    _ran(copy, mol, case)
    if source == "folder":
        service.import_results(db, settings, uid, copy, announce=False)
        return copy.resolve()
    archive = shutil.make_archive(str(tmp_path / "devolvido"), "zip", copy.parent, copy.name)
    with open(archive, "rb") as upload:
        service.import_results_zip(db, settings, uid, upload)
    [back] = (settings.home / "pipelines" / "retornos").glob(f"{uid}_*/{root.name}/{root.name}")
    return back.resolve()


def _status(world, uid: str, status: str) -> None:
    with world["db"].session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().status = status


def _pipe(world, uid: str) -> dict:
    with world["db"].session() as s:
        p = s.query(PipelineRun).filter_by(uid=uid).one()
        return {"status": p.status, "returned_dir": p.returned_dir, "zip_path": p.zip_path,
                "corrections": list(p.config.get("corrections") or []), "errors": list(p.errors or [])}


# --------------------------------------------------------------- os 3 lugares × origem × estado


@pytest.mark.parametrize("status", ["failed", "completed_with_warnings"])
@pytest.mark.parametrize("source", list(SOURCES))
def test_diagnosis_reads_the_folder_that_came_back(world, tmp_path, source, status):
    uid, root, mol = _package(world)
    back = _bring_back(world, uid, root, mol, source, "reject", tmp_path)
    _status(world, uid, status)
    assert _pipe(world, uid)["returned_dir"] == (None if source == "original" else str(back))
    diag = world["client"].get(f"/api/pipeline/{uid}/diagnosis").json()
    assert diag["source"] == SOURCES[source]
    item = next(d for d in diag["diagnoses"] if d["rule"] == "freq_reject")
    assert item["mol_dir"] == mol and item["releasable"] is True, "o formulário aparece para o pacote que voltou"
    assert str(back) not in json.dumps(diag) and str(root) not in json.dumps(diag), "a tela recebe a origem, nunca o caminho"


@pytest.mark.parametrize("status", ["failed", "completed_with_warnings"])
@pytest.mark.parametrize("source", list(SOURCES))
def test_release_writes_in_the_folder_that_came_back(world, tmp_path, source, status):
    uid, root, mol = _package(world)
    back = _bring_back(world, uid, root, mol, source, "reject", tmp_path)
    _status(world, uid, status)
    service.release_geometry(world["db"], world["settings"], uid, mol_dir=mol, stage="xtb", reason=REASON)
    stage = f"{mol}/{inputs.STAGE_DIRS['xtb']}"
    assert REASON in (back / stage / gates.RELEASE_FILE).read_text()
    if source != "original":
        assert not (root / stage / gates.RELEASE_FILE).exists(), "a pasta original não é a que voltou"
    pipe = _pipe(world, uid)
    assert pipe["status"] == "ready"
    with zipfile.ZipFile(pipe["zip_path"]) as zf:  # o pacote novo leva o que já foi calculado e a liberação
        names = zf.namelist()
    assert any(n.endswith(f"{stage}/{gates.RELEASE_FILE}") for n in names)
    assert any(n.endswith(f"{stage}/tentativas/{pipe['corrections'][-1]['attempt']}/.polycalc_freq_gate") for n in names)


def test_zip_without_a_top_folder_rebuilds_the_package_with_its_own_name(world, tmp_path):
    """Censor #68: um .zip compactado de dentro da pasta (sem pasta por cima) volta com o nome do pacote, não "conteudo"."""
    uid, root, mol = _package(world)
    copy = tmp_path / "voltou" / root.name
    shutil.copytree(root, copy)
    _ran(copy, mol, "no_result")
    archive = shutil.make_archive(str(tmp_path / "sem_pasta"), "zip", copy)   # nomes como "MOL_N1/01_xtb/..."
    with zipfile.ZipFile(archive) as zf:
        assert not any(n.startswith(f"{root.name}/") for n in zf.namelist())
    with open(archive, "rb") as upload:
        service.import_results_zip(world["db"], world["settings"], uid, upload)
    _status(world, uid, "failed")
    assert service.retry_pipeline(world["db"], world["settings"], uid)["retried"]
    with zipfile.ZipFile(_pipe(world, uid)["zip_path"]) as zf:
        tops = {n.split("/", 1)[0] for n in zf.namelist()}
    assert tops == {root.name}


@pytest.mark.parametrize("status", ["failed", "completed_with_warnings"])
@pytest.mark.parametrize("source", list(SOURCES))
def test_try_again_uses_the_folder_that_came_back(world, tmp_path, source, status):
    uid, root, mol = _package(world)
    back = _bring_back(world, uid, root, mol, source, "no_result", tmp_path)
    _status(world, uid, status)
    out = service.retry_pipeline(world["db"], world["settings"], uid)
    stage = f"{mol}/{inputs.STAGE_DIRS['xtb']}"
    assert out["retried"] and out["record"]["rules"] == ["no_result"] and out["record"]["rerun"] == [stage]
    archived = back / stage / "tentativas" / out["record"]["attempt"]
    assert (archived / inputs.NO_RESULT_LOG).is_file() and not (back / stage / ".polycalc_status").exists()
    if source != "original":
        assert not (root / stage / "tentativas").exists(), "a pasta original não é a que voltou"
    pipe = _pipe(world, uid)
    assert pipe["status"] == "ready"
    note = next(n for n in world["client"].get("/api/notifications").json() if "reenviado" in n["title"])
    assert "Falta calcular 1 etapa(s): baixe o pacote novo e rode `bash run.sh`" in note["message"], note
    assert "Rodam de novo" not in note["message"], "no modo pacote nada roda no PolyCalc"
    with zipfile.ZipFile(pipe["zip_path"]) as zf:
        assert any(f"{stage}/tentativas/{out['record']['attempt']}/" in n for n in zf.namelist())


# --------------------------------------------------------------- a pasta guardada que não serve mais


def test_folder_that_is_gone_falls_back_to_the_original_and_says_so(world, tmp_path):
    uid, root, mol = _package(world)
    back = _bring_back(world, uid, root, mol, "folder", "reject", tmp_path)
    _status(world, uid, "failed")
    shutil.rmtree(back)
    diag = world["client"].get(f"/api/pipeline/{uid}/diagnosis").json()
    assert diag["source"] == "gone" and diag["diagnoses"] == [], "a original não tem a falha: nada inventado"
    with pytest.raises(service.ServiceError) as exc:
        service.release_geometry(world["db"], world["settings"], uid, mol_dir=mol, stage="xtb", reason=REASON)
    assert exc.value.code == "NOT_REJECTED" and str(exc.value).endswith(service.RETURNED_GONE)
    with pytest.raises(service.ServiceError) as exc:
        service.retry_pipeline(world["db"], world["settings"], uid)
    assert exc.value.code == "NO_FIX" and service.RETURNED_GONE in str(exc.value)
    assert not (root / mol / inputs.STAGE_DIRS["xtb"] / gates.RELEASE_FILE).exists()


def test_link_that_leaves_the_folder_makes_it_unusable(world, tmp_path):
    uid, root, mol = _package(world)
    back = _bring_back(world, uid, root, mol, "folder", "reject", tmp_path)
    inside = back / mol / "dentro.txt"
    make_symlink(inside, back / "run.sh")
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "folder", "link para dentro não atrapalha"
    secret = tmp_path / "fora.txt"
    secret.write_text("conteúdo de fora\n")
    make_symlink(back / mol / inputs.STAGE_DIRS["xtb"] / "fora.txt", secret)
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "gone"
    (back / mol / inputs.STAGE_DIRS["xtb"] / "fora.txt").unlink()
    make_symlink(back / "pasta_fora", tmp_path, is_dir=True)
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "gone", "link de pasta também conta"
    (back / "pasta_fora").unlink()
    make_symlink(back / "laco", back / "laco")
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "gone", "laço de links"
    (back / "laco").unlink()
    make_symlink(back / "quebrado", tmp_path / "ainda_nao_existe")
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "gone", "link quebrado para fora"
    (back / "quebrado").unlink()
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "folder", "sem os links, volta a valer"


@pytest.mark.parametrize("kind", ["relative", "alias", "file"])
def test_stored_path_must_be_absolute_resolved_and_a_folder(world, tmp_path, kind):
    uid, root, mol = _package(world)
    back = _bring_back(world, uid, root, mol, "folder", "reject", tmp_path)
    if kind == "relative":
        stored = str(Path("voltou") / root.name)
    elif kind == "alias":  # um link no caminho: o guardado é sempre o resolvido
        make_symlink(tmp_path / "atalho", back, is_dir=True)
        stored = str(tmp_path.resolve() / "atalho")
    else:
        (tmp_path / "arquivo").write_text("x")
        stored = str((tmp_path / "arquivo").resolve())
    with world["db"].session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().returned_dir = stored
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "gone"


def test_importing_the_original_again_goes_back_to_it(world, tmp_path):
    uid, root, mol = _package(world)
    _bring_back(world, uid, root, mol, "zip", "reject", tmp_path)
    assert _pipe(world, uid)["returned_dir"]
    service.import_results(world["db"], world["settings"], uid, root, announce=False)
    assert _pipe(world, uid)["returned_dir"] is None
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "package"


def test_other_modes_ignore_the_stored_folder(world, tmp_path):
    uid, root, mol = _package(world)
    back = _bring_back(world, uid, root, mol, "folder", "reject", tmp_path)
    with world["db"].session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().mode = "remote"
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "package"
    assert back.is_dir()


# --------------------------------------------------------------- a frase da etapa sem resultado


@pytest.mark.parametrize("source", list(SOURCES))
def test_no_result_message_points_to_the_diagnosis_only_when_it_shows_something(world, tmp_path, monkeypatch, source):
    uid, root, mol = _package(world)
    back = _bring_back(world, uid, root, mol, source, "no_result", tmp_path)
    [message] = [e for e in _pipe(world, uid)["errors"] if service.NO_RESULT_MARK in e]
    assert message.endswith("veja o Diagnóstico."), message
    # A mesma pasta, mas o Diagnóstico não tem o que mostrar: a frase manda rodar o run.sh, nunca para uma tela vazia.
    monkeypatch.setattr(D, "diagnose", lambda *a, **k: [])
    result = service.import_results(world["db"], world["settings"], uid, back, announce=False)
    assert result["package_pending"] is True
    [message] = [e for e in _pipe(world, uid)["errors"] if service.NO_RESULT_MARK in e]
    assert "rode `bash run.sh` outra vez" in message and "Diagnóstico" not in message


# --------------------------------------------------------------- banco no formato anterior


def _alembic(engine, target: str, action=command.upgrade) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(SCRIPT_LOCATION))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        action(cfg, target)


def test_old_database_gets_the_empty_column_and_keeps_reading_the_original(settings, tmp_path):
    engine = create_engine(settings.db_url)
    _alembic(engine, "0005_work_plans")
    assert "returned_dir" not in {c["name"] for c in inspect(engine).get_columns("pipeline_runs")}
    package = tmp_path / "pacote"
    package.mkdir()
    db_file = settings.db_url.removeprefix("sqlite:///")
    with sqlite3.connect(db_file) as con:  # linha gravada por uma versão anterior
        con.execute("INSERT INTO pipeline_runs (uid, project_id, name, mode, status, config, parameter_sources, warnings,"
                    " errors, oligomer_uids, molecule_dirs, stage_status, run_uids, package_dir, created_at)"
                    " VALUES ('PIPE-ANTIGO', 1, 'antigo', 'package', 'failed', '{}', '[]', '[]', '[]', '[]', '{}',"
                    " '{}', '[]', ?, '2026-01-01 00:00:00')", (str(package),))
    engine.dispose()
    backup = ensure_schema(settings)
    assert backup is not None and backup.is_file(), "SQLite: backup antes de atualizar"
    engine = create_engine(settings.db_url)
    assert "returned_dir" in {c["name"] for c in inspect(engine).get_columns("pipeline_runs")}
    db = Database(settings.db_url)
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid="PIPE-ANTIGO").one()
        assert pipe.returned_dir is None and pipe.name == "antigo" and pipe.package_dir == str(package)
        assert service.results_root(settings, pipe) == (package, "package")
    # Idempotente: rodar a revisão outra vez com a coluna já lá não muda nada; e ela volta atrás sem perder a linha.
    _alembic(engine, "0005_work_plans", command.stamp)
    assert ensure_schema(settings) is not None
    _alembic(engine, "0005_work_plans", command.downgrade)
    assert "returned_dir" not in {c["name"] for c in inspect(engine).get_columns("pipeline_runs")}
    _alembic(engine, "head")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT name, returned_dir FROM pipeline_runs").fetchall() == [("antigo", None)]
        assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == head_revision()


# --------------------------------------------------------------- tela


def test_screen_says_which_folder_was_read():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado: a tela é verificada onde houver node")
    js = Path(__file__).resolve().parent / "js"
    assets = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web" / "assets"

    def run(source: str) -> dict:
        return json.loads(subprocess.run([node, str(js / "liberar_geometria.mjs"), str(assets), "package", source],
                                         capture_output=True, text=True, check=True, timeout=60).stdout)

    assert service.RETURNED_GONE in (assets / "diagnosis.js").read_text(encoding="utf-8"), "mesmo texto na tela e no erro"
    assert run("package")["source"] is None, "a pasta original não precisa de aviso"
    assert run("zip")["source"] == {"kind": "zip", "text": "Saídas lidas do .zip que você trouxe de volta."}
    folder = run("folder")
    assert folder["source"]["text"] == ("Saídas lidas da pasta que você indicou ao trazer os resultados. Os botões do"
                                        " Diagnóstico (tentar de novo, corrigir ou liberar) gravam nessa pasta."), \
        "a pessoa sabe que o PolyCalc grava na pasta dela"
    assert folder["sourceClass"] == "small muted" and folder["notes"] == 1, "origem comum: nota discreta, uma só"
    gone = run("gone")
    assert gone["source"] == {"kind": "gone", "text": service.RETURNED_GONE} and gone["forms"] == 1
    assert gone["sourceClass"] == "small callout warn", "a pasta que sumiu é aviso, não nota de rodapé"
    empty = run("gone:empty")
    assert empty["source"] == {"kind": "gone", "text": service.RETURNED_GONE} and empty["forms"] == 0, \
        "sem diagnóstico, o aviso da pasta que sumiu ainda aparece"
