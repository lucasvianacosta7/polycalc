"""Identidade molecular: InChI/InChIKey com status explícito.

Reproduz as regras da célula "Inchikey" do notebook de origem:
status ``OK``, ``MISSING_SMILES``, ``INVALID_SMILES``, ``WILDCARD_REMAINS``,
``INCHIKEY_FAILED``, ``INVALID_INCHIKEY_FORMAT`` e ``ERROR``.

Representações com wildcards (unidades repetitivas) **não** recebem InChIKey:
o status ``WILDCARD_REMAINS`` é registrado com a razão, e a unidade recebe um
identificador interno estável (ver ``polycalc.db.ids``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ._rdkit import Chem, inchi, require_rdkit

INCHIKEY_RE = re.compile(r"[A-Z]{14}-[A-Z]{10}-[A-Z]")


@dataclass
class IdentityResult:
    inchikey: str | None
    inchi: str | None
    status: str
    details: str = ""


def compute_identity(smiles: str | None) -> IdentityResult:
    require_rdkit()
    if smiles is None or not str(smiles).strip():
        return IdentityResult(None, None, "MISSING_SMILES", "The SMILES field is empty.")

    try:
        mol = Chem.MolFromSmiles(str(smiles).strip())
        if mol is None:
            return IdentityResult(None, None, "INVALID_SMILES", "RDKit could not parse or sanitize the SMILES.")
        if any(atom.GetAtomicNum() == 0 for atom in mol.GetAtoms()):
            return IdentityResult(None, None, "WILDCARD_REMAINS", "The SMILES contains wildcard atoms.")

        key = inchi.MolToInchiKey(mol)
        if not key:
            return IdentityResult(None, None, "INCHIKEY_FAILED", "InChIKey generation returned an empty value.")
        if not INCHIKEY_RE.fullmatch(key):
            return IdentityResult(None, None, "INVALID_INCHIKEY_FORMAT", f"Unexpected InChIKey format: {key}")
        return IdentityResult(key, Chem.MolToInchi(mol), "OK")
    except Exception as exc:
        return IdentityResult(None, None, "ERROR", f"{type(exc).__name__}: {exc}")
