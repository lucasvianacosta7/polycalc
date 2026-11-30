"""Supervisor, reversão e API do "Atualizar" por tags assinadas.

Usa repositório de origem, espelho bare e worktrees reais (git) e chaves ssh-keygen efêmeras no tmp_path.
"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import sqlite3
import sys
from pathlib import Path

import pytest

from polycalc.services import lab_update as lu
from polycalc.services import updates
from polycalc.services.errors import ServiceError

from .lab_git_helper import HAS_TOOLS, Origin, make_lab, run

ROOT = Path(__file__).resolve().parents[1]
FAKE_SERVER = ROOT / "tests" / "fixtures" / "fake_polycalc_server.py"
pytestmark = pytest.mark.skipif(not HAS_TOOLS or os.name == "nt", reason="precisa de git e ssh-keygen (Linux/macOS)")

MIG = "src/polycalc/db/migrations/versions/{rev}.py"


def migration(rev: str, down: str | None) -> dict:
    return {MIG.format(rev=rev): f'revision = "{rev}"\ndown_revision = {down!r}\n'}


def _load_supervisor():
    spec = importlib.util.spec_from_file_location("polycalc_supervisor", ROOT / "installer" / "supervisor.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _db(home: Path, revision="0005") -> Path:
    home.mkdir(parents=True, exist_ok=True)
    db = home / "polycalc.sqlite3"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
    con.execute("CREATE TABLE dados (x TEXT)")
    con.execute("INSERT INTO alembic_version VALUES (?)", (revision,))
    con.execute("INSERT INTO dados VALUES ('original')")
    con.commit()
    con.close()
    return db


def _sql(db: Path, *stmts: str) -> None:
    con = sqlite3.connect(db)
    for s in stmts:
        con.execute(s)
    con.commit()
    con.close()


def _rev(db: Path) -> str:
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    finally:
        con.close()


def _rows(db: Path) -> list[str]:
    con = sqlite3.connect(db)
    try:
        return [r[0] for r in con.execute("SELECT x FROM dados ORDER BY rowid")]
    finally:
        con.close()


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    """PC do lab com v1.0.0 instalada por setup (bootstrap), banco na revisão 0005 e supervisor de teste."""
    monkeypatch.delenv("POLYCALC_DB_URL", raising=False)
    origin = Origin(tmp_path)
    origin.release("v1.0.0", extra=migration("0005", "0004"))
    lab_git, labo, url = make_lab(tmp_path, origin)
    labo.bootstrap(url)
    layout = lu.Layout(labo.root)
    home = tmp_path / "polycalc_data"
    db = _db(home)
    port = _free_port()
    sup_mod = _load_supervisor()

    def supervisor(health_timeout=8.0):
        return sup_mod.Supervisor(labo.root, home, port, health_timeout=health_timeout,
                                  server_cmd=[sys.executable, str(FAKE_SERVER), str(port)])

    def update_to(tag, behavior="ok", migrates=False):
        extra = migration("0006", "0005") if migrates else {}
        origin.release(tag, behavior=behavior, extra=extra)
        a = layout.active()
        labo.fetch()
        prepared = labo.prepare(tag, current_commit=a["commit"], current_version=a["version"],
                                highest=layout.highest_seen())
        lu.request_switch(layout, Path(prepared["target"]), prepared)
        return Path(prepared["target"])

    return {"origin": origin, "lab_git": lab_git, "lab": labo, "layout": layout, "home": home, "db": db,
            "supervisor": supervisor, "update_to": update_to, "old": Path(os.path.realpath(layout.current))}


def _active(lab) -> str:
    return lab["layout"].active().get("tag")


def test_setup_points_current_to_the_newest_signed_tag(lab):
    assert _active(lab) == "v1.0.0" and lab["layout"].highest_seen() == "1.0.0"
    assert lab["layout"].active()["alembic_head"] == "0005"


def test_supervisor_switches_and_confirms_a_healthy_update(lab):
    new = lab["update_to"]("v1.1.0")
    assert lab["supervisor"]().run(max_cycles=1) == 0
    lay = lab["layout"]
    assert Path(os.path.realpath(lay.current)) == new.resolve() and _active(lab) == "v1.1.0"
    assert Path(os.path.realpath(lay.previous)) == lab["old"]
    last = json.loads((lay.state / "last-update.json").read_text())
    assert last["result"] == "ok" and Path(last["db_backup"]).is_file()
    assert lay.highest_seen() == "1.1.0"


def test_failed_update_after_migration_rolls_back_code_and_database(lab):
    lab["update_to"]("v1.1.0", behavior="migrate_then_crash", migrates=True)
    assert lab["supervisor"]().run(max_cycles=2) == 0
    assert _active(lab) == "v1.0.0" and _rev(lab["db"]) == "0005"
    last = json.loads((lab["layout"].state / "last-update.json").read_text())
    assert last["result"] == "rolled_back" and last["db_restored"]
    kept = list((lab["home"] / "backups").glob("polycalc-falhou-*.db"))
    assert kept and _rev(kept[0]) == "9999"  # o banco migrado não foi descartado


def test_update_without_health_answer_rolls_back(lab):
    lab["update_to"]("v1.1.0", behavior="hang")
    assert lab["supervisor"](health_timeout=2.0).run(max_cycles=2) == 0
    assert _active(lab) == "v1.0.0" and _rev(lab["db"]) == "0005"


def test_supervisor_refuses_a_target_edited_after_prepare(lab):
    """revisão de segurança B4: entre o preparo e a troca, alguém mexe no código: a troca é recusada."""
    new = lab["update_to"]("v1.1.0")
    (new / "src" / "polycalc" / "__init__.py").write_text('__version__ = "1.1.0"\nBEHAVIOR = "ok"\nX = 1\n')
    assert lab["supervisor"]().run(max_cycles=1) == 0
    assert _active(lab) == "v1.0.0"
    assert json.loads((lab["layout"].state / "last-update.json").read_text())["result"] == "refused"


def test_supervisor_refuses_a_folder_without_proof(lab):
    lay = lab["layout"]
    forged = lay.versions / "v9.9.9"
    run(lab["lab"].repo, "git", "worktree", "add", "--detach", str(forged), lay.active()["commit"])
    lay.state.mkdir(exist_ok=True)
    (lay.state / "request.json").write_text(json.dumps({"action": "update", "to": str(forged), "version": "9.9.9"}))
    assert lab["supervisor"]().run(max_cycles=1) == 0
    assert _active(lab) == "v1.0.0" and not lay.previous.exists()


def test_second_rollback_never_moves_forward_nor_restores_an_old_backup(lab):
    """revisão de código B1 (mantido): depois de voltar 1.1 → 1.0, um 2º "Voltar" não ativa a 1.1 nem restaura B0."""
    lay, db = lab["layout"], lab["db"]
    lab["update_to"]("v1.1.0", migrates=True)
    lab["supervisor"]().run(max_cycles=1)
    _sql(db, "UPDATE alembic_version SET version_num = '0006'")
    lu.request_rollback(lay, "0006", confirm_data_loss=True)
    lab["supervisor"]().run(max_cycles=1)
    assert _active(lab) == "v1.0.0" and _rev(db) == "0005"
    _sql(db, "INSERT INTO dados VALUES ('gravado na 1.0 depois da volta')")
    with pytest.raises(ServiceError) as exc:
        lu.request_rollback(lay, "0005", confirm_data_loss=True)
    assert exc.value.code == "ROLLBACK_TO_NEWER" and not (lay.state / "request.json").exists()
    assert _rows(db) == ["original", "gravado na 1.0 depois da volta"]


def test_manual_rollback_needs_confirmation_after_migration(lab):
    lay, db = lab["layout"], lab["db"]
    lab["update_to"]("v1.1.0", migrates=True)
    lab["supervisor"]().run(max_cycles=1)
    _sql(db, "UPDATE alembic_version SET version_num = '0006'", "INSERT INTO dados VALUES ('depois')")
    with pytest.raises(ServiceError) as exc:
        lu.request_rollback(lay, "0006")
    assert exc.value.code == "ROLLBACK_NEEDS_CONFIRMATION"
    lu.request_rollback(lay, "0006", confirm_data_loss=True)
    lab["supervisor"]().run(max_cycles=1)
    assert _active(lab) == "v1.0.0" and _rev(db) == "0005"


def test_manual_rollback_without_migration_keeps_database(lab):
    lay, db = lab["layout"], lab["db"]
    lab["update_to"]("v1.1.0")
    lab["supervisor"]().run(max_cycles=1)
    lu.request_rollback(lay, "0005")
    assert json.loads((lay.state / "request.json").read_text())["restore_backup"] is None
    lab["supervisor"]().run(max_cycles=1)
    assert _active(lab) == "v1.0.0" and _rev(db) == "0005"


def test_after_rollback_the_update_button_does_not_offer_anything_below_the_highest(lab):
    lay = lab["layout"]
    lab["update_to"]("v1.2.0")
    lab["supervisor"]().run(max_cycles=1)
    lu.request_rollback(lay, "0005")
    lab["supervisor"]().run(max_cycles=1)
    lab["origin"].release("v1.1.0")  # versão menor que a maior já aplicada
    labo = lab["lab"]
    a = lay.active()
    info = labo.check(current_commit=a["commit"], current_version=a["version"], highest=lay.highest_seen())
    assert info["newer"] is False


def test_service_check_and_apply_via_subprocess(lab, monkeypatch):
    """O servidor chama bin/lab_git.py por subprocesso (nunca importa o código novo)."""
    lay = lab["layout"]
    (lay.root / "bin").mkdir(exist_ok=True)
    (lay.root / "bin" / "lab_git.py").write_text((ROOT / "installer" / "lab_git.py").read_text())
    lab["origin"].release("v1.1.0")
    info = lu.check(lay)
    assert info["newer"] and info["tag"] == "v1.1.0" and info["current"] == "1.0.0"
    out = lu.apply(lay)
    assert out["tag"] == "v1.1.0" and out["restart"]
    req = json.loads((lay.state / "request.json").read_text())
    assert req["action"] == "update" and req["tag"] == "v1.1.0" and Path(req["to"]).name == "v1.1.0"
    lab["origin"].release("v1.2.0", key=lab["origin"].new_key("intruso"))
    with pytest.raises(ServiceError) as exc:
        lu.check(lay)
    assert exc.value.code == "UPDATE_BAD_SIGNATURE"


def test_installed_mode_turns_off_automatic_update(lab, settings, monkeypatch):
    monkeypatch.setenv("POLYCALC_APP_ROOT", str(lab["layout"].root))
    updates.save_settings(settings, {"auto": True})
    assert updates.startup_check(settings) is None
    st = updates.program_status(settings, fetch=False)
    assert st["kind"] == "lab" and st["installed"] and st["tag"] == "v1.0.0"


@pytest.fixture()
def api(lab, settings, monkeypatch):
    from fastapi.testclient import TestClient

    from polycalc.api.app import create_app
    from polycalc.db import Database
    from polycalc.runners import InlineRunner

    from .conftest import login

    lay = lab["layout"]
    lab["db"].unlink(missing_ok=True)
    (lay.root / "bin").mkdir(exist_ok=True)
    (lay.root / "bin" / "lab_git.py").write_text((ROOT / "installer" / "lab_git.py").read_text())
    monkeypatch.setenv("POLYCALC_APP_ROOT", str(lay.root))
    restarts = []
    monkeypatch.setattr(lu, "schedule_restart", lambda *a, **k: restarts.append(1))
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        me = login(c)
        yield c, me, restarts


def test_api_only_maintainer_updates_and_restart_is_scheduled(api, lab, settings):
    c, me, restarts = api
    lab["origin"].release("v1.1.0")
    assert c.post("/api/updates/program/apply").status_code == 403
    assert c.post("/api/updates/program/rollback", json={}).status_code == 403
    assert c.post("/api/updates/program/apply-file", content=b"x").status_code in (404, 405)  # rota removida
    assert not restarts
    updates.set_maintainer(settings, me["user"]["uid"] if "user" in me else me["uid"])
    st = c.get("/api/updates/program").json()
    assert st["kind"] == "lab" and st["can_update"] and st["latest"] == "v1.1.0"
    r = c.post("/api/updates/program/apply")
    assert r.status_code == 200, r.text
    assert r.json()["tag"] == "v1.1.0" and restarts == [1]
