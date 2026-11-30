"""Descritores RDKit (``Descriptors._descList``), como no notebook de origem.

Nomes das colunas: ``rdk_<nome>`` (o tamanho do oligômero nunca entra no nome
da feature; ele é um atributo da estrutura).
"""

from __future__ import annotations

import numpy as np

from ..chem._rdkit import Descriptors, require_rdkit, rdkit_version
from .common import DescriptorValue, convert_descriptor_result

PREFIX = "rdk_"


def descriptor_names() -> list[str]:
    require_rdkit()
    return [f"{PREFIX}{name}" for name, _ in Descriptors._descList]


def calculate(mol) -> list[DescriptorValue]:
    require_rdkit()
    results: list[DescriptorValue] = []
    for name, function in Descriptors._descList:
        column = f"{PREFIX}{name}"
        try:
            value, reason_type, reason = convert_descriptor_result(function(mol))
        except Exception as exc:
            value, reason_type, reason = np.nan, f"RDKitException.{type(exc).__name__}", f"{type(exc).__name__}: {exc}"
        results.append(
            DescriptorValue(column, None if np.isnan(value) else float(value), reason_type, reason)
        )
    return results


def software() -> dict:
    return {"name": "RDKit", "version": rdkit_version(), "descriptor_set": "Descriptors._descList"}
