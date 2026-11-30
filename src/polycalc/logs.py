"""Log em arquivo, sem segredos (NFR-SEG-3, D15).

``configure_logging`` grava ``POLYCALC_HOME/logs/polycalc.log`` (5 arquivos de 5 MB). Tudo o que sai passa por
``mask``: segredos registrados (``register_secret``), padrões ``senha=...``/``password: ...``/``"token": "..."``
e blocos de chave privada. O mesmo ``mask`` protege o texto gravado no banco pelo runner (mensagem e log do job).

Limite conhecido: um segredo que nunca foi registrado e não segue esses padrões não é reconhecido. Por isso
quem recebe uma credencial (perfil de cluster, cofre da sessão) deve chamá-lo em ``register_secret``.
"""

from __future__ import annotations

import logging
import logging.handlers
import re
import threading

from .config import Settings

MASK = "***"
MIN_SECRET_LEN = 4
LOGGER = "polycalc"
_HANDLER_MARK = "_polycalc_file_handler"

_secrets: set[str] = set()
_lock = threading.Lock()

_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)
_KEY_VALUE = re.compile(
    r"""(?ix)
    (?P<key>["']?(?:password|passphrase|passwd|senha|secret|token|api[_-]?key|private[_-]?key)["']?\s*[:=]\s*)
    (?P<value>"[^"]*"|'[^']*'|[^\s,;}&]+)""")


def register_secret(value: str | None) -> None:
    """Passa a mascarar ``value`` em qualquer texto. Valores vazios ou curtos demais são ignorados."""
    if value is None or len(value.strip()) < MIN_SECRET_LEN:
        return
    with _lock:
        _secrets.add(value)


def clear_secrets() -> None:
    with _lock:
        _secrets.clear()


def mask(text: str) -> str:
    text = _PRIVATE_KEY.sub(MASK, text)
    text = _KEY_VALUE.sub(lambda m: m.group("key") + MASK, text)
    with _lock:
        secrets = sorted(_secrets, key=len, reverse=True)
    for secret in secrets:
        text = text.replace(secret, MASK)
    return text


class MaskingFormatter(logging.Formatter):
    """Mascara a linha final, incluindo o traceback."""

    def format(self, record: logging.LogRecord) -> str:
        return mask(super().format(record))


def configure_logging(settings: Settings) -> None:
    """Liga o arquivo de log. Idempotente: chamar de novo troca o handler anterior em vez de duplicar."""
    close_logging()
    folder = settings.home / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(folder / "polycalc.log", maxBytes=5 * 1024 * 1024, backupCount=5,
                                                   encoding="utf-8")
    handler.setFormatter(MaskingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    setattr(handler, _HANDLER_MARK, True)
    logger = logging.getLogger(LOGGER)
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)


def close_logging() -> None:
    logger = logging.getLogger(LOGGER)
    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            logger.removeHandler(handler)
            handler.close()
