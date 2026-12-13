"""Proveniência de cada cálculo exportado (pedido 0812, item 1).

Todo resultado exportado leva junto, por cálculo:

- a versão do PolyCalc que importou o cálculo (``polycalc_version``), ao lado da versão que gerou a exportação;
- o programa e a versão dele (``program``, ``program_version``);
- o nível de convergência usado (``convergence``): os parâmetros de convergência da etapa (``opt_level``, ``acc``,
  ``scf``, ``grid``, ``scc_tolerance``) ou, num cálculo importado de fora, as palavras-chave do ORCA
  (``TightSCF``, ``ExtremeSCF``, ``VeryTightOpt``, ``DefGrid3``, ``Grid5``…). Sem nada disso: "não registrado";
- a identidade da estrutura (``formula_expected``, ``formula_observed``, ``identity``): a fórmula esperada
  (n × unidade + terminais) conferida contra a do arquivo de saída na importação; ``identity`` = ok, falha ou
  não conferida;
- como a otimização do ORCA fechou (``opt_closure``, pedido 1616): todos os critérios, ``overachieved`` (gradiente ou
  passo), tudo menos a energia, convergiu sem classe identificada ou não convergiu, lido da saída; e os resíduos do
  último ciclo (``opt_residuals``), cada critério em valor, tolerância e múltiplo da tolerância. Vazio fora de otimização;
- como o SCF começou (``scf_start``, pedido 1616, adendo 3): ``do zero`` (com o chute do programa) ou ``orbitais
  lidos`` (MORead pedido na entrada ou AutoStart), lido da saída do ORCA. Vazio quando a saída não diz;
- o solvente implícito usado de fato (``solvation``, pedido 2026-12-13 18:45): modelo, solvente, constante dielétrica,
  índice de refração, Rsolv e, no TD-DFT, o regime (equilíbrio ou não), copiados da saída com a linha. Vazio
  em fase gasosa.

Uma rodada de teste e uma de produção não se misturam num texto: cada linha diz de onde veio.
"""

from __future__ import annotations

import re
from typing import Any

from .. import __version__
from ..parsers.orca import SOLVATION_LABEL_MAX, closure_label, closure_residuals, scf_start_label, solvation_label

NOT_RECORDED = "não registrado"
CONVERGENCE_KEYS = ("opt_level", "acc", "scf", "grid", "scc_tolerance")
# TightSCF, VeryTightOpt, ExtremeSCF…; grades do ORCA 5/6 (DefGrid3) e do ORCA 4 (Grid5, FinalGrid6).
_ORCA_CONVERGENCE = re.compile(
    r"^(?:(?:very|extreme)?(?:tight|loose|normal|sloppy|strong)(?:scf|opt)|extremescf|(?:def|final)?grid\d)$", re.I)
FIELDS = ("polycalc_version", "program", "program_version", "convergence", "formula_expected", "formula_observed",
          "identity", "opt_closure", "opt_residuals", "scf_start", "solvation")


def _text(value: Any, limit: int = 120) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = " ".join(str(value).split())[:limit]
    return text or None


def convergence_level(parameters: dict | None, metadata: dict | None = None) -> str:
    """Parâmetros de convergência da etapa (``chave=valor``) ou palavras-chave do ORCA; "não registrado" sem nada."""
    params = parameters if isinstance(parameters, dict) else {}
    parts = [f"{k}={v}" for k in CONVERGENCE_KEYS if (v := _text(params.get(k), 40)) is not None]
    if parts:
        return "; ".join(parts)
    lines = (metadata or {}).get("keywords") if isinstance(metadata, dict) else None
    words = [w for line in lines or [] if isinstance(line, str) for w in line.replace("!", " ").split()]
    found = list(dict.fromkeys(w for w in words if _ORCA_CONVERGENCE.match(w)))
    return " ".join(found) if found else NOT_RECORDED


def identity(metadata: dict | None) -> dict[str, str | None]:
    """Fórmula esperada × obtida gravada na importação (``structure_check``) e o resultado."""
    check = (metadata or {}).get("structure_check") if isinstance(metadata, dict) else None
    if not isinstance(check, dict):
        return {"formula_expected": None, "formula_observed": None, "identity": "não conferida"}
    result = ("ok" if check.get("match") else "falha") if check.get("checked") else "não conferida"
    return {"formula_expected": _text(check.get("expected")), "formula_observed": _text(check.get("observed")),
            "identity": result}


def closure(metadata: dict | None) -> dict[str, str | None]:
    """Classe de fechamento e resíduos do último ciclo gravados na importação (``optimization_closure``)."""
    record = metadata.get("optimization_closure") if isinstance(metadata, dict) else None
    return {"opt_closure": closure_label(record), "opt_residuals": _text(closure_residuals(record), 600)}


def start_of_scf(metadata: dict | None) -> str | None:
    """Como o SCF começou, gravado na importação (``scf_start``): ``do zero (…)`` ou ``orbitais lidos (…)``."""
    record = metadata.get("scf_start") if isinstance(metadata, dict) else None
    return _text(scf_start_label(record))


def solvation(metadata: dict | None) -> str | None:
    """Solvente implícito gravado na importação (``implicit_solvation``), numa linha: o arquivo uma vez e ``(l. N)`` em cada campo."""
    record = metadata.get("implicit_solvation") if isinstance(metadata, dict) else None
    return _text(solvation_label(record), SOLVATION_LABEL_MAX)   # o rótulo já tem teto: nada some aqui


def run_provenance(run: Any) -> dict[str, str | None]:
    """Os campos de ``FIELDS`` de um ``CalculationRun``."""
    software = run.software if isinstance(run.software, dict) else {}
    return {"polycalc_version": _text(run.polycalc_version, 20), "program": _text(software.get("name"), 40),
            "program_version": _text(software.get("version"), 60),
            "convergence": convergence_level(run.parameters, run.run_metadata), **identity(run.run_metadata),
            **closure(run.run_metadata), "scf_start": start_of_scf(run.run_metadata),
            "solvation": solvation(run.run_metadata)}


def export_header() -> dict[str, str]:
    """O que vai no topo (ou no arquivo irmão) de toda exportação: a versão do PolyCalc que gerou."""
    return {"polycalc_version_export": __version__}
