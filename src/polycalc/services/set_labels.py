"""Rótulos calculados contra um conjunto de comparação.

Um rótulo que depende de outros cálculos (ex.: "a ligação varia demais em relação ao vizinho da série") só vale para
o conjunto contra o qual foi calculado. Cada rótulo guarda os itens usados na comparação e o conjunto em vigor naquele
momento: todos os cálculos não substituídos e sem falha do mesmo molde de unidade no mesmo módulo. Esse conjunto é mais
largo que a série comparada (entra também outro protocolo ou outra terminação do mesmo molde): o erro é para o lado
seguro, um cálculo desses marca o rótulo para recálculo sem precisar. Quando
esse conjunto muda (entra um tamanho novo, um cálculo é refeito e substitui o antigo), o rótulo é marcado para
recálculo e o cálculo recebe um aviso. Nada é apagado: o rótulo antigo fica, marcado.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import CalculationRun, Oligomer

KEY = "set_labels"
STALE = ("O alerta \"{label}\" foi calculado com {itens} da série, e a série mudou depois. "
         "Importe a série de novo para refazer a comparação antes de confiar nesse alerta.")


def _count(n: int) -> str:
    return f"{n} {'cálculo' if n == 1 else 'cálculos'}"


def _scope(template_id: int, module: str):
    return (
        select(CalculationRun)
        .join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
        .where(Oligomer.template_id == template_id, CalculationRun.module == module,
               CalculationRun.superseded.is_not(True), CalculationRun.status != "failed")
    )


def current_set(s: Session, template_id: int, module: str) -> list[str]:
    """Cálculos em vigor da série no módulo (os que um rótulo de comparação poderia usar)."""

    return sorted(run.uid for run in s.scalars(_scope(template_id, module)))


def attach(s: Session, run: CalculationRun, label: str, items: list[str]) -> dict:
    """Grava em ``run`` o rótulo ``label`` calculado contra ``items`` (uids dos cálculos comparados)."""

    s.flush()
    template_id = run.oligomer.template_id
    entry = {"rotulo": label, "itens": sorted(set(items)), "conjunto": current_set(s, template_id, run.module),
             "recalcular": False}
    meta = dict(run.run_metadata or {})
    meta[KEY] = [*(meta.get(KEY) or []), entry]
    run.run_metadata = meta
    return entry


def refresh(s: Session, template_id: int, module: str) -> list[str]:
    """Marca para recálculo os rótulos da série cujo conjunto mudou; devolve os uids dos cálculos marcados agora."""

    s.flush()
    runs = list(s.scalars(_scope(template_id, module)))
    now = sorted(run.uid for run in runs)
    marked = []
    for run in runs:
        labels = [dict(e) for e in (run.run_metadata or {}).get(KEY) or []]
        stale = [e for e in labels if not e.get("recalcular") and e.get("conjunto") != now]
        if not stale:
            continue
        for e in stale:
            e["recalcular"] = True
        run.run_metadata = {**(run.run_metadata or {}), KEY: labels}
        run.warnings = [*(run.warnings or []),
                        *(STALE.format(label=e.get("rotulo"), itens=_count(len(e.get("itens") or []))) for e in stale)]
        if run.status == "completed":
            run.status = "completed_with_warnings"
        marked.append(run.uid)
    return marked
