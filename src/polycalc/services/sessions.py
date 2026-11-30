"""Sessões do pesquisador em memória (E11-S01, ADR-006).

Token aleatório de 32 bytes no cookie ``polycalc_session``. A sessão expira depois de ``idle_seconds`` sem uso
(padrão 8 h, ``POLYCALC_SESSION_IDLE``) e some ao sair ou ao reiniciar o PolyCalc. Nada vai para disco.
Quando uma sessão expira, ``on_expire`` é chamado (o app apaga as senhas de cluster da memória, como no Sair);
``sweep`` faz essa conferência sem depender de um pedido do navegador (o vigia chama a cada rodada).
O relógio é monotônico e tem ``advance`` para os testes de expiração.
"""

from __future__ import annotations

import logging
import math
import secrets
import threading
import time
from dataclasses import dataclass

COOKIE = "polycalc_session"


@dataclass
class SessionInfo:
    user_uid: str
    name: str
    last_seen: float


class SessionStore:
    def __init__(self, idle_seconds: float = 8 * 3600, clock=time.monotonic, on_expire=None):
        self.idle_seconds = idle_seconds
        self._on_expire = on_expire
        self._clock = clock
        self._offset = 0.0
        self._sessions: dict[str, SessionInfo] = {}
        # Tokens vencidos (removidos pelo vigia ou por outro pedido) -> quando venceram. Quem volta com um deles vê
        # "sessão terminou por inatividade" e não "entre de novo" (revisão de código D1). Some depois de mais idle_seconds.
        self._expired: dict[str, float] = {}
        self._lock = threading.Lock()

    def now(self) -> float:
        return self._clock() + self._offset

    def advance(self, seconds: float) -> None:
        """Só para testes: avança o relógio da sessão."""
        self._offset += seconds

    def create(self, user_uid: str, name: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions[token] = SessionInfo(user_uid, name, self.now())
        return token

    def lookup(self, token: str | None) -> tuple[str, SessionInfo | None]:
        """Devolve ``("ok", info)``, ``("expired", None)`` ou ``("missing", None)``; uso renova o prazo."""
        if not token:
            return "missing", None
        expired = self.sweep()
        with self._lock:
            info = self._sessions.get(token)
            if info is None:
                return ("expired" if token in expired or token in self._expired else "missing"), None
            info.last_seen = self.now()
            return "ok", info

    def sweep(self) -> set[str]:
        """Remove as sessões vencidas e, se alguma venceu, chama ``on_expire``. Devolve os tokens removidos."""
        with self._lock:
            now = self.now()
            expired = {t for t, i in self._sessions.items() if now - i.last_seen > self.idle_seconds}
            for token in expired:
                del self._sessions[token]
                self._expired[token] = now
            for token in [t for t, when in self._expired.items() if now - when > self.idle_seconds]:
                del self._expired[token]
        if expired and self._on_expire is not None:
            self._on_expire()
        return expired

    def end(self, token: str | None) -> None:
        with self._lock:
            self._sessions.pop(token or "", None)


class LoginThrottle:
    """Limite de senhas erradas por pesquisador (upgrade v1.1, lacuna 6). Só na memória, como as sessões.

    Cada tentativa é reservada em ``begin`` antes de a senha ser conferida, sob o mesmo lock que consulta o bloqueio:
    pedidos simultâneos não passam juntos (revisão de código M1, revisão de segurança R1). Na ``max_failures``-ésima tentativa seguida sem
    acerto, o nome fica bloqueado por ``lock_seconds``; a senha certa (``succeeded``) zera a conta, e um erro que não
    seja senha errada devolve a reserva (``cancel``). O servidor só aceita pedidos do próprio computador (ADR-003),
    então o limite é por nome, não por endereço. Só nomes cadastrados entram (a rota confere): a memória fica do
    tamanho da lista de pesquisadores e nomes inventados não apagam a conta de ninguém (revisão de código B1, revisão de segurança N1).
    Reiniciar o PolyCalc zera tudo.
    """

    def __init__(self, max_failures: int = 5, lock_seconds: float = 300, clock=time.monotonic):
        self.max_failures = max_failures
        self.lock_seconds = lock_seconds
        self._clock = clock
        self._offset = 0.0
        self._attempts: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def now(self) -> float:
        return self._clock() + self._offset

    def advance(self, seconds: float) -> None:
        """Só para testes: avança o relógio."""
        self._offset += seconds

    def begin(self, key: str) -> int:
        """Reserva uma tentativa para ``key``. Devolve 0 (pode conferir a senha) ou os segundos até poder tentar."""
        with self._lock:
            now = self.now()
            until = self._locked_until.get(key)
            if until is not None:
                if until > now:
                    return math.ceil(until - now)
                del self._locked_until[key]
                self._attempts.pop(key, None)
            count = self._attempts.get(key, 0) + 1
            self._attempts[key] = count
            if count >= self.max_failures:
                self._locked_until[key] = now + self.lock_seconds
                logging.getLogger("polycalc").warning("entrada: '%s' bloqueado por %d s depois de %d tentativas sem "
                                                      "acerto", key, self.lock_seconds, count)
            return 0

    def cancel(self, key: str) -> None:
        """Devolve a reserva de uma tentativa que não chegou a conferir a senha."""
        with self._lock:
            count = self._attempts.get(key, 0) - 1
            if count > 0:
                self._attempts[key] = count
            else:
                self._attempts.pop(key, None)
            if count < self.max_failures:
                self._locked_until.pop(key, None)

    def succeeded(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)
            self._locked_until.pop(key, None)
