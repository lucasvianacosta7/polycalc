"""Avisos do PolyCalc (E16-S02): lista guardada em disco e notificação do sistema.

Os avisos só têm texto montado pelo PolyCalc (nome do polímero, estado, motivo curto); nada vem de e-mail nem
de saída de programa sem passar por aqui. A notificação do sistema usa lista de argumentos, nunca shell.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import threading
from datetime import datetime, timezone
from typing import Any

from .. import platform as platform_mod
from ..config import Settings
from ..files import atomic_write_text
from ..logs import mask

_LOCK = threading.Lock()
MAX_KEPT = 200


def _file(settings: Settings):
    return settings.home / "notifications.json"


def _read(settings: Settings) -> list[dict]:
    try:
        return json.loads(_file(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def add(settings: Settings, kind: str, title: str, message: str = "", *, project_uid: str | None = None,
        pipeline_uid: str | None = None, link: str | None = None, desktop_too: bool = True) -> dict:
    item: dict[str, Any] = {"id": "NTF-" + secrets.token_hex(4).upper(), "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "kind": kind, "title": mask(title)[:160], "message": mask(message)[:500], "project_uid": project_uid,
            "pipeline_uid": pipeline_uid, "link": link, "read": False}
    with _LOCK:
        items = [item, *_read(settings)][:MAX_KEPT]
        settings.home.mkdir(parents=True, exist_ok=True)
        atomic_write_text(_file(settings), json.dumps(items, ensure_ascii=False, indent=1))
    if desktop_too:
        desktop(item["title"], item["message"])
    return item


def list_for(settings: Settings, visible_project_uids: set[str]) -> list[dict]:
    """Avisos sem projeto ou de projetos que o pesquisador pode ver."""
    return [n for n in _read(settings) if not n.get("project_uid") or n["project_uid"] in visible_project_uids]


def mark_read(settings: Settings, ids: list[str] | None, visible_project_uids: set[str]) -> int:
    with _LOCK:
        items = _read(settings)
        count = 0
        for n in items:
            visible = not n.get("project_uid") or n["project_uid"] in visible_project_uids
            if visible and not n["read"] and (not ids or n["id"] in ids):
                n["read"] = True
                count += 1
        atomic_write_text(_file(settings), json.dumps(items, ensure_ascii=False, indent=1))
    return count


def _apple(text: str) -> str:
    text = re.sub(r"[\x00-\x1f]", " ", text)[:200]
    return text.replace("\\", "\\\\").replace('"', '\\"')


def desktop(title: str, body: str) -> None:
    """Central de notificações do sistema (macOS e Linux). Desligue com POLYCALC_DESKTOP_NOTIFY=0."""
    if os.environ.get("POLYCALC_DESKTOP_NOTIFY", "1") == "0":
        return
    system = platform_mod.os_name()
    try:
        if system == "macos":
            subprocess.run(["osascript", "-e", f'display notification "{_apple(body)}" with title "{_apple(title)}"'],
                           check=False, timeout=10, capture_output=True)
        elif system == "linux" and shutil.which("notify-send"):
            subprocess.run(["notify-send", "--", re.sub(r"[\x00-\x1f]", " ", title)[:200],
                            re.sub(r"[\x00-\x1f]", " ", body)[:200]], check=False, timeout=10, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass  # aviso do sistema é um extra; o aviso na tela já foi gravado
