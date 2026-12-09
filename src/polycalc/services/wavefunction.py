"""Tipo da função de onda de cada cálculo e o aviso de mistura nas comparações.

Resultado de uma função de onda irrestrita com simetria quebrada (singleto que deixou de ser camada fechada, em geral
depois do reinício pedido pela análise de estabilidade) não se compara direto com resultado de camada fechada: HOMO,
LUMO, gap e energias vêm de descrições diferentes. Tabelas, gráficos e datasets que juntam os dois tipos avisam.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..parsers.orca import BROKEN_SYMMETRY, CLOSED_SHELL

SHOWN = 5  # nomes listados no aviso; o resto vira "e mais N"


def kind_of(run_metadata: dict | None) -> str | None:
    """Tipo gravado pelo leitor do ORCA (``wavefunction``), ou o do registro de estabilidade; ``None`` se não há."""

    meta = run_metadata or {}
    kind = meta.get("wavefunction") or (meta.get("scf_stability") or {}).get("final_wavefunction")
    return kind if isinstance(kind, str) else None


def mixes_broken_symmetry(kinds: Iterable[str | None]) -> bool:
    """Há simetria quebrada junto com outro tipo (camada fechada, outra função de onda ou tipo não registrado)."""

    found = list(kinds)
    return BROKEN_SYMMETRY in found and any(k != BROKEN_SYMMETRY for k in found)


def mixed_note(items: list[tuple[str, str | None]]) -> str | None:
    """Aviso para uma comparação com pares (nome mostrado, tipo); ``None`` quando não mistura simetria quebrada."""

    if not mixes_broken_symmetry(k for _, k in items):
        return None
    broken = sorted({name for name, k in items if k == BROKEN_SYMMETRY})
    others = sorted({k or "sem tipo registrado" for _, k in items if k != BROKEN_SYMMETRY})
    n_others = sum(1 for _, k in items if k != BROKEN_SYMMETRY)
    if len(broken) > SHOWN:
        listed = ", ".join(broken[:SHOWN]) + f" e mais {len(broken) - SHOWN}"
    else:
        listed = " e ".join([", ".join(broken[:-1]), broken[-1]]) if len(broken) > 1 else broken[0]
    verb = "vem" if len(broken) == 1 else "vêm"
    rest = "o outro resultado é" if n_others == 1 else "os outros resultados são"
    return (f"Mistura tipos de função de onda: {listed} {verb} de função irrestrita com simetria quebrada (singleto "
            f"cujos elétrons α e β ocupam orbitais diferentes); {rest} {' ou '.join(_kind_phrase(k) for k in others)}. "
            "Não são diretamente comparáveis: compare dentro de cada tipo.")


def _kind_phrase(kind: str) -> str:
    """Tipo com o substantivo junto: "de camada fechada", "de função irrestrita", "sem tipo registrado"."""

    if kind == "sem tipo registrado":
        return kind
    return f"de {kind}" if kind == CLOSED_SHELL else f"de função {kind}"
