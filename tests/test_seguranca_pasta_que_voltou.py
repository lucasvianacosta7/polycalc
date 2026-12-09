"""Segurança da pasta que voltou (Custos #68 r1/r2, Censor #68/#69; pedido do Nexus para a limpeza dos retornos).

- As rotas de árvore, arquivo e download leem a mesma pasta do diagnóstico (``results_root``) e confinam o arquivo
  pedido depois do ``resolve()``.
- O .zip refeito, a árvore e a leitura de arquivo só tocam no que é do pacote (lista branca).
- A varredura da pasta tem teto e não pula subpasta sem permissão.
- A limpeza de ``pipelines/retornos`` só apaga o que nenhum pipeline usa, sem seguir links nem sair dela.

Moléculas, arquivos e textos são fictícios; nenhum programa de química roda.
"""

from __future__ import annotations

import io
import os
import shutil
import stat
import sys
import tarfile
import time
import zipfile
from pathlib import Path

import pytest

from polycalc.db import PipelineRun
from polycalc.pipeline import environment as env
from polycalc.pipeline import inputs, service

from . import test_pasta_que_voltou as T
from .conftest import make_symlink

world = T.world  # fixture do cluster falso

ALIEN = "anotacoes_pessoais.txt"


def _alien(folder: Path) -> None:
    """Coisas que não são do pacote, deixadas na pasta indicada."""
    (folder / ALIEN).write_text("anotação fictícia que não é do cálculo\n")
    (folder / "outra_pasta").mkdir()
    (folder / "outra_pasta" / "planilha.csv").write_text("a,b\n1,2\n")


def _set_pipe(world, uid: str, **values) -> None:
    with world["db"].session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        for key, value in values.items():
            setattr(pipe, key, value)


def _returns(world) -> Path:
    return world["settings"].home / "pipelines" / "retornos"


# --------------------------------------------------------------- rotas: árvore, arquivo e download


def test_tree_and_file_read_the_folder_that_came_back_and_only_the_package(world, tmp_path):
    uid, root, mol = T._package(world)
    back = T._bring_back(world, uid, root, mol, "folder", "reject", tmp_path)
    _alien(back)
    c = world["client"]
    tree = c.get(f"/api/pipeline/{uid}/tree").json()
    log = f"{mol}/{inputs.STAGE_DIRS['xtb']}/polycalc_freq.log"
    assert log in tree, "a árvore é a da pasta que voltou (a original não tem este arquivo)"
    assert "run.sh" in tree and "manifest.json" in tree
    assert ALIEN not in tree and not any(n.startswith("outra_pasta") for n in tree), "nada alheio na árvore"
    assert "POLYCALC_FREQ_REJECT" in c.get(f"/api/pipeline/{uid}/file", params={"path": log}).text
    for path in (ALIEN, "outra_pasta/planilha.csv", f"../{back.name}/{ALIEN}", str(back / ALIEN), "", "."):
        assert c.get(f"/api/pipeline/{uid}/file", params={"path": path}).status_code == 404, path


def test_scheduler_logs_at_the_top_are_shown_but_not_zipped(world, tmp_path):
    uid, root, mol = T._package(world)
    back = T._bring_back(world, uid, root, mol, "folder", "reject", tmp_path)
    for name in ("polycalc-123.log", "slurm-456.out", "pc-7.o89"):
        (back / name).write_text(f"log fictício do agendador: {name}\n")
    (back / "outro.log").write_text("log alheio\n")
    (back / "planilha.e1.xlsx").write_text("não é log do PBS\n")  # Custos, #70 O10
    (back / "polycalc.e4242").write_text("log de erro fictício do PBS\n")
    make_symlink(back / "polycalc-999.log", back / ALIEN)  # link com nome de log: não aparece nem lê o alvo
    _alien(back)
    c = world["client"]
    tree = c.get(f"/api/pipeline/{uid}/tree").json()
    assert {"polycalc-123.log", "slurm-456.out", "pc-7.o89", "polycalc.e4242"} <= set(tree), \
        "o log do job é o primeiro a olhar"
    assert "outro.log" not in tree and "polycalc-999.log" not in tree and "planilha.e1.xlsx" not in tree
    assert "polycalc-123.log" in c.get(f"/api/pipeline/{uid}/file", params={"path": "polycalc-123.log"}).text
    for path in ("outro.log", "polycalc-999.log"):
        assert c.get(f"/api/pipeline/{uid}/file", params={"path": path}).status_code == 404, path
    with zipfile.ZipFile(service.package_zip(world["settings"], uid, back, service.package_members([mol]))) as zf:
        assert not any(n.endswith((".log", ".out", ".o89", ".e4242")) and n.count("/") == 1 for n in zf.namelist()), \
            "o .zip refeito leva só o pacote"


