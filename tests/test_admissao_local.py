"""Controle de admissão do lançador local (pedido 0830, item 3a). Números e máquinas fictícios."""

from __future__ import annotations

import json
import threading
from contextlib import ExitStack

import pytest

from polycalc.db import PipelineRun
from polycalc.pipeline import admission as A
from polycalc.pipeline import service as P
from polycalc.pipeline import sizing
from polycalc.services.errors import ServiceError

from .conftest import requires_bash
from .test_runner_sem_resultado import clean_xtb_reader  # noqa: F401 - fixture


class Clock:
    """Relógio de mentira: cada ``sleep`` avança o tempo, sem esperar de verdade."""

    def __init__(self, on_sleep=None):
        self.t, self.sleeps, self.on_sleep = 0.0, 0, on_sleep

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds
        self.sleeps += 1
        if self.on_sleep:
            self.on_sleep(self.sleeps)


def _quiet(**kw):
    """Máquina fria e parada (carga 0), a não ser que o teste diga outra coisa."""
    return {"temperature": lambda: 50.0, "load": lambda: 0.0, **kw}


# ---------------------------------------------------------------- decisão pura


def test_check_waits_for_running_loads_and_heat_and_only_warns_about_cores():
    ok = A.check(others_running=0, cores=4, cpu_count=8, load1=1.0, temp_C=60.0)
    assert ok.ok and not ok.warnings and "4 de 8 núcleo(s)" in ok.info and "temperatura 60 °C (limite 90 °C)" in ok.info
    busy = A.check(others_running=1, cores=4, cpu_count=8, load1=1.0, temp_C=60.0)
    assert not busy.ok and busy.wait == ["já há 1 cálculo(s) local(is) rodando (máximo 1, 'max_locais')"]
    assert busy.wait_codes == [A.SLOT]
    assert A.check(others_running=1, cores=4, cpu_count=8, load1=1.0, temp_C=60.0, max_local=2).ok
    hot = A.check(others_running=0, cores=4, cpu_count=8, load1=1.0, temp_C=91.0)
    assert not hot.ok and hot.wait == ["temperatura da máquina 91 °C (limite 90 °C, 'temperatura_max_C')"]
    assert hot.wait_codes == [A.HEAT]
    edge = A.check(others_running=0, cores=4, cpu_count=8, load1=1.0, temp_C=90.0)        # no limite exato já espera
    assert not edge.ok and edge.wait_codes == [A.HEAT]
    assert A.check(others_running=0, cores=4, cpu_count=8, load1=1.0, temp_C=91.0, max_temp_C=95).ok
    over = A.check(others_running=0, cores=16, cpu_count=8, load1=0.0, temp_C=60.0)
    assert over.ok and over.warnings[0].startswith("16 núcleos pedidos, a máquina tem 8")
    loaded = A.check(others_running=0, cores=4, cpu_count=8, load1=6.0, temp_C=60.0)
    assert loaded.ok and not loaded.warnings                                             # carga de fundo: só no log
    assert loaded.info[-1].startswith("4 de 8 núcleo(s); carga média do último minuto 6,0")


def test_report_says_what_was_not_checked():
    adm = A.check(others_running=0, cores=2, cpu_count=None, load1=None, temp_C=None)
    assert adm.ok
    assert adm.lines() == ["Admissão: temperatura não conferida (sem sensor legível nesta máquina)",
                           "Admissão: 2 núcleo(s) pedido(s); núcleos da máquina não conhecidos"]


def test_requested_cores_is_the_largest_of_the_enabled_stages():
    config = {"stages": {"xtb": {"enabled": True, "params": {"threads": 6}},
                         "dft": {"enabled": True, "params": {"nprocs": 12}},
                         "md": {"enabled": False, "params": {"threads": 64}},
                         "ff": {"enabled": True, "params": {"threads": True}}}}         # bool não é número
    assert A.requested_cores(config, ["ff", "xtb", "dft", "md"]) == 12
    assert A.requested_cores({"stages": {}}, ["xtb"]) == 1


