"""Três defeitos de tela achados nas capturas da v1.1.0 (UX, 06/12/2026).

- Novo cálculo: o resumo das linhas DFT e TD-DFT mostrava "null/null" sem funcional e base escolhidos.
- Aba Cálculos: o cartão do xTB dizia que o PolyCalc só importa as saídas, mas o pipeline roda o xtb.
- Datasets: "calcule na aba Oligômeros" era texto solto; agora é um link para onde o resultado é feito.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from polycalc.modules.registry import MODULES

ASSETS = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web" / "assets"


def _function_source(text: str, name: str) -> str:
    start = text.index(f"function {name}(")
    end = text.index("\n}\n", start) + 2
    return text[start:end]


def _stage_summaries(cases: list[dict]) -> list[str]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado: o resumo das etapas é verificado onde houver node")
    js = (ASSETS / "pipeline.js").read_text(encoding="utf-8")
    code = "\n".join([_function_source(js, "visible"), _function_source(js, "stageSummary"),
                      f"const cases = {json.dumps(cases)};",
                      "console.log(JSON.stringify(cases.map((c) => stageSummary(c.stage, c.values))));"])
    out = subprocess.run([node, "--input-type=module", "-e", code], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


# Etapas sintéticas mínimas com a mesma forma do schema: base escondida para método composto.
def _stage(sid: str) -> dict:
    return {"id": sid, "params": [
        {"key": "functional", "options": [{"value": "FUNC-X", "label": "Func X"}, {"value": "COMP-3c", "label": "Comp-3c"}]},
        {"key": "basis", "hide_if": {"functional": ["COMP-3c"]}},
        {"key": "task", "options": [{"value": "OPT", "label": "otimização"}]},
    ]}


def test_dft_and_tddft_summary_never_show_null():
    dft, tddft = _stage("dft"), _stage("tddft")
    out = _stage_summaries([
        {"stage": dft, "values": {"functional": None, "basis": None, "task": "OPT"}},
        {"stage": tddft, "values": {"functional": None, "basis": None, "nroots": 10, "tda": True}},
        {"stage": dft, "values": {"functional": "FUNC-X", "basis": None, "task": "OPT"}},
        {"stage": dft, "values": {"functional": None, "basis": "BASE-Y", "task": "OPT"}},
        {"stage": dft, "values": {"functional": "FUNC-X", "basis": "BASE-Y", "task": "OPT"}},
        {"stage": dft, "values": {"functional": "COMP-3c", "basis": None, "task": "OPT"}},
    ])
    assert out == [
        "funcional e base a escolher · otimização",
        "funcional e base a escolher · 10 estados · TDA",
        "Func X/base a escolher · otimização",
        "funcional a escolher/BASE-Y · otimização",
        "Func X/BASE-Y · otimização",
        "Comp-3c · otimização",
    ]
    assert not any("null" in s or "undefined" in s for s in out)


def test_xtb_card_no_longer_says_the_app_only_imports():
    text = MODULES["xtb"].explanation
    assert "Na v1 o PolyCalc importa" not in text
    assert "pipeline roda o xtb" in text


def test_datasets_missing_result_is_a_link_to_where_it_is_made():
    js = (ASSETS / "app.js").read_text(encoding="utf-8")
    assert "calcule na aba Oligômeros" not in js and "importe na aba Cálculos" not in js
    fn = _function_source(js, "missingResultLink")
    assert re.search(r'h\("a", \{ class: "small", href \}', fn)
    for target in ("/oligomers`", '"#/"', "/calculations`"):
        assert target in fn
    assert "missingResultLink(m, project, sends, pipes)" in js   # R7 (M2): com o envio em andamento, não manda rodar de novo