def test_file_route_confines_after_resolve(world, tmp_path):
    uid, root, mol = T._package(world)
    back = T._bring_back(world, uid, root, mol, "folder", "reject", tmp_path)
    _alien(back)
    c = world["client"]
    stage = back / mol / inputs.STAGE_DIRS["xtb"]
    # Link para dentro da pasta, mas para um arquivo que não é do pacote: o resolvido cai fora da lista branca.
    make_symlink(stage / "atalho.txt", back / ALIEN)
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "folder"
    assert c.get(f"/api/pipeline/{uid}/file",
                 params={"path": f"{mol}/{inputs.STAGE_DIRS['xtb']}/atalho.txt"}).status_code == 404
    assert "atalho.txt" not in " ".join(c.get(f"/api/pipeline/{uid}/tree").json()), "link não aparece na árvore"
    (stage / "atalho.txt").unlink()
    # Link para dentro e para um arquivo do pacote: lê, porque o resolvido continua na pasta e é do pacote.
    make_symlink(stage / "atalho.txt", back / "run.sh")
    assert c.get(f"/api/pipeline/{uid}/file",
                 params={"path": f"{mol}/{inputs.STAGE_DIRS['xtb']}/atalho.txt"}).text.startswith("#!")
    (stage / "atalho.txt").unlink()
    # Saída por "..": nunca.
    secret = tmp_path / "fora.txt"
    secret.write_text("conteúdo de fora\n")
    assert c.get(f"/api/pipeline/{uid}/file", params={"path": f"{mol}/../../fora.txt"}).status_code == 404


def test_routes_follow_the_original_when_the_folder_is_gone(world, tmp_path):
    uid, root, mol = T._package(world)
    back = T._bring_back(world, uid, root, mol, "folder", "reject", tmp_path)
    secret = tmp_path / "fora.txt"
    secret.write_text("conteúdo de fora\n")
    make_symlink(back / mol / "fora.txt", secret)  # link para fora: a pasta não serve mais
    c = world["client"]
    tree = c.get(f"/api/pipeline/{uid}/tree").json()
    assert f"{mol}/{inputs.STAGE_DIRS['xtb']}/polycalc_freq.log" not in tree, "vale a pasta original"
    assert c.get(f"/api/pipeline/{uid}/file", params={"path": f"{mol}/fora.txt"}).status_code == 404


def test_download_rebuilds_the_zip_from_the_folder_that_came_back_with_only_the_package(world, tmp_path):
    uid, root, mol = T._package(world)
    back = T._bring_back(world, uid, root, mol, "folder", "reject", tmp_path)
    _alien(back)
    c = world["client"]
    Path(T._pipe(world, uid)["zip_path"] or tmp_path / "nada").unlink(missing_ok=True)
    r = c.get(f"/api/pipeline/{uid}/download")
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        names = zf.namelist()
        mode = zf.getinfo(f"{back.name}/run.sh").external_attr >> 16
    assert f"{back.name}/{mol}/{inputs.STAGE_DIRS['xtb']}/polycalc_freq.log" in names, "o zip sai da pasta que voltou"
    assert not any(ALIEN in n or "outra_pasta" in n for n in names), names
    assert mode & stat.S_IXUSR, "o run.sh continua executável"
    zip_path = Path(T._pipe(world, uid)["zip_path"])
    assert zip_path.parent == world["settings"].home / "pipelines" and zip_path.is_file()


