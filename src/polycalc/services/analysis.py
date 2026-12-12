"""Dados para os gráficos de análise (E14, AC-14-1..6).

As grandezas comparáveis entre métodos são quatro, cada uma com a origem escrita:

- ``homo`` / ``lumo`` / ``gap``: do DFT e do TD-DFT vêm da tabela de orbitais (``HOMO_eV``, ``LUMO_eV``, ``gap_eV``);
  do xTB vêm de ``-IP`` e ``-EA`` verticais (``--vipea``) e do gap fundamental ``IP - EA``.
- ``e_opt``: energia da primeira excitação permitida (sTDA e TD-DFT).

Toda estatística (r de Pearson, MAE, regressão em 1/N) é calculada aqui, com numpy, e coberta por teste com valores
conferidos à mão. Valor ausente continua ausente: nunca vira zero e nunca entra numa estatística.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..db import CalculationRun, MonomerUnit, Oligomer, PipelineRun, Project, RepeatUnitTemplate, TimingSample
from ..parsers.spectra import DEFAULT_SETTINGS, gaussian_broaden
from ..parsers.timing import classify_keywords
from . import experimental as exp_data
from .errors import ServiceError
from .series_consistency import check_inverse_n_trend
from .study_keys import study_keys
from .wavefunction import kind_of, mixed_note

VALID = ("completed", "completed_with_warnings")
# UX v2 (1B): só estes módulos têm grandeza ou espectro para os gráficos. ff, rdkit, mordred, scan, md e dftb ficam de
# fora da coleta (antes entravam como "protocolos" sem nenhum gráfico e custavam tempo a cada troca de seletor).
CHART_MODULES = ("xtb", "dft", "tddft", "stda")
# Estado de pipeline ainda sem resultado final no banco (o resultado só entra quando o pacote inteiro termina).
PIPELINE_ACTIVE = ("preparing", "submitted", "running", "collecting")
# Modo pacote: o zip está pronto para baixar e ninguém está executando (revisão IRIS do 1B). Não é "rodando": quem
# usa o pacote precisa executá-lo e importar os resultados.
PIPELINE_PACKAGE_READY = "ready"
PIPELINE_DONE = ("completed", "completed_with_warnings")
# Largura FWHM aceita nos espectros (nm), nas duas rotas: fora disso a gaussiana degenera (0 divide; inf/NaN).
FWHM_LIMITS_NM = (1.0, 200.0)
MIN_POINTS = 3
QUANTITIES = {
    "homo": {"label": "HOMO", "unit": "eV"},
    "lumo": {"label": "LUMO", "unit": "eV"},
    "gap": {"label": "Gap (DFT: HOMO–LUMO; xTB: IP−EA)", "unit": "eV"},
    "e_opt": {"label": "1ª excitação permitida", "unit": "eV"},
    # Sprint leigo R4: λmax do cartão (transição mais forte na janela), em energia, para a Convergência com N.
    "e_lmax": {"label": "λmax (energia da transição mais forte)", "unit": "eV"},
}
# Grandeza calculada → propriedade experimental usada no diagrama de níveis.
EXPERIMENTAL_FOR = {"homo": "HOMO_eV", "lumo": "LUMO_eV", "gap": "Eg_eV"}


def quantities_of(module: str, values: dict) -> dict:
    out: dict[str, dict] = {}

    def put(name, value, origin):
        if value is not None and math.isfinite(value):
            out[name] = {"value": float(value), "origin": origin}

    if module == "xtb":
        ip, ea = values.get("IP_eV"), values.get("EA_eV")
        put("homo", -ip if ip is not None else None, "−IP vertical (xTB --vipea)")
        put("lumo", -ea if ea is not None else None, "−EA vertical (xTB --vipea)")
        put("gap", values.get("fundamental_gap_eV"), "IP − EA (xTB --vipea)")
    elif module in ("dft", "tddft"):
        put("homo", values.get("HOMO_eV"), "orbital HOMO (ORCA, estado fundamental)")
        put("lumo", values.get("LUMO_eV"), "orbital LUMO (ORCA, estado fundamental)")
        put("gap", values.get("gap_eV"), "LUMO − HOMO (ORCA)")
    if module in ("stda", "tddft"):
        put("e_opt", values.get("first_allowed_energy_eV"), "primeira excitação com força de oscilador acima do limite")
        put("e_lmax", values.get("strongest_energy_eV_in_window"), "transição mais forte na janela do espectro (λmax)")
    return out


def strongest_state(states):
    """Estado de maior força do oscilador (empate: o de menor energia), entre os que têm energia e λ finitos."""
    valid = [st for st in states or [] if _finite(st.energy_eV) and _finite(st.wavelength_nm) and st.wavelength_nm > 0
             and _finite(st.oscillator_strength)]
    if not valid:
        return None
    return max(sorted(valid, key=lambda st: st.energy_eV), key=lambda st: st.oscillator_strength)


def short_label(module: str, signature: str | None, geometry: str | None) -> str:
    signature = signature or ""
    suffix = f" · {geometry}" if geometry else ""
    pattern = re.search(r" \| padrão: (anti|syn)\Z", signature)  # pacote com os dois padrões: séries separadas
    suffix += f" · {pattern.group(1)}" if pattern else ""
    if module == "xtb":
        gfn = re.search(r"--gfn\s*(\d)", signature)
        if re.search(r"--gxtb(?:\s|$)", signature):
            name = "g-xTB"
        elif "--gfnff" in signature:
            name = "xTB GFN-FF"
        else:
            name = f"xTB GFN{gfn.group(1) if gfn else '2'}"
        solvent = re.search(r"--(alpb|gbsa|cosmo)\s+(\S+)", signature)
        return name + (f" · {solvent.group(1).upper()}({solvent.group(2)})" if solvent else "") + suffix
    if module in ("dft", "tddft"):
        parts = signature.split(" | ")
        keywords = [p for p in parts if p.strip().startswith("!")]
        method, basis, _ = classify_keywords(keywords, has_tddft_block=module == "tddft")
        level = "/".join(x for x in (method, basis) if x) or "?"
        level += _solvent_label(" ".join(keywords), " ".join(p for p in parts if not p.strip().startswith("!")))
        return ("TD-DFT " if module == "tddft" else "DFT ") + level + suffix
    if module == "stda":
        return ("sTD-DFT-xTB" if "-rpa" in signature else "sTDA") + suffix
    return module + suffix


def _solvent_label(keywords: str, blocks: str) -> str:
    """Modelo de solvente do ORCA para o rótulo: ``CPCM(x)``, ``CPCMC(x)`` ou ``SMD(x)``; ``CPCM`` sem nome quando a linha ``!`` não traz o solvente.

    O SMD pode vir como palavra-chave ``SMD(x)`` ou como ``CPCM(x)`` + bloco ``%cpcm smd true … end`` (o que o próprio
    pipeline escreve); nos dois casos o rótulo é SMD, para não colidir com o CPCM do mesmo solvente.
    """
    found = re.search(r"\b(CPCMC|CPCM|SMD)\b(?:\(([^)]*)\))?", keywords, re.IGNORECASE)
    # Bloco a bloco (corte em "%" e no primeiro "end"): linear no tamanho do eco do input, que vem da saída importada.
    smd_block = any(re.match(r"%cpcm\b", chunk, re.IGNORECASE)
                    and re.search(r"\bsmd\s+true\b", re.split(r"\bend\b", chunk, maxsplit=1, flags=re.IGNORECASE)[0],
                                  re.IGNORECASE)
                    for chunk in re.split(r"(?=%)", blocks))
    if not found and not smd_block:
        return ""
    model = "SMD" if smd_block else found.group(1).upper() if found else "CPCM"
    solvent = (found.group(2) or "").strip() if found else ""
    if not solvent:
        named = re.search(r"\bSMDsolvent\s+\"?([^\"\s]+)", blocks, re.IGNORECASE)
        solvent = named.group(1) if named else ""
    return f" · {model}({solvent})" if solvent else f" · {model}"


HIDDEN_SERIES_FILE = "series_ocultas.json"
_hidden_home: Path | None = None


def configure_hidden_series(home: Path | None) -> None:
    """Pasta onde fica ``series_ocultas.json`` ({código ou uid do estudo: [rótulos]}). Arquivo local, fora do banco."""
    global _hidden_home
    _hidden_home = Path(home) if home else None


def _series_config(project: Project) -> dict:
    if _hidden_home is None:
        return {}
    try:
        data = json.loads((_hidden_home / HIDDEN_SERIES_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    keys, _ambiguous = study_keys(project)  # uid; o código só quando nenhum outro estudo o usa
    entry = next((data[k] for k in (project.uid, project.code) if k in keys and k in data), None)
    if isinstance(entry, list):  # formato curto: só a lista de rótulos a esconder
        return {"ocultar": entry}
    return entry if isinstance(entry, dict) else {}


def hidden_labels(project: Project) -> set[str]:
    """Rótulos que o estudo esconde dos gráficos (as corridas continuam no banco; tirar o rótulo do arquivo volta a mostrar).

    Vale o rótulo **original** da série, não o nome dado em "renomear" (que só muda a exibição)."""
    labels = _series_config(project).get("ocultar") or []
    return {str(x) for x in labels} if isinstance(labels, list) else set()


def display_names(project: Project, labels: set[str]) -> tuple[dict[str, str], list[str]]:
    """Renomeações que valem na tela e as recusadas (com o motivo).

    ``labels`` são os rótulos originais do estudo. Um nome novo que já é rótulo de outra série, ou que duas séries
    receberiam, juntaria séries diferentes num gráfico só: essa renomeação é recusada e a série fica com o rótulo original.
    """
    valid: dict[str, str] = {}
    refused: list[str] = []
    used: set[str] = set()
    for old, new in sorted(label_aliases(project).items()):
        if new == old:
            continue
        if new in labels:
            refused.append(f"“{old}” → “{new}”: já existe uma série com esse nome")
        elif new in used:
            refused.append(f"“{old}” → “{new}”: outra série já recebeu esse nome")
        else:
            valid[old] = new
            used.add(new)
    return valid, refused


def project_labels(s: Session, project: Project) -> set[str]:
    """Rótulos originais das execuções válidas do estudo, sem ler resultados (séries ocultas e renomeações)."""
    stmt = (select(CalculationRun.module, CalculationRun.protocol_signature, CalculationRun.parameters)
            .join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
            .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
            .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
            .where(MonomerUnit.project_id == project.id, CalculationRun.status.in_(VALID),
                   CalculationRun.superseded.is_(False), CalculationRun.module.in_(CHART_MODULES)))
    return {short_label(module, sig, (params or {}).get("geometry")) for module, sig, params in s.execute(stmt)}


def label_aliases(project: Project) -> dict[str, str]:
    """Nome de exibição de um rótulo neste estudo ({"renomear": {rótulo: nome}}), ex.: dizer de que geometria veio."""
    names = _series_config(project).get("renomear") or {}
    return {str(k): str(v) for k, v in names.items() if str(v).strip()} if isinstance(names, dict) else {}


def collect(s: Session, project: Project) -> list[dict]:
    """Uma entrada por execução válida e não substituída do projeto (a mais recente por oligômero e protocolo)."""
    stmt = (select(CalculationRun, Oligomer, MonomerUnit)
            .join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
            .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
            .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
            .where(MonomerUnit.project_id == project.id, CalculationRun.status.in_(VALID),
                   CalculationRun.superseded.is_(False), CalculationRun.module.in_(CHART_MODULES))
            .options(selectinload(CalculationRun.results), selectinload(CalculationRun.states))
            .order_by(CalculationRun.created_at))
    latest: dict[tuple, dict] = {}
    for run, oligomer, monomer in s.execute(stmt):
        geometry = (run.parameters or {}).get("geometry")
        label = short_label(run.module, run.protocol_signature, geometry)
        values = {r.key: r.value for r in run.results}
        quantities = quantities_of(run.module, values)
        strongest = strongest_state(run.states)
        if run.module in ("stda", "tddft") and strongest is not None:
            # Venustas (#45 r1): a mesma definição do cartão (todos os estados), não a janela 250–1200 nm do resumo:
            # um tamanho com o pico abaixo de 250 nm sumia calado da Convergência com N.
            quantities["e_lmax"] = {"value": float(strongest.energy_eV),
                                    "origin": "transição mais forte entre todos os estados (λmax do cartão)"}
        check = (run.run_metadata or {}).get("structure_check") or {}
        latest[(oligomer.id, label)] = {
            "structure_match": check.get("match") if check.get("checked") else None,
            "polymer": monomer.name, "variant": monomer.variant, "n_units": oligomer.n_units, "module": run.module,
            "label": label, "protocol": run.protocol_signature, "geometry": geometry, "run_uid": run.uid,
            "oligomer_uid": oligomer.uid, "status": run.status, "n_states": len(run.states),
            "quantities": quantities, "wavefunction": kind_of(run.run_metadata),
        }
    return sorted(latest.values(), key=lambda r: (r["polymer"], r["variant"], r["n_units"], r["label"]))


def _select(records: list[dict], *, n_units: int | None = None, variant: str | None = None, label: str | None = None) -> list[dict]:
    return [r for r in records if (n_units is None or r["n_units"] == n_units)
            and (variant is None or r["variant"] == variant) and (label is None or r["label"] == label)]


def _value(record: dict, quantity: str) -> float | None:
    item = record["quantities"].get(quantity)
    return item["value"] if item and item.get("value") is not None else None


def stats(xs: list[float], ys: list[float]) -> dict | None:
    """r de Pearson, MAE, viés médio (y − x) e RMSE; ``None`` com menos de 3 pontos."""
    if len(xs) < MIN_POINTS:
        return None
    x, y = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
    diff = y - x
    r = None
    if x.std() > 0 and y.std() > 0:
        r = float(np.corrcoef(x, y)[0, 1])
    return {"n": int(len(x)), "r": r, "mae": float(np.mean(np.abs(diff))), "bias": float(np.mean(diff)),
            "rmse": float(np.sqrt(np.mean(diff ** 2)))}


def fit_inverse_n(points: list[dict]) -> dict | None:
    """Reta valor × 1/N (extrapolação para a cadeia longa); ``None`` com menos de 3 pontos (AC-08-4)."""
    if len(points) < MIN_POINTS:
        return None
    x = np.asarray([1.0 / p["n"] for p in points])
    y = np.asarray([p["value"] for p in points], dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    residual = float(np.sum((y - (intercept + slope * x)) ** 2))
    total = float(np.sum((y - y.mean()) ** 2))
    return {"slope": float(slope), "intercept": float(intercept), "r2": 1.0 - residual / total if total > 0 else 1.0,
            "n": len(points)}


def _too_few(n: int) -> str:
    return f"São precisos {MIN_POINTS} pontos para a estatística; há {n}."


def _has_levels(record: dict) -> bool:
    return _value(record, "homo") is not None or _value(record, "lumo") is not None


def coverage(records: list[dict]) -> dict:
    """Por N: quantos polímeros têm HOMO/LUMO e quantos têm espectro (e quais), para abrir no N mais completo."""
    out: dict[str, dict] = {}
    for n in sorted({r["n_units"] for r in records}):
        rows = [r for r in records if r["n_units"] == n]
        with_levels = sorted({r["polymer"] for r in rows if _has_levels(r)})
        with_spectrum = sorted({r["polymer"] for r in rows if r.get("n_states", 0) > 0})
        names = sorted({r["polymer"] for r in rows})
        out[str(n)] = {"polymers": len(names), "levels": len(with_levels), "spectra": len(with_spectrum),
                       "names": names, "levels_polymers": with_levels, "spectra_polymers": with_spectrum}
    return out


def default_n(cov: dict) -> int | None:
    """N com mais polímeros com HOMO/LUMO (empate: o maior N); sem HOMO/LUMO em nenhum N, o N com mais polímeros."""
    if not cov:
        return None
    return int(max(cov, key=lambda n: (cov[n]["levels"], cov[n]["polymers"], int(n))))


def project_status(s: Session, project: Project) -> dict[str, dict]:
    """Situação de cada polímero pelo pipeline mais recente: ``running``, ``ready``, ``failed``, ``done`` ou ``none``.

    ``ready`` = pacote pronto para download (modo pacote): ninguém executa; falta rodar o pacote e importar.

    Só leitura. Um pipeline remoto só grava resultados quando o pacote inteiro termina: enquanto roda, o polímero não
    tem resultado novo e a tela precisa dizer isso em vez de deixá-lo sumir.
    """
    names = s.execute(select(MonomerUnit.id, MonomerUnit.name).where(MonomerUnit.project_id == project.id)).all()
    by_id = {mid: name for mid, name in names}
    out: dict[str, dict] = {name: {"polymer": name, "state": "none", "pipeline_uid": None, "running": []}
                            for name in sorted(set(by_id.values()))}
    rows = s.scalars(select(PipelineRun).where(PipelineRun.project_id == project.id)
                     .order_by(PipelineRun.created_at, PipelineRun.id))
    for pipe in rows:
        name = by_id.get(pipe.monomer_id) if pipe.monomer_id is not None else None
        if name is None:
            continue
        state = ("running" if pipe.status in PIPELINE_ACTIVE else "ready" if pipe.status == PIPELINE_PACKAGE_READY
                 else "done" if pipe.status in PIPELINE_DONE else "failed" if pipe.status == "failed" else "none")
        running = sorted({(sid, *_n_of(mol)) for mol, stages in (pipe.stage_status or {}).items()
                          for sid, st in (stages or {}).items() if st == "running"},
                         key=lambda x: (x[1] or 0, x[2] or "", x[0]))
        out[name] = {"polymer": name, "state": state, "pipeline_uid": pipe.uid,
                     "running": [{"stage": sid, "n_units": n, "pattern": pat} for sid, n, pat in running]}
    return out


def _n_of(mol_dir: str) -> tuple[int | None, str | None]:
    """N e padrão conformacional da pasta (``<nome>_N<n>`` ou ``<nome>_N<n>_anti|syn``)."""
    m = re.search(r"_N(\d+)(?:_(anti|syn))?$", mol_dir or "")
    return (int(m.group(1)), m.group(2)) if m else (None, None)


def overview(records: list[dict], exp_summary: dict, status: dict[str, dict] | None = None) -> dict:
    labels: dict[str, dict] = {}
    for r in records:
        item = labels.setdefault(r["label"], {"label": r["label"], "module": r["module"], "n_runs": 0,
                                               "quantities": set(), "n_units": set(), "has_spectrum": False})
        item["n_runs"] += 1
        item["quantities"] |= set(r["quantities"])
        item["n_units"].add(r["n_units"])
        item["has_spectrum"] = item["has_spectrum"] or r.get("n_states", 0) > 0
    cov = coverage(records)
    status = status or {}
    return {
        "n_units": sorted({r["n_units"] for r in records}),
        "variants": sorted({r["variant"] for r in records}),
        "polymers": sorted({r["polymer"] for r in records}),
        "labels": [{**v, "quantities": sorted(v["quantities"]), "n_units": sorted(v["n_units"])}
                   for v in sorted(labels.values(), key=lambda v: v["label"])],
        "quantities": QUANTITIES,
        "experimental_keys": sorted({k for by_key in exp_summary.values() for k in by_key}),
        "min_points": MIN_POINTS,
        # Execuções cuja geometria não tem a fórmula do oligômero (ex.: faltam H nas pontas): entram nos gráficos
        # como estão, mas o aviso precisa aparecer junto (nada é corrigido nem escondido em silêncio).
        "n_runs": len(records),
        "n_structure_mismatch": sum(1 for r in records if r.get("structure_match") is False),
        # UX v2 (1B): cobertura por N, o N mais completo e a situação de cada polímero do projeto (pipeline).
        "coverage": cov,
        "default_n": default_n(cov),
        "status": [status[k] for k in sorted(status)],
        "pending": sorted(k for k, v in status.items() if v["state"] == "running"),
    }


def _missing(records: list[dict], present: set[str], expected: list[str] | None, status: dict[str, dict] | None,
             *, n_units: int, variant: str | None) -> list[dict]:
    """Polímeros esperados que não aparecem neste N, com o motivo (nada some em silêncio)."""
    status = status or {}
    here = {r["polymer"] for r in _select(records, n_units=n_units, variant=variant)}
    out = []
    for polymer in sorted(set(expected or []) - present):
        state = status.get(polymer, {}).get("state")
        reason = (state if state in ("running", "ready", "failed")
                  else "no_levels" if polymer in here else "no_n")
        out.append({"polymer": polymer, "reason": reason})
    return out


def _wavefunction_note(records: list[dict], used: Iterable[str], *, with_n: bool = False) -> str | None:
    """Aviso de mistura de simetria quebrada com outro tipo entre as execuções usadas (por ``run_uid``)."""

    used = set(used)
    return mixed_note([(f"{r['polymer']}{' N=' + str(r['n_units']) if with_n else ''} ({r['label']})",
                        r.get("wavefunction")) for r in records if r["run_uid"] in used])


def levels(records: list[dict], exp_summary: dict, *, n_units: int, variant: str | None = None,
           expected: list[str] | None = None, status: dict[str, dict] | None = None) -> dict:
    chosen = _select(records, n_units=n_units, variant=variant)
    by_polymer: dict[tuple, list[dict]] = defaultdict(list)
    for r in chosen:
        by_polymer[(r["polymer"], r["variant"])].append(r)
    polymers = []
    for (polymer, var), rows in sorted(by_polymer.items()):
        series = [{"label": r["label"], "module": r["module"], "run_uid": r["run_uid"],
                   "homo": _value(r, "homo"), "lumo": _value(r, "lumo"), "gap": _value(r, "gap"),
                   "origin": {q: r["quantities"][q]["origin"] for q in ("homo", "lumo", "gap") if q in r["quantities"]}}
                  for r in sorted(rows, key=lambda r: r["label"])]
        series = [x for x in series if x["homo"] is not None or x["lumo"] is not None]
        experimental = {q: exp_summary[polymer][key] for q, key in EXPERIMENTAL_FOR.items()
                        if polymer in exp_summary and key in exp_summary[polymer]}
        if series or experimental:
            polymers.append({"polymer": polymer, "variant": var, "series": series, "experimental": experimental})
    present = {p["polymer"] for p in polymers if p["series"]}
    return {"n_units": n_units, "variant": variant, "polymers": polymers,
            "labels": sorted({x["label"] for p in polymers for x in p["series"]}),
            "wavefunction_note": _wavefunction_note(chosen, (x["run_uid"] for p in polymers for x in p["series"])),
            # Um item por polímero e nível: com duas variantes o mesmo valor experimental não conta duas vezes.
            "scale_note": exp_data.scale_note(list({(p["polymer"], q): (p["polymer"], p["experimental"][q])
                                                    for p in polymers for q in ("homo", "lumo")
                                                    if q in p["experimental"]}.values())),
            "missing": _missing(records, present, expected, status, n_units=n_units, variant=variant)}


def record_flags(record: dict) -> list[str]:
    """Bandeiras de uma execução que pesam numa comparação: concluída com aviso, ou fórmula do arquivo de saída que
    não confere com a esperada. Sem bandeira: lista vazia."""
    flags = []
    if record.get("status") == "completed_with_warnings":
        flags.append("concluído com aviso")
    if record.get("structure_match") is False:
        flags.append("fórmula da saída não confere com a esperada")
    return flags


def parity(records: list[dict], quantity: str, x_label: str, y_label: str, *, n_units: int, variant: str | None = None) -> dict:
    """Método × método no mesmo sistema. O par fica marcado (``flagged``) quando qualquer um dos dois lados tem
    bandeira (``record_flags``), e o resumo sai em duas versões: com todos os pares (``stats``) e sem os marcados
    (``stats_unflagged``). Nenhum par é descartado calado: o marcado continua no gráfico e na tabela."""
    x_rows = {(r["polymer"], r["variant"]): r for r in _select(records, n_units=n_units, variant=variant, label=x_label)}
    y_rows = {(r["polymer"], r["variant"]): r for r in _select(records, n_units=n_units, variant=variant, label=y_label)}
    xs = {k: _value(r, quantity) for k, r in x_rows.items()}
    ys = {k: _value(r, quantity) for k, r in y_rows.items()}
    points = []
    for k in sorted(xs):
        if k not in ys or xs[k] is None or ys[k] is None:
            continue
        flags = [f"{label}: {flag}" for label, row in ((x_label, x_rows[k]), (y_label, y_rows[k]))
                 for flag in record_flags(row)]
        points.append({"polymer": k[0], "variant": k[1], "x": xs[k], "y": ys[k], "flagged": bool(flags),
                       "flags": flags})
    result = stats([p["x"] for p in points], [p["y"] for p in points])
    clean = [p for p in points if not p["flagged"]]
    result_clean = stats([p["x"] for p in clean], [p["y"] for p in clean])
    used = [r["run_uid"] for p in points for r in (x_rows[(p["polymer"], p["variant"])], y_rows[(p["polymer"], p["variant"])])]
    return {"quantity": quantity, "x_label": x_label, "y_label": y_label, "n_units": n_units, "points": points,
            "stats": result, "reason": None if result else _too_few(len(points)),
            "n_flagged": len(points) - len(clean), "stats_unflagged": result_clean,
            "reason_unflagged": None if result_clean else _too_few(len(clean)),
            "wavefunction_note": _wavefunction_note(records, used)}


def versus_experimental(records: list[dict], exp_summary: dict, quantity: str, exp_key: str, *, n_units: int,
                        variant: str | None = None) -> dict:
    by_label: dict[str, list[dict]] = defaultdict(list)
    for r in _select(records, n_units=n_units, variant=variant):
        calc = _value(r, quantity)
        exp = exp_summary.get(r["polymer"], {}).get(exp_key)
        if calc is None or exp is None:
            continue
        by_label[r["label"]].append({"polymer": r["polymer"], "variant": r["variant"], "calc": calc, "exp": exp["mean"],
                                     "exp_std": exp["std"], "exp_n": exp["n"], "run_uid": r["run_uid"]})
    series = []
    for label in sorted(by_label):
        points = sorted(by_label[label], key=lambda p: p["polymer"])
        result = stats([p["exp"] for p in points], [p["calc"] for p in points])
        series.append({"label": label, "points": points, "stats": result,
                       "reason": None if result else _too_few(len(points))})
    used = [p["run_uid"] for points in by_label.values() for p in points]
    compared = sorted({p["polymer"] for points in by_label.values() for p in points})
    note = (exp_data.scale_note([(polymer, exp_summary[polymer][exp_key]) for polymer in compared])
            if exp_key in exp_data.ABSOLUTE_LEVELS else None)
    return {"quantity": quantity, "exp_key": exp_key, "n_units": n_units, "series": series,
            "wavefunction_note": _wavefunction_note(records, used), "scale_note": note}


def convergence(records: list[dict], quantity: str, label: str, *, variant: str | None = None) -> dict:
    by_polymer: dict[tuple, list[dict]] = defaultdict(list)
    for r in _select(records, variant=variant, label=label):
        value = _value(r, quantity)
        if value is not None:
            by_polymer[(r["polymer"], r["variant"])].append({"n": r["n_units"], "value": value, "run_uid": r["run_uid"]})
    polymers = []
    for (polymer, var), points in sorted(by_polymer.items()):
        points.sort(key=lambda p: p["n"])
        fit = fit_inverse_n(points)
        alt = fit_inverse_n(points[1:]) if fit else None
        extrapolated = [f["intercept"] for f in (fit, alt) if f]
        trend = check_inverse_n_trend(points)
        polymers.append({"polymer": polymer, "variant": var, "points": points, "fit": fit, "fit_without_first": alt,
                         "range": [min(extrapolated), max(extrapolated)] if len(extrapolated) > 1 else None,
                         "outliers": trend["outliers"],
                         "reason": None if fit else f"São precisos {MIN_POINTS} pontos para a reta em 1/N; há {len(points)}."})
    used = [p["run_uid"] for item in polymers for p in item["points"]]
    return {"quantity": quantity, "label": label, "polymers": polymers,
            "wavefunction_note": _wavefunction_note(records, used, with_n=True)}


def cost_accuracy(records: list[dict], exp_summary: dict, quantity: str, exp_key: str, walltimes: dict[str, float], *,
                  n_units: int, variant: str | None = None) -> list[dict]:
    """Por protocolo: MAE contra o experimental e tempo de parede mediano das execuções que têm tempo registrado."""
    versus = versus_experimental(records, exp_summary, quantity, exp_key, n_units=n_units, variant=variant)
    rows = []
    for item in versus["series"]:
        times = [walltimes[r["run_uid"]] for r in _select(records, n_units=n_units, variant=variant, label=item["label"])
                 if r["run_uid"] in walltimes]
        rows.append({"label": item["label"], "mae": item["stats"]["mae"] if item["stats"] else None,
                     "n": len(item["points"]), "median_walltime_s": float(np.median(times)) if times else None,
                     "n_timed": len(times)})
    return rows


def run_walltimes(s: Session) -> dict[str, float]:
    return {ref: t for ref, t in s.execute(select(TimingSample.source_ref, TimingSample.walltime_s)
                                           .where(TimingSample.source == "run"))}


# Limites do eixo de exibição do espectro (nm). Fora disso o gráfico não estica a janela.
DISPLAY_LIMITS_NM = (50.0, 2000.0)
DISPLAY_MIN_SPAN_NM = 100.0


def display_window(states: list[dict], fwhm_nm: float, threshold: float = DEFAULT_SETTINGS.oscillator_threshold) -> tuple[float, float]:
    """Janela **só de exibição**: dos estados com f ≥ limiar (sem nenhum, todos), com margem de 2 × FWHM, em múltiplos de 10 nm."""
    valid = [st for st in states if _finite(st.get("wavelength_nm")) and st["wavelength_nm"] > 0
             and _finite(st.get("oscillator_strength"))]
    basis = [st for st in valid if st["oscillator_strength"] >= threshold] or valid
    if not basis:
        return DEFAULT_SETTINGS.wavelength_min_nm, DEFAULT_SETTINGS.wavelength_max_nm
    wls = [st["wavelength_nm"] for st in basis]
    lo = math.floor((min(wls) - 2 * fwhm_nm) / 10) * 10
    hi = math.ceil((max(wls) + 2 * fwhm_nm) / 10) * 10
    if hi - lo < DISPLAY_MIN_SPAN_NM:
        mid = (lo + hi) / 2
        lo, hi = math.floor((mid - DISPLAY_MIN_SPAN_NM / 2) / 10) * 10, math.ceil((mid + DISPLAY_MIN_SPAN_NM / 2) / 10) * 10
    return _clamp_window(lo, hi)


def _clamp_window(lo: float, hi: float) -> tuple[float, float]:
    """Põe a janela dentro de 50–2000 nm **deslocando-a**, sem invertê-la e sem ficar menor que 100 nm (THEMIS, 1B).

    Ex.: estado claro a 2300 nm → (1900, 2000), com o estado fora do eixo e contado; a 30 nm → (50, 150).
    """
    lo_limit, hi_limit = DISPLAY_LIMITS_NM
    if lo < lo_limit:
        lo, hi = lo_limit, max(hi, lo_limit + DISPLAY_MIN_SPAN_NM)
    if hi > hi_limit:
        lo, hi = min(lo, hi_limit - DISPLAY_MIN_SPAN_NM), hi_limit
    return float(max(lo, lo_limit)), float(hi)


def check_fwhm(fwhm_nm: float) -> float:
    """FWHM aceita pelas rotas de espectro (1–200 nm); fora disso, erro de pedido (400), nunca 500 (AEGIS, 1B)."""
    lo, hi = FWHM_LIMITS_NM
    if not (isinstance(fwhm_nm, (int, float)) and lo <= fwhm_nm <= hi):
        raise ServiceError(f"A largura (FWHM) deve ficar entre {lo:.0f} e {hi:.0f} nm.")
    return float(fwhm_nm)


def _finite(v) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(v)


def display_spectrum(states: list[dict], fwhm_nm: float = DEFAULT_SETTINGS.gaussian_fwhm_nm,
                     window_nm: tuple[float, float] | None = None,
                     threshold: float = DEFAULT_SETTINGS.oscillator_threshold) -> dict:
    """Curva alargada para o **gráfico**, numa janela ajustada aos estados (UX v2, 1B).

    Mesma soma de gaussianas de ``parsers.spectra`` (``gaussian_broaden``, todos os estados entram), só que numa grade
    que contém os estados com f ≥ limiar. A janela científica (250–1200 nm de ``DEFAULT_SETTINGS``), os descritores de
    ``summarize_states``, o CSV e os presets **não mudam**: esta função só serve ao desenho.
    """
    lo, hi = window_nm or display_window(states, fwhm_nm, threshold)
    step = DEFAULT_SETTINGS.wavelength_step_nm
    grid = np.arange(lo, hi + step / 2, step)
    intensity = gaussian_broaden([st["wavelength_nm"] for st in states], [st["oscillator_strength"] for st in states],
                                 grid, fwhm_nm)
    inside = [st for st in states if lo <= st["wavelength_nm"] <= hi]
    outside = [st for st in states if not lo <= st["wavelength_nm"] <= hi]
    top = float(intensity.max()) if intensity.size else 0.0
    return {
        "wavelength_nm": grid.round(3).tolist(), "intensity": intensity.round(6).tolist(), "fwhm_nm": fwhm_nm,
        "window_nm": [lo, hi], "sticks": inside, "n_states": len(states),
        "n_bright": sum(1 for st in states if (st.get("oscillator_strength") or 0) >= threshold),
        "n_below": sum(1 for st in outside if st["wavelength_nm"] < lo),
        "n_above": sum(1 for st in outside if st["wavelength_nm"] > hi),
        "n_bright_outside": sum(1 for st in outside if (st.get("oscillator_strength") or 0) >= threshold),
        # Curva ainda alta na borda (> 1 % do máximo): a janela foi limitada e há pico cortado.
        "cut": bool(top > 0 and (intensity[0] > 0.01 * top or intensity[-1] > 0.01 * top)),
        "threshold": threshold,
    }


def spectra(s: Session, project: Project, polymer: str, n_units: int, *, variant: str | None = None,
            fwhm_nm: float = 25.0, window_nm: tuple[float, float] | None = None, hidden: set[str] | None = None,
            aliases: dict[str, str] | None = None) -> dict:
    """``hidden``: rótulos que a tela não mostra; ``aliases``: nome de exibição por rótulo (``series_ocultas.json``,
    aplicados pela rota). As séries ocultas voltam em ``hidden``, pelo rótulo original."""
    hidden = hidden or set()
    aliases = aliases or {}
    gone: set[str] = set()
    stmt = (select(CalculationRun, MonomerUnit)
            .join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
            .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
            .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
            .where(MonomerUnit.project_id == project.id, MonomerUnit.name == polymer, Oligomer.n_units == n_units,
                   CalculationRun.status.in_(VALID), CalculationRun.superseded.is_(False),
                   CalculationRun.module.in_(("stda", "tddft")))
            .options(selectinload(CalculationRun.states))
            .order_by(CalculationRun.created_at))
    latest: dict[tuple, dict] = {}
    for run, monomer in s.execute(stmt):
        if variant and monomer.variant != variant:
            continue
        states = [{"state": st.state, "energy_eV": st.energy_eV, "wavelength_nm": st.wavelength_nm,
                   "oscillator_strength": st.oscillator_strength} for st in run.states]
        if not states:
            continue
        label = short_label(run.module, run.protocol_signature, (run.parameters or {}).get("geometry"))
        if label in hidden:
            gone.add(label)
            continue
        label = aliases.get(label, label)
        latest[(monomer.variant, label)] = {"label": label, "module": run.module, "variant": monomer.variant,
                                            "run_uid": run.uid, **display_spectrum(states, fwhm_nm, window_nm)}
    return {"polymer": polymer, "n_units": n_units, "fwhm_nm": fwhm_nm,
            "series": [latest[k] for k in sorted(latest)], "hidden": sorted(gone),
            "note": "Alargamento gaussiano apenas para visualização — não é previsão experimental calibrada."}


# --------------------------------------------------------------------------- #
# Transições dos estados excitados (E23)
# --------------------------------------------------------------------------- #

def run_transitions(s: Session, run_uid: str) -> dict:
    """Contribuições orbitais de cada estado, lidas na hora do arquivo de saída guardado na importação."""
    from pathlib import Path

    from ..db import RunFile
    from ..parsers import transitions as T
    from .errors import NotFound, ServiceError

    run = s.scalar(select(CalculationRun).where(CalculationRun.uid == run_uid))
    if run is None:
        raise NotFound(f"Execução {run_uid} não encontrada.")
    if run.module not in ("tddft", "stda"):
        raise ServiceError("Só execuções de TD-DFT e sTDA têm estados excitados.", code="NOT_EXCITED")
    role = "tddft_out" if run.module == "tddft" else "stda_out"
    file = s.scalar(select(RunFile).where(RunFile.run_id == run.id, RunFile.role == role))
    path = next((Path(p) for p in (file.stored_path, file.original_path) if p and Path(p).is_file()), None) if file else None
    if path is None:
        raise ServiceError("A saída desta execução não está neste computador (só o resumo foi importado).", code="NO_OUTPUT")
    text = path.read_text(errors="replace")
    parsed = T.orca_transitions(text) if run.module == "tddft" else T.stda_transitions(text)
    states = T.labelled(parsed)
    by_state = {st.state: st for st in run.states}
    for st in states:  # força do oscilador e λ da tabela de absorção já importada (o ORCA não repete no bloco)
        known = by_state.get(st["state"])
        if known is not None:
            st["f"] = known.oscillator_strength if st["f"] is None else st["f"]
            st["wavelength_nm"] = st["wavelength_nm"] or known.wavelength_nm
    return {"run_uid": run.uid, "module": run.module, "states": states, **T.homo_and_note(parsed)}
