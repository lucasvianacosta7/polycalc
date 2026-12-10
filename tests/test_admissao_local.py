"""Controle de admissão do lançador local (pedido 0830, item 3a). Números e máquinas fictícios."""

from __future__ import annotations

import json
import threading
from contextlib import ExitStack
from pathlib import Path

import pytest

from polycalc.db import PipelineRun
from polycalc.pipeline import admission as A
from polycalc.pipeline import service as P
from polycalc.pipeline import sizing
from polycalc.services.errors import ServiceError

from .conftest import requires_bash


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
    assert A.check(others_running=1, cores=4, cpu_count=8, load1=1.0, temp_C=60.0, max_local=2).ok
    hot = A.check(others_running=0, cores=4, cpu_count=8, load1=1.0, temp_C=91.0)
    assert not hot.ok and hot.wait == ["temperatura da máquina 91 °C (limite 90 °C, 'temperatura_max_C')"]
    assert A.check(others_running=0, cores=4, cpu_count=8, load1=1.0, temp_C=91.0, max_temp_C=95).ok
    over = A.check(others_running=0, cores=16, cpu_count=8, load1=0.0, temp_C=60.0)
    assert over.ok and over.warnings[0].startswith("16 núcleos pedidos, a máquina tem 8")
    loaded = A.check(others_running=0, cores=4, cpu_count=8, load1=6.0, temp_C=60.0)
    assert loaded.ok and loaded.warnings[0].startswith("carga atual 6.0 + 4 núcleo(s) pedidos passa dos 8")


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


def test_wait_has_a_ceiling_and_then_the_launch_does_not_start():
    with A.admitted("PIPE-A", cores=1, **_quiet()):
        clock = Clock()
        with pytest.raises(ServiceError, match="não iniciado depois de 1 min de espera: já há 1 cálculo"):
            with A.admitted("PIPE-B", cores=1, sleep=clock.sleep, clock=clock, wait_max_s=60, **_quiet()):
                pytest.fail("não devia começar")
    assert A.others_running("PIPE-X") == 0                                               # o B não ficou registrado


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
    """Conferir e registrar acontecem sob a mesma trava."""
    barrier, inside, errors = threading.Barrier(2), [], []

    def launch(uid: str) -> None:
        barrier.wait()
        try:
            with A.admitted(uid, cores=1, wait_max_s=0, **_quiet()):
                inside.append(uid)
                barrier_hold.wait(timeout=5)
        except ServiceError:
            errors.append(uid)
            barrier_hold.set()

    barrier_hold = threading.Event()
    threads = [threading.Thread(target=launch, args=(u,)) for u in ("PIPE-A", "PIPE-B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(inside) == 1 and len(errors) == 1
    assert A.others_running("PIPE-X") == 0


# ---------------------------------------------------------------- limites no checagem_envio.json


def test_limits_come_from_the_local_config(tmp_path):
    assert (sizing.load_local_config(tmp_path).max_local, sizing.load_local_config(tmp_path).max_temp_C) == (1, 90.0)
    (tmp_path / sizing.CONFIG_NAME).write_text(json.dumps({"max_locais": 2, "temperatura_max_C": 80}))
    cfg = sizing.load_local_config(tmp_path)
    assert (cfg.max_local, cfg.max_temp_C) == (2, 80.0)


@pytest.mark.parametrize("data, word", [({"max_locais": 0}, "max_locais"), ({"max_locais": True}, "max_locais"),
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
def test_local_launch_waits_while_another_runs_and_does_not_start(tmp_path, monkeypatch):
    from .test_runner_sem_resultado import _local

    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, "#!/usr/bin/env bash\nexit 0\n")
    monkeypatch.setattr(A, "WAIT_MAX_S", 0)
    with A.admitted("PIPE-OUTRO", cores=1, **_quiet()):
        with pytest.raises(ServiceError, match="já há 1 cálculo"):
            P._run_local(db, settings, uid, root, dirs, config, ctx)
    with db.session() as s:
        assert s.query(PipelineRun).filter_by(uid=uid).one().status != "running"
    assert not (root / "run.log").exists(), "o run.sh não começou"


@pytest.mark.rdkit
@requires_bash
def test_local_launch_with_more_cores_than_the_machine_warns_and_runs(tmp_path, monkeypatch):
    from .test_runner_sem_resultado import _local

    settings, db, uid, root, dirs, config, ctx = _local(tmp_path, "#!/usr/bin/env bash\nexit 0\n")
    monkeypatch.setattr(A.os, "cpu_count", lambda: 2)
    config = {**config, "stages": {**config["stages"],
                                   "xtb": {**config["stages"]["xtb"], "params": {**config["stages"]["xtb"]["params"],
                                                                                 "threads": 64}}}}
    P._run_local(db, settings, uid, root, dirs, config, ctx)
    assert Path(root / "run.log").exists()
    with db.session() as s:
        warnings = list(s.query(PipelineRun).filter_by(uid=uid).one().warnings or [])
    assert sum(w.startswith("Admissão: 64 núcleos pedidos, a máquina tem 2") for w in warnings) == 1, warnings
    assert A.others_running("PIPE-X") == 0