def test_download_never_serves_a_stored_zip_outside_the_pipelines_folder(world, tmp_path):
    uid, root, mol = T._package(world)
    outside = tmp_path / "qualquer.zip"
    with zipfile.ZipFile(outside, "w") as zf:
        zf.writestr("segredo.txt", "não deve sair")
    _set_pipe(world, uid, zip_path=str(outside))
    r = world["client"].get(f"/api/pipeline/{uid}/download")
    assert r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert "segredo.txt" not in zf.namelist() and f"{root.name}/run.sh" in zf.namelist()


def test_routes_without_a_package_yet(world):
    uid, _root, _mol = T._package(world)
    _set_pipe(world, uid, package_dir=None)
    c = world["client"]
    assert c.get(f"/api/pipeline/{uid}/tree").json() == []
    assert c.get(f"/api/pipeline/{uid}/file", params={"path": "run.sh"}).status_code == 404
    assert c.get(f"/api/pipeline/{uid}/download").status_code == 404


# --------------------------------------------------------------- .zip do reenvio por lista branca


@pytest.mark.parametrize("source", ["folder", "zip"])
def test_try_again_rezips_only_what_belongs_to_the_package(world, tmp_path, source):
    uid, root, mol = T._package(world)
    back = T._bring_back(world, uid, root, mol, source, "no_result", tmp_path)
    _alien(back)
    (back / mol / "dentro.txt").write_text("arquivo dentro da pasta do oligômero\n")
    make_symlink(back / mol / "atalho_dentro", back / "run.sh")  # link para dentro: aceito, mas não vai ao .zip
    T._status(world, uid, "failed")
    out = service.retry_pipeline(world["db"], world["settings"], uid)
    with zipfile.ZipFile(T._pipe(world, uid)["zip_path"]) as zf:
        names = set(zf.namelist())
    top = back.name
    assert {f"{top}/run.sh", f"{top}/manifest.json", f"{top}/LEIA-ME.txt", f"{top}/tools/xyz2gen.py"} <= names
    assert f"{top}/{mol}/dentro.txt" in names, "a pasta do oligômero vai inteira"
    assert any(f"{mol}/{inputs.STAGE_DIRS['xtb']}/tentativas/{out['record']['attempt']}/" in n for n in names)
    assert not any(ALIEN in n or "outra_pasta" in n for n in names), "nada alheio no .zip"
    assert not any("atalho_dentro" in n for n in names), "links não entram"
    assert all(n.startswith(f"{top}/") for n in names)


def test_a_rezip_that_fails_midway_keeps_the_previous_zip(world, tmp_path, monkeypatch):
    uid, root, mol = T._package(world)
    target = world["settings"].home / "pipelines" / f"polycalc_{uid}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"zip anterior")

    def broken(folder, top=None, limit=None):
        yield from list(os.scandir(folder))[:1]
        raise service.FolderScanError(service.FOLDER_UNREADABLE)

    monkeypatch.setattr(service, "walk_folder", broken)
    with pytest.raises(service.ServiceError, match="O pacote não foi refeito"):
        service.package_zip(world["settings"], uid, root, service.package_members([mol]))
    assert target.read_bytes() == b"zip anterior", "o .zip bom fica no lugar"
    assert not list(target.parent.glob("*.parcial")), "nada pela metade sobra"


@pytest.mark.skipif(sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="permissão de arquivo: conferida no Unix sem root")
def test_a_file_that_cannot_be_read_gives_a_screen_error_when_zipping(world, tmp_path):
    uid, root, mol = T._package(world)
    locked = root / mol / "fechado.txt"
    locked.write_text("arquivo fictício\n")
    locked.chmod(0)
    try:
        with pytest.raises(service.ServiceError, match="Não deu para montar o .zip.*O pacote não foi refeito"):
            service.package_zip(world["settings"], uid, root, service.package_members([mol]))
    finally:
        locked.chmod(0o644)
    assert not list((world["settings"].home / "pipelines").glob("*.parcial"))


def test_two_rezips_at_once_do_not_share_the_half_written_file(world, tmp_path):
    uid, root, mol = T._package(world)
    target = world["settings"].home / "pipelines" / f"polycalc_{uid}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    other = target.with_name(target.name + ".parcial")  # o .zip pela metade de outro pedido (Custos, #70 O7)
    other.write_bytes(b"outro pedido escrevendo")
    service.package_zip(world["settings"], uid, root, service.package_members([mol]))
    assert other.read_bytes() == b"outro pedido escrevendo" and zipfile.is_zipfile(target)


