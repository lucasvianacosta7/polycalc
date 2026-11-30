"""Segurança da API local e do servidor (E00-S02: NFR-SEG-1, NFR-SEG-2; ADR-003; risco R-8).

O app real é usado (sem mock
do middleware); o ``TestClient`` fala com ele como se fosse ``http://127.0.0.1:8765``.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from polycalc.api import app as app_module
from polycalc.api import create_app
from polycalc.config import load_settings
from polycalc.db import Database, Project
from polycalc.runners import InlineRunner

from .conftest import login, make_symlink, requires_bash

LOCAL = "http://127.0.0.1:8765"


@pytest.fixture()
def local_client(tmp_path):
    settings = load_settings(tmp_path / "polycalc_data")
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)))
    with TestClient(app, base_url=LOCAL) as client:
        login(client)  # E11-S01: a API exige sessão; os testes daqui cuidam de Host/Origin
        yield client


def project_count(client) -> int:
    with client.app.state.db.session() as s:
        return s.query(Project).count()


def new_project(client, **headers):
    return client.post("/api/projects", json={"name": "Teste"}, headers=headers)


# ---------------------------------------------------------------- unidade


def test_u1_allowed_hosts():
    assert app_module.allowed_hosts("127.0.0.1", 8765) == {"127.0.0.1:8765", "localhost:8765", "[::1]:8765"}
    assert "10.0.0.5:8765" in app_module.allowed_hosts("10.0.0.5", 8765)
    assert "localhost:8765" in app_module.allowed_hosts("10.0.0.5", 8765)


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"origin": "http://127.0.0.1:8765"}, ("http", "127.0.0.1:8765")),
        ({"origin": "https://evil.example"}, ("https", "evil.example:443")),
        ({"origin": "http://evil.example"}, ("http", "evil.example:80")),
        ({"referer": "http://localhost:8765/#/projects"}, ("http", "localhost:8765")),
        ({"origin": "null"}, ("null", "null")),
        ({}, None),
    ],
)
def test_u2_request_origin(headers, expected):
    assert app_module.request_origin(headers) == expected


@pytest.mark.parametrize(("method", "expected"), [
    ("POST", True), ("PUT", True), ("PATCH", True), ("DELETE", True),
    ("GET", False), ("HEAD", False), ("OPTIONS", False),
])
def test_u3_is_state_changing(method, expected):
    assert app_module.is_state_changing(method) is expected


# ---------------------------------------------------------------- integração


def test_i1_foreign_origin_cannot_change_state(local_client):
    r = new_project(local_client, origin="https://evil.example")
    assert r.status_code == 403
    error = r.json()["error"]
    assert error["code"] == "FORBIDDEN_ORIGIN" and "outro site" in error["message"]
    assert project_count(local_client) == 0


def test_i2_dns_rebinding_host_is_refused(local_client):
    r = new_project(local_client, host="evil.example")
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "FORBIDDEN_HOST"
    assert project_count(local_client) == 0


@pytest.mark.parametrize("origin", ["http://127.0.0.1:8765", "http://localhost:8765"])
def test_i3_polycalc_ui_still_works(local_client, origin):
    host = origin.removeprefix("http://")
    assert new_project(local_client, origin=origin, host=host).status_code == 201


def test_i3_request_without_origin_from_local_tools(local_client):
    assert new_project(local_client).status_code == 201


def test_i4_reads_are_not_blocked_by_origin(local_client):
    r = local_client.get("/api/projects", headers={"origin": "https://evil.example"})
    assert r.status_code == 200


def test_i4b_reads_with_foreign_host_are_refused(local_client):
    # Endurecimento além do design: DNS rebinding também não lê dados.
    assert local_client.get("/api/projects", headers={"host": "evil.example"}).status_code == 403


def test_i5_cli_warns_only_when_exposed():
    from polycalc import cli

    assert cli.serve_warnings("127.0.0.1") == []
    [warning] = cli.serve_warnings("0.0.0.0")
    assert "acessível na rede" in warning


# ---------------------------------------------------------------- bordas


def test_e1_null_origin_is_refused(local_client):
    assert new_project(local_client, origin="null").status_code == 403


def test_e2_other_port_is_refused(local_client):
    assert new_project(local_client, host="127.0.0.1:9999").status_code == 403


@pytest.mark.parametrize("host", ["LOCALHOST:8765", "[::1]:8765"])
def test_e3_host_variants_are_accepted(local_client, host):
    assert new_project(local_client, host=host).status_code == 201


def test_e4_https_origin_on_http_server_is_refused(local_client):
    assert new_project(local_client, origin="https://127.0.0.1:8765").status_code == 403


def test_e5_options_from_foreign_origin_does_nothing(local_client):
    r = local_client.options("/api/projects", headers={
        "origin": "https://evil.example", "access-control-request-method": "POST"})
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}
    assert project_count(local_client) == 0


# ================================================================ E00-S04
# Escrita atômica, caminhos confinados e quoting no shell (NFR-CONF-3, NFR-SEG-4, NFR-SEG-5; R-7).

import shlex  # noqa: E402
import subprocess  # noqa: E402

from polycalc.pipeline import inputs  # noqa: E402
from polycalc.pipeline.schema import default_config, validate_config  # noqa: E402

MALICIOUS = "--acc 0.5; rm -rf ~"


def xtb_params(**overrides):
    prm = dict(default_config()["stages"]["xtb"]["params"])
    prm.update(overrides)
    return prm


def test_s04_u1_extra_args_are_separate_quoted_tokens():
    line = inputs.xtb_flags(xtb_params(extra_args=MALICIOUS), opt=True)
    tokens = shlex.split(line)
    assert tokens[-5:] == ["--acc", "0.5;", "rm", "-rf", "~"]
    assert "'0.5;'" in line and "'~'" in line


def test_s04_u2_substitutions_stay_literal():
    line = inputs.xtb_flags(xtb_params(extra_args="--name $(whoami) `id`"), opt=True)
    assert shlex.split(line)[-3:] == ["--name", "$(whoami)", "`id`"]
    assert "'$(whoami)'" in line and "'`id`'" in line


def test_s04_u3_import_paths_are_confined(tmp_path):
    from polycalc.services.calculations import resolve_folder

    root = tmp_path / "raiz"
    (root / "sub" / "pasta").mkdir(parents=True)
    outside = tmp_path / "fora"
    outside.mkdir()
    make_symlink(root / "atalho", outside, is_dir=True)
    make_symlink(root / "interno", root / "sub", is_dir=True)
    assert resolve_folder(root, "sub/pasta") == root / "sub" / "pasta"
    assert resolve_folder(root, "../fora") is None
    assert resolve_folder(root, str(outside)) is None
    assert resolve_folder(root, "atalho") is None
    assert resolve_folder(root, "interno/pasta") is not None  # E4: link interno é aceito


def test_s04_u4_atomic_write_leaves_nothing_on_failure(tmp_path, monkeypatch):
    from polycalc import files

    target = tmp_path / "run.sh"
    target.write_text("versão anterior")

    def boom(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(files.os, "replace", boom)
    with pytest.raises(OSError):
        files.atomic_write_text(target, "novo")
    assert target.read_text() == "versão anterior"
    assert list(tmp_path.glob("*.tmp")) == []


def test_s04_u4_atomic_write_success(tmp_path):
    from polycalc import files

    files.atomic_write_text(tmp_path / "a.txt", "conteúdo")
    assert (tmp_path / "a.txt").read_text() == "conteúdo" and list(tmp_path.glob("*.tmp")) == []


@requires_bash
def test_s04_u5_submit_script_profile_values_are_escaped():
    script = inputs.submit_script("slurm", "PIPE-1", {
        "modules": "orca/6.1.1, x; rm -rf ~", "binaries": {"ORCA": '/opt/$(id)/"orca"'},
        "partition": "gpu", "ntasks": 4})
    assert "module load 'x; rm -rf ~'" in script
    assert 'export ORCA="/opt/\\$(id)/\\"orca\\""' in script
    assert subprocess.run(["bash", "-n"], input=script, text=True).returncode == 0


@pytest.mark.parametrize("field", ["partition", "account", "walltime"])
def test_s04_u6_scheduler_directives_reject_line_breaks(settings, field):
    from polycalc.pipeline import environment as env

    with pytest.raises(ValueError):
        env.save_profile(settings, {"name": "lab", "host": "h", "username": "u", field: "gpu\nrm -rf ~"})


@requires_bash
def test_s04_i1_run_script_passes_malicious_args_as_text(tmp_path):
    record = tmp_path / "args.txt"
    fake = tmp_path / "xtb"
    fake.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > {shlex.quote(str(record))}\n')
    fake.chmod(0o755)
    work = tmp_path / "mol"
    (work.parent / "00_ff").mkdir()
    (work.parent / "00_ff" / "geom.xyz").write_text("1\n\nH 0 0 0\n")
    work.mkdir()
    canary = tmp_path / "canario"
    body = inputs.xtb_stage_script(xtb_params(extra_args=f"--x $(touch {canary}); touch {canary}"))
    subprocess.run(["bash", "-c", body], cwd=work, env={"XTB": str(fake), "PATH": "/usr/bin:/bin"}, check=False)
    assert not canary.exists()
    args = record.read_text().splitlines()
    # shlex separa por espaço: "$(touch" e "<caminho>);" chegam como argumentos literais.
    assert "$(touch" in args and f"{canary});" in args


def test_s04_e1_empty_extra_args_add_nothing():
    base = shlex.split(inputs.xtb_flags(xtb_params(extra_args=""), opt=True))
    assert shlex.split(inputs.xtb_flags(xtb_params(extra_args="   "), opt=True)) == base


def test_s04_e2_unbalanced_quotes_are_a_validation_error():
    config = default_config()
    config["stages"]["xtb"]["params"]["extra_args"] = "--acc '0.5"
    _, errors, _ = validate_config(config)
    assert any("Argumentos extras" in e for e in errors)


@requires_bash
def test_s04_e3_odd_material_name_in_run_script():
    from .conftest import with_user_choices

    config, errors, _ = validate_config(with_user_choices(default_config()))
    assert not errors
    script = inputs.run_script("PIPE-1", "x", "agora", config, ['PTQ 10 "beta"_N1'], {'PTQ 10 "beta"_N1': 0})
    assert subprocess.run(["bash", "-n"], input=script, text=True).returncode == 0
    assert shlex.quote('PTQ 10 "beta"_N1') in script


# ---------------------------------------------------------------- memória e Open MPI no PBS


@requires_bash
def test_pbs_mem_pbs_header_requests_memory_and_oversubscribe():
    script = inputs.submit_script("pbs", "PIPE-12345678", {
        "ntasks": 24, "walltime": "48:00:00", "mem": "64GB", "binaries": {"ORCA": "/opt/orca/orca"}})
    lines = script.splitlines()
    assert "#PBS -l mem=64gb" in lines and "#PBS -l nodes=1:ppn=24" in lines
    assert "export OMPI_MCA_rmaps_base_oversubscribe=1" in lines and 'export ORCA="/opt/orca/orca"' in lines
    # diretivas antes do primeiro comando (o PBS para de ler #PBS no primeiro comando) e export antes do run.sh
    first_cmd = next(i for i, l in enumerate(lines) if l and not l.startswith("#"))
    assert lines.index("#PBS -l mem=64gb") < first_cmd
    assert lines.index("export OMPI_MCA_rmaps_base_oversubscribe=1") < lines.index("bash run.sh")
    assert subprocess.run(["bash", "-n"], input=script, text=True).returncode == 0


def test_pbs_mem_pbs_without_memory_and_slurm_unchanged():
    pbs = inputs.submit_script("pbs", "PIPE-12345678", {"ntasks": 4})
    assert "#PBS -l mem=" not in pbs and "export OMPI_MCA_rmaps_base_oversubscribe=1" in pbs
    slurm = inputs.submit_script("slurm", "PIPE-12345678", {"ntasks": 4, "mem": "64gb"})
    assert "mem" not in slurm and "OMPI_MCA" not in slurm


@pytest.mark.parametrize("value", ["64gb\nrm -rf ~", "64 gb", "64", "gb", "0gb", "64gb; id", "-1gb", "64GiB"])
def test_pbs_mem_memory_rejects_anything_but_integer_and_unit(settings, value):
    from polycalc.pipeline import environment as env

    with pytest.raises(ValueError):
        env.save_profile(settings, {"name": "lab", "host": "h", "username": "u", "scheduler": "pbs", "mem": value})
    with pytest.raises(ValueError):
        inputs.submit_script("pbs", "PIPE-1", {"mem": value})


def test_pbs_mem_memory_is_saved_in_profile(settings):
    from polycalc.pipeline import environment as env

    env.save_profile(settings, {"name": "pbs1", "host": "h", "username": "u", "scheduler": "pbs", "mem": "120GB"})
    assert env.get_profile(settings, "pbs1")["mem"] == "120gb"
    assert next(p for p in env.list_profiles(settings) if p["name"] == "pbs1")["mem"] == "120gb"
    env.save_profile(settings, {"name": "sem", "host": "h", "username": "u", "scheduler": "pbs"})
    assert env.get_profile(settings, "sem")["mem"] is None


def test_pbs_mem_saving_the_profile_keeps_the_memory(settings):
    """revisão de código B1: salvar o perfil de novo não apaga a memória; só um valor vazio explícito apaga."""
    from polycalc.pipeline import environment as env

    base = {"name": "pbs1", "host": "h", "username": "u", "scheduler": "pbs"}
    env.save_profile(settings, {**base, "mem": "64gb"})
    env.save_profile(settings, {**base, "mem": "64gb", "ntasks": 24})  # como a tela envia (campo preenchido)
    assert env.get_profile(settings, "pbs1")["mem"] == "64gb"
    env.save_profile(settings, {**base, "ntasks": 12})  # cliente sem o campo (tela antiga, script)
    assert env.get_profile(settings, "pbs1")["mem"] == "64gb"
    env.save_profile(settings, {**base, "mem": "96gb"})
    assert env.get_profile(settings, "pbs1")["mem"] == "96gb"
    env.save_profile(settings, {**base, "mem": ""})  # a pessoa apagou o campo na tela
    assert env.get_profile(settings, "pbs1")["mem"] is None


def test_pbs_mem_profile_form_has_memory_in_gb():
    """revisão de código B1 / revisão de UX A1: a tela tem "Memória total (GB)" e envia "<n>gb"; o vazio mantém valor em outra unidade."""
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "src/polycalc/web/assets/pipeline.js").read_text(encoding="utf-8")
    form = js[js.index("function profileForm"):js.index("async function scheduleCard")]
    assert '"Memória total (GB)"' in form and 'name: "mem", type: "number", min: 1, step: 1' in form
    assert "data.mem = data.mem ? `${data.mem}gb` : memOther;" in form
