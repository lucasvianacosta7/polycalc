"""Controle de admissão do lançador local (pedido 0830, item 3a).

Antes de iniciar o ``run.sh`` na própria máquina, o PolyCalc confere três coisas:

- **cargas**: quantos cálculos locais deste PolyCalc já estão rodando. No limite (``max_locais``, padrão 1), o novo
  espera a vez em vez de disputar a CPU, sem teto: começa quando a vaga abre;
- **threads**: os núcleos pedidos (o maior ``threads``/``nprocs`` das etapas ligadas) contra os da máquina e a carga
  média do último minuto. Pedir mais núcleos que a máquina tem vira aviso na execução (o cálculo roda, mais devagar,
  e o estado final não muda por isso); a carga de fundo vai só para o log;
- **temperatura**: a maior leitura dos sensores térmicos do sistema (Linux, ``/sys/class/thermal``). Acima do
  limite (``temperatura_max_C``, padrão 90 °C), espera esfriar. Onde não há leitura (macOS, Windows), o relatório
  diz que a temperatura não foi conferida.

A espera pela temperatura tem teto (``WAIT_MAX_S``); passado o teto, o cálculo não começa e o motivo vai para a
execução. Os avisos levam o prefixo ``PREFIX`` e não mudam o estado final da execução. Os limites
ficam em ``checagem_envio.json`` (ver ``sizing.load_local_config``).
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from ..services.errors import ServiceError

DEFAULT_MAX_LOCAL = 1
DEFAULT_MAX_TEMP_C = 90.0
WAIT_STEP_S = 10.0
WAIT_MAX_S = 3600.0
THERMAL_ROOT = Path("/sys/class/thermal")
PREFIX = "Admissão:"
SLOT, HEAT = "cargas", "temperatura"   # motivos de espera (código fixo: a frase pode mudar)
CORE_KEYS = ("threads", "nprocs")

_lock = threading.Lock()
_active: Counter[str] = Counter()  # uid → lançamentos locais em curso neste processo


@dataclass
class Admission:
    """Resultado da conferência: ``wait`` com os motivos para esperar (``wait_codes``: ``SLOT``/``HEAT``, na mesma
    ordem); ``warnings`` não impedem o início."""
    wait: list[str] = field(default_factory=list)
    wait_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.wait

    def _wait(self, code: str, text: str) -> None:
        self.wait_codes.append(code)
        self.wait.append(text)

    def lines(self) -> list[str]:
        return [*(f"{PREFIX} espera: {w}" for w in self.wait), *(f"{PREFIX} aviso: {w}" for w in self.warnings),
                *(f"{PREFIX} {i}" for i in self.info)]


def requested_cores(config: dict, stages: tuple[str, ...] | list[str]) -> int:
    """O maior número de núcleos pedido entre as etapas ligadas (``threads`` ou ``nprocs``); 1 se nenhuma pede."""
    best = 1
    for sid in stages:
        stage = (config.get("stages") or {}).get(sid) or {}
        if not stage.get("enabled"):
            continue
        for key in CORE_KEYS:
            value = (stage.get("params") or {}).get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                best = max(best, int(value))
    return best


def cpu_temperature_C(root: Path | None = None) -> float | None:
    """Maior temperatura dos sensores em ``root/thermal_zone*/temp`` (milésimos de °C; padrão ``THERMAL_ROOT``). None
    sem leitura válida."""
    readings = []
    try:
        zones = sorted((THERMAL_ROOT if root is None else root).glob("thermal_zone*/temp"))
    except OSError:
        return None
    for path in zones[:64]:
        try:
            raw = path.read_text(encoding="ascii", errors="replace")[:32].strip()
            value = int(raw) / 1000.0
        except (OSError, ValueError):
            continue
        if 0.0 < value < 150.0:  # fora disso é sensor desligado ou leitura errada
            readings.append(value)
    return max(readings) if readings else None


def load_average() -> float | None:
    try:
        return float(os.getloadavg()[0])
    except (AttributeError, OSError):  # Windows não tem carga média
        return None


def check(*, others_running: int, cores: int, cpu_count: int | None, load1: float | None, temp_C: float | None,
          max_local: int = DEFAULT_MAX_LOCAL, max_temp_C: float = DEFAULT_MAX_TEMP_C) -> Admission:
    """Decide com números já lidos (puro, para testar com valores fictícios)."""
    adm = Admission()
    if others_running >= max_local:
        adm._wait(SLOT, f"já há {others_running} cálculo(s) local(is) rodando (máximo {max_local}, 'max_locais')")
    if temp_C is None:
        adm.info.append("temperatura não conferida (sem sensor legível nesta máquina)")
    elif temp_C >= max_temp_C:
        adm._wait(HEAT, f"temperatura da máquina {temp_C:.0f} °C (limite {max_temp_C:.0f} °C, 'temperatura_max_C')")
    else:
        adm.info.append(f"temperatura {temp_C:.0f} °C (limite {max_temp_C:.0f} °C)")
    if cpu_count is None:
        adm.info.append(f"{cores} núcleo(s) pedido(s); núcleos da máquina não conhecidos")
    elif cores > cpu_count:
        adm.warnings.append(f"{cores} núcleos pedidos, a máquina tem {cpu_count}: o cálculo disputa a CPU e fica mais "
                            "lento (ajuste 'Núcleos' nas etapas)")
    elif load1 is not None and load1 + cores > cpu_count:  # carga de fundo é normal: só no log, não vira aviso
        adm.info.append(f"{cores} de {cpu_count} núcleo(s); carga média do último minuto "
                        f"{f'{load1:.1f}'.replace('.', ',')}: o cálculo pode dividir a CPU com outros programas")
    else:
        adm.info.append(f"{cores} de {cpu_count} núcleo(s)")
    return adm


def _others(uid: str) -> int:
    return sum(1 for key, n in _active.items() if key != uid and n > 0)


def others_running(uid: str) -> int:
    """Lançamentos locais em curso neste processo, sem contar ``uid``."""
    with _lock:
        return _others(uid)


@contextmanager
def admitted(uid: str, *, cores: int, max_local: int = DEFAULT_MAX_LOCAL, max_temp_C: float = DEFAULT_MAX_TEMP_C,
             log: Callable[[str], None] = lambda _m: None, sleep: Callable[[float], None] | None = None,
             clock: Callable[[], float] | None = None, wait_max_s: float | None = None,
             temperature: Callable[[], float | None] | None = None,
             load: Callable[[], float | None] | None = None) -> Iterator[Admission]:
    """Espera a vez (cargas e temperatura) e registra o lançamento até o fim do bloco. A conferência das cargas e o
    registro acontecem juntos, sob a mesma trava: dois lançamentos ao mesmo tempo não passam os dois. A espera pela
    vaga não tem teto (começa quando o outro termina); a pela temperatura tem ``wait_max_s`` (padrão ``WAIT_MAX_S``)."""
    sleep, clock = sleep or time.sleep, clock or time.monotonic
    temperature, load = temperature or cpu_temperature_C, load or load_average
    wait_max_s = WAIT_MAX_S if wait_max_s is None else wait_max_s
    hot_since: float | None = None
    announced: set[str] = set()
    while True:
        temp, load1 = temperature(), load()
        with _lock:
            adm = check(others_running=_others(uid), cores=cores, cpu_count=os.cpu_count(), load1=load1, temp_C=temp,
                        max_local=max_local, max_temp_C=max_temp_C)
            if adm.ok:
                _active[uid] += 1
                break
        for code, reason in zip(adm.wait_codes, adm.wait):
            if code not in announced:
                announced.add(code)
                log(f"{PREFIX} aguardando para começar: {reason}")
        if adm.wait_codes == [HEAT]:  # o teto conta só a espera pela temperatura com a vaga já livre
            hot_since = clock() if hot_since is None else hot_since
            if clock() - hot_since >= wait_max_s:
                heat = adm.wait[adm.wait_codes.index(HEAT)]
                raise ServiceError(f"Cálculo local não iniciado: a máquina não esfriou em {wait_max_s / 60:.0f} min "
                                   f"({heat}). Reenvie quando ela esfriar ou suba 'temperatura_max_C'.")
        else:
            hot_since = None
        sleep(WAIT_STEP_S)
    for line in adm.lines():
        log(line)
    try:
        yield adm
    finally:
        with _lock:
            _active[uid] -= 1
            if _active[uid] <= 0:
                del _active[uid]