# --------------------------------------------------------------- teto e subpasta sem permissão (O2, O3)


def _calls(monkeypatch) -> list:
    sent: list = []
    monkeypatch.setattr(service.notify, "add", lambda *a, **k: sent.append(a))
    return sent


@pytest.mark.skipif(sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="permissão de pasta: conferida no Unix sem root")
@pytest.mark.parametrize("what", ["fechada", "fechado.txt"])  # subpasta ou arquivo sem leitura (Censor, #70 r2)
@pytest.mark.parametrize("action", ["retry", "release"])
def test_a_folder_that_cannot_be_zipped_leaves_the_calculation_as_it_was(world, tmp_path, monkeypatch, action, what):
    uid, root, mol = T._package(world)
    case = "no_result" if action == "retry" else "reject"  # o que cada ação corrige
    T._bring_back(world, uid, root, mol, "original", case, tmp_path)  # a original não passa pelo teto na importação
    T._status(world, uid, "failed")
    before = T._pipe(world, uid)
    sent = _calls(monkeypatch)
    locked = root / mol / what
    locked.mkdir() if what == "fechada" else locked.write_text("arquivo fictício\n")
    locked.chmod(0)
    try:
        with pytest.raises(service.ServiceError, match="sem permissão de leitura.*nada mudou no cálculo"):
            if action == "retry":
                service.retry_pipeline(world["db"], world["settings"], uid)
            else:
                service.release_geometry(world["db"], world["settings"], uid, mol_dir=mol, stage="xtb", reason=T.REASON)
        after = T._pipe(world, uid)
        assert after["status"] == "failed" and after["corrections"] == before["corrections"]
        assert not sent, "nenhum aviso de reenvio"
        assert not (root / mol / inputs.STAGE_DIRS["xtb"] / "tentativas").exists(), "nada arquivado"
        locked.chmod(0o755 if what == "fechada" else 0o644)
        if action == "retry":
            service.retry_pipeline(world["db"], world["settings"], uid)
        else:
            service.release_geometry(world["db"], world["settings"], uid, mol_dir=mol, stage="xtb", reason=T.REASON)
        assert T._pipe(world, uid)["status"] == "ready" and sent, "com a permissão de volta, funciona"
    finally:
        locked.chmod(0o755 if what == "fechada" else 0o644)


def test_resend_builds_the_zip_before_changing_the_state_or_warning(world, tmp_path, monkeypatch):
    uid, root, mol = T._package(world)
    T._bring_back(world, uid, root, mol, "original", "no_result", tmp_path)
    T._status(world, uid, "failed")
    sent = _calls(monkeypatch)
    monkeypatch.setattr(service, "check_package_folder", lambda *a: None)

    def broken(*_a):
        raise service.ServiceError("pacote fictício que não fecha")

    monkeypatch.setattr(service, "package_zip", broken)
    with pytest.raises(service.ServiceError, match="não fecha"):
        service.retry_pipeline(world["db"], world["settings"], uid)
    assert T._pipe(world, uid)["status"] == "failed" and not sent




def test_too_many_entries_is_refused_at_import_and_makes_the_folder_unusable_later(world, tmp_path, monkeypatch):
    uid, root, mol = T._package(world)
    copy = tmp_path / "voltou" / root.name
    shutil.copytree(root, copy)
    T._ran(copy, mol, "reject")
    n = sum(1 for _ in service.walk_folder(copy))
    monkeypatch.setattr(service, "FOLDER_MAX_ENTRIES", n - 1)
    with pytest.raises(service.ServiceError, match="mil arquivos e pastas. Indique só a pasta do pacote.*Nada foi importado"):
        service.import_results(world["db"], world["settings"], uid, copy, announce=False)
    assert T._pipe(world, uid)["returned_dir"] is None, "nada foi guardado"
    monkeypatch.setattr(service, "FOLDER_MAX_ENTRIES", n + 5)  # a importação grava o manifesto_calculos.csv
    service.import_results(world["db"], world["settings"], uid, copy, announce=False)
    T._status(world, uid, "failed")
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "folder"
    for i in range(6):
        (copy / f"mais_{i}.txt").write_text("x")
    assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "gone", "cresceu além do teto"