def test_temperature_is_the_hottest_valid_sensor(tmp_path):
    assert A.cpu_temperature_C(tmp_path) is None                                         # sem sensor
    for name, raw in [("thermal_zone0", "45000"), ("thermal_zone1", "72500\n"), ("thermal_zone2", "abc"),
                      ("thermal_zone3", "0"), ("thermal_zone4", "250000")]:            # 0 e 250 °C: leitura inválida
        (tmp_path / name).mkdir()
        (tmp_path / name / "temp").write_text(raw)
    assert A.cpu_temperature_C(tmp_path) == pytest.approx(72.5)


# ---------------------------------------------------------------- espera e registro


def test_second_launch_waits_until_the_first_ends():
    first = ExitStack()
    first.enter_context(A.admitted("PIPE-A", cores=1, **_quiet()))
    assert A.others_running("PIPE-B") == 1 and A.others_running("PIPE-A") == 0
    clock, logs = Clock(on_sleep=lambda n: first.close() if n == 3 else None), []
    with A.admitted("PIPE-B", cores=1, log=logs.append, sleep=clock.sleep, clock=clock, **_quiet()) as adm:
        assert adm.ok and clock.sleeps == 3 and A.others_running("PIPE-X") == 1          # só o B agora
    assert A.others_running("PIPE-X") == 0
    assert logs.count("Admissão: aguardando para começar: já há 1 cálculo(s) local(is) rodando "
                      "(máximo 1, 'max_locais')") == 1, logs                              # avisa uma vez, não a cada volta


def test_waiting_for_a_slot_has_no_ceiling():
    """A fila não vira falha: o B espera o A terminar, por mais que passe do teto da temperatura."""
    first = ExitStack()
    first.enter_context(A.admitted("PIPE-A", cores=1, **_quiet()))
    clock = Clock(on_sleep=lambda n: first.close() if n == 50 else None)                # 500 s > 60 s de teto
    with A.admitted("PIPE-B", cores=1, sleep=clock.sleep, clock=clock, wait_max_s=60, **_quiet()) as adm:
        assert adm.ok and clock.sleeps == 50
    assert A.others_running("PIPE-X") == 0


def test_heat_wait_has_a_ceiling_and_then_the_launch_does_not_start():
    clock = Clock()
    with pytest.raises(ServiceError, match="não esfriou em 1 min .*temperatura da máquina 95 °C.*temperatura_max_C"):
        with A.admitted("PIPE-B", cores=1, sleep=clock.sleep, clock=clock, wait_max_s=60, temperature=lambda: 95.0,
                        load=lambda: 0.0):
            pytest.fail("não devia começar")
    assert A.others_running("PIPE-X") == 0                                               # o B não ficou registrado


def test_heat_ceiling_counts_only_the_time_spent_hot():
    """Fila primeiro (sem teto), depois quente por menos que o teto: começa."""
    first = ExitStack()
    first.enter_context(A.admitted("PIPE-A", cores=1, **_quiet()))
    temps = iter([95.0] * 10 + [70.0])
    clock = Clock(on_sleep=lambda n: first.close() if n == 8 else None)
    with A.admitted("PIPE-B", cores=1, sleep=clock.sleep, clock=clock, wait_max_s=40, temperature=lambda: next(temps),
                    load=lambda: 0.0) as adm:
        assert adm.ok and clock.sleeps == 10      # 8 voltas na fila (quente também) e 2 só quente


def test_hot_machine_waits_to_cool_down():
    temps, clock = iter([95.0, 93.0, 70.0]), Clock()
    with A.admitted("PIPE-A", cores=1, sleep=clock.sleep, clock=clock, temperature=lambda: next(temps),
                    load=lambda: 0.0) as adm:
        assert clock.sleeps == 2 and "temperatura 70 °C (limite 90 °C)" in adm.info


def test_the_same_pipeline_relaunching_itself_does_not_wait():
    """O reenvio automático chama o lançador de dentro do lançamento do mesmo pipeline."""
    with A.admitted("PIPE-A", cores=1, **_quiet()):
        with A.admitted("PIPE-A", cores=1, sleep=lambda s: pytest.fail("esperou"), **_quiet()):
            pass
        assert A.others_running("PIPE-X") == 1
    assert A.others_running("PIPE-X") == 0


