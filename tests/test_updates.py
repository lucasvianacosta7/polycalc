"""Atualizações do programa (git) e dos pacotes (E20). Repositórios git temporários; nada sai para a rede."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from polycalc.services import updates
from polycalc.services.errors import ServiceError

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git não instalado")


def git(cwd: Path, *args: str) -> str:
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x",
           "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(cwd)}
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout.strip()


@pytest.fixture()
def repos(tmp_path):
    """Um "GitHub" (repositório bare), o clone do lab e um segundo clone que publica as atualizações."""
    remote = tmp_path / "github.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", str(remote), str(seed))
    (seed / "pyproject.toml").write_text("[project]\nname='polycalc'\n")
    (seed / "a.py").write_text("x = 1\n")
    git(seed, "add", ".")
    git(seed, "commit", "-m", "inicio")
    git(seed, "push", "origin", "HEAD:main")
    lab = tmp_path / "lab"
    git(tmp_path, "clone", str(remote), str(lab))
    return {"remote": remote, "seed": seed, "lab": lab}


def publish(repos, text="x = 2\n", message="melhoria"):
    (repos["seed"] / "a.py").write_text(text)
    git(repos["seed"], "commit", "-am", message)
    git(repos["seed"], "push", "origin", "HEAD:main")


def test_ac20_1_up_to_date(settings, repos):
    st = updates.program_status(settings, root=repos["lab"])
    assert st["kind"] == "git" and st["behind"] == 0 and not st["can_update"]
    assert "mais nova" in st["message"]


def test_ac20_1_new_commits_on_github_are_listed_and_applied(settings, repos):
    publish(repos, message="corrige o parser do ORCA")
    st = updates.program_status(settings, root=repos["lab"])
    assert st["behind"] == 1 and st["can_update"] and "corrige o parser do ORCA" in st["new_commits"][0]
    out = updates.apply_update(settings, root=repos["lab"])
    assert out["updated"] and (repos["lab"] / "a.py").read_text() == "x = 2\n" and "Reinicie" in out["message"]
    assert updates.program_status(settings, root=repos["lab"])["behind"] == 0


def test_ac20_1_local_changes_block_the_update(settings, repos):
    publish(repos)
    (repos["lab"] / "a.py").write_text("x = 99  # mudança local\n")
    st = updates.program_status(settings, root=repos["lab"])
    assert not st["can_update"] and st["dirty_files"] == ["a.py"] and "sem commit" in st["message"]
    with pytest.raises(ServiceError):
        updates.apply_update(settings, root=repos["lab"])
    assert (repos["lab"] / "a.py").read_text() == "x = 99  # mudança local\n"


def test_ac20_2_auto_update_is_off_by_default_and_applies_when_on(settings, repos, monkeypatch):
    publish(repos)
    monkeypatch.setattr(updates, "source_root", lambda: repos["lab"])
    assert updates.startup_check(settings) is None
    updates.save_settings(settings, {"auto": True})
    notes = []
    result = updates.startup_check(settings, notify_fn=lambda t, m: notes.append(t))
    assert result["updated"] and notes == ["Atualizado sozinho"]


def test_ac20_3_package_versions_against_the_latest_published():
    latest = {"rdkit": "2026.09.2", "numpy": "0.0.1"}
    rows = {r["name"]: r for r in updates.package_status(fetch=lambda src: latest.get(src[1], "9999.0"))}
    assert rows["RDKit"]["installed"] and rows["RDKit"]["update"] and "fixado" in rows["RDKit"]["note"]
    assert rows["NumPy"]["update"] is False


def test_ac20_3_offline_package_check_reports_instead_of_failing():
    def offline(_src):
        raise OSError("sem rede")
    rows = updates.package_status(fetch=offline)
    assert rows and all(r["error"] == "OSError" and r["latest"] is None for r in rows)


# ---------------------------------------------------------------- só quem mantém o PolyCalc atualiza (revisão de segurança)

@pytest.fixture()
def app_client(settings, repos, monkeypatch):
    from fastapi.testclient import TestClient

    from polycalc.api import create_app
    from polycalc.db import Database
    from polycalc.runners import InlineRunner

    from .conftest import login

    publish(repos)
    monkeypatch.setattr(updates, "source_root", lambda: repos["lab"])
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        me = login(c)
        yield c, me


def test_ac20_4_researcher_who_does_not_maintain_cannot_update(app_client, repos):
    c, _me = app_client
    st = c.get("/api/updates/program").json()
    assert st["behind"] == 1 and st["can_update"] is False and st["maintainer"] is False
    assert "root" not in st and "dirty_files" not in st
    r = c.post("/api/updates/program/apply")
    assert r.status_code == 403 and r.json()["error"]["code"] == "NOT_MAINTAINER"
    assert c.put("/api/updates/settings", json={"auto": True}).status_code == 403
    assert (repos["lab"] / "a.py").read_text() == "x = 1\n"


def test_ac20_4_maintainer_marked_in_the_terminal_can_update(app_client, settings, repos):
    c, me = app_client
    updates.set_maintainer(settings, me["user"]["uid"] if "user" in me else me["uid"])
    st = c.get("/api/updates/program").json()
    assert st["maintainer"] and st["can_update"]
    assert c.post("/api/updates/program/apply").json()["updated"]
    assert (repos["lab"] / "a.py").read_text() == "x = 2\n"