def test_the_ceiling_text_says_the_number():
    assert service.FOLDER_MAX_ENTRIES == 100_000
    assert service.FOLDER_TOO_BIG == "A pasta tem mais de 100 mil arquivos e pastas."


def test_the_original_package_is_not_checked_against_the_ceiling(world, tmp_path, monkeypatch):
    uid, root, mol = T._package(world)
    T._ran(root, mol, "reject")
    monkeypatch.setattr(service, "FOLDER_MAX_ENTRIES", 1)
    service.import_results(world["db"], world["settings"], uid, root, announce=False)  # a pasta do próprio PolyCalc


@pytest.mark.skipif(sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="permissão de leitura de pasta: conferida no Unix sem root")
def test_unreadable_subfolder_is_refused_at_import_and_makes_the_folder_unusable_later(world, tmp_path):
    uid, root, mol = T._package(world)
    copy = tmp_path / "voltou" / root.name
    shutil.copytree(root, copy)
    T._ran(copy, mol, "reject")
    locked = copy / mol / "fechada"
    locked.mkdir()
    locked.chmod(0)
    try:
        with pytest.raises(service.ServiceError, match="sem permissão de leitura.*Nada foi importado"):
            service.import_results(world["db"], world["settings"], uid, copy, announce=False)
        locked.chmod(0o755)
        service.import_results(world["db"], world["settings"], uid, copy, announce=False)
        T._status(world, uid, "failed")
        assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "folder"
        locked.chmod(0)
        assert service.diagnosis(world["db"], world["settings"], uid)["source"] == "gone", "não dá para conferir"
    finally:
        locked.chmod(0o755)


# --------------------------------------------------------------- tar com filter="data"


@pytest.mark.skipif(not hasattr(tarfile, "data_filter"), reason="Python sem tarfile.data_filter")
def test_fetched_files_lose_setuid_and_group_write(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("pkg/M_N1/01_xtb/xtb.out")
        info.size, info.mode = 5, 0o4777
        tar.addfile(info, io.BytesIO(b"saida"))

    class Conn:
        def run_bytes(self, command, timeout=3600):
            return 0, buf.getvalue(), ""

    env.fetch_results(Conn(), "/remoto/pkg", tmp_path / "local")
    mode = (tmp_path / "local/pkg/M_N1/01_xtb/xtb.out").stat().st_mode
    assert not mode & (stat.S_ISUID | stat.S_IWGRP | stat.S_IWOTH), oct(mode)


# --------------------------------------------------------------- limpeza de pipelines/retornos


def _back_zip(world, uid: str, root: Path, mol: str, tmp_path: Path, name: str) -> Path:
    copy = tmp_path / name / root.name
    shutil.copytree(root, copy)
    T._ran(copy, mol, "reject")
    archive = shutil.make_archive(str(tmp_path / name / "devolvido"), "zip", copy.parent, copy.name)
    with open(archive, "rb") as upload:
        service.import_results_zip(world["db"], world["settings"], uid, upload)
    return Path(T._pipe(world, uid)["returned_dir"])


def _return_of(world, path: Path) -> Path:
    base = _returns(world).resolve()
    return base / path.relative_to(base).parts[0]


def test_a_new_zip_replaces_the_previous_return(world, tmp_path):
    uid, root, mol = T._package(world)
    first = _return_of(world, _back_zip(world, uid, root, mol, tmp_path, "um"))
    second = _return_of(world, _back_zip(world, uid, root, mol, tmp_path, "dois"))
    assert first != second and not first.exists() and second.is_dir(), "o retorno antigo sai, o novo fica"


def test_importing_a_folder_or_the_original_drops_the_previous_zip_return(world, tmp_path):
    uid, root, mol = T._package(world)
    first = _return_of(world, _back_zip(world, uid, root, mol, tmp_path, "um"))
    service.import_results(world["db"], world["settings"], uid, root, announce=False)
    assert not first.exists() and T._pipe(world, uid)["returned_dir"] is None


def test_a_folder_the_person_chose_is_never_deleted(world, tmp_path):
    uid, root, mol = T._package(world)
    back = T._bring_back(world, uid, root, mol, "folder", "reject", tmp_path)
    _back_zip(world, uid, root, mol, tmp_path, "um")
    assert back.is_dir() and (back / "run.sh").is_file()


def test_a_return_still_used_by_another_pipeline_stays(world, tmp_path):
    uid, root, mol = T._package(world)
    other, _root2, _mol2 = T._package(world)
    first_dir = _back_zip(world, uid, root, mol, tmp_path, "um")
    _set_pipe(world, other, returned_dir=str(first_dir / mol))  # outro pipeline aponta para dentro dela
    _back_zip(world, uid, root, mol, tmp_path, "dois")
    assert first_dir.is_dir()


def test_cleanup_lists_and_removes_only_unused_old_returns(world, tmp_path):
    uid, root, mol = T._package(world)
    used = _return_of(world, _back_zip(world, uid, root, mol, tmp_path, "um"))
    base = _returns(world)
    old, recent = base / "PIPE-SUMIU_20260101T000000000000", base / "PIPE-NOVO_20260101T000000000000"
    for folder in (old, recent):
        (folder / "pac").mkdir(parents=True)
        (folder / "pac" / "saida.out").write_bytes(b"0" * 1000)
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "importante.txt").write_text("não apagar\n")
    make_symlink(old / "pac" / "link_fora", outside, is_dir=True)   # lá dentro: apagado sem seguir
    make_symlink(base / "link_para_fora", outside, is_dir=True)     # no topo: nunca é retorno
    (base / "arquivo_solto.txt").write_text("x")                    # arquivo no topo: nunca
    week_ago = time.time() - 7 * 24 * 3600
    for folder in (old, used):
        os.utime(folder, (week_ago, week_ago))
    found = service.unused_returns(world["db"], world["settings"])
    assert [f.name for f, _ in found] == [old.name], "nem o usado, nem o recente, nem links ou arquivos"
    assert found[0][1] >= 1000
    removed, freed = service.remove_returns(world["db"], world["settings"],
                                            [f for f, _ in found] + [used, base / "link_para_fora"])
    assert (removed, freed) == (1, found[0][1])
    assert not old.exists() and used.is_dir() and recent.is_dir() and (base / "link_para_fora").is_symlink()
    assert (outside / "importante.txt").read_text() == "não apagar\n", "nunca segue link"