def test_two_launches_at_the_same_time_do_not_both_pass():
    """Conferir e registrar acontecem sob a mesma trava: um entra, o outro espera a vez e só entra depois."""
    barrier, release, lock = threading.Barrier(2), threading.Event(), threading.Lock()
    inside, most, waited = [0], [0], []

    def waiting(_s: float) -> None:          # quem espera solta quem entrou
        waited.append(1)
        release.set()

    def launch(uid: str) -> None:
        barrier.wait()
        with A.admitted(uid, cores=1, sleep=waiting, **_quiet()):
            with lock:
                inside[0] += 1
                most[0] = max(most[0], inside[0])
            release.wait(timeout=5)
            with lock:
                inside[0] -= 1

    threads = [threading.Thread(target=launch, args=(u,)) for u in ("PIPE-A", "PIPE-B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert most[0] == 1 and waited and not any(t.is_alive() for t in threads)
    assert A.others_running("PIPE-X") == 0


# ---------------------------------------------------------------- limites no checagem_envio.json


def test_limits_come_from_the_local_config(tmp_path):
    assert (sizing.load_local_config(tmp_path).max_local, sizing.load_local_config(tmp_path).max_temp_C) == (1, 90.0)
    (tmp_path / sizing.CONFIG_NAME).write_text(json.dumps({"max_locais": 2, "temperatura_max_C": 80}))
    cfg = sizing.load_local_config(tmp_path)
    assert (cfg.max_local, cfg.max_temp_C) == (2, 80.0)


@pytest.mark.parametrize("data, word", [({"max_locais": 0}, "max_locais"), ({"max_locais": True}, "max_locais"),
                                        ({"max_locais": 65}, "max_locais"),
                                        ({"max_locais": 1.5}, "max_locais"),
                                        ({"temperatura_max_C": 200}, "temperatura_max_C"),
                                        ({"temperatura_max_C": "90"}, "temperatura_max_C")])
def test_invalid_limits_are_refused(tmp_path, data, word):
    (tmp_path / sizing.CONFIG_NAME).write_text(json.dumps(data))
    with pytest.raises(ServiceError, match=word):
        sizing.load_local_config(tmp_path)


# ---------------------------------------------------------------- no lançador


@pytest.mark.rdkit
@requires_bash
def test_local_launch_on_a_hot_machine_does_not_start(tmp_path, monkeypatch):
    from .test_runner_sem_resultado import _local

    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, "#!/usr/bin/env bash\nexit 0\n")
    monkeypatch.setattr(A, "WAIT_MAX_S", 0)
    monkeypatch.setattr(A, "cpu_temperature_C", lambda root=None: 99.0)
    with pytest.raises(ServiceError, match="não esfriou"):
        P._run_local(db, settings, uid, root, dirs, config, ctx)
    with db.session() as s:
        assert s.query(PipelineRun).filter_by(uid=uid).one().status != "running"
    assert not (root / "run.log").exists(), "o run.sh não começou"


@pytest.mark.rdkit
@requires_bash
@pytest.mark.usefixtures("clean_xtb_reader")
def test_clean_local_launch_with_more_cores_than_the_machine_warns_and_ends_completed(tmp_path, monkeypatch):
    """Censor r1 (PR 102): o aviso de núcleos fica na execução, mas um cálculo limpo termina "completed"."""
    from .test_runner_sem_resultado import GOOD_XTB, _local

    run_sh = f"#!/usr/bin/env bash\nset -- */01_xtb\n{GOOD_XTB}exit 0\n"
    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, run_sh)
    monkeypatch.setattr(A.os, "cpu_count", lambda: 2)
    monkeypatch.setattr(A, "load_average", lambda: 1.5)                                  # carga de fundo: só log
    config = {**config, "stages": {**config["stages"],
                                   "xtb": {**config["stages"]["xtb"], "params": {**config["stages"]["xtb"]["params"],
                                                                                 "threads": 64}}}}
    assert P._run_local(db, settings, uid, root, dirs, config, ctx) == "completed"
    with db.session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        warnings, status = list(pipe.warnings or []), pipe.status
    assert status == "completed"
    assert [w for w in warnings if w.startswith("Admissão:")] == [
        "Admissão: 64 núcleos pedidos, a máquina tem 2: o cálculo disputa a CPU e fica mais lento (ajuste 'Núcleos' "
        "nas etapas)"], warnings
    assert A.others_running("PIPE-X") == 0


