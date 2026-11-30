"""Importação centralizada do RDKit.

O RDKit é obrigatório para o núcleo químico, mas a aplicação (API, parsers,
banco de dados) deve conseguir iniciar e informar o problema de forma clara
quando ele não estiver instalado.
"""

from __future__ import annotations

try:  # pragma: no cover - depende do ambiente
    from rdkit import Chem, RDLogger, rdBase  # noqa: F401
    from rdkit.Chem import Descriptors, inchi, rdMolDescriptors  # noqa: F401
    from rdkit.Chem.Draw import rdMolDraw2D  # noqa: F401

    RDKIT_AVAILABLE = True
    RDKIT_IMPORT_ERROR: str | None = None
except ImportError as exc:  # pragma: no cover - depende do ambiente
    Chem = RDLogger = rdBase = Descriptors = inchi = rdMolDescriptors = rdMolDraw2D = None  # type: ignore
    RDKIT_AVAILABLE = False
    RDKIT_IMPORT_ERROR = str(exc)


class ChemistryUnavailable(RuntimeError):
    """O RDKit não está disponível no ambiente Python atual."""


def require_rdkit() -> None:
    if not RDKIT_AVAILABLE:
        raise ChemistryUnavailable(
            "O RDKit não está instalado neste ambiente Python. "
            "Crie o ambiente com `conda env create -f environment.yml` "
            f"(detalhe: {RDKIT_IMPORT_ERROR})."
        )


def rdkit_version() -> str | None:
    return rdBase.rdkitVersion if RDKIT_AVAILABLE else None
