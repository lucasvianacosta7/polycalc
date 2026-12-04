"""README e metadados de citação coerentes com o código.

- A tabela "Recursos" do README não pode marcar como planejado um módulo que o registro
  (``polycalc.modules.registry``) diz que roda, nem marcar como pronto um módulo planejado.
- ``CITATION.cff`` e ``.zenodo.json`` seguem a versão do ``pyproject.toml``.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from polycalc.modules.registry import MODULES

ROOT = Path(__file__).resolve().parents[1]

# Trecho da coluna "Etapa" que identifica cada módulo do registro no README.
README_KEY = {
    "rdkit": "Descritores RDKit",
    "mordred": "Mordred 2D",
    "ff": "UFF/MMFF94/MMFF94s/GAFF",
    "xtb": "xTB",
    "stda": "sTDA",
    "dftb": "DFTB+ (molécula ou célula periódica",
    "dft": "DFT",
    "tddft": "TD-DFT",
    "md": "Dinâmica molecular de uma cadeia",
    "scan": "Varredura torsional do dímero",
    "ml": "modelos de ML",
}


def _recursos_rows() -> list[tuple[str, str]]:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    section = text.split("\n## Recursos\n", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0] not in ("Etapa", "---"):
            rows.append((cells[0], cells[1]))
    return rows


def test_every_registry_module_has_a_readme_key():
    assert set(README_KEY) == set(MODULES), "módulo novo no registro: acrescente-o à tabela Recursos e a README_KEY"


def test_readme_recursos_matches_registry_modes():
    rows = _recursos_rows()
    assert rows, "tabela Recursos não encontrada no README"
    planned = [stage for stage, status in rows if "planejad" in status]
    ready = [stage for stage, status in rows if status.startswith("✅")]
    for mid, spec in MODULES.items():
        key = README_KEY[mid]
        in_planned = any(key in stage for stage in planned)
        in_ready = any(key in stage for stage in ready)
        if spec.mode == "planned":
            assert in_planned and not in_ready, f"{mid}: planejado no registro, README deve dizer 🗓 planejado"
        else:
            assert in_ready and not in_planned, f"{mid}: mode={spec.mode} no registro, README não pode dizer planejado"


def test_citation_and_zenodo_follow_pyproject_version():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    cff = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    match = re.search(r'^version:\s*"?([^"\n]+)"?\s*$', cff, re.MULTILINE)
    assert match and match.group(1) == version
    assert re.search(r"^cff-version:\s*1\.2\.0\s*$", cff, re.MULTILINE)
    assert "@" not in cff, "sem e-mail nos metadados de citação"
    zenodo = json.loads((ROOT / ".zenodo.json").read_text(encoding="utf-8"))
    assert zenodo["version"] == version
    assert zenodo["upload_type"] == "software"
    assert zenodo["creators"] and all("@" not in json.dumps(c) for c in zenodo["creators"])
