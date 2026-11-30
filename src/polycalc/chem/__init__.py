"""Núcleo químico do PolyCalc (depende do RDKit).

Os submódulos importam o RDKit de forma protegida (``_rdkit``), para que o
restante da aplicação possa iniciar e reportar claramente a ausência do RDKit.
"""

from ._rdkit import RDKIT_AVAILABLE, ChemistryUnavailable, rdkit_version, require_rdkit

__all__ = ["RDKIT_AVAILABLE", "ChemistryUnavailable", "rdkit_version", "require_rdkit"]
