"""R7 (G1): o resultado de um envio sem fila chega sozinho, sem a janela do envio aberta.

O vigia do servidor segue o envio com intervalo que cresce com a idade dele e as mesmas travas da janela (para no 1º
erro que não seja "fora do ar" e depois de 3 "fora do ar" seguidos; volta quando o andamento é atualizado à mão).
Com fila, nada muda. SSH falso; nenhum programa externo roda; dados fictícios.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from polycalc.api import create_app
from polycalc.db import Database, PipelineRun
from polycalc.pipeline import environment as env
from polycalc.pipeline import service, watcher
from polycalc.pipeline.watcher import Watcher
from polycalc.runners import InlineRunner

from .conftest import login
from .test_watcher import PROFILE, FakeConn, finished, notifications, pipeline_row, remote_pipeline

pytest.importorskip("rdkit")

ASSETS = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web" / "assets"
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
    world["conn"].status = finished(world, uid)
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


def test_screens_learn_who_checks_the_send(world):
    """Venustas (#57 r1): a tela só diz "confere sozinho" quando o vigia existe e não parou; parado, sem vigia e com
    fila têm texto próprio."""
    c = world["client"]
    _, uid = remote_pipeline(world)

    def seen():
        one = c.get(f"/api/pipeline/{uid}").json()
        listed = [(p["follow"], p["auto_follow"]) for p in c.get("/api/pipeline").json() if p["uid"] == uid]
        assert listed == [(one["follow"], one["auto_follow"])]
        return one["follow"], one["auto_follow"]

    assert seen() == ("off", False), "sem vigia (POLYCALC_WATCH_SECONDS=0): ninguém confere sozinho"
    w = Watcher(world["app"], 60)
    world["app"].state.watcher = w
    assert seen() == ("auto", True)
    w.stopped[uid] = DENIED
    assert seen() == ("stopped", False), "parou depois da recusa: a tela não promete seguir sozinho"
    w.resume(uid)
    assert seen() == ("auto", True)
    env.save_profile(world["settings"], PROFILE)
    assert seen() == ("queue", False)
    world["app"].state.watcher = None
    assert seen() == ("off", False), "Venustas (#57 r2): sem vigia, nem o e-mail nem a consulta da fila rodam"
    world["app"].state.watcher = w
    env.delete_profile(world["settings"], PROFILE["name"])
    assert seen() == ("noprofile", False), "Venustas (#57 r2): perfil apagado não é \"na fila\""


def test_refresh_with_a_deleted_profile_says_what_to_do(world):
    """Venustas (#57 r2): perfil apagado dava "Erro 500"; a frase pronta pede para recriar o perfil."""
    _, uid = remote_pipeline(world)
    env.delete_profile(world["settings"], NO_QUEUE["name"])
    r = world["client"].post(f"/api/pipeline/{uid}/refresh")
    assert r.status_code != 500
    assert "Recrie o perfil com o mesmo nome em Ambiente" in r.text and "O cálculo continua lá." in r.text


def test_lock_is_released_after_an_error(world, monkeypatch):
    """Censor (#57 r1): sem o finally, um erro deixaria o envio "ocupado" para sempre."""
    _, uid = remote_pipeline(world)

    def boom(db, settings, u, conn=None):
        raise OSError("caiu")

    monkeypatch.setattr(service, "_refresh_remote", boom)
    with pytest.raises(Exception):
        service.refresh_remote(world["db"], world["settings"], uid)
    monkeypatch.setattr(service, "_refresh_remote", lambda db, settings, u, conn=None: {"overall": "running"})
    assert service.refresh_remote(world["db"], world["settings"], uid) == {"overall": "running"}


def test_follow_waits_the_interval_after_a_check(world):
    """Censor (#57 r1): sem guardar a hora da consulta, o vigia consultaria a cada rodada."""
    _, uid = remote_pipeline(world)
    with world["db"].session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().created_at = datetime.now(timezone.utc) - timedelta(hours=2)
        s.commit()
    world["conn"].status = "running\n"
    w, now = Watcher(world["app"], 60), datetime.now(timezone.utc)
    assert w.following(now) == [uid]
    w.follow([uid])
    assert w.following(now + timedelta(seconds=60)) == []
    assert w.following(now + timedelta(minutes=14)) == [uid]  # a idade cresce: o intervalo passa de 12 min


def test_resume_clears_the_offline_count(world, monkeypatch):
    """Censor (#57 r1): depois de retomar, um único "fora do ar" não para o seguimento de novo."""
    _, uid = remote_pipeline(world)
    monkeypatch.setattr(watcher, "check", lambda db, s, uids, announce=True: {
        "checked": 1, "errors": [{"pipeline_uid": uid, "error": OFFLINE}]})
    w = Watcher(world["app"], 60)
    for _ in range(3):
        w.follow([uid])
    w.resume(uid)
    w.follow([uid])
    assert uid not in w.stopped


def test_busy_is_neither_success_nor_failure(world, monkeypatch):
    """Censor (#57 r1): "ocupado" (a janela consultava ao mesmo tempo) não zera a contagem de "fora do ar"."""
    _, uid = remote_pipeline(world)
    answers = iter([{"checked": 1, "errors": [{"pipeline_uid": uid, "error": OFFLINE}]}] * 2
                   + [{"checked": 1, "errors": [], "busy": [uid]}]
                   + [{"checked": 1, "errors": [{"pipeline_uid": uid, "error": OFFLINE}]}])
    monkeypatch.setattr(watcher, "check", lambda db, s, uids, announce=True: next(answers))
    w = Watcher(world["app"], 60)
    for _ in range(4):
        w.follow([uid])
    assert w.is_stopped(uid), "2 fora do ar, ocupado, fora do ar: são 3 seguidos"


def test_check_reports_busy_sends(world, monkeypatch):
    _, uid = remote_pipeline(world)
    monkeypatch.setattr(service, "refresh_remote", lambda db, settings, u, conn=None: {"busy": True})
    assert watcher.check(world["db"], world["settings"], [uid], announce=False)["busy"] == [uid]


def test_the_watcher_round_calls_follow(world, monkeypatch):
    """Censor (#57 r1): sem a chamada na rodada, o vigia nunca seguiria nada."""
    _, uid = remote_pipeline(world)
    w, seen = Watcher(world["app"], 60), threading.Event()
    monkeypatch.setattr(w, "following", lambda now=None: [uid])
    monkeypatch.setattr(w, "follow", lambda uids: seen.set())
    monkeypatch.setattr(watcher, "tick", lambda db, s: {"checked": 0, "errors": []})
    w.wake = 0.01
    t = threading.Thread(target=w._run, daemon=True)
    t.start()
    ok = seen.wait(3)
    w.stop()
    t.join(3)
    assert ok


def test_opening_check_seeds_the_follow_clock(world, monkeypatch):
    """Censor (#57 r1): a consulta de abertura conta; o seguimento não repete logo em seguida."""
    _, uid = remote_pipeline(world)
    monkeypatch.setattr(watcher, "tick", lambda db, s: {"checked": 1, "errors": []})
    w = Watcher(world["app"], 3600)
    w.stop()
    w._run()
    assert uid in w.follow_last
    assert w.following(datetime.now(timezone.utc) + timedelta(seconds=30)) == []


def test_reserve_check_skips_sends_without_a_queue(world, monkeypatch):
    """Censor (#57 r1): no Linux a consulta de reserva vem ligada e passava por cima das travas do seguimento."""
    _, uid = remote_pipeline(world)
    monkeypatch.setattr(watcher, "load_schedule", lambda settings: {
        "enabled": True, "first_fraction": 0.5, "min_hours": 1, "max_hours": 6})
    w, later = Watcher(world["app"], 60), datetime.now(timezone.utc) + timedelta(hours=13)
    w.stopped[uid] = DENIED
    assert w.due(later) == [], "sem fila: só o seguimento consulta"
    env.save_profile(world["settings"], PROFILE)
    assert w.due(later) == [uid], "com fila: a reserva volta"


def test_refresh_says_busy_instead_of_updated(world, monkeypatch):
    """Venustas (#57 r1): com o vigia consultando o mesmo envio, o botão não diz "Andamento atualizado."."""
    _, uid = remote_pipeline(world)
    w = Watcher(world["app"], 60)
    world["app"].state.watcher = w
    w.stopped[uid] = DENIED
    monkeypatch.setattr(service, "refresh_remote", lambda db, settings, u: {"busy": True})
    assert world["client"].post(f"/api/pipeline/{uid}/refresh").json() == {"busy": True}
    assert w.is_stopped(uid), "ocupado não é sucesso: o seguimento não volta"
    js = (ASSETS / "pipeline.js").read_text(encoding="utf-8")
    assert 'out?.busy ? "Já estou conferindo; o andamento aparece em instantes." : "Andamento atualizado."' in js
    assert "WINDOW_FOLLOW[p.follow] || WINDOW_FOLLOW.off" in js, "janela: a frase segue o mesmo campo do resumo"
    assert "Com a janela fechada, o PolyCalc não está conferindo: ele parou depois de um erro." in js
    assert "Sem o e-mail da fila ou a consulta automática ligados (Avançado → Ambiente), o PolyCalc pode não ver sozinho" in js
    assert 'p.follow === "noprofile" ? h("p", { class: "small" }, WINDOW_NOPROFILE)' in js, "sem perfil: parágrafo próprio"


class _Closing(FakeConn):
    def __init__(self):
        super().__init__()
        self.closed = 0

    def close(self):
        self.closed += 1


def test_each_check_closes_the_connection_it_opened(world, monkeypatch):
    """Custos (#57 r1): o paramiko não fecha sozinho; cada rodada do vigia e cada consulta da janela fecham a conexão."""
    _, uid = remote_pipeline(world)
    opened: list[_Closing] = []

    def connect(profile):
        opened.append(_Closing())
        return opened[-1]

    monkeypatch.setattr(env, "connect", connect)
    watcher.check(world["db"], world["settings"], [uid])
    assert [c.closed for c in opened] == [1], "vigia: uma conexão por rodada, fechada"
    service.refresh_remote(world["db"], world["settings"], uid)
    assert [c.closed for c in opened] == [1, 1], "janela: a consulta fecha a conexão que abriu"
    mine = _Closing()
    service.refresh_remote(world["db"], world["settings"], uid, conn=mine)
    assert mine.closed == 0 and len(opened) == 2, "conexão de quem chamou: quem abriu fecha"

    def broken(*args, **kwargs):
        raise env.RemoteError(OFFLINE)

    monkeypatch.setattr(service, "_refresh_on", broken)
    with pytest.raises(env.RemoteError):
        service.refresh_remote(world["db"], world["settings"], uid)
    watcher.check(world["db"], world["settings"], [uid], announce=False)
    assert [c.closed for c in opened] == [1, 1, 1, 1], "com erro também fecha"


def test_paramiko_close_closes_sftp_and_client_even_if_one_fails():
    calls = []

    class Part:
        def __init__(self, name, fail=False):
            self.name, self.fail = name, fail

        def close(self):
            calls.append(self.name)
            if self.fail:
                raise OSError("já caiu")

    conn = object.__new__(env.ParamikoSSH)
    conn.sftp, conn.client = Part("sftp", fail=True), Part("client")
    env.close(conn)
    assert calls == ["sftp", "client"]
    env.close(FakeConn())  # ssh do sistema: sem close, nada a fazer
