"""Configuração da aplicação.

Tudo é configurável por variáveis de ambiente para não acoplar a aplicação a
uma máquina específica:

- ``POLYCALC_HOME``    diretório de dados (banco, arquivos importados, exportações).
                       Padrão: ``./polycalc_data``.
- ``POLYCALC_DB_URL``  URL SQLAlchemy. Padrão: SQLite em ``$POLYCALC_HOME/polycalc.sqlite3``.
- ``POLYCALC_WORKERS`` número de tarefas simultâneas no executor local. Padrão: 2.
- ``POLYCALC_HOST`` / ``POLYCALC_PORT``  endereço em que o servidor escuta (definidos pelo
                       ``polycalc serve``); a API só aceita requisições endereçadas a ele.
- ``POLYCALC_SESSION_IDLE``  segundos sem uso até a sessão do pesquisador expirar. Padrão: 28800 (8 h).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    home: Path
    db_url: str
    workers: int = 2
    host: str = "127.0.0.1"
    port: int = 8765
    session_idle_seconds: int = 8 * 3600
    files_dir: Path = field(init=False)
    exports_dir: Path = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "files_dir", self.home / "files")
        object.__setattr__(self, "exports_dir", self.home / "exports")

    def ensure_dirs(self) -> None:
        for path in (self.home, self.files_dir, self.exports_dir):
            path.mkdir(parents=True, exist_ok=True)


def load_settings(home: str | os.PathLike | None = None) -> Settings:
    home_path = Path(home or os.environ.get("POLYCALC_HOME", "polycalc_data")).expanduser().resolve()
    db_url = os.environ.get("POLYCALC_DB_URL") or f"sqlite:///{home_path / 'polycalc.sqlite3'}"
    workers = int(os.environ.get("POLYCALC_WORKERS", "2"))
    host = os.environ.get("POLYCALC_HOST", "127.0.0.1")
    port = int(os.environ.get("POLYCALC_PORT", "8765"))
    idle = int(os.environ.get("POLYCALC_SESSION_IDLE", str(8 * 3600)))
    settings = Settings(home=home_path, db_url=db_url, workers=max(1, workers), host=host, port=port,
                        session_idle_seconds=max(60, idle))
    settings.ensure_dirs()
    return settings
