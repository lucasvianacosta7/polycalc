"""Guarda do ambiente de referência (E01-S01, AC-01-1).

Com ``POLYCALC_REFERENCE_ENV=1`` (o ambiente conda do environment.yml), faltar RDKit/Mordred ou
estar numa versão do RDKit diferente da dos notebooks é **falha**, não teste pulado.
"""

from __future__ import annotations

import os

import pytest

from .conftest import HAS_MORDRED, HAS_RDKIT, reference_env_problems

@pytest.mark.parametrize(("has_rdkit", "has_mordred", "version", "expected"), [
    (True, True, "2025.09.3", []),
    (False, True, None, ["RDKit não instalado"]),
    (True, False, "2025.09.3", ["Mordred não instalado"]),
    (True, True, "2024.09.6", ["RDKit 2024.09.6 (a referência usa 2025.09.3)"]),
])
def test_reference_env_problems(has_rdkit, has_mordred, version, expected):
    assert reference_env_problems(has_rdkit, has_mordred, version) == expected


@pytest.mark.skipif(os.environ.get("POLYCALC_REFERENCE_ENV") != "1",
                    reason="defina POLYCALC_REFERENCE_ENV=1 no ambiente conda de referência")
def test_reference_environment_is_complete():
    version = None
    if HAS_RDKIT:
        import rdkit

        version = rdkit.__version__
    assert reference_env_problems(HAS_RDKIT, HAS_MORDRED, version) == []
