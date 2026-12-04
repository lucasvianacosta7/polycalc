"""README e metadados de citação coerentes com o código.

- A tabela "Recursos" do README não pode marcar como planejado um módulo que o registro
  (``polycalc.modules.registry``) diz que roda, nem marcar como pronto um módulo planejado.
- ``CITATION.cff`` e ``.zenodo.json`` seguem a versão do ``pyproject.toml``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from polycalc.modules.registry import MODULES

ROOT = Path(__file__).resolve().parents[1]

# Trecho exato da coluna "Etapa" que identifica cada módulo do registro numa linha ✅ do README.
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

# Termos genéricos (casefold, casados como palavra inteira) que denunciam o módulo em qualquer linha.
# Um módulo que roda não pode ter nenhum deles numa linha 🗓 planejada; um planejado, numa linha ✅.
GENERIC_TERMS = {
    "rdkit": ("rdkit",),
    "mordred": ("mordred",),
    "ff": ("campo de força", "uff", "mmff94", "gaff"),
    "xtb": ("xtb",),
    "stda": ("stda",),
    "dftb": ("dftb+",),
    "dft": ("dft",),
    "tddft": ("td-dft",),
    "md": ("dinâmica molecular",),
    "scan": ("varredura torsional", "varredura"),
    "ml": ("ml", "aprendizado de máquina"),
}

_WORD = r"[\w+\-]"


def _has_term(text: str, term: str) -> bool:
    return re.search(rf"(?<!{_WORD}){re.escape(term)}(?!{_WORD})", text.casefold()) is not None


def _recursos_rows(text: str) -> list[tuple[str, str]]:
    assert "\n## Recursos\n" in text, "seção '## Recursos' não encontrada no README"
    section = text.split("\n## Recursos\n", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0] not in ("Etapa", "---"):
            rows.append((cells[0], cells[1]))
    return rows


def _incoherences(rows: list[tuple[str, str]]) -> list[str]:
    planned = [stage for stage, status in rows if "planejad" in status]
    ready = [stage for stage, status in rows if status.startswith("✅")]
    errors = []
    for mid, spec in MODULES.items():
        if spec.mode == "planned":
            if not any(README_KEY[mid] in stage for stage in planned):
                errors.append(f"{mid}: planejado no registro, falta na linha 🗓 planejada")
            wrong = [s for s in ready for t in GENERIC_TERMS[mid] if _has_term(s, t)]
        else:
            if not any(README_KEY[mid] in stage for stage in ready):
                errors.append(f"{mid}: mode={spec.mode} no registro, falta numa linha ✅")
            wrong = [s for s in planned for t in GENERIC_TERMS[mid] if _has_term(s, t)]
        errors += [f"{mid}: mode={spec.mode} no registro, mas aparece em {s!r}" for s in wrong]
    return errors


def _readme() -> str:
    return (ROOT / "README.md").read_text(encoding="utf-8")


def test_every_registry_module_has_readme_terms():
    assert set(README_KEY) == set(MODULES) == set(GENERIC_TERMS), (
        "módulo novo no registro: acrescente-o à tabela Recursos, a README_KEY e a GENERIC_TERMS"
    )


def test_readme_recursos_matches_registry_modes():
    rows = _recursos_rows(_readme())
    assert rows, "tabela Recursos vazia no README"
    assert _incoherences(rows) == []


PLANNED_LINE = "| Dinâmica clássica de várias cadeias em caixa, multiescala completa e modelos de ML | 🗓 planejados |"


@pytest.mark.parametrize("mutant", [
    "| Dinâmica molecular, multiescala completa e modelos de ML | 🗓 parâmetros registrados / planejados |",
    "| Dinâmica molecular, varredura torsional e modelos de ML | 🗓 planejados |",
    "| DFTB+ periódico e modelos de ML | 🗓 planejados |",
])
def test_generic_mention_of_running_module_in_planned_row_fails(mutant):
    text = _readme()
    assert PLANNED_LINE in text
    assert _incoherences(_recursos_rows(text.replace(PLANNED_LINE, mutant)))


def test_ml_marked_ready_fails():
    text = _readme()
    mutant = text.replace(PLANNED_LINE, PLANNED_LINE.replace("🗓 planejados", "✅"))
    assert _incoherences(_recursos_rows(mutant))


def test_dft_term_does_not_match_dftb():
    assert _has_term("DFT e TD-DFT", "dft")
    assert not _has_term("DFTB+ periódico", "dft")
    assert _has_term("DFTB+ periódico", "dftb+")


def test_citation_and_zenodo_follow_pyproject_version():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    project = pyproject.split("[project]", 1)[1].split("\n[", 1)[0]
    version_match = re.search(r'^version\s*=\s*"([^"]+)"', project, re.MULTILINE)
    assert version_match
    version = version_match.group(1)
    cff = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    match = re.search(r'^version:\s*"?([^"\n]+)"?\s*$', cff, re.MULTILINE)
    assert match and match.group(1) == version
    assert re.search(r"^cff-version:\s*1\.2\.0\s*$", cff, re.MULTILINE)
    assert "@" not in cff, "sem e-mail nos metadados de citação"
    zenodo = json.loads((ROOT / ".zenodo.json").read_text(encoding="utf-8"))
    assert zenodo["version"] == version
    assert zenodo["upload_type"] == "software"
    assert zenodo["creators"] and all("@" not in json.dumps(c) for c in zenodo["creators"])
