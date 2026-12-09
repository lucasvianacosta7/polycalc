"""Arquivos: escrita atômica e confinamento de caminhos (NFR-CONF-3, NFR-SEG-5)."""

from __future__ import annotations

import errno
import os
import re
import stat
import zipfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any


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


class UnsafeArchive(ValueError):
    """O .zip tem caminho fora da pasta, link simbólico ou passa dos limites de tamanho."""


def safe_extract_zip(archive: Path, dest: Path, *, max_bytes: int, max_files: int) -> int:
    """Extrai ``archive`` em ``dest`` sem sair da pasta: recusa caminho absoluto, ``..``, letra de unidade e link
    simbólico, e conta os bytes de fato escritos (não confia no tamanho declarado). Devolve o número de arquivos."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    written = 0
    count = 0
    with zipfile.ZipFile(archive) as zf:
        members = zf.infolist()
        if len(members) > max_files:
            raise UnsafeArchive(f"O .zip tem {len(members)} itens; o limite é {max_files}.")
        for info in members:
            name = info.filename.replace("\\", "/")
            parts = PurePosixPath(name).parts
            if (not name or name.startswith("/") or ".." in parts or (parts and ":" in parts[0])
                    or stat.S_ISLNK(info.external_attr >> 16)):
                raise UnsafeArchive(f"Item recusado no .zip: {info.filename!r} (caminho fora da pasta ou link).")
            target = dest.joinpath(*parts)
            if not is_within(dest, target):
                raise UnsafeArchive(f"Item recusado no .zip: {info.filename!r} (caminho fora da pasta).")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as out:
                while chunk := src.read(1 << 20):
                    written += len(chunk)
                    if written > max_bytes:
                        raise UnsafeArchive(f"O .zip descompactado passa de {max_bytes // 2**20} MB.")
                    out.write(chunk)
            count += 1
    return count


def write_error_message(path: Path, exc: OSError) -> str:
    if exc.errno == errno.ENOSPC:
        return f"Sem espaço em disco ao gravar {Path(path).name}."
    # Windows: arquivo aberto no Excel/outro programa (WinError 32) ou sem permissão de escrita.
    if isinstance(exc, PermissionError) or exc.errno == errno.EACCES or getattr(exc, "winerror", None) == 32:
        return (f"Não foi possível gravar {Path(path).name}: o arquivo está aberto em outro programa "
                "(ex.: Excel) ou a pasta não permite escrita. Feche o arquivo e tente de novo.")
    return f"Não foi possível gravar {Path(path).name}: {exc.strerror or exc}."


# Planilha (Excel, LibreOffice) lê como fórmula o texto que começa com um destes caracteres. Um nome, uma máquina ou
# um motivo vindo de fora como "=HYPERLINK(...)" viraria fórmula ao abrir o CSV.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_NUMBER = re.compile(r"[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?", re.ASCII)  # só 0-9, como no JS


def spreadsheet_text(value: Any) -> Any:
    """Texto que a planilha abriria como fórmula ganha o prefixo ``'``; números (inclusive em texto, como "-1.5") e
    o resto passam sem mudança."""
    if isinstance(value, str) and value.startswith(_FORMULA_START) and not _NUMBER.fullmatch(value):
        return "'" + value
    return value


def spreadsheet_rows(rows: Iterable[dict]) -> list[dict]:
    """Linhas de um ``csv.DictWriter`` com os valores neutralizados (``spreadsheet_text``). As chaves ficam iguais,
    para casar com o ``fieldnames``; o cabeçalho sai protegido por ``write_spreadsheet_header``."""
    return [{k: spreadsheet_text(v) for k, v in row.items()} for row in rows]


def write_spreadsheet_header(writer: Any) -> None:
    """``writeheader`` de um ``csv.DictWriter`` com os nomes de coluna neutralizados (``spreadsheet_text``)."""
    writer.writerow({k: spreadsheet_text(k) for k in writer.fieldnames})


def spreadsheet_frame(frame: Any) -> Any:
    """Cópia de um ``DataFrame`` com nomes de coluna e células de texto neutralizados, para gravar em CSV. Colunas
    numéricas ficam como estão."""
    out = frame.rename(columns=spreadsheet_text)
    for col in out.columns:
        if out[col].dtype.kind == "O":  # texto (object, str ou categoria); número e data não mudam
            out[col] = out[col].astype(object).map(spreadsheet_text)
    return out


def xlsx_without_formulas(book: Any) -> None:
    """No XLSX (openpyxl), célula de texto que começa com "=" vira fórmula; aqui volta a ser texto, com o valor
    exato. Chamar antes de salvar o livro."""
    for sheet in book.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
