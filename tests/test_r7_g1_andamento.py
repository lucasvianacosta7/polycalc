"""R7 (G1): o resultado de um envio sem fila chega sozinho, sem a janela do envio aberta.

O vigia do servidor segue o envio com intervalo que cresce com a idade dele e as mesmas travas da janela (para no 1º
erro que não seja "fora do ar" e depois de 3 "fora do ar" seguidos; volta quando o andamento é atualizado à mão).
Com fila, nada muda. SSH falso; nenhum programa externo roda; dados fictícios.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.db import Database, PipelineRun
from polycalc.pipeline import environment as env
from polycalc.pipeline import service, watcher
from polycalc.pipeline.watcher import Watcher
from polycalc.runners import InlineRunner

from .conftest import login
from .test_watcher import PROFILE, FakeConn, notifications, pipeline_row, remote_pipeline

pytest.importorskip("rdkit")

NO_QUEUE = {**PROFILE, "scheduler": "none"}  # mesmo nome ("pbs1"), sem fila
OFFLINE = "Computador de cálculo fora do ar: não consegui falar com pbs1 para ver o andamento."
DENIED = "O computador de cálculo pbs1 recusou o acesso (chave ou senha). Confira o perfil em Ambiente; o cálculo continua lá."


@pytest.fixture()
def world(settings, monkeypatch):
    env.save_profile(settings, NO_QUEUE)
    conn = FakeConn()
    monkeypatch.setattr(env, "connect", lambda profile: conn)
    app = create_app(settings, runner=InlineRunner(Database(settings.db_url)), hosts={"testserver"}, watch_interval=0)
    with TestClient(app) as c:
        login(c)
        yield {"app": app, "client": c, "conn": conn, "settings": settings, "db": app.state.db}


def _created(world, uid) -> datetime:
    with world["db"].session() as s:
        created = s.query(PipelineRun).filter_by(uid=uid).one().created_at
    return created if created.tzinfo else created.replace(tzinfo=timezone.utc)


@pytest.mark.parametrize(("age_min", "gap_s"), [(0, 60), (5, 60), (30, 180), (90, 540), (600, 900), (6000, 900)])
def test_follow_interval_grows_with_the_age_of_the_send(age_min, gap_s):
    assert watcher.follow_interval(age_min * 60) == pytest.approx(gap_s)


def test_no_queue_send_is_followed_by_the_server_and_queued_send_is_not(world):
    _, uid = remote_pipeline(world)
    assert pipeline_row(world, uid)["job"], "envio sem fila confirmado pelo status: já tem o que acompanhar"
    w, t0 = Watcher(world["app"], 60), _created(world, uid)
    assert w.following(t0 + timedelta(seconds=30)) == [], "nem 1 min: ainda não"
    assert w.following(t0 + timedelta(seconds=61)) == [uid]
    w.follow_last[uid] = t0 + timedelta(minutes=30)
    assert w.following(t0 + timedelta(minutes=32)) == [], "por volta dos 30 min, o intervalo passa de 3 min"
    assert w.following(t0 + timedelta(minutes=34)) == [uid]
    env.save_profile(world["settings"], PROFILE)  # o mesmo perfil, agora com fila
    assert w.following(t0 + timedelta(hours=5)) == [], "com fila: e-mail do escalonador e consulta de reserva"


def test_followed_send_is_imported_without_the_window(world):
    _, uid = remote_pipeline(world)
    world["conn"].status = "completed\n"
    w = Watcher(world["app"], 60)
    w.follow([uid])
    assert pipeline_row(world, uid)["status"] in ("completed", "completed_with_warnings", "failed")
    assert world["conn"].downloads, "o vigia baixou os resultados"
    assert w.following(datetime.now(timezone.utc) + timedelta(hours=1)) == [], "terminado: não consulta mais"


def test_follow_stops_at_the_first_refusal_with_one_notice_and_resumes_by_hand(world, monkeypatch):
    _, uid = remote_pipeline(world)
    calls = []
    monkeypatch.setattr(watcher, "check", lambda db, s, uids, announce=True: calls.append(announce)
                        or {"checked": 1, "errors": [{"pipeline_uid": uid, "error": DENIED}]})
    w, later = Watcher(world["app"], 60), datetime.now(timezone.utc) + timedelta(hours=1)
    w.follow([uid])
    assert calls == [False], "o seguimento decide o aviso (não um por consulta)"
    assert w.stopped[uid] == DENIED and w.following(later) == []
    notes = [n for n in notifications(world) if n["pipeline_uid"] == uid and n["kind"] == "watch_error"]
    assert len(notes) == 1 and "parei de acompanhar" in notes[0]["title"]
    assert "Atualizar andamento" in notes[0]["message"] and "Tento de novo" not in notes[0]["message"]
    # Atualizar andamento à mão, com sucesso: o seguimento volta
    world["conn"].status = "running\n"
    assert world["client"].post(f"/api/pipeline/{uid}/refresh").status_code == 200
    world["app"].state.watcher = w
    assert world["client"].post(f"/api/pipeline/{uid}/refresh").status_code == 200
    assert uid not in w.stopped and w.following(later) == [uid]


def test_follow_tries_three_times_when_the_machine_is_offline(world, monkeypatch):
    _, uid = remote_pipeline(world)
    answers = [OFFLINE, OFFLINE, None, OFFLINE, OFFLINE, OFFLINE]
    monkeypatch.setattr(watcher, "check", lambda db, s, uids, announce=True: {
        "checked": 1, "errors": [{"pipeline_uid": uid, "error": e} for e in [answers.pop(0)] if e]})
    w = Watcher(world["app"], 60)
    for _ in range(3):  # 2 "fora do ar" e uma resposta: zera a contagem
        w.follow([uid])
    assert uid not in w.stopped and not notifications(world)
    w.follow([uid])
    w.follow([uid])
    assert uid not in w.stopped, "2 seguidos: ainda tenta"
    w.follow([uid])
    assert w.stopped[uid] == OFFLINE
    assert len([n for n in notifications(world) if n["pipeline_uid"] == uid]) == 1


def test_one_check_per_send_at_a_time(world, monkeypatch):
    """A janela aberta e o vigia podem consultar o mesmo envio juntos: a segunda consulta volta na hora."""
    _, uid = remote_pipeline(world)
    inside, release = threading.Event(), threading.Event()

    def slow(db, settings, u, conn=None):
        inside.set()
        release.wait(5)
        return {"overall": "running"}

    monkeypatch.setattr(service, "_refresh_remote", slow)
    first: list = []
    t = threading.Thread(target=lambda: first.append(service.refresh_remote(world["db"], world["settings"], uid)))
    t.start()
    assert inside.wait(5)
    assert service.refresh_remote(world["db"], world["settings"], uid) == {"busy": True}
    release.set()
    t.join(5)
    assert first == [{"overall": "running"}]
    assert service.refresh_remote(world["db"], world["settings"], uid) == {"overall": "running"}, "liberada depois"


def test_screens_learn_whether_the_send_is_followed(world):
    c = world["client"]
    _, uid = remote_pipeline(world)
    assert c.get(f"/api/pipeline/{uid}").json()["auto_follow"] is True
    assert [p["auto_follow"] for p in c.get("/api/pipeline").json() if p["uid"] == uid] == [True]
    env.save_profile(world["settings"], PROFILE)
    assert c.get(f"/api/pipeline/{uid}").json()["auto_follow"] is False
