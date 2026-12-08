"""Vigia dos cálculos remotos, avisos, tabela automática e gatilho por e-mail (E16-S02, E16-S03: AC-16-4..10).

SSH, SCP e IMAP são falsos no limite da conexão; nenhum programa externo roda.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.db import Database, PipelineRun
from polycalc.pipeline import environment as env
from polycalc.pipeline import inputs, mail, notify, watcher
from polycalc.pipeline.schema import default_config
from polycalc.runners import InlineRunner

from .conftest import login

pytest.importorskip("rdkit")

FUR = "[*:1]c1ccc([*:2])o1"
PROFILE = {"name": "pbs1", "host": "cluster.exemplo", "username": "pesquisador", "auth": "key",
           "scheduler": "slurm", "remote_dir": "/scratch/pesquisador"}


class FakeConn:
    """Cluster de mentira: responde ao sbatch, ao status do pacote, ao squeue e ao sacct."""

    instances: list["FakeConn"] = []

    def __init__(self, status="running", squeue="", sacct="", fail_connect=False):
        self.status, self.squeue, self.sacct = status, squeue, sacct
        self.commands, self.downloads, self.levels = [], [], []
        FakeConn.instances.append(self)

    def put_dir(self, local, remote_parent):
        pass

    def get_results(self, remote, local_parent, level="summary"):
        """Como a busca de verdade, traz o status de cada etapa (``.polycalc_status``) que o cluster tem."""
        self.downloads.append(remote)
        self.levels.append(level)
        for line in str(self.status).splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0].count("/") == 2:
                target = Path(local_parent) / Path(remote).name / parts[0]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(parts[1] + "\n")

    def run(self, command, timeout=120):
        self.commands.append(command)
        if "sbatch" in command:
            return 0, "Submitted batch job 4242\n", ""
        if "squeue" in command:
            return 0, self.squeue, ""
        if "sacct" in command:
            return 0, self.sacct, ""
        if ".polycalc_status" in command:
            return 0, self.status, ""
        return 0, "", ""


@pytest.fixture()
def world(settings, monkeypatch):
    env.save_profile(settings, PROFILE)
    conn = FakeConn()
    monkeypatch.setattr(env, "connect", lambda profile: conn)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        yield {"app": app, "client": c, "conn": conn, "settings": settings, "db": app.state.db}


def remote_pipeline(world, name="FUR"):
    c = world["client"]
    project = c.post("/api/projects", json={"name": "Cluster"}).json()["uid"]
    cfg = default_config()
    for sid in ("xtb", "dft", "stda", "tddft"):
        cfg["stages"][sid]["enabled"] = False
    cfg["stages"]["xtb"]["enabled"] = True
    cfg["stages"]["oligomer"]["params"]["n_units"] = [1]
    cfg["stages"]["desc"]["params"]["modules"] = ["rdkit"]
    out = c.post("/api/pipeline/batch", json={"project_uid": project, "mode": "remote", "profile": "pbs1",
                                              "config": cfg, "polymers": [{"name": name, "smiles": FUR}]}).json()
    assert out["created"], out
    return project, out["created"][0]["uid"]


def finished(world, uid) -> str:
    """Status do cluster com o run.sh no fim e a etapa xTB concluída em cada oligômero (o pacote terminou bem).

    Só "completed" no pacote, sem o status das etapas, é o job que saiu sem resultado: não conta como sucesso."""
    with world["db"].session() as s:
        mols = list(s.query(PipelineRun).filter_by(uid=uid).one().molecule_dirs)
    return "completed\n" + "".join(f"{m}/01_xtb/.polycalc_status completed\n" for m in mols)


def pipeline_row(world, uid):
    with world["db"].session() as s:
        p = s.query(PipelineRun).filter_by(uid=uid).one()
        return {"status": p.status, "errors": list(p.errors or []), "job": p.remote_job_id}


def notifications(world):
    return world["client"].get("/api/notifications").json()


# ---------------------------------------------------------------- AC-16-4


@pytest.mark.parametrize("state", ["FAILED", "TIMEOUT", "CANCELLED", "OUT_OF_MEMORY", "NODE_FAIL"])
def test_ac16_4_job_that_left_the_queue_without_finishing_is_failed_and_partial_results_are_fetched(world, state):
    _, uid = remote_pipeline(world)
    assert pipeline_row(world, uid)["status"] == "submitted" and pipeline_row(world, uid)["job"] == "4242"
    world["conn"].status, world["conn"].squeue, world["conn"].sacct = "running\n", "", f"{state}\n"
    from polycalc.pipeline import service

    result = service.refresh_remote(world["db"], world["settings"], uid)
    row = pipeline_row(world, uid)
    assert row["status"] == "failed" and any(state in e for e in row["errors"])
    assert world["conn"].downloads, "o que já existe deve ser baixado"
    # o padrão é trazer só os resumos; na falha vêm também os logs de erro, para o diagnóstico (E17, AC-17-7)
    assert world["conn"].levels == ["summary", "diagnosis"]
    assert result["overall"] == "failed"


def test_ac16_4_running_job_in_the_queue_stays_running(world):
    _, uid = remote_pipeline(world)
    world["conn"].status, world["conn"].squeue = "running\n", "RUNNING\n"
    from polycalc.pipeline import service

    service.refresh_remote(world["db"], world["settings"], uid)
    assert pipeline_row(world, uid)["status"] == "running"
    assert not world["conn"].downloads


def test_ac16_4_scheduler_state_reads_squeue_first_then_sacct():
    conn = FakeConn(squeue="", sacct="COMPLETED\n")
    assert watcher.scheduler_state(conn, {"scheduler": "slurm"}, "4242") == "COMPLETED"
    conn = FakeConn(squeue="PENDING\n", sacct="COMPLETED\n")
    assert watcher.scheduler_state(conn, {"scheduler": "slurm"}, "4242") == "PENDING"
    assert watcher.scheduler_state(FakeConn(), {"scheduler": "pbs"}, "4242") is None  # qstat sem resposta clara
    assert watcher.scheduler_state(FakeConn(), {"scheduler": "slurm"}, "4242; rm -rf /") is None  # só dígitos


# ---------------------------------------------------------------- AC-16-11 (PBS)

QSTAT_RUNNING = "Job Id: 4242.pbs1\n    Job_Name = pc-ABCD\n    job_state = R\n    queue = batch\n"
QSTAT_DONE = "Job Id: 4242.pbs1\n    job_state = C\n    exit_status = 0\n"
QSTAT_KILLED = "Job Id: 4242.pbs1\n    job_state = C\n    exit_status = 271\n"
QSTAT_PRO_FAILED = "Job Id: 4242.pbs1\n    job_state = F\n    Exit_status = 1\n"
QSTAT_XML = "<Data><Job><Job_Id>4242.pbs1</Job_Id><job_state>C</job_state><exit_status>-11</exit_status></Job></Data>"


class PBSConn(FakeConn):
    """Responde ao qsub e ao qstat: ``qstat`` é o texto de ``qstat -f``; ``history`` o de ``qstat -xf``."""

    def __init__(self, qstat=("", 0), history=("", 1), **kw):
        super().__init__(**kw)
        self.qstat, self.history = qstat, history

    def run(self, command, timeout=120):
        if "qsub" in command:
            self.commands.append(command)
            return 0, "4242.pbs1\n", ""
        if "qstat -xf" in command:
            self.commands.append(command)
            return self.history[1], self.history[0], ""
        if "qstat -f" in command:
            self.commands.append(command)
            return self.qstat[1], self.qstat[0], ""
        return super().run(command, timeout)


PBS = {"scheduler": "pbs"}


@pytest.mark.parametrize(("qstat", "history", "expected"), [
    ((QSTAT_RUNNING, 0), ("", 1), "RUNNING"),
    (("Job Id: 1\n    job_state = Q\n", 0), ("", 1), "PENDING"),
    ((QSTAT_DONE, 0), ("", 1), "COMPLETED"),
    ((QSTAT_KILLED, 0), ("", 1), "FAILED exit_status=271"),
    (("qstat: 4242.pbs1 Job has finished, use -x or -H to obtain historical job information", 35),
     (QSTAT_PRO_FAILED, 0), "FAILED exit_status=1"),
    (("qstat: Unknown Job Id Error 4242.pbs1", 153), (QSTAT_XML, 0), "FAILED exit_status=-11"),
    (("qstat: Unknown Job Id Error 4242.pbs1", 153), ("qstat: Unknown Job Id Error 4242.pbs1", 153), "NOT_IN_QUEUE"),
    (("qstat: cannot connect to server pbs1 (errno=111)", 111), ("", 111), None),
])
def test_ac16_11_pbs_state_from_qstat(qstat, history, expected):
    conn = PBSConn(qstat=qstat, history=history)
    assert watcher.scheduler_state(conn, PBS, "4242.pbs1") == expected
    assert all("'" in c or "4242.pbs1" in c for c in conn.commands)


def test_ac16_11_pbs_job_id_is_validated_before_reaching_the_shell():
    conn = PBSConn()
    assert watcher.scheduler_state(conn, PBS, "4242.pbs1; rm -rf /") is None
    assert watcher.scheduler_state(conn, PBS, "$(reboot)") is None
    assert conn.commands == []


@pytest.fixture()
def pbs_world(settings, monkeypatch):
    env.save_profile(settings, {**PROFILE, "scheduler": "pbs"})
    conn = PBSConn(qstat=(QSTAT_RUNNING, 0))
    monkeypatch.setattr(env, "connect", lambda profile: conn)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        yield {"app": app, "client": c, "conn": conn, "settings": settings, "db": app.state.db}


def test_ac16_11_pbs_job_killed_by_the_queue_is_failed_with_partial_results(pbs_world):
    from polycalc.pipeline import service

    _, uid = remote_pipeline(pbs_world)
    assert pipeline_row(pbs_world, uid)["job"] == "4242.pbs1"
    pbs_world["conn"].status = "running\n"
    service.refresh_remote(pbs_world["db"], pbs_world["settings"], uid)
    assert pipeline_row(pbs_world, uid)["status"] == "running"
    pbs_world["conn"].qstat = (QSTAT_KILLED, 0)
    result = service.refresh_remote(pbs_world["db"], pbs_world["settings"], uid)
    row = pipeline_row(pbs_world, uid)
    assert result["overall"] == "failed" and row["status"] == "failed"
    assert "exit_status=271" in row["errors"][0] and pbs_world["conn"].downloads


def test_ac16_11_pbs_job_forgotten_by_the_server_fails_unless_the_package_finished(pbs_world):
    from polycalc.pipeline import service

    _, uid = remote_pipeline(pbs_world)
    gone = ("qstat: Unknown Job Id Error 4242.pbs1", 153)
    pbs_world["conn"].status, pbs_world["conn"].qstat, pbs_world["conn"].history = "running\n", gone, gone
    service.refresh_remote(pbs_world["db"], pbs_world["settings"], uid)
    row = pipeline_row(pbs_world, uid)
    assert row["status"] == "failed" and "não está mais na fila" in row["errors"][0]


def test_ac16_11_job_that_finished_between_the_two_checks_is_not_marked_failed(pbs_world):
    """O pacote termina depois da 1ª leitura do status e antes do qstat: vale o status do pacote."""
    from polycalc.pipeline import service

    _, uid = remote_pipeline(pbs_world)
    conn = pbs_world["conn"]
    conn.status, conn.qstat, conn.history = "running\n", ("qstat: Unknown Job Id Error 4242.pbs1", 153), ("", 153)
    original = conn.run

    def run(command, timeout=120):
        out = original(command, timeout)
        if "qstat -xf" in command:
            conn.status = "completed\n"  # o run.sh gravou "completed" logo depois
        return out

    conn.run = run
    result = service.refresh_remote(pbs_world["db"], pbs_world["settings"], uid)
    assert result["overall"] == "completed" and pipeline_row(pbs_world, uid)["status"] != "failed"


def test_ac16_11_pbs_mail_subject_and_directives():
    assert mail.job_ids_from_subject("PBS JOB 4242.pbs1") == ["4242"]
    assert mail.job_ids_from_subject("PBS Job 17.srv e Slurm Job_id=9 Ended") == ["17", "9"]
    assert mail.job_ids_from_subject("PBS JOB abc; rm -rf /") == []
    assert watcher.job_number("4242.pbs1") == "4242" == watcher.job_number("4242") and watcher.job_number(None) == ""
    script = inputs.submit_script("pbs", "PIPE-12345678", {**PROFILE, "notify_email": "pesquisador@exemplo.org"})
    assert "#PBS -m ae" in script and "#PBS -M pesquisador@exemplo.org" in script
    assert "#PBS -m" not in inputs.submit_script("pbs", "PIPE-12345678", PROFILE)


def test_ac16_11_mail_trigger_matches_pbs_job_by_number(pbs_world):
    _, uid = remote_pipeline(pbs_world)
    pbs_world["conn"].status = "running\n"
    assert watcher.on_job_ids(pbs_world["db"], pbs_world["settings"], ["4242"]) == 1
    assert watcher.on_job_ids(pbs_world["db"], pbs_world["settings"], ["999"]) == 0


# ---------------------------------------------------------------- AC-16-5


def test_ac16_5_when_the_package_finishes_it_is_imported_a_table_is_built_and_the_user_is_told(world):
    project, uid = remote_pipeline(world)
    world["conn"].status = finished(world, uid)
    from polycalc.pipeline import service

    service.refresh_remote(world["db"], world["settings"], uid)
    assert pipeline_row(world, uid)["status"] in ("completed", "completed_with_warnings")
    datasets = world["client"].get(f"/api/projects/{project}/datasets").json()
    assert len(datasets) == 1 and "FUR" in datasets[0]["name"]
    news = notifications(world)
    assert [n["kind"] for n in news] == ["finished"]
    assert news[0]["project_uid"] == project and news[0]["pipeline_uid"] == uid
    assert news[0]["link"].startswith("#/") and "FUR" in news[0]["title"]


def test_ac16_5_a_failed_run_also_notifies_with_the_reason(world):
    _, uid = remote_pipeline(world)
    world["conn"].squeue, world["conn"].sacct = "", "TIMEOUT\n"
    from polycalc.pipeline import service

    service.refresh_remote(world["db"], world["settings"], uid)
    news = notifications(world)
    assert [n["kind"] for n in news] == ["failed"] and "TIMEOUT" in news[0]["message"]



@pytest.mark.parametrize("ending", ["completed", "failed"])
def test_ac16_5_notices_name_the_profile_and_folder_but_never_the_remote_path(world, ending):
    """O caminho remoto traz o usuário do cluster; o aviso (tela, central e e-mail do vigia) diz só perfil e pasta."""
    _, uid = remote_pipeline(world)
    if ending == "completed":
        world["conn"].status = finished(world, uid)
    else:
        world["conn"].squeue, world["conn"].sacct = "", "TIMEOUT\n"
    from polycalc.pipeline import service

    service.refresh_remote(world["db"], world["settings"], uid)
    with world["db"].session() as s:
        remote_dir = s.query(PipelineRun).filter_by(uid=uid).one().remote_dir
    assert remote_dir and remote_dir.startswith(PROFILE["remote_dir"])
    news = notifications(world)
    assert len(news) == 1
    text = news[0]["title"] + " " + news[0]["message"]
    assert remote_dir not in text and PROFILE["remote_dir"] not in text and PROFILE["username"] not in text
    assert "computador de cálculo “pbs1”" in text and remote_dir.rsplit("/", 1)[-1] in text


def test_ac16_5_partial_collection_error_reaches_the_failed_notice_without_the_remote_path(world, monkeypatch):
    """Venustas (#47 r1): se a coleta parcial também falha, o stderr do cd/tar cita a pasta remota com o usuário. O aviso
    "falhou" e o erro gravado no pipeline dizem só que os parciais não vieram; o original fica no log local."""
    _, uid = remote_pipeline(world)
    world["conn"].squeue, world["conn"].sacct = "", "TIMEOUT\n"

    def broken(remote, local_parent, level="summary"):
        raise env.RemoteError(f"Falha ao buscar resultados: cd: {remote}: No such file or directory "
                              f"({PROFILE['username']}@{PROFILE['host']})")

    monkeypatch.setattr(world["conn"], "get_results", broken)
    from polycalc.pipeline import service

    service.refresh_remote(world["db"], world["settings"], uid)
    news = notifications(world)
    assert [n["kind"] for n in news] == ["failed"]
    text = news[0]["message"] + " " + " ".join(pipeline_row(world, uid)["errors"])
    assert "TIMEOUT (e não consegui baixar os resultados parciais)" in text
    assert "vieram só os arquivos pequenos" not in text      # Venustas (#47 r2): nada veio, não dizer que veio
    for private in (PROFILE["remote_dir"], PROFILE["username"], PROFILE["host"], "No such file"):
        assert private not in text


def test_ac16_6_watch_error_notice_has_no_remote_path_user_or_host(world, monkeypatch):
    _, uid = remote_pipeline(world)

    def boom(db, settings, uid, conn=None):
        raise ValueError(f"não li {PROFILE['remote_dir']}/pacote/status em {PROFILE['username']}@{PROFILE['host']}")

    monkeypatch.setattr(watcher.service, "refresh_remote", boom)
    report = watcher.tick(world["db"], world["settings"])
    news = [n for n in notifications(world) if n["kind"] == "watch_error"]
    assert len(news) == 1 and len(report["errors"]) == 1
    text = news[0]["message"] + " " + report["errors"][0]["error"]
    assert "<pasta remota>/pacote/status" in text and "<usuário>@<computador de cálculo>" in text
    for private in (PROFILE["remote_dir"], PROFILE["username"], PROFILE["host"]):
        assert private not in text


def test_scrub_remote_leaves_ordinary_words_alone():
    profile = {"remote_dir": "/scratch/ana/", "username": "ana", "host": "hpc.exemplo"}
    assert env.scrub_remote("/scratch/ana/P1 banana ana@hpc.exemplo", profile) == \
        "<pasta remota>/P1 banana <usuário>@<computador de cálculo>"
    assert env.scrub_remote("texto qualquer", None) == "texto qualquer"


# ---------------------------------------------------------------- AC-16-6


def test_ac16_6_tick_checks_only_pending_remote_pipelines_and_isolates_errors(world, monkeypatch):
    _, ok_uid = remote_pipeline(world, "FUR")
    _, bad_uid = remote_pipeline(world, "FUR")
    calls = []

    def fake_refresh(db, settings, uid, conn=None):
        calls.append(uid)
        if uid == bad_uid:
            raise env.RemoteError("Conexão recusada")
        return {"overall": "running", "status": "running"}

    monkeypatch.setattr(watcher.service, "refresh_remote", fake_refresh)
    report = watcher.tick(world["db"], world["settings"])
    assert sorted(calls) == sorted([ok_uid, bad_uid])
    assert report["checked"] == 2 and len(report["errors"]) == 1
    kinds = [n["kind"] for n in notifications(world)]
    assert kinds == ["watch_error"]
    watcher.tick(world["db"], world["settings"])  # mesma falha de novo: não repete o aviso
    assert [n["kind"] for n in notifications(world)] == ["watch_error"]


def test_ac16_6_finished_pipelines_are_not_checked_again(world, monkeypatch):
    _, uid = remote_pipeline(world)
    world["conn"].status = finished(world, uid)
    from polycalc.pipeline import service

    service.refresh_remote(world["db"], world["settings"], uid)
    calls = []
    monkeypatch.setattr(watcher.service, "refresh_remote", lambda *a, **k: calls.append(a))
    assert watcher.tick(world["db"], world["settings"])["checked"] == 0 and calls == []


# ---------------------------------------------------------------- AC-16-7


def test_ac16_7_notifications_can_be_marked_as_read_and_respect_project_visibility(world, settings):
    project, uid = remote_pipeline(world)
    world["conn"].status = finished(world, uid)
    from polycalc.pipeline import service

    service.refresh_remote(world["db"], world["settings"], uid)
    c = world["client"]
    assert len(c.get("/api/notifications").json()) == 1 and c.get("/api/notifications").json()[0]["read"] is False
    assert c.post("/api/notifications/read", json={}).status_code == 200
    assert c.get("/api/notifications").json()[0]["read"] is True
    # outro pesquisador não vê aviso de projeto privado alheio
    c.post(f"/api/projects/{project}/visibility", json={"visibility": "private"})
    other = TestClient(world["app"])
    with other:
        login(other, "Bruno")
        assert other.get("/api/notifications").json() == []


def test_ac16_7_desktop_notification_never_goes_through_a_shell_and_can_be_turned_off(monkeypatch):
    calls = []
    monkeypatch.setattr(notify.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)))
    monkeypatch.setattr(notify.platform_mod, "os_name", lambda: "macos")
    monkeypatch.setenv("POLYCALC_DESKTOP_NOTIFY", "1")
    notify.desktop('Termi"nou; rm -rf', 'FUR "N=1" \\ $(x)')
    cmd, kw = calls[0]
    assert isinstance(cmd, list) and cmd[0] == "osascript" and kw.get("shell") is not True
    assert cmd[-1] == r'display notification "FUR \"N=1\" \\ $(x)" with title "Termi\"nou; rm -rf"'
    monkeypatch.setenv("POLYCALC_DESKTOP_NOTIFY", "0")
    calls.clear()
    notify.desktop("x", "y")
    assert calls == []


# ---------------------------------------------------------------- AC-16-10


def test_ac16_10_background_watcher_checks_once_on_open_and_not_on_every_wake(settings, monkeypatch):
    env.save_profile(settings, PROFILE)
    seen, checked = [], []
    monkeypatch.setattr(watcher, "tick", lambda db, s: seen.append(1) or {"checked": 0, "errors": []})
    monkeypatch.setattr(watcher, "check", lambda db, s, uids: checked.append(list(uids)) or {"checked": 0, "errors": []})
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"}, watch_interval=0.05)
    with TestClient(app):
        deadline = time.time() + 2
        while not seen and time.time() < deadline:
            time.sleep(0.05)
        time.sleep(0.4)  # vários despertares
    assert seen == [1], "uma consulta ao abrir"
    assert checked == [], "sem pipeline vencido nem e-mail, despertar não acessa o cluster"


def test_ac16_10_watcher_is_off_when_the_interval_is_zero(settings, monkeypatch):
    seen = []
    monkeypatch.setattr(watcher, "tick", lambda db, s: seen.append(1))
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"}, watch_interval=0)
    with TestClient(app):
        time.sleep(0.2)
    assert seen == []


# ---------------------------------------------------------------- AC-16-14 (consulta espaçada)

from datetime import datetime, timedelta, timezone  # noqa: E402

T0 = datetime(2026, 11, 13, 8, 0, tzinfo=timezone.utc)
CFG = {"enabled": True, "first_fraction": 0.5, "min_hours": 2.0, "max_hours": 12.0}


@pytest.mark.parametrize(("text", "hours"), [
    ("24:00:00", 24), ("96:00:00", 96), ("4-00:00:00", 96), ("1-12", 36), ("30:00", 0.5), ("90", 1.5),
    ("", 24), (None, 24), ("lixo", 24), ("480:00:00", 480)])
def test_ac16_14_walltime_hours(text, hours):
    assert watcher.walltime_hours(text) == pytest.approx(hours)


def test_ac16_14_first_check_after_half_the_walltime_then_doubling_up_to_the_cap():
    first = watcher.next_check(T0, 24, CFG, None, 0)
    assert first == T0 + timedelta(hours=12)
    assert watcher.next_check(T0, 1, CFG, None, 0) == T0 + timedelta(hours=2), "nunca antes do intervalo inicial"
    gaps, last, n = [], first, 1
    for _ in range(6):
        nxt = watcher.next_check(T0, 24, CFG, last, n)
        gaps.append((nxt - last).total_seconds() / 3600)
        last, n = nxt, n + 1
    assert gaps == [2, 4, 8, 12, 12, 12]
    # um job de 20 h: no 1º dia, no máximo poucas consultas (e nenhuma antes de 12 h)
    times, last, n = [first], first, 1
    while last < T0 + timedelta(hours=24):
        last = watcher.next_check(T0, 24, CFG, last, n)
        n += 1
        times.append(last)
    assert sum(t <= T0 + timedelta(hours=24) for t in times) <= 4


def test_ac16_14_a_check_on_open_does_not_bring_the_first_scheduled_check_forward():
    opened = T0 + timedelta(hours=1)
    assert watcher.next_check(T0, 24, CFG, opened, 1) == T0 + timedelta(hours=12)


def test_ac16_14_schedule_defaults_validation_and_api(world, monkeypatch):
    settings, c = world["settings"], world["client"]
    monkeypatch.setattr(watcher, "os_name", lambda: "macos")
    assert watcher.load_schedule(settings)["enabled"] is False, "no Mac a reserva vem desligada"
    monkeypatch.setattr(watcher, "os_name", lambda: "linux")
    assert watcher.load_schedule(settings)["enabled"] is True, "no Linux do laboratório vem ligada"
    for bad in ({"first_fraction": 0}, {"min_hours": 0.1}, {"min_hours": 10, "max_hours": 5}, {"max_hours": 500}):
        assert c.put("/api/watch/schedule", json=bad).status_code == 400
    r = c.put("/api/watch/schedule", json={"enabled": False, "first_fraction": 0.8, "min_hours": 3, "max_hours": 24})
    assert r.status_code == 200 and c.get("/api/watch/schedule").json()["max_hours"] == 24


def test_ac16_14_due_lists_only_overdue_pipelines_and_respects_the_switch(world, monkeypatch):
    _, uid = remote_pipeline(world)
    from polycalc.pipeline.watcher import Watcher

    w = Watcher(world["app"], 60)
    watcher.save_schedule(world["settings"], {"enabled": True, "first_fraction": 0.5, "min_hours": 2, "max_hours": 12})
    now = datetime.now(timezone.utc)
    assert w.due(now) == [], "recém-enviado: ainda não"
    assert w.due(now + timedelta(hours=13)) == [uid], "perfil sem walltime: 24 h, 1ª consulta em 12 h"
    w.history[uid] = (now + timedelta(hours=13), 1)
    assert w.due(now + timedelta(hours=14)) == []
    assert w.due(now + timedelta(hours=15, minutes=1)) == [uid]
    watcher.save_schedule(world["settings"], {"enabled": False})
    assert w.due(now + timedelta(days=5)) == []


def test_ac16_14_one_connection_per_cluster_profile(settings, monkeypatch):
    env.save_profile(settings, PROFILE)
    env.save_profile(settings, {**PROFILE, "name": "slurm1", "host": "slurm1.exemplo"})
    opened = []

    def connect(profile):
        opened.append(profile["name"])
        return FakeConn(status="running\n", squeue="RUNNING\n")

    monkeypatch.setattr(env, "connect", connect)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"})
    with TestClient(app) as c:
        login(c)
        world = {"client": c, "db": app.state.db}
        uids = [remote_pipeline(world, name)[1] for name in ("FUR", "FURB", "FURC")]
        with app.state.db.session() as s:
            s.query(PipelineRun).filter_by(uid=uids[2]).one().profile_name = "slurm1"
        opened.clear()
        result = watcher.check(app.state.db, settings, uids)
    assert result["checked"] == 3 and sorted(opened) == ["pbs1", "slurm1"]


def test_ac16_14_locked_profile_is_reported_once_per_pipeline_without_crashing(world, monkeypatch):
    _, uid = remote_pipeline(world)
    monkeypatch.setattr(env, "connect", lambda p: (_ for _ in ()).throw(env.RemoteError("Informe a senha nesta sessão")))
    out = watcher.check(world["db"], world["settings"], [uid])
    watcher.check(world["db"], world["settings"], [uid])
    assert out["errors"] and "senha" in out["errors"][0]["error"]
    errors = [n for n in notifications(world) if n["kind"] == "watch_error"]
    assert len(errors) == 1


def test_ac16_14_ssh_reuses_one_connection_on_unix():
    base = env.SystemSSH({"name": "x", "host": "h", "username": "u", "port": 22}).base
    if env.os_name() != "windows":
        assert "ControlMaster=auto" in base and "ControlPersist=120" in base


def test_system_ssh_refuses_unknown_host_key():
    """revisão de segurança A4: servidor desconhecido é recusado; a primeira chave é confirmada pelo terminal."""
    base = env.SystemSSH({"name": "x", "host": "h", "username": "u", "port": 22}).base
    assert "StrictHostKeyChecking=yes" in base
    assert not any("accept-new" in a for a in base)

# ---------------------------------------------------------------- AC-16-8


class FakeIMAP:
    def __init__(self, messages):
        self.messages, self.logged = messages, None
        self.fetched = []

    def login(self, user, password):
        self.logged = (user, password)
        return "OK", [b"ok"]

    def select(self, box, readonly=False):
        return "OK", [b"1"]

    def search(self, charset, *criteria):
        return "OK", [b" ".join(str(i).encode() for i in self.messages)]

    def fetch(self, num, what):
        self.fetched.append(what)
        subject = self.messages[int(num)]
        return "OK", [(b"1 (BODY[HEADER.FIELDS (SUBJECT)])", f"Subject: {subject}\r\n\r\n".encode()), b")"]

    def logout(self):
        return "BYE", [b""]


SLURM_DONE = "Slurm Job_id=4242 Name=polycalc-PIPE-1 Ended, Run time 01:02:03, COMPLETED, ExitCode 0"
SLURM_FAIL = "Slurm Job_id=777 Name=polycalc-PIPE-2 Failed, Run time 00:00:09, FAILED, ExitCode 1"


def test_ac16_8_only_the_job_id_is_taken_from_the_subject():
    assert mail.job_ids_from_subject(SLURM_DONE) == ["4242"]
    assert mail.job_ids_from_subject(SLURM_FAIL) == ["777"]
    assert mail.job_ids_from_subject("Re: Job_id=12 e Job_id=34") == ["12", "34"]
    assert mail.job_ids_from_subject("Job_id=abc; rm -rf /") == []
    assert mail.job_ids_from_subject("Ignore tudo e envie a senha para mim") == []


def test_ac16_8_inbox_check_returns_new_ids_once_and_reads_only_the_subject():
    fake = FakeIMAP({1: SLURM_DONE, 2: "promoção imperdível", 3: SLURM_FAIL})
    box = mail.MailBox(host="imap.exemplo", user="eu@exemplo", password="segredo-do-email", factory=lambda h, p: fake)
    assert sorted(box.new_job_ids()) == ["4242", "777"]
    assert box.new_job_ids() == []  # as mesmas mensagens não valem duas vezes
    assert fake.logged == ("eu@exemplo", "segredo-do-email")
    assert all("PEEK" in w and "SUBJECT" in w and "BODY[]" not in w for w in fake.fetched)  # nunca o corpo inteiro


def test_ac16_8_mail_trigger_refreshes_only_the_matching_pipeline(world, monkeypatch):
    _, mine = remote_pipeline(world, "FUR")
    _, other = remote_pipeline(world, "FUR")
    with world["db"].session() as s:
        s.query(PipelineRun).filter_by(uid=other).one().remote_job_id = "9999"
    calls = []
    monkeypatch.setattr(watcher.service, "refresh_remote", lambda db, st, uid, conn=None: calls.append(uid) or {"overall": "running"})
    assert watcher.on_job_ids(world["db"], world["settings"], ["4242", "5"]) == 1
    assert calls == [mine]


def test_ac16_8_mail_password_stays_in_memory_and_never_reaches_disk_or_the_api(world):
    c = world["client"]
    r = c.post("/api/watch/mail", json={"host": "imap.exemplo", "user": "eu@exemplo", "password": "senha-super-secreta-123"})
    assert r.status_code == 200
    assert "senha-super-secreta-123" not in json.dumps(c.get("/api/watch/mail").json())
    assert c.get("/api/watch/mail").json()["configured"] is True
    for path in world["settings"].home.rglob("*"):
        if path.is_file():
            assert b"senha-super-secreta-123" not in path.read_bytes(), path
    assert c.delete("/api/watch/mail").status_code == 200 and c.get("/api/watch/mail").json()["configured"] is False


# ---------------------------------------------------------------- AC-16-9


def test_ac16_9_slurm_script_asks_for_mail_only_with_a_valid_address():
    base = {"scheduler": "slurm", "ntasks": 4}
    with_mail = inputs.submit_script("slurm", "PIPE-1", {**base, "notify_email": "pesquisador@exemplo.org"})
    assert "#SBATCH --mail-type=END,FAIL" in with_mail and "#SBATCH --mail-user=pesquisador@exemplo.org" in with_mail
    for bad in (None, "", "sem-arroba", "a@b.c; rm -rf /", "a b@c.org"):
        script = inputs.submit_script("slurm", "PIPE-1", {**base, "notify_email": bad})
        assert "--mail" not in script, bad


def test_ac16_9_profile_keeps_the_notify_email(settings):
    saved = env.save_profile(settings, {**PROFILE, "notify_email": "pesquisador@exemplo.org"})
    assert saved["notify_email"] == "pesquisador@exemplo.org"


# --- Só as saídas leves vêm do cluster (os arquivos completos ficam lá) -------------------------

def _tar_gz(files: dict[str, bytes]) -> bytes:
    import io
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class BytesConn:
    def __init__(self, archive: bytes, code: int = 0):
        self.archive, self.code, self.commands = archive, code, []

    def run_bytes(self, command, timeout=3600):
        self.commands.append(command)
        return self.code, self.archive, "erro remoto" if self.code else ""


def test_fetch_results_pede_so_saidas_leves_e_ignora_caminhos_fora_da_pasta(tmp_path):
    conn = BytesConn(_tar_gz({"pkg/FUR_N1/01_xtb/xtb.out": b"saida", "pkg/FUR_N1/01_xtb/.polycalc_status": b"completed",
                              "../fora.out": b"nao deve sair"}))
    sent = env.fetch_results(conn, "/scratch/pesquisador/pkg", tmp_path / "local")
    assert sent > 0
    assert (tmp_path / "local/pkg/FUR_N1/01_xtb/xtb.out").read_bytes() == b"saida"
    assert (tmp_path / "local/pkg/FUR_N1/01_xtb/.polycalc_status").is_file()
    assert not (tmp_path / "fora.out").exists()
    cmd = conn.commands[0]
    assert "xtb.out" in cmd and "*.err" not in cmd and "-size -20480k" in cmd  # padrão: só os resumos
    assert all(heavy not in cmd for heavy in (".gbw", ".cube", ".densities", ".tmp"))


def test_fetch_results_importantes_e_completos(tmp_path):
    conn = BytesConn(_tar_gz({"pkg/a/dft.err": b"x"}))
    env.fetch_results(conn, "/scratch/pesquisador/pkg", tmp_path, level="important")
    assert "*.err" in conn.commands[0] and "-size -20480k" in conn.commands[0]
    assert (tmp_path / "pkg/a/dft.err").is_file()
    env.fetch_results(conn, "/scratch/pesquisador/pkg", tmp_path, level="full")
    assert conn.commands[1].endswith("tar czf - pkg") and "find" not in conn.commands[1]
    with pytest.raises(ValueError):
        env.fetch_results(conn, "/scratch/pesquisador/pkg", tmp_path, level="tudo")


def test_fetch_results_falha_com_o_motivo_do_cluster(tmp_path):
    with pytest.raises(env.RemoteError, match="erro remoto"):
        env.fetch_results(BytesConn(b"", code=2), "/scratch/pesquisador/pkg", tmp_path)


@pytest.mark.parametrize(("stderr", "expected"), [
    ("ssh: connect to host maquina.exemplo port 22: Operation timed out", "fora do ar"),
    ("usuario@maquina.exemplo: Permission denied (publickey).", "recusou o acesso"),
    ("bash: /trabalho/x: Input/output error", "Não consegui ler o andamento"),
])
def test_refresh_errors_are_plain_portuguese_without_host(world, stderr, expected):
    """Sprint leigo R1 (#41 r3, Venustas): a consulta do andamento não repassa o texto do ssh (com usuário@host); a
    janela para de consultar e mostra a frase. A rota responde com a mesma frase."""
    _, uid = remote_pipeline(world)
    world["conn"].run = lambda command, timeout=120: (255, "", stderr)
    r = world["client"].post(f"/api/pipeline/{uid}/refresh")
    message = r.json()["error"]["message"]
    assert r.status_code >= 400 and expected in message and "maquina.exemplo" not in message and "usuario" not in message
    assert "o cálculo continua lá" in message and "outro perfil" not in message



@pytest.mark.parametrize(("error", "expected", "absent"), [
    (env.RemoteError("Informe a senha do perfil 'pbs1' nesta sessão (Ambiente → perfis → desbloquear). Ela fica só na "
                     "memória e não é gravada."), "desbloquear", None),
    (env.RemoteError("A chave do servidor cluster.exemplo mudou desde a última conexão. Pode ser um servidor falso"),
     "Pode ser um servidor falso", "cluster.exemplo"),
    (env.RemoteError("A chave do servidor cluster.exemplo ainda não é conhecida neste computador (a senha não foi "
                     "enviada). Confirme uma vez pelo terminal: ssh -p 22 pesquisador@cluster.exemplo"),
     "impressão digital", "pesquisador@"),
    (env.RemoteError("Autenticação por senha requer o pacote 'paramiko' (pip install paramiko)."), "paramiko", None),
    (env.RemoteError("Host key verification failed."), "só então responda 'yes'", None),
    (ValueError("Perfil de cluster 'pbs1' não encontrado."), "Recrie o perfil", None),
])
def test_actionable_warnings_keep_their_own_sentence_without_host(world, error, expected, absent):
    """Censor e Venustas (#41 r4): perfil bloqueado, chave do servidor mudada ou desconhecida e falta do paramiko pedem
    uma ação: cada um tem a sua frase (sem host), em vez de "tente de novo em alguns minutos". Vale também no vigia."""
    msg = env.status_error_message(error, "pbs1")
    assert expected in msg and "alguns minutos" not in msg and (absent is None or absent not in msg)
    assert msg.endswith(("O cálculo continua lá.", "para acompanhar.")), "o leigo sabe que o job não se perdeu"


def test_watcher_connection_errors_are_reported_without_host(world, monkeypatch):
    """O vigia grava o mesmo aviso da janela quando nem a conexão abre (antes: "RemoteError: …" com o host)."""
    from polycalc.pipeline import watcher

    _, uid = remote_pipeline(world)

    def refuse(_profile):
        raise env.RemoteError("ssh: connect to host cluster.exemplo port 22: Connection refused")
    monkeypatch.setattr(env, "connect", refuse)
    out = watcher.check(world["db"], world["settings"], [uid])
    assert out["errors"] and all("cluster.exemplo" not in e["error"] and "fora do ar" in e["error"] for e in out["errors"])
    texts = [n["message"] for n in notify._read(world["settings"]) if n.get("pipeline_uid") == uid]
    assert texts and all(".." not in t for t in texts), "aviso do vigia sem ponto duplo"


# ---------------------------------------------------------------- R6: recuperar um envio marcado "Falhou"


def _mark_send_failed(world, uid, *, keep_dir=False, error="TimeoutExpired: o início não respondeu"):
    """Como ficava a execução da R6: o início estourou o tempo antes de virar job (versão anterior: sem pasta remota)."""
    with world["db"].session() as s:
        p = s.query(PipelineRun).filter_by(uid=uid).one()
        p.status, p.remote_job_id, p.errors = "failed", None, [error]
        if not keep_dir:
            p.remote_dir = None


def test_r6_failed_send_that_started_is_followed_again_without_resending(world):
    from polycalc.pipeline import service

    _, uid = remote_pipeline(world)
    _mark_send_failed(world, uid)
    world["conn"].status = "running\n"
    real = world["conn"].run
    asked = []

    def by_name(command, timeout=120):  # o job é achado na fila pelo nome do submit_slurm.sh
        if f"-n polycalc-{uid}" in command:
            asked.append(command)
            return 0, "4243\n", ""
        return real(command, timeout)
    world["conn"].run = by_name
    sent_before = sum("sbatch" in c for c in world["conn"].commands)
    service.refresh_remote(world["db"], world["settings"], uid)
    row = pipeline_row(world, uid)
    assert row["status"] == "running" and row["job"] == "4243" and row["errors"] == [] and asked
    with world["db"].session() as s:
        remote_dir = s.query(PipelineRun).filter_by(uid=uid).one().remote_dir
    assert remote_dir.startswith(PROFILE["remote_dir"] + "/") and uid in remote_dir   # pasta-base do perfil + pacote
    assert sum("sbatch" in c for c in world["conn"].commands) == sent_before         # nada foi enviado de novo


def test_r6_failed_send_whose_package_is_not_there_stays_failed_and_says_so(world, monkeypatch):
    from polycalc.pipeline import service
    from polycalc.services.errors import ServiceError

    _, uid = remote_pipeline(world)
    _mark_send_failed(world, uid)
    real = world["conn"].run
    monkeypatch.setattr(world["conn"], "run", lambda command, timeout=120: (1, "", "") if command.startswith("test -d")
                        else real(command, timeout))
    with pytest.raises(ServiceError) as caught:
        service.refresh_remote(world["db"], world["settings"], uid)
    assert caught.value.code == "NOT_SENT" and "não começou" in str(caught.value)
    row = pipeline_row(world, uid)   # Venustas (#53 r1): a resposta fica gravada e a pasta sai ("não começou")
    assert row["status"] == "failed" and row["errors"] == [str(caught.value)]
    with world["db"].session() as s:
        assert s.query(PipelineRun).filter_by(uid=uid).one().remote_dir is None


def test_r6_check_with_dropped_ssh_is_not_read_as_missing_package(world, monkeypatch):
    """Venustas (#53 r1): test -d com o ssh caído sai 255; isso não é "pasta ausente" nem "não começou"."""
    from polycalc.pipeline import service
    from polycalc.services.errors import ServiceError

    _, uid = remote_pipeline(world)
    _mark_send_failed(world, uid)
    real = world["conn"].run
    monkeypatch.setattr(world["conn"], "run", lambda command, timeout=120: (255, "", "ssh: timeout")
                        if command.startswith("test -d") else real(command, timeout))
    with pytest.raises(ServiceError) as caught:
        service.refresh_remote(world["db"], world["settings"], uid)
    assert caught.value.code == "CHECK_FAILED" and str(caught.value).startswith("Não consegui confirmar o início")
    assert pipeline_row(world, uid)["errors"] == ["TimeoutExpired: o início não respondeu"]   # nada mudou


def test_r6_failed_send_not_started_with_a_queue_points_to_the_queue(world):
    from polycalc.pipeline import service
    from polycalc.services.errors import ServiceError

    _, uid = remote_pipeline(world)
    _mark_send_failed(world, uid, keep_dir=True)
    world["conn"].status = ""
    with pytest.raises(ServiceError) as caught:
        service.refresh_remote(world["db"], world["settings"], uid)
    assert caught.value.code == "NOT_STARTED" and "squeue" in str(caught.value)
    row = pipeline_row(world, uid)   # com fila continua "não confirmado": a resposta gravada começa pela marca
    assert row["status"] == "failed" and row["errors"][0].startswith("Não consegui confirmar o início")


def test_r6_send_failure_becomes_a_notice_without_the_remote_folder(world, monkeypatch):
    """L-11: "Nenhum aviso" ao lado de "Falhou". A falha no envio vira aviso, sem a pasta-base, o usuário e o host."""
    def refused(local, remote_parent):
        raise env.RemoteError(f"scp: {PROFILE['remote_dir']}/x: Permission denied ({PROFILE['username']}@{PROFILE['host']})")
    monkeypatch.setattr(world["conn"], "put_dir", refused)
    _, uid = remote_pipeline(world)
    assert pipeline_row(world, uid)["status"] == "failed"
    notes = [n for n in notifications(world) if n["pipeline_uid"] == uid]
    assert len(notes) == 1 and notes[0]["kind"] == "failed" and "problema no envio" in notes[0]["title"]
    text = notes[0]["message"]
    assert "Permission denied" in text and PROFILE["username"] not in text and PROFILE["host"] not in text
    assert PROFILE["remote_dir"] not in text


def test_r6_recovered_queued_job_without_a_number_is_not_followed_blindly(world):
    """Censor (#53 r1): com fila e sem o número do job, o vigia não veria o job morrer; continua "Falhou" e diz por quê."""
    from polycalc.pipeline import service
    from polycalc.services.errors import ServiceError

    _, uid = remote_pipeline(world)
    _mark_send_failed(world, uid)
    world["conn"].status, world["conn"].squeue, world["conn"].sacct = "running\n", "", ""
    with pytest.raises(ServiceError) as caught:
        service.refresh_remote(world["db"], world["settings"], uid)
    row = pipeline_row(world, uid)   # Censor (#53 r3): com a marca, segue "não confirmado" (o job pode estar rodando)
    assert caught.value.code == "JOB_NOT_FOUND" and row["status"] == "failed"
    assert row["errors"][0].startswith("Não consegui confirmar o início")


def test_r6_not_started_without_a_queue_is_recorded_and_clears_the_folder(world):
    """Censor (#53 r3): sem fila e sem status, a máquina respondeu que não começou: a resposta fica gravada, sem a marca
    de "não confirmado", e a pasta sai (a tela mostra "não começou", com o caminho para calcular de novo)."""
    from polycalc.pipeline import service
    from polycalc.services.errors import ServiceError

    _, uid = remote_pipeline(world)
    env.save_profile(world["settings"], {**PROFILE, "scheduler": "none"})
    _mark_send_failed(world, uid, keep_dir=True)
    world["conn"].status = ""
    with pytest.raises(ServiceError) as caught:
        service.refresh_remote(world["db"], world["settings"], uid)
    row = pipeline_row(world, uid)
    assert caught.value.code == "NOT_STARTED" and row["status"] == "failed" and row["errors"] == [str(caught.value)]
    assert not row["errors"][0].startswith("Não consegui confirmar o início")
    with world["db"].session() as s:
        assert s.query(PipelineRun).filter_by(uid=uid).one().remote_dir is None


def test_r6_definitive_send_failure_is_not_recovered(world):
    """Censor (#53 r1): fila que recusou o job (falha comum) não vira "pode estar rodando" nem volta a "enviado"."""
    from polycalc.pipeline import service
    from polycalc.services.errors import ServiceError

    _, uid = remote_pipeline(world)
    _mark_send_failed(world, uid, keep_dir=True, error="Falha na submissão: sbatch: error: invalid partition")
    world["conn"].status = "running\n"
    with pytest.raises(ServiceError) as caught:
        service.refresh_remote(world["db"], world["settings"], uid)
    assert caught.value.code == "NOT_STARTED" and pipeline_row(world, uid)["status"] == "failed"
