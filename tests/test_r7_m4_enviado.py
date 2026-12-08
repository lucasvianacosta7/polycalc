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


def _run(tmp_path, mode):
    from polycalc.pipeline.schema import default_config, schema

    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    schema_file = tmp_path / "schema.json"
    schema_file.write_text(json.dumps({**schema(), "default_config": default_config()}), encoding="utf-8")
    harness = Path(__file__).resolve().parent / "js" / "leigo_m4.mjs"
    return json.loads(subprocess.run([node, str(harness), str(WEB / "assets"), str(schema_file), mode], capture_output=True,
                                     text=True, check=True, timeout=60).stdout)


@pytest.mark.parametrize(("mode", "going", "busy", "idle"), [("remote", "Enviando…", "Enviado", "Calcular"),
                                                            ("package", "Gerando…", "Pacote gerado", "Gerar pacote")])
def test_step_three_follows_the_real_state_of_the_send(tmp_path, mode, going, busy, idle):
    """Venustas e Censor (#60 r1): "Enviado" só quando o envio chegou (com job) ou o pacote existe; antes disso,
    "Enviando…"/"Gerando…"; falha certa solta o botão; mudar a molécula ou uma opção solta; voltar trava de novo."""
    out = _run(tmp_path, mode)
    link = "Abrir o pacote" if mode == "package" else "Abrir o envio"
    assert out["errors"] == []
    assert out["before"] == {"text": idle, "disabled": False}
    assert out["sent"] == 1
    assert out["after"] == {"text": going, "disabled": True, "pronto": False, "link": link, "focus": "sent-open", "msg": True}
    assert out["settled"] == {"text": busy, "disabled": True, "msg": True, "polling": mode == "remote"}, "chegou; o envio relê devagar"
    assert out["goalChanged"] == {"text": idle, "disabled": False}, "mudou o que a pessoa quer saber: outro cálculo"
    assert out["goalBack"] == {"text": busy, "disabled": True}
    assert out["changed"] == {"text": idle, "disabled": False, "done": False}, "mudou a molécula: pode calcular de novo"
    assert out["failed"] == {"text": idle, "disabled": False, "msg": True, "enviado": False}, "falha certa: botão volta"
    assert out["postError"] == {"text": idle, "disabled": False, "enviado": False, "alert": True}
    assert "todos os polímeros do projeto escolhido · com as cadeias laterais · 1, 2 e 3 unidades" in out["batchSummary"]
    assert out["batch"] == {"text": "Pedido feito", "disabled": True, "partial": True, "path": False}, "lote parcial diz quem ficou"
    assert out["batchVariant"] == {"text": idle, "disabled": False, "partial": False}, "outra variante: outro lote"
    assert out["batchAll"] == {"text": "Pedido feito", "disabled": True, "msg": True}
    assert out["batchNone"] == {"text": idle, "disabled": False, "msg": True}, "Venustas (#60 r2): nenhum aceito, com o motivo"
    assert out["batchOne"], "1 pedido, no singular"


def test_remote_only_cases_fetch_option_and_unconfirmed_start(tmp_path):
    out = _run(tmp_path, "remote")
    assert out["fetchChanged"] == {"text": "Calcular", "disabled": False, "done": False}, "trazer para este PC: não prende"
    assert out["fetchBack"] == {"text": "Enviado", "disabled": True}
    assert out["unconfirmed"] == {"text": "Não confirmado", "disabled": True, "msg": True, "enviado": False, "polling": True}
    assert out["doubleClick"] == 1, "Venustas (#60 r2): dois cliques com o pedido a caminho mandam um só"
    assert out["quiet"] == {"sameNode": True, "preflights": 0}, "sem mudança: nada refeito, foco no mesmo link"
    assert out["readDown"] == {"text": "Pedido feito", "disabled": True, "msg": True, "raw": False, "focus": "sent-open"}
    assert out["jobFailed"] == {"enviado": {"text": "Enviado", "disabled": True}, "after": {"text": "Calcular", "disabled": False},
                                "msg": True}, "Censor (#60 r2): job que falha depois de Enviado solta o botão"
    assert out["retried"] == {"text": "Enviado", "disabled": True}, "Venustas (#60 r2): reenviado pela janela, trava de novo"
    assert out["stoppedOnChange"] == 0, "Censor (#60 r2): mudou a molécula: para de reler"
    assert out["resumed"]["disabled"] and out["resumed"]["reads"] >= 1, "voltou ao mesmo pedido: volta a reler"
    t = out["table"]
    assert t["remotePreparing"][:3] == ["Enviando…", True, True]
    assert t["remoteJob"][:3] == ["Enviado", True, True]
    # Venustas (#60 r3): reenvio após falha (id antigo, ainda preparando) não diz "Enviado"
    assert t["remoteResend"] == ["Enviando…", True, True,
                                 "Preparando o reenvio. O cálculo ainda não recomeçou no computador de cálculo."]
    assert t["localRunning"][:3] == ["Calculando", True, True]
    assert t["localFailed"][:3] == [None, False, True]
    assert t["done"] == ["Concluído", True, False, "✓ Cálculo concluído."]
    assert t["doneWarn"] == ["Concluído", True, False, "Cálculo concluído com ressalva."]
    assert t["unread"][:3] == ["Pedido feito", True, True] and t["unread"][3].startswith("Pedido recebido, mas não consegui ler")
    assert t["packagePreparing"][:3] == ["Gerando…", True, True]


@pytest.mark.parametrize("mode", ["remote", "package"])
def test_r7_light_items_on_the_new_calculation_screen(tmp_path, mode):
    """R7 (L1): o resumo do passo 3 mostra o SMILES e os tamanhos, sem "(RDKit, Mordred) (RDKit / Mordred)"; a caixa de
    lote não repete a variante. (L3): o perfil sem fila aparece só pelo nome; o modo diz "computador de cálculo". (L7): o
    erro de sintaxe explica o que é SMILES; outro erro, não."""
    out = _run(tmp_path, mode)
    assert out["l1"] == {"smiles": True, "sizes": True, "desc": True, "doubleParen": False, "batch": True}
    assert out["l3"] == {"profile": ["calc"] if mode == "remote" else [], "modeLabel": True, "cluster": False}
    assert out["l7"] == {"syntax": True, "other": False}