def test_cleanup_never_leaves_the_returns_folder(world, tmp_path):
    base = _returns(world)
    base.parent.mkdir(parents=True, exist_ok=True)
    elsewhere = tmp_path / "outra"
    (elsewhere / "PIPE-X_1").mkdir(parents=True)
    os.utime(elsewhere / "PIPE-X_1", (0, 0))
    make_symlink(base, elsewhere, is_dir=True)  # retornos virou link: nada a fazer
    assert service.unused_returns(world["db"], world["settings"]) == []
    assert service.remove_returns(world["db"], world["settings"], [elsewhere / "PIPE-X_1"]) == (0, 0)
    assert (elsewhere / "PIPE-X_1").is_dir()


def test_cleanup_only_takes_whole_returns_never_a_piece_or_a_folder_outside(world, tmp_path):
    base = _returns(world)
    inner = base / "PIPE-SUMIU_1" / "pac"
    inner.mkdir(parents=True)
    outside = tmp_path / "PIPE-FORA_1"
    outside.mkdir()
    for folder in (inner.parent, outside):
        os.utime(folder, (0, 0))
    assert service.remove_returns(world["db"], world["settings"], [inner, outside]) == (0, 0)
    assert inner.is_dir() and outside.is_dir()


def test_cleanup_is_not_fooled_by_dot_dot_in_the_path(world, tmp_path):
    """Custos, #70 C1: "retornos/.." é filha de "retornos" só no texto; apagaria pipelines/ inteira."""
    base = _returns(world)
    (base / "PIPE-SUMIU_1").mkdir(parents=True)
    pipelines = base.parent
    (pipelines / "polycalc_FICTICIO.zip").write_bytes(b"zip")
    os.utime(pipelines, (0, 0))
    db, settings = world["db"], world["settings"]
    for path in (base / "..", base / ".", base / "PIPE-SUMIU_1" / ".."):
        assert service.remove_returns(db, settings, [path]) == (0, 0), path
    service._drop_replaced_return(db, settings, str(base / ".." / "polycalc_FICTICIO.zip"))
    service._drop_replaced_return(db, settings, str(base / "PIPE-SUMIU_1" / ".." / ".."))
    assert (pipelines / "polycalc_FICTICIO.zip").is_file() and (base / "PIPE-SUMIU_1").is_dir()


