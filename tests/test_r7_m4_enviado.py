"""R7 (M4): depois do envio, o passo 3 dizia "✓ Pronto para executar" com "Calcular" ativo e convidava a mandar o
mesmo cálculo de novo. Agora diz "Enviado" (ou "Pacote gerado"), o botão para e volta quando a molécula ou as opções
mudam. Tela Novo cálculo aberta de verdade (viewPipeline) num DOM mínimo, schema real, API falsa e dados sintéticos."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web"


@pytest.mark.parametrize(("mode", "busy", "idle"), [("remote", "Enviado", "Calcular"), ("package", "Pacote gerado", "Gerar pacote")])
def test_step_three_does_not_invite_to_send_the_same_calculation_again(tmp_path, mode, busy, idle):
    from polycalc.pipeline.schema import default_config, schema

    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    schema_file = tmp_path / "schema.json"
    schema_file.write_text(json.dumps({**schema(), "default_config": default_config()}), encoding="utf-8")
    harness = Path(__file__).resolve().parent / "js" / "leigo_m4.mjs"
    out = json.loads(subprocess.run([node, str(harness), str(WEB / "assets"), str(schema_file), mode], capture_output=True,
                                    text=True, check=True, timeout=60).stdout)
    assert out["errors"] == []
    assert out["before"] == {"text": idle, "disabled": False}
    assert out["sent"] == 1
    assert out["after"] == {"text": busy, "disabled": True, "done": True, "pronto": False}
    assert out["changed"] == {"text": idle, "disabled": False, "done": False}, "mudou a molécula: pode calcular de novo"
