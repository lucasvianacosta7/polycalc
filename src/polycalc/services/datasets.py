"""Construção e exportação de datasets consolidados.

Dois formatos de linha:

- ``oligomer``: uma linha por oligômero (estrutura molecular). Colunas de
  features: ``<prefixo>_<propriedade>`` (ex.: ``xtb_HOMO_eV``, ``rdk_MolWt``).
- ``polymer``: uma linha por unidade repetitiva, escolhendo o N de cada módulo,
  por exemplo (descritores em N = 2, xTB em N = 4,
  InChIKey de N = 1). Colunas de métodos quânticos levam o N no prefixo
  (``xtb4_HOMO_eV``).

Regras de integridade:

- valores ausentes ficam vazios (NaN), nunca zero;
- só entram execuções concluídas e não substituídas; para cada célula, a
  execução de origem fica registrada (``<prefixo>_run_uid``);
- se execuções com protocolos diferentes alimentam a mesma coluna, o relatório
  registra um aviso e a coluna ``<prefixo>_protocol`` mostra o protocolo por linha;
- a "matriz limpa" (remoção de colunas com ausências/invariantes, regra do
  notebook) só é aplicada quando pedida, e o relatório lista o que saiu.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import __version__
from ..parsers import method_warnings as MW
from ..files import atomic_path, spreadsheet_frame, write_error_message, xlsx_without_formulas
from ..config import Settings
from ..db import CalculationRun, Dataset, MonomerUnit, Oligomer, Result
from ..db.models import RepeatUnitTemplate
from ..descriptors.common import audit_features
from ..modules import MODULES
from . import provenance as PROV
from .errors import ServiceError
from .series_consistency import check_dataframe_series
from .structures import get_project, safe_name
from .wavefunction import kind_of, mixes_broken_symmetry

DESCRIPTOR_MODULES = ("rdkit", "mordred")
VALID_RUN_STATUS = ("completed", "completed_with_warnings")
CONFORMER_SINGLE_LABEL = "confôrmero único"
CONFORMER_SENSITIVE_KEYS = frozenset({
    "dipole_Debye",
    "Qxx_raw", "Qxy_raw", "Qxz_raw", "Qyy_raw", "Qyz_raw", "Qzz_raw",
    "quad_q1", "quad_q2", "quad_q3", "quad_trace", "quad_anisotropy",
})


def release_reason(run_metadata: dict) -> str | None:
    """Motivo da liberação à mão de uma geometria reprovada no portão de frequências; segue com o dado exportado."""
    reasons = [str(release["reason"]) for gate in run_metadata.get("gates") or []
               if isinstance(release := (gate.get("checks") or {}).get("freq_release"), dict) and release.get("reason")]
    return " | ".join(reasons) or None


def _prefix(module: str, n: int | None, mode: str, repeated: bool) -> str:
    spec = MODULES[module]
    base = spec.feature_prefix.rstrip("_")
    if module in DESCRIPTOR_MODULES:
        if mode == "polymer" and repeated and n is not None:
            return f"{base}{n}_"
        return f"{base}_"
    if mode == "polymer" and n is not None:
        return f"{base}{n}_"
    return f"{base}_"


def _latest_runs(s: Session, oligomer_ids: list[int], module: str, protocol: str | None) -> dict[int, CalculationRun]:
    stmt = select(CalculationRun).where(
        CalculationRun.oligomer_id.in_(oligomer_ids),
        CalculationRun.module == module,
        CalculationRun.status.in_(VALID_RUN_STATUS),
        CalculationRun.superseded.is_(False),
    ).order_by(CalculationRun.created_at)
    if protocol:
        stmt = stmt.where(CalculationRun.protocol_signature == protocol)
    chosen: dict[int, CalculationRun] = {}
    for run in s.scalars(stmt):
        chosen[run.oligomer_id] = run  # o mais recente prevalece
    return chosen


def available_protocols(s: Session, project_uid: str) -> dict:
    """Protocolos disponíveis por módulo (para o usuário escolher e não misturar)."""

    project = get_project(s, project_uid)
    stmt = (
        select(CalculationRun.module, CalculationRun.protocol_signature, Oligomer.n_units)
        .join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
        .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
        .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
        .where(MonomerUnit.project_id == project.id, CalculationRun.status.in_(VALID_RUN_STATUS),
               CalculationRun.superseded.is_(False))
    )
    out: dict = {}
    for module, signature, n in s.execute(stmt):
        entry = out.setdefault(module, {})
        item = entry.setdefault(signature, {"protocol": signature, "n_runs": 0, "n_units": set()})
        item["n_runs"] += 1
        item["n_units"].add(n)
    return {m: [{**v, "n_units": sorted(v["n_units"])} for v in sigs.values()] for m, sigs in out.items()}


def _window_nm() -> tuple[int, int]:
    """Faixa fixa dos descritores ``*_in_window`` (parsers/spectra.py, DEFAULT_SETTINGS)."""
    from ..parsers.spectra import DEFAULT_SETTINGS

    return int(DEFAULT_SETTINGS.wavelength_min_nm), int(DEFAULT_SETTINGS.wavelength_max_nm)


# Venustas (#61 r1): colunas de espectro que não estão no registro dos módulos (o registro tem só as de energia, λ e f).
_SPECTRUM_EXTRA = {
    "n_states_in_window": "Número de estados na janela {lo}–{hi} nm",
    "strongest_state_in_window": "Número do estado da transição mais intensa na janela {lo}–{hi} nm",
    "first_allowed_state": "Número do estado da 1ª transição com f ≥ {f}",
}


def _output_label(module: str, key: str) -> str | None:
    """Descrição da coluna no dicionário do XLSX (a do registro dos módulos; R7, M7: diz a faixa das colunas "na janela")."""
    spec = MODULES.get(module)
    label = next((o.label for o in spec.outputs if o.key == key), None) if spec else None
    if label is None and module in ("stda", "tddft") and key in _SPECTRUM_EXTRA:
        from ..parsers.spectra import DEFAULT_SETTINGS

        lo, hi = _window_nm()
        label = _SPECTRUM_EXTRA[key].format(lo=lo, hi=hi, f=f"{DEFAULT_SETTINGS.oscillator_threshold:g}".replace(".", ","))
    if label is None and key.endswith("_in_window"):   # Censor (#61 r1): toda coluna na janela diz a faixa
        lo, hi = _window_nm()
        label = f"Só estados na janela {lo}–{hi} nm"
    return label


def window_note() -> str:
    """R7 (M7): o λmax tem duas leituras no PolyCalc. As colunas ``*_in_window`` são descritores da janela fixa de
    parsers/spectra.py; o resumo e a Convergência com N usam a transição mais forte entre todos os estados."""
    lo, hi = _window_nm()
    return (f"Colunas que terminam em _in_window: só estados entre {lo} e {hi} nm. O λmax do resumo e da Convergência com N usa a "
            "transição mais forte entre todos os estados; nos tamanhos pequenos os dois podem diferir.")


def build_dataset(s: Session, project_uid: str, config: dict) -> dict:
    """Monta o DataFrame + dicionário de colunas + proveniência + relatório."""

    project = get_project(s, project_uid)
    mode = config.get("mode", "oligomer")
    if mode not in ("oligomer", "polymer"):
        raise ServiceError("Formato de linha inválido (use 'oligomer' ou 'polymer').")
    module_specs = config.get("modules") or []
    if not module_specs:
        raise ServiceError("Selecione ao menos um módulo/família de features.")
    for spec in module_specs:
        if spec.get("module") not in MODULES or MODULES[spec["module"]].mode == "planned":
            raise ServiceError(f"Módulo inválido para dataset: {spec.get('module')}")
        if mode == "polymer" and not spec.get("n_units"):
            raise ServiceError(f"Informe o N para o módulo {spec['module']} (formato por polímero).")

    stmt = (
        select(Oligomer)
        .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
        .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
        .where(MonomerUnit.project_id == project.id)
        .order_by(MonomerUnit.name, MonomerUnit.variant, Oligomer.n_units)
    )
    if config.get("monomer_uids"):
        stmt = stmt.where(MonomerUnit.uid.in_(config["monomer_uids"]))
    if config.get("variants"):
        stmt = stmt.where(MonomerUnit.variant.in_(config["variants"]))
    oligomers = s.scalars(stmt).all()
    if mode == "oligomer" and config.get("n_units"):
        oligomers = [o for o in oligomers if o.n_units in set(config["n_units"])]
    if not oligomers:
        raise ServiceError("Nenhum oligômero corresponde à seleção.")

    report: dict = {"warnings": [], "modules": [], "cleaning": None}
    columns: list[dict] = []
    provenance: dict[str, dict] = {}

    # ---------------- linhas base ----------------
    rows: dict = {}
    order: list = []
    row_oligomer: dict[int, dict[Any, Oligomer]]
    if mode == "oligomer":
        for o in oligomers:
            t, m = o.template, o.template.monomer
            key: int | str = o.id
            order.append(key)
            rows[key] = {
                "oligomer_uid": o.uid, "polymer": m.name, "variant": m.variant, "n_units": o.n_units,
                "inchikey": o.inchikey, "inchikey_status": o.inchikey_status, "smiles": o.smiles,
                "monomer_smiles_input": m.input_smiles, "monomer_smiles": m.canonical_smiles,
                "repeat_unit_smiles": t.template_smiles, "tail_atom_idx": t.tail_atom_idx,
                "head_atom_idx": t.head_atom_idx, "end_groups": o.end_group_treatment,
                "monomer_uid": m.uid, "template_uid": t.uid, "project_uid": project.uid, "project": project.name,
            }
        row_oligomer = {o.id: {None: o} for o in oligomers}
    else:
        by_template: dict[int, dict[int, Oligomer]] = {}
        for o in oligomers:
            by_template.setdefault(o.template_id, {})[o.n_units] = o
        id_n = int(config.get("identifier_n") or 1)
        for template_id, by_n in by_template.items():
            any_o = next(iter(by_n.values()))
            t, m = any_o.template, any_o.template.monomer
            order.append(template_id)
            ident = by_n.get(id_n)
            rows[template_id] = {
                "template_uid": t.uid, "polymer": m.name, "variant": m.variant,
                "inchikey": ident.inchikey if ident else None, "inchikey_n_units": id_n,
                "monomer_smiles_input": m.input_smiles, "monomer_smiles": m.canonical_smiles,
                "repeat_unit_smiles": t.template_smiles, "tail_atom_idx": t.tail_atom_idx,
                "head_atom_idx": t.head_atom_idx, "monomer_uid": m.uid, "project_uid": project.uid,
                "project": project.name,
            }
            if ident is None:
                report["warnings"].append(f"{m.name} ({m.variant}): não há oligômero N={id_n} para o InChIKey.")
        row_oligomer = {tid: by_n for tid, by_n in by_template.items()}

    if not config.get("include_structure_columns", True):
        for r in rows.values():
            for k in ("monomer_smiles_input", "monomer_smiles", "repeat_unit_smiles", "tail_atom_idx",
                      "head_atom_idx", "smiles"):
                r.pop(k, None)
    for col in next(iter(rows.values())).keys():
        columns.append({"column": col, "kind": "identifier/metadata", "module": None, "key": None, "unit": None,
                        "n_units": None, "conformer_scope": None})

    # ---------------- features ----------------
    module_counts: dict[str, int] = {}
    for spec in module_specs:
        module_counts[spec["module"]] = module_counts.get(spec["module"], 0) + 1

    feature_columns: list[str] = []
    for spec in module_specs:
        module = spec["module"]
        n = spec.get("n_units")
        prefix = _prefix(module, n, mode, module_counts[module] > 1)
        keys_filter = set(spec["keys"]) if spec.get("keys") else None

        targets: dict = {}
        for row_key in order:
            olig = row_oligomer[row_key].get(None) if mode == "oligomer" else row_oligomer[row_key].get(n)
            if olig is not None:
                targets[row_key] = olig
        runs = _latest_runs(s, [o.id for o in targets.values()], module, spec.get("protocol"))
        signatures = {cast(str, r.protocol_signature) for r in runs.values()}  # sempre preenchida (calculations.py)
        module_report = {"module": module, "n_units": n, "prefix": prefix, "protocol_filter": spec.get("protocol"),
                         "rows_with_result": len(runs), "rows_total": len(order), "protocols": sorted(signatures)}
        if len(signatures) > 1:
            report["warnings"].append(
                f"{module}{' N=' + str(n) if n else ''}: {len(signatures)} protocolos diferentes alimentam as mesmas "
                "colunas. Veja a coluna de protocolo por linha ou filtre por um protocolo."
            )
        kinds = {run.uid: kind_of(run.run_metadata) for run in runs.values()}
        mixed = mixes_broken_symmetry(kinds.values())
        if mixed:
            report["warnings"].append(
                f"{module}{' N=' + str(n) if n else ''}: mistura função de onda irrestrita com simetria quebrada e outro "
                "tipo nas mesmas colunas. Não são diretamente comparáveis: veja a coluna de função de onda por linha.")
        report["modules"].append(module_report)

        run_ids = [r.id for r in runs.values()]
        results = s.scalars(select(Result).where(Result.run_id.in_(run_ids))).all() if run_ids else []
        by_run: dict[int, list[Result]] = {}
        units: dict[str, str | None] = {}
        for res in results:
            if keys_filter and res.key not in keys_filter:
                continue
            by_run.setdefault(res.run_id, []).append(res)
            units.setdefault(res.key, res.unit)

        all_keys: list[str] = []
        seen = set()
        for res in results:
            if (keys_filter and res.key not in keys_filter) or res.key in seen:
                continue
            seen.add(res.key)
            all_keys.append(res.key)

        col_name: dict[str, str] = {}
        has_conformer_sensitive = any(
            res.key in CONFORMER_SENSITIVE_KEYS and res.value is not None
            for res_list in by_run.values() for res in res_list
        )
        for key in all_keys:
            bare = key
            for p in ("rdk_", "mordred_"):
                if bare.startswith(p):
                    bare = bare[len(p):]
            col_name[key] = f"{prefix}{bare}"
            feature_columns.append(col_name[key])
            columns.append({"column": col_name[key], "kind": "feature", "module": module, "key": key,
                            "unit": units.get(key), "description": _output_label(module, key),
                            "n_units": n if mode == "polymer" else None,
                            "conformer_scope": CONFORMER_SINGLE_LABEL if key in CONFORMER_SENSITIVE_KEYS else None})

        meta_cols = [f"{prefix}run_uid", f"{prefix}status"]
        if has_conformer_sensitive:
            meta_cols.append(f"{prefix}conformer_scope")
        if len(signatures) > 1 or config.get("include_protocol_columns"):
            meta_cols.append(f"{prefix}protocol")
        if mixed:
            meta_cols.append(f"{prefix}funcao_de_onda")
        for c in meta_cols:
            columns.append({"column": c, "kind": "provenance", "module": module, "key": None, "unit": None,
                            "n_units": n if mode == "polymer" else None, "conformer_scope": None})

        for row_key in order:
            row = rows[row_key]
            olig = targets.get(row_key)
            run = runs.get(olig.id) if olig is not None else None
            for key in all_keys:
                row[col_name[key]] = np.nan
            row[f"{prefix}run_uid"] = run.uid if run else None
            row[f"{prefix}status"] = (run.status if run else ("sem oligômero" if olig is None else "sem execução"))
            if f"{prefix}conformer_scope" in meta_cols:
                has_row_sensitive = run is not None and any(
                    res.key in CONFORMER_SENSITIVE_KEYS and res.value is not None
                    for res in by_run.get(run.id, [])
                )
                row[f"{prefix}conformer_scope"] = (
                    (run.run_metadata or {}).get("conformer_scope") or CONFORMER_SINGLE_LABEL
                ) if has_row_sensitive and run is not None else None
            if f"{prefix}protocol" in meta_cols:
                row[f"{prefix}protocol"] = run.protocol_signature if run else None
            if mixed:
                row[f"{prefix}funcao_de_onda"] = kinds.get(run.uid) if run else None
            if run:
                olig = cast(Oligomer, olig)  # só há execução quando há oligômero (linha acima)
                meta_run = run.run_metadata or {}
                provenance[run.uid] = {
                    "run_uid": run.uid, "module": module, "mode": run.mode, "status": run.status,
                    "suspect": bool(meta_run.get("xtb_suspect")),
                    "suspect_reasons": " | ".join(meta_run.get("suspect_reasons") or []),
                    "oligomer_uid": olig.uid, "polymer": olig.template.monomer.name,
                    "variant": olig.template.monomer.variant, "n_units": olig.n_units,
                    "protocol": run.protocol_signature, "software": json.dumps(run.software, ensure_ascii=False),
                    "parameters": json.dumps(run.parameters, ensure_ascii=False), "source_dir": run.source_dir,
                    "warnings": " | ".join(run.warnings or []),
                    "geometry_release_reason": release_reason(meta_run),
                    "geometry_provisional": meta_run.get("geometry_provisional"),
                    "method_warnings": " | ".join(MW.effective_warnings(meta_run)) or None,
                    "geometry_characterization": (meta_run.get("geometry_characterization") or {}).get("label"),
                    "wavefunction": kinds.get(run.uid),
                    "finished_at": run.finished_at.isoformat() if run.finished_at else None,
                    **PROV.run_provenance(run),   # pedido 0812: versões, convergência e identidade da estrutura
                }
                for res in by_run.get(run.id, []):
                    row[col_name[res.key]] = res.value if res.value is not None else np.nan

    df = pd.DataFrame([rows[k] for k in order])
    for col in feature_columns:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    audit = audit_features(df, [c for c in feature_columns if c in df.columns]) if feature_columns else pd.DataFrame()
    if config.get("clean") == "notebook" and not audit.empty:
        drop = audit.loc[audit["status"] != "OK", "feature"].tolist()
        df = df.drop(columns=drop)
        columns = [c for c in columns if c["column"] not in set(drop)]
        report["cleaning"] = {
            "rule": "mantém apenas colunas completas, finitas e não invariantes",
            "dropped": len(drop),
            "dropped_by_status": audit.loc[audit["status"] != "OK", "status"].value_counts().to_dict(),
            "retained": int((audit["status"] == "OK").sum()),
        }
    _alerts_order_and_columns(config, df, audit, columns, report)
    catalog = report.pop("_catalog")
    df = report.pop("_df")
    columns = report.pop("_columns")
    report["n_rows"] = int(len(df))
    report["n_feature_columns"] = int(sum(1 for c in columns if c["kind"] == "feature"))
    report["missing_cells"] = int(df[[c["column"] for c in columns if c["kind"] == "feature"]].isna().sum().sum()) if report["n_feature_columns"] else 0
    conformer_cols = [c["column"] for c in columns if c.get("conformer_scope") == CONFORMER_SINGLE_LABEL]
    if conformer_cols:
        report["conformer_scope"] = {
            "label": CONFORMER_SINGLE_LABEL,
            "columns": conformer_cols,
            "note": "Dipolo e quadrupolo vêm de um único confôrmero (não são médias de ensemble).",
        }
    failed = sorted(f"{p['polymer']} N={p['n_units']} ({p['module']}): esperada {p['formula_expected']}, "
                    f"obtida {p['formula_observed']}" for p in provenance.values() if p.get("identity") == "falha")
    if failed:
        report["warnings"].append(
            f"{len(failed)} cálculo(s) com fórmula diferente da esperada (estrutura com átomos a mais ou a menos?): "
            + "; ".join(failed[:10]) + (" …" if len(failed) > 10 else "") + ". Depois de exportar, veja a aba/arquivo de proveniência.")
    report["identity"] = {k: sum(1 for p in provenance.values() if p.get("identity") == k)
                          for k in ("ok", "falha", "não conferida")}
    return {"data": df, "columns": pd.DataFrame(columns), "provenance": pd.DataFrame(list(provenance.values())),
            "audit": audit, "report": report, "catalog": catalog}


def _identity_text(counts: dict) -> str:
    """Resumo do portão de identidade para a aba "sobre"."""
    if not any(counts.values()):
        return "nenhum cálculo no dataset"
    return (f"{counts.get('ok', 0)} ok, {counts.get('falha', 0)} com fórmula diferente da esperada, "
            f"{counts.get('não conferida', 0)} não conferido(s) (fórmula esperada = n × unidade + terminais)")


IDENTITY = ("polymer", "variant", "n_units")
STATUS_TEXT = {
    "ALL_MISSING": "sem nenhum valor",
    "HAS_MISSING": "incompleta (faltam valores em algumas linhas)",
    "CONSTANT": "invariante (o mesmo valor em todas as linhas: não informa nada)",
    "CONSTANT_WITH_MISSING": "incompleta e, onde existe, sempre o mesmo valor",
}


def _alerts_order_and_columns(config: dict, df: pd.DataFrame, audit: pd.DataFrame, columns: list[dict], report: dict) -> None:
    """E21: alertas de colunas e linhas incompletas, ordem (por sistema ou por N) e só as colunas escolhidas."""
    module_of = {c["column"]: c["module"] for c in columns if c["kind"] == "feature"}
    col_alerts = []
    if not audit.empty:
        for rec in audit.to_dict(orient="records"):
            if rec["status"] != "OK":
                col_alerts.append({"column": rec["feature"], "family": module_of.get(rec["feature"]), "status": rec["status"],
                                   "n_missing": int(rec["n_missing"]), "text": STATUS_TEXT.get(rec["status"], rec["status"])})
    row_alerts = []
    by_module: dict[str, list[str]] = {}
    for col, mod in module_of.items():
        if col in df.columns:
            by_module.setdefault(mod, []).append(col)
    for _, row in df.iterrows():
        missing = sorted(m for m, cols in by_module.items() if row[cols].isna().all())
        if missing:
            row_alerts.append({"polymer": row.get("polymer"), "variant": row.get("variant"),
                               "n_units": int(row["n_units"]) if "n_units" in df.columns and pd.notna(row.get("n_units")) else None,
                               "missing": missing})
    report["alerts"] = {"columns": col_alerts, "rows": row_alerts}

    sc_raw = config.get("series_consistency")
    sc_kwargs: dict[str, float] = {}
    if sc_raw is not None:
        if not isinstance(sc_raw, dict):
            raise ServiceError("series_consistency precisa ser um objeto com limiares numéricos.")
        for key in sc_raw:
            if key not in ("energy_jump_kcal_mol", "trend_residual_eV"):
                raise ServiceError(f"Parâmetro desconhecido em series_consistency: '{key}'.")
            if sc_raw[key] is not None:
                val = sc_raw[key]
                if isinstance(val, bool) or not isinstance(val, (int, float)) or not np.isfinite(float(val)) or float(val) <= 0:
                    raise ServiceError(f"{key} precisa ser um número positivo.")
                sc_kwargs[key] = float(val)
    if config.get("mode", "oligomer") == "oligomer":
        try:
            series_check = check_dataframe_series(df, columns, **sc_kwargs)
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc
        report["alerts"]["series"] = {"energy": series_check["energy"], "trend": series_check["trend"]}
        report["warnings"].extend(series_check["warnings"])

    sort = config.get("sort") or "polymer"
    keys = (["n_units", "polymer", "variant"] if sort == "n_units" and "n_units" in df.columns
            else [k for k in ("polymer", "variant", "n_units") if k in df.columns])
    df = df.sort_values(keys, kind="stable").reset_index(drop=True)

    kind_of = {c["column"]: c for c in columns}
    report["_catalog"] = [{"column": c, "kind": kind_of.get(c, {}).get("kind", "identifier/metadata"),
                           "family": kind_of.get(c, {}).get("module") or "identificação"} for c in df.columns]
    chosen = config.get("columns")
    if chosen:
        unknown = [c for c in chosen if c not in df.columns]
        if unknown:
            raise ServiceError(f"Colunas que não existem nesta seleção: {', '.join(unknown)}.", code="UNKNOWN_COLUMNS")
        keep = [c for c in IDENTITY if c in df.columns] + [c for c in chosen if c not in IDENTITY]
        df = df[keep]
        columns = [c for c in columns if c["column"] in set(keep)]
    report["_df"], report["_columns"] = df, columns


def export_dataset(s: Session, settings: Settings, project_uid: str, name: str, config: dict) -> Dataset:
    built = build_dataset(s, project_uid, config)
    project = get_project(s, project_uid)
    dataset = Dataset(project_id=project.id, name=name or "dataset", config=config, polycalc_version=__version__)
    s.add(dataset)
    s.flush()

    folder = settings.exports_dir / dataset.uid
    folder.mkdir(parents=True, exist_ok=True)
    stem = safe_name(f"{project.name}_{dataset.name}")
    csv_path = folder / f"{stem}.csv"
    xlsx_path = folder / f"{stem}.xlsx"
    # R7 (M7, opção a do Nexus): as linhas da aba "sobre" também num arquivo irmão, para quem baixa só o CSV.
    sobre_path = folder / f"{stem}.sobre.json"
    # Pedido 0812: a proveniência por cálculo (versões, convergência, identidade) também em CSV, ao lado do dataset.
    prov_path = folder / f"{stem}.proveniencia.csv"

    meta_rows = [
        {"campo": "dataset_uid", "valor": dataset.uid},
        {"campo": "projeto", "valor": f"{project.name} ({project.uid})"},
        {"campo": "gerado_em", "valor": dataset.created_at.isoformat()},
        {"campo": "polycalc_version", "valor": __version__},
        {"campo": "proveniencia_por_calculo",
         "valor": f"{prov_path.name} e aba 'proveniencia': versão do PolyCalc que importou, programa e versão, "
                  "nível de convergência, identidade (fórmula esperada × obtida) e, nas otimizações do ORCA, classe "
                  "de fechamento e resíduos do último ciclo de cada cálculo"},
        {"campo": "identidade", "valor": _identity_text(built["report"].get("identity") or {})},
        {"campo": "configuracao", "valor": json.dumps(config, ensure_ascii=False)},
        {"campo": "avisos", "valor": " | ".join(built["report"]["warnings"]) or "nenhum"},
        {"campo": "limpeza", "valor": json.dumps(built["report"]["cleaning"], ensure_ascii=False)},
        {"campo": "valores_ausentes", "valor": "células vazias = ausente/não calculado (nunca zero)"},
    ]
    if built["report"].get("conformer_scope"):
        scope = built["report"]["conformer_scope"]
        meta_rows.append({
            "campo": "dependencia_conformacional",
            "valor": f"{scope['label']} (não são médias de ensemble): " + ", ".join(scope["columns"]),
        })
    if any(str(c).endswith("_in_window") for c in built["data"].columns):
        meta_rows.append({"campo": "lambda_max", "valor": window_note()})
        built["report"]["window_note"] = True  # a tela só avisa da faixa quando ela está mesmo neste XLSX
    meta = pd.DataFrame(meta_rows)
    # Escrita atômica (NFR-CONF-3): os três arquivos vão para *.tmp e só ganham o nome final no fim.
    try:
        with atomic_path(csv_path) as tmp_csv, atomic_path(xlsx_path) as tmp_xlsx, atomic_path(sobre_path) as tmp_sobre, \
                atomic_path(prov_path) as tmp_prov:
            # Texto que abriria como fórmula: prefixo ' no CSV; no XLSX a célula fica como texto (valor exato).
            spreadsheet_frame(built["data"]).to_csv(tmp_csv, index=False, encoding="utf-8-sig", na_rep="")
            tmp_sobre.write_text(json.dumps(meta_rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            spreadsheet_frame(built["provenance"]).to_csv(tmp_prov, index=False, encoding="utf-8-sig", na_rep="")
            writer = pd.ExcelWriter(tmp_xlsx, engine="openpyxl")
            try:
                built["data"].to_excel(writer, sheet_name="dataset", index=False)
                built["columns"].to_excel(writer, sheet_name="colunas", index=False)
                built["provenance"].to_excel(writer, sheet_name="proveniencia", index=False)
                if not built["audit"].empty:
                    built["audit"].to_excel(writer, sheet_name="auditoria_features", index=False)
                meta.to_excel(writer, sheet_name="sobre", index=False)
                xlsx_without_formulas(writer.book)
            except BaseException:
                try:
                    writer.close()
                except Exception:  # noqa: S110 - o erro original é o que importa
                    pass
                raise
            writer.close()
    except OSError as exc:
        raise ServiceError(write_error_message(xlsx_path, exc)) from exc

    dataset.n_rows = int(len(built["data"]))
    dataset.n_columns = int(len(built["data"].columns))
    dataset.files = {"csv": str(csv_path), "xlsx": str(xlsx_path), "sobre": str(sobre_path),
                     "proveniencia": str(prov_path)}
    dataset.report = built["report"]
    s.flush()
    return dataset


def dataset_dict(d: Dataset) -> dict:
    return {
        "uid": d.uid, "name": d.name, "config": d.config, "n_rows": d.n_rows, "n_columns": d.n_columns,
        "files": {k: Path(v).name for k, v in (d.files or {}).items()}, "report": d.report,
        "created_at": d.created_at.isoformat() if d.created_at else None,
    }


def preview_dataset(s: Session, project_uid: str, config: dict, limit: int = 30) -> dict:
    built = build_dataset(s, project_uid, config)
    df = built["data"]
    head = df.head(limit).replace({np.nan: None})
    return {
        "columns": list(df.columns), "rows": head.to_dict(orient="records"), "n_rows": int(len(df)),
        "n_columns": int(len(df.columns)), "report": built["report"], "catalog": built["catalog"],
        "audit_counts": built["audit"]["status"].value_counts().to_dict() if not built["audit"].empty else {},
    }