def test_cleanup_size_counts_a_link_not_its_target(world, tmp_path):
    big = tmp_path / "grande.bin"
    big.write_bytes(b"0" * 3_000_000)
    old = _returns(world) / "PIPE-SUMIU_1"
    (old / "pac").mkdir(parents=True)
    (old / "pac" / "saida.out").write_bytes(b"0" * 1000)
    make_symlink(old / "pac" / "grande.bin", big)
    os.utime(old, (0, 0))
    [(_folder, size)] = service.unused_returns(world["db"], world["settings"])
    assert 1000 <= size < 10_000, "um link conta o próprio tamanho, não o do alvo"


def test_cleanup_command_shows_what_it_frees_and_only_deletes_when_asked(world, tmp_path, capsys):
    from polycalc import cli

    base = _returns(world)
    old = base / "PIPE-SUMIU_20260101T000000000000"
    (old / "pac").mkdir(parents=True)
    (old / "pac" / "saida.out").write_bytes(b"0" * 2_000_000)
    os.utime(old, (0, 0))
    home = str(world["settings"].home)
    assert cli.main(["limpar-retornos", "--home", home]) == 0
    out = capsys.readouterr().out
    assert "liberaria 2.0 MB" in out and "Nada foi apagado" in out and old.is_dir()
    assert cli.main(["limpar-retornos", "--home", home, "--apagar"]) == 0
    assert "2.0 MB liberados" in capsys.readouterr().out and not old.exists()
    assert cli.main(["limpar-retornos", "--home", home]) == 0
    assert "Nenhuma pasta de retorno sem uso" in capsys.readouterr().out


def test_cleanup_command_on_an_old_database_says_to_upgrade(world, monkeypatch, capsys):
    from sqlalchemy.exc import OperationalError

    from polycalc import cli

    def old_db(*_a, **_k):
        raise OperationalError("SELECT returned_dir", {}, Exception("no such column"))

    monkeypatch.setattr(service, "unused_returns", old_db)
    assert cli.main(["limpar-retornos", "--home", str(world["settings"].home)]) == 1
    assert "rode polycalc db upgrade" in capsys.readouterr().err


def test_cleanup_command_counts_only_what_it_really_deleted(world, tmp_path, monkeypatch, capsys):
    from polycalc import cli

    uid, root, mol = T._package(world)
    used = _return_of(world, _back_zip(world, uid, root, mol, tmp_path, "um"))
    # Entre listar e apagar, a pasta passou a ser usada: a reconferência a deixa, e a contagem diz 0.
    monkeypatch.setattr(service, "unused_returns", lambda *a, **k: [(used, 5)])
    assert cli.main(["limpar-retornos", "--home", str(world["settings"].home), "--apagar"]) == 0
    assert "0 pasta(s) apagada(s): 0.0 MB liberados" in capsys.readouterr().out and used.is_dir()


@pytest.mark.skipif(sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="permissão de pasta: conferida no Unix sem root")
def test_cleanup_command_that_stops_midway_says_what_already_went(world, capsys):
    from polycalc import cli

    base = _returns(world)
    first, second = base / "PIPE-A_1", base / "PIPE-B_1"
    for folder in (first, second):
        (folder / "pac").mkdir(parents=True)
        (folder / "pac" / "saida.out").write_bytes(b"0" * 1_000_000)
        os.utime(folder, (0, 0))
    (second / "pac").chmod(0o555)  # o arquivo lá dentro não pode ser apagado
    try:
        assert cli.main(["limpar-retornos", "--home", str(world["settings"].home), "--apagar"]) == 1
        err = capsys.readouterr().err
        assert "Parei no meio: 1 pasta(s) apagada(s), 1.0 MB liberados" in err and "PIPE-B_1" in err
        assert "Recusado" not in err and not first.exists() and second.is_dir()
    finally:
        (second / "pac").chmod(0o755)