@pytest.mark.rdkit
@requires_bash
def test_admission_warning_is_not_repeated_on_a_second_pass(tmp_path):
    """O reenvio automático passa de novo pelo lançador: o mesmo aviso não entra duas vezes."""
    from .test_runner_sem_resultado import _local

    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, "#!/usr/bin/env bash\nexit 0\n")
    with db.session() as s:
        before = list(s.query(PipelineRun).filter_by(uid=uid).one().warnings or [])
    P._warn_once(db, uid, ["16 núcleos pedidos"])
    P._warn_once(db, uid, ["16 núcleos pedidos", "outro"])
    with db.session() as s:
        after = list(s.query(PipelineRun).filter_by(uid=uid).one().warnings or [])
    assert after == [*before, "Admissão: 16 núcleos pedidos", "Admissão: outro"]


def test_pipeline_esperando_vaga_nao_prende_as_tarefas_curtas(tmp_path):
    """Custos r2 C1: com max_locais=1 e o pool de 2 threads, A calcula e B espera a vaga; uma terceira tarefa curta
    (importar, descritores) roda mesmo assim, antes de A terminar."""
    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.runners import local as L

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    runner = L.LocalRunner(db, workers=2)
    a_inside, b_inside, release_a, third_ran = (threading.Event() for _ in range(4))

    def pipeline(uid, inside, release=None):
        def task(ctx, payload):
            with A.admitted(uid, cores=1, max_local=1, **_quiet(), sleep=lambda _s: inside.wait(0.01) or None):
                inside.set()
                if release is not None:
                    assert release.wait(10)
        return task

    try:
        runner.submit("pipeline", pipeline("PIPE-A", a_inside, release_a), {})
        assert a_inside.wait(10)
        runner.submit("pipeline", pipeline("PIPE-B", b_inside), {})
        runner.submit("descriptors", lambda ctx, payload: third_ran.set(), {})
        assert third_ran.wait(10), "a tarefa curta ficou presa atrás do pipeline que espera a vaga"
        assert not b_inside.is_set()   # B continua esperando: A ainda calcula
        release_a.set()
        assert b_inside.wait(10)
    finally:
        release_a.set()
        runner.shutdown()
        A._active.clear()


def test_preparo_dos_pipelines_fica_limitado_a_workers(tmp_path, monkeypatch):
    """Custos r3 C2: com os pipelines em threads próprias, a parte antes do cálculo (montar o pacote, descritores,
    envio por SSH) continua limitada a ``workers`` de cada vez; 12 pipelines enviados juntos não preparam 12 juntos."""
    import time
    from types import SimpleNamespace

    from polycalc.config import load_settings
    from polycalc.db import Database
    from polycalc.db.migrate import ensure_schema
    from polycalc.runners import local as L

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    runner = L.LocalRunner(db, workers=settings.workers)
    lock, active, peak, done = threading.Lock(), [0], [0], threading.Semaphore(0)

    def fake_build(_db, _settings, _uid, _ctx):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1
        return tmp_path

    def fake_submit(*_args, **_kw):
        done.release()
        return "completed"

    monkeypatch.setattr(P, "build_package", fake_build)
    monkeypatch.setattr(P, "run_descriptors", lambda *_a: None)
    monkeypatch.setattr(P, "get_pipeline", lambda _s, _uid: SimpleNamespace(
        mode="remote", molecule_dirs={}, config={}, profile_name="perfil-ficticio"))
    monkeypatch.setattr(P, "_submit_remote", fake_submit)
    try:
        for i in range(12):
            runner.submit("pipeline", P.task_pipeline(db, settings), {"pipeline_uid": f"PIPE-{i}"})
        for _ in range(12):
            assert done.acquire(timeout=20)
    finally:
        runner.shutdown()
    assert 1 <= peak[0] <= settings.workers
