"""Gatilho por e-mail do Slurm e do PBS (E16-S03, E16-S04).

Lê só o **assunto** das mensagens novas (BODY.PEEK, sem marcá-las como lidas e sem baixar o corpo) e extrai dele
apenas números de job (``Job_id=<dígitos>`` no Slurm, ``PBS JOB <dígitos>`` no PBS). Nada do texto do e-mail é executado, obedecido ou guardado. A senha
fica só na memória do processo (ADR-006), registrada no filtro de logs.
"""

from __future__ import annotations

import email
import imaplib
import re
from email.header import decode_header, make_header

from ..logs import register_secret

# Slurm: "Slurm Job_id=4242 Name=... Ended"; PBS (Torque e PBS Pro): "PBS JOB 4242.servidor"
JOB_ID = re.compile(r"Job_id=(\d+)|PBS\s+JOB\s+(\d+)", re.I)


def job_ids_from_subject(subject: str) -> list[str]:
    return [a or b for a, b in JOB_ID.findall(subject or "")]


def _default_factory(host: str, port: int):
    return imaplib.IMAP4_SSL(host, port, timeout=30)


class MailBox:
    def __init__(self, host: str, user: str, password: str, port: int = 993, folder: str = "INBOX", factory=_default_factory):
        self.host, self.user, self.port, self.folder = host, user, int(port), folder
        self._password = password
        self._factory = factory
        self._seen: set[tuple[str, str]] = set()
        register_secret(password)

    def public(self) -> dict:
        return {"configured": True, "host": self.host, "user": self.user, "port": self.port, "folder": self.folder}

    def new_job_ids(self) -> list[str]:
        imap = self._factory(self.host, self.port)
        try:
            imap.login(self.user, self._password)
            imap.select(self.folder, readonly=True)
            _, data = imap.search(None, "UNSEEN")
            found: list[str] = []
            for num in (data[0] or b"").split():
                _, parts = imap.fetch(num, "(BODY.PEEK[HEADER.FIELDS (SUBJECT)])")
                raw = parts[0][1] if parts and isinstance(parts[0], tuple) else b""
                subject = str(make_header(decode_header(email.message_from_bytes(raw).get("Subject", ""))))
                key = (num.decode() if isinstance(num, bytes) else str(num), subject)
                if key in self._seen:
                    continue
                self._seen.add(key)
                found += job_ids_from_subject(subject)
            return found
        finally:
            try:
                imap.logout()
            except Exception:  # noqa: BLE001 - encerrar a conexão nunca pode derrubar o vigia
                pass
