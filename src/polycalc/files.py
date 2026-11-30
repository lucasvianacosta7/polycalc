"""Arquivos: escrita atômica e confinamento de caminhos (NFR-CONF-3, NFR-SEG-5)."""

from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def atomic_path(path: Path) -> Iterator[Path]:
    """Entrega um caminho temporário no mesmo diretório; no fim, troca pelo definitivo de uma vez.

    Se algo falhar, o temporário é apagado e o arquivo final continua como estava (ou não existe).
    """
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        yield tmp
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def atomic_write_text(path: Path, text: str) -> None:
    with atomic_path(path) as tmp:
        tmp.write_text(text)


def is_within(root: Path | str, path: Path | str) -> bool:
    """``path`` (seguindo links simbólicos) fica dentro de ``root``?"""
    return Path(path).resolve().is_relative_to(Path(root).resolve())


def write_error_message(path: Path, exc: OSError) -> str:
    if exc.errno == errno.ENOSPC:
        return f"Sem espaço em disco ao gravar {Path(path).name}."
    # Windows: arquivo aberto no Excel/outro programa (WinError 32) ou sem permissão de escrita.
    if isinstance(exc, PermissionError) or exc.errno == errno.EACCES or getattr(exc, "winerror", None) == 32:
        return (f"Não foi possível gravar {Path(path).name}: o arquivo está aberto em outro programa "
                "(ex.: Excel) ou a pasta não permite escrita. Feche o arquivo e tente de novo.")
    return f"Não foi possível gravar {Path(path).name}: {exc.strerror or exc}."
