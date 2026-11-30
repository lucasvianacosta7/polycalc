"""Descritores Mordred 2D (``Calculator(descriptors, ignore_3D=True)``), como no notebook.

Nomes das colunas: ``mordred_<nome>``. Resultados ausentes guardam o tipo e a
mensagem de erro do Mordred (``reason_type``/``reason``) para auditoria.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np

from ..chem._rdkit import require_rdkit
from .common import DescriptorValue, convert_descriptor_result

PREFIX = "mordred_"

try:  # pragma: no cover - depende do ambiente
    import mordred
    from mordred import Calculator
    from mordred import descriptors as mordred_descriptors

    MORDRED_AVAILABLE = True
except ImportError:  # pragma: no cover
    mordred = Calculator = mordred_descriptors = None  # type: ignore
    MORDRED_AVAILABLE = False


class MordredUnavailable(RuntimeError):
    pass


def require_mordred() -> None:
    require_rdkit()
    if not MORDRED_AVAILABLE:
        raise MordredUnavailable(
            "O Mordred não está instalado. Instale com: python -m pip install mordredcommunity"
        )


@lru_cache(maxsize=1)
def _calculator():
    require_mordred()
    calc = Calculator(mordred_descriptors, ignore_3D=True)
    return calc, list(calc.descriptors)


def descriptor_names() -> list[str]:
    _, objects = _calculator()
    return [f"{PREFIX}{d}" for d in objects]


def calculate(mol) -> tuple[list[DescriptorValue], str]:
    """Devolve (valores, erro_do_calculador). Se o cálculo inteiro falhar, todas as colunas ficam ausentes."""

    calc, objects = _calculator()
    names = [f"{PREFIX}{d}" for d in objects]
    try:
        calculated = list(calc(mol))
        if len(calculated) != len(objects):
            raise ValueError("Mordred returned a different number of values than the number of requested descriptors.")
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        return [DescriptorValue(n, None, "MORDRED_CALCULATOR_EXCEPTION", error) for n in names], error

    results = []
    for name, raw in zip(names, calculated):
        value, reason_type, reason = convert_descriptor_result(raw)
        results.append(DescriptorValue(name, None if np.isnan(value) else float(value), reason_type, reason))
    return results, ""


def _installed_version() -> str | None:
    """O mordredcommunity não expõe ``__version__``; a versão vem dos metadados do pacote."""
    from importlib.metadata import PackageNotFoundError, version

    for dist in ("mordredcommunity", "mordred"):
        try:
            return version(dist)
        except PackageNotFoundError:
            continue
    return getattr(mordred, "__version__", None)


def software() -> dict:
    return {
        "name": "Mordred (mordredcommunity)",
        "version": _installed_version() if MORDRED_AVAILABLE else None,
        "mode": "2D only (ignore_3D=True)",
    }
