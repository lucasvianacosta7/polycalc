"""Dados experimentais por projeto (E14, AC-14-4).

Entram por tabela CSV (uma linha por medida; várias linhas por polímero são repetições) e ficam numa tabela à parte:
valor experimental nunca entra na mesma série de um valor calculado. Aceita vírgula decimal; célula vazia ou não
numérica é ignorada (nunca vira zero). Reimportar um arquivo com o mesmo nome substitui o que veio dele.

Escala de referência (pedido 1205): HOMO/LUMO medidos por voltametria são absolutos só depois de escolhido o nível do
par de referência contra o vácuo, e as fontes escolhem valores diferentes. Duas colunas opcionais guardam isso por
linha: ``escala_referencia`` (rótulo livre) e ``ref_vs_vacuo_eV`` (o nível do par contra o vácuo adotado pela fonte,
negativo). Com uma escala-alvo (``presets.target_scale``), só HOMO e LUMO absolutos mudam:
``E_alvo = E_fonte + (ref_alvo − ref_fonte)``. Gaps e diferenças dentro da mesma fonte não mudam. Sem escala-alvo,
nada é convertido, e o código não traz nenhum valor de escala. Fonte sem ``ref_vs_vacuo_eV`` nunca é convertida;
a comparação avisa quando junta escalas diferentes ou valores sem escala (:func:`scale_note`), sem bloquear.
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import re
import unicodedata
from collections import defaultdict
from typing import cast

from sqlalchemy import CursorResult, delete, select
from sqlalchemy.orm import Session

from ..db import ExperimentalValue, MonomerUnit, Project
from .errors import ServiceError

POLYMER_HEADER = re.compile(r"pol[ií]mero|polymer|mol_name|^name$|^nome$", re.I)
# Colunas de escala: nome inteiro ancorado (um cabeçalho de propriedade como "HOMO (eV escala X)" nunca casa) e sem
# repetição aninhada (custo linear no tamanho do cabeçalho).
SCALE_LABEL_HEADER = re.compile(r"^(escala|scale)([ _-]*(de[ _-]*)?(refer[eê]ncia|reference|ref\.?))?$"
                                r"|^(reference|ref\.?)[ _-]*scale$", re.I)
SCALE_REF_HEADER = re.compile(r"^ref(\.|erence|er[eê]ncia)?[ _-]*(vs\.?|contra)[ _-]*(o[ _-]*)?(v[aá]cuo|vacuum)"
                              r"[ _-]*(ev|\(ev\))?$", re.I)
SCALE_LABEL_MAX = 60
# Faixa aceita para o nível da referência contra o vácuo: só negativo e longe de estourar a conta (não é uma escala).
REF_MIN_EV = -1000.0
# Só estes são níveis absolutos: gaps (óptico ou eletroquímico) são diferenças e não dependem da escala.
ABSOLUTE_LEVELS = ("HOMO_eV", "LUMO_eV")
# Cabeçalho da tabela → (chave, unidade). A ordem importa: o primeiro padrão que casa vence.
KNOWN = [
    (re.compile(r"homo", re.I), ("HOMO_eV", "eV")),
    (re.compile(r"lumo", re.I), ("LUMO_eV", "eV")),
    (re.compile(r"eg\s*eletro|egeletro|eg.*electro", re.I), ("Eg_electro_eV", "eV")),
    (re.compile(r"^eg\b|band\s*gap|gap", re.I), ("Eg_eV", "eV")),
    (re.compile(r"max\s*2", re.I), ("lambda_max2_nm", "nm")),
    (re.compile(r"onset.*\(nm\)|onset\s*$", re.I), ("lambda_onset_nm", "nm")),
    (re.compile(r"max", re.I), ("lambda_max_nm", "nm")),
    (re.compile(r"^mn$", re.I), ("Mn", "g/mol")),
    (re.compile(r"^mw$", re.I), ("Mw", "g/mol")),
    (re.compile(r"^pdi$", re.I), ("PDI", None)),
]
LABELS = {"HOMO_eV": "HOMO experimental", "LUMO_eV": "LUMO experimental", "Eg_eV": "Eg experimental",
          "Eg_electro_eV": "Eg eletroquímico", "lambda_max_nm": "λmax", "lambda_onset_nm": "λonset",
          "lambda_max2_nm": "λmax 2", "Mn": "Mn", "Mw": "Mw", "PDI": "PDI"}


def _clean(header: str) -> str:
    text = "".join(ch for ch in unicodedata.normalize("NFKC", header or "") if ch.isprintable() and ch != "​")
    return text.replace("λ", "lambda ").strip()


def header_key(header: str) -> tuple[str, str | None] | None:
    text = _clean(header)
    for pattern, key in KNOWN:
        if pattern.search(text):
            return key
    return None


def scale_label(text: str | None) -> str | None:
    """Rótulo de escala de uma célula: só caracteres imprimíveis, espaços juntados, até 60 caracteres."""
    clean = " ".join(_clean(text or "").split())
    return clean[:SCALE_LABEL_MAX] or None


def valid_ref(value: float | None) -> float | None:
    """Nível do par de referência contra o vácuo: só número finito e negativo (o par fica abaixo do vácuo)."""
    return value if value is not None and math.isfinite(value) and REF_MIN_EV < value < 0 else None


def _number(cell: str | None) -> float | None:
    text = (cell or "").strip().replace(",", ".").replace("−", "-")  # aceita o sinal tipográfico de menos
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def import_csv(s: Session, project: Project, content: str, filename: str, *, name_map: dict | None = None,
               user_uid: str | None = None) -> dict:
    name_map = {k.casefold(): v for k, v in (name_map or {}).items()}
    reader = csv.DictReader(io.StringIO(content.lstrip("﻿")))
    headers = reader.fieldnames or []
    polymer_col = next((h for h in headers if POLYMER_HEADER.search(_clean(h))), None)
    if polymer_col is None:
        raise ServiceError("A tabela precisa de uma coluna com o nome do polímero (ex.: POLÍMEROS, polymer, mol_name).")
    free = [h for h in headers if h != polymer_col and header_key(h) is None]  # coluna de propriedade nunca é escala
    label_col = next((h for h in free if SCALE_LABEL_HEADER.search(_clean(h))), None)
    ref_col = next((h for h in free if h != label_col and SCALE_REF_HEADER.search(_clean(h))), None)
    columns = cast(dict[str, tuple[str, str | None]],
                   {h: header_key(h) for h in headers if h not in (polymer_col, label_col, ref_col) and header_key(h)})
    if not columns:
        raise ServiceError("Nenhuma coluna de propriedade reconhecida (ex.: E HOMO (eV), E LUMO (eV), Eg (eV), λmax (nm)).")
    sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    replaced = cast(CursorResult, s.execute(delete(ExperimentalValue).where(ExperimentalValue.project_id == project.id,
                                                         ExperimentalValue.source == filename))).rowcount
    units = {m.name.casefold(): m.name for m in s.scalars(select(MonomerUnit).where(MonomerUnit.project_id == project.id))}
    counters: dict[tuple, int] = defaultdict(int)
    n_values, keys, unmatched, refused = 0, set(), set(), set()
    for row in reader:
        original = (row.get(polymer_col) or "").strip()
        if not original:
            continue
        label = scale_label(row.get(label_col)) if label_col else None
        cell = (row.get(ref_col) or "").strip() if ref_col else ""
        ref = valid_ref(_number(cell)) if cell else None
        if cell and ref is None:
            refused.add(original)  # a escala fica só com o rótulo: essa linha nunca é convertida
        mapped = name_map.get(original.casefold(), original)
        polymer = units.get(mapped.casefold(), mapped)
        if mapped.casefold() not in units:
            unmatched.add(original)
        for header, (key, unit) in columns.items():
            value = _number(row.get(header))
            if value is None:
                continue
            counters[(polymer, key)] += 1
            s.add(ExperimentalValue(project_id=project.id, polymer=polymer, source_name=original, key=key, value=value,
                                    unit=unit, replicate=counters[(polymer, key)], source=filename, source_sha256=sha,
                                    created_by=user_uid, scale_label=label, ref_vs_vacuum_eV=ref))
            n_values += 1
            keys.add(key)
    s.flush()
    return {"n_values": n_values, "replaced": replaced, "keys": sorted(keys), "unmatched": sorted(unmatched),
            "n_polymers": len({p for p, _ in counters}), "source_sha256": sha, "scale_refused": sorted(refused)}


def _scale_of(row: ExperimentalValue, target: dict | None) -> tuple[float, dict | None]:
    """Valor de uma medida na escala em que entra na comparação, e essa escala (``None`` = não informada)."""
    ref = valid_ref(row.ref_vs_vacuum_eV)
    if row.key not in ABSOLUTE_LEVELS:
        return row.value, None
    if target is not None and ref is not None:
        return row.value + (target["ref_eV"] - ref), {"label": target["label"], "ref_vs_vacuum_eV": target["ref_eV"],
                                                       "converted": True}
    if row.scale_label or ref is not None:
        return row.value, {"label": row.scale_label, "ref_vs_vacuum_eV": ref, "converted": False}
    return row.value, None


def _scale_id(scale: dict) -> tuple:
    """Duas escalas são a mesma quando têm o mesmo nível contra o vácuo; sem ele, quando têm o mesmo rótulo."""
    if scale["converted"]:
        return ("alvo",)
    if scale["ref_vs_vacuum_eV"] is not None:
        return ("ref", round(scale["ref_vs_vacuum_eV"], 6))
    return ("rotulo", (scale["label"] or "").casefold())


def _distinct(scales) -> list[dict]:
    """Escalas distintas: mesma referência é uma só; rótulo sem número igual ao de uma escala da fonte com número também.

    A escala-alvo não absorve rótulo sem número: esse valor não foi convertido e continua na escala dele.
    """
    by_id: dict[tuple, dict] = {}
    for sc in scales:
        by_id.setdefault(_scale_id(sc), sc)
    numbered = {(sc["label"] or "").casefold() for sc in by_id.values()
                if sc["ref_vs_vacuum_eV"] is not None and not sc["converted"]}
    return [sc for key, sc in by_id.items() if key[0] != "rotulo" or key[1] not in numbered]


def scale_text(scale: dict) -> str:
    ref = scale["ref_vs_vacuum_eV"]
    number = f"{ref:g} eV".replace(".", ",").replace("-", "−") if ref is not None else None
    if scale["label"] and number:
        return f"{scale['label']} ({number})"
    return scale["label"] or number or ""


def summary(s: Session, project: Project, *, target: dict | None = None) -> dict[str, dict]:
    """Por polímero e propriedade: média, desvio-padrão amostral (``None`` com uma medida só) e número de medidas.

    ``target`` (``{"label", "ref_eV"}``, ver ``presets.target_scale``): escala-alvo dos HOMO/LUMO absolutos. Cada
    HOMO/LUMO traz ainda ``scales`` (escalas distintas das medidas, já depois da conversão), ``n_converted``,
    ``n_without_scale`` e ``mixed`` (a média junta repetições de escalas diferentes, ou com e sem escala).
    """
    values: dict[str, dict[str, list[tuple[float, dict | None]]]] = defaultdict(lambda: defaultdict(list))
    for row in s.scalars(select(ExperimentalValue).where(ExperimentalValue.project_id == project.id)
                         .order_by(ExperimentalValue.polymer, ExperimentalValue.key, ExperimentalValue.replicate)):
        values[row.polymer][row.key].append(_scale_of(row, target))
    out: dict[str, dict] = {}
    for polymer, by_key in values.items():
        out[polymer] = {}
        for key, items in by_key.items():
            numbers = [v for v, _ in items]
            mean = sum(numbers) / len(numbers)
            std = math.sqrt(sum((v - mean) ** 2 for v in numbers) / (len(numbers) - 1)) if len(numbers) > 1 else None
            out[polymer][key] = {"mean": mean, "std": std, "n": len(numbers)}
            if key in ABSOLUTE_LEVELS:
                scales = _distinct(sc for _, sc in items if sc is not None)
                n_without = sum(1 for _, sc in items if sc is None)
                out[polymer][key].update({"scales": scales,
                                          "n_converted": sum(1 for _, sc in items if sc and sc["converted"]),
                                          "n_without_scale": n_without,
                                          # repetições de escalas diferentes (ou com e sem escala) na mesma média
                                          "mixed": len(scales) + (1 if n_without else 0) > 1})
    return out


def _names(names: list[str], limit: int = 8, sep: str = ", ") -> str:
    rest = len(names) - limit
    shown = sep.join(names[:limit])
    return shown if rest <= 0 else f"{shown} e mais {rest}"


def scale_note(items: list[tuple[str, dict]]) -> str | None:
    """Aviso de escala para uma comparação com HOMO/LUMO experimentais absolutos (``(polímero, item do summary)``).

    Diz quantos valores foram convertidos para a escala-alvo, se a comparação junta escalas diferentes, quais
    polímeros misturam escalas na mesma média e quais têm valor sem escala informada, sempre com o que fazer. Nunca
    bloqueia; ``None`` quando não há nada a dizer.
    """
    scales: list[dict] = []
    missing: set[str] = set()
    mixed: set[str] = set()
    converted = total = 0
    for polymer, item in items:
        n = int(item.get("n") or 0)
        total += n
        scales += item.get("scales") or []
        if (item["n_without_scale"] if "scales" in item else n) > 0:
            missing.add(polymer)
        if item.get("mixed"):
            mixed.add(polymer)
        converted += int(item.get("n_converted") or 0)
    seen = _distinct(scales)
    target = next((sc for sc in seen if sc["converted"]), None)
    parts = []
    if target is not None:
        parts.append(f"HOMO/LUMO experimentais na escala-alvo {scale_text(target)}: {converted} de {total} "
                     f"{'valor convertido' if total == 1 else 'valores convertidos'}.")
    if len(seen) > 1:
        how = ("Para converter os que faltam, importe o CSV de novo com ref_vs_vacuo_eV dessas fontes."
               if target is not None else
               "Para converter, informe ref_vs_vacuo_eV de cada fonte no CSV e uma escala-alvo no pacote de padrões "
               "(docs/ATUALIZACAO-LAB.md).")
        parts.append(f"Esta comparação junta HOMO/LUMO experimentais de escalas de referência diferentes: "
                     f"{_names([scale_text(sc) for sc in seen], sep='; ')}. Valores absolutos de escalas diferentes "
                     f"não se comparam direto. {how}")
    if mixed:
        parts.append(f"Média com repetições de escalas diferentes (ou com e sem escala): {_names(sorted(mixed))}.")
    if missing:
        parts.append(f"Sem escala de referência informada: {_names(sorted(missing))}. Esses valores entram como vieram, "
                     f"sem conversão. Para informar, importe o CSV de novo com as colunas escala_referencia e "
                     f"ref_vs_vacuo_eV.")
    return " ".join(parts) or None


def keys_of(summary_: dict) -> list[str]:
    return sorted({k for by_key in summary_.values() for k in by_key})
