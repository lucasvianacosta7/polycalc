"""Segunda opinião da IA sobre uma falha (E17-S02). Só roda quando o pesquisador pede, e só sugere.

Vai para a API: o título, o arquivo e as últimas linhas de cada diagnóstico, o estado do escalonador e os
parâmetros das etapas que falharam. Não vão: perfil do cluster (host, usuário), nomes de pessoas, caminhos locais.
A credencial é a do ambiente (``ANTHROPIC_API_KEY`` ou ``ant auth login``); o PolyCalc não grava chave nenhuma.
O SDK é opcional (``pip install anthropic``), como o paramiko.
"""

from __future__ import annotations

import json

from ..services.errors import ServiceError

MODEL = "claude-opus-5-5"
SYSTEM = (
    "Você ajuda um grupo de modelagem computacional de polímeros conjugados. Os cálculos usam xTB, "
    "sTDA, DFTB+ e ORCA, rodando em clusters Slurm e PBS. Você recebe o diagnóstico de uma "
    "etapa que falhou: as últimas linhas das saídas e os parâmetros usados.\n"
    "Responda em português do Brasil, em até 250 palavras: (1) a causa mais provável, citando a linha que a "
    "sustenta; (2) a mudança concreta no input (palavra-chave, bloco %, parâmetro do xtb ou diretiva do "
    "escalonador). Se as linhas não bastam para concluir, diga isso e diga o que faltaria ver.\n"
    "Separe o que só ajuda a convergência ou o recurso (não muda o resultado) do que muda o modelo — funcional, "
    "base, carga, multiplicidade, temperatura eletrônica: esses ficam marcados como decisão do pesquisador.\n"
    "Quando vierem trechos dos manuais oficiais, apoie a resposta neles e cite a fonte entre colchetes, como "
    "[ORCA 6.1 — manual, p. 123]. Não invente palavra-chave que não esteja no manual ou na saída."
)


def build_prompt(diagnosis: dict, config: dict) -> str:
    items = [d for d in diagnosis.get("diagnoses", [])]
    stages = sorted({s for d in items for s in (d.get("targets") or []) if s})
    params = {s: config["stages"][s]["params"] for s in stages if s in config.get("stages", {})}
    lines = ["Diagnóstico automático do PolyCalc:"]
    for d in items:
        where = " / ".join(x for x in (d.get("mol_dir"), d.get("stage"), d.get("file")) if x) or "job"
        lines += [f"- [{d['rule']}] {d['title']} ({where})", "  Evidência:", *("    " + l for l in str(d["evidence"]).splitlines())]
    lines += ["", "Parâmetros das etapas envolvidas:", json.dumps(params, ensure_ascii=False, indent=1, default=str)]
    refs = [(d.get("rule"), m) for d in items for m in (d.get("manual") or [])]
    if refs:
        lines += ["", "Trechos dos manuais oficiais (biblioteca local do PolyCalc):"]
        for rule, m in refs[:6]:
            body = m.get("text") or m.get("snippet") or ""
            lines += [f"[{m.get('title')}, {m.get('location') or m.get('section')}] (para {rule})", *("    " + l for l in body.splitlines()[:40])]
    resubmit = (diagnosis.get("plan") or {}).get("resubmit")
    if resubmit:
        lines.append(f"Recursos já ajustados para o reenvio: {resubmit}")
    return "\n".join(lines)


def ask(diagnosis: dict, config: dict) -> dict:
    """Texto da IA sobre a falha. Nunca altera a configuração."""
    if not diagnosis.get("diagnoses"):
        raise ServiceError("Não há falha para a IA analisar.", code="NOTHING_TO_ASK")
    try:
        import anthropic
    except ImportError as exc:
        raise ServiceError("A consulta à IA precisa do pacote 'anthropic' (pip install anthropic) e de uma credencial "
                           "no ambiente (ANTHROPIC_API_KEY, ou 'ant auth login'). O PolyCalc não grava a chave.",
                           code="AI_UNAVAILABLE") from exc
    try:
        response = anthropic.Anthropic().beta.messages.create(
            model=MODEL, max_tokens=4000, output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            system=SYSTEM, messages=[{"role": "user", "content": build_prompt(diagnosis, config)}],
        )
    except anthropic.AuthenticationError as exc:
        raise ServiceError("Credencial da API recusada: confira ANTHROPIC_API_KEY ou 'ant auth login'.",
                           code="AI_AUTH") from exc
    except anthropic.RateLimitError as exc:
        raise ServiceError("A API está no limite de uso agora; tente de novo em alguns minutos.", code="AI_BUSY") from exc
    except anthropic.APIConnectionError as exc:
        raise ServiceError("Sem conexão com a API da Anthropic.", code="AI_OFFLINE") from exc
    except anthropic.APIStatusError as exc:
        raise ServiceError(f"A API respondeu com erro {exc.status_code}.", code="AI_ERROR") from exc
    if response.stop_reason == "refusal":
        return {"text": "A IA não respondeu a esta consulta.", "model": response.model}
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    return {"text": text or "A IA não devolveu texto.", "model": response.model}
