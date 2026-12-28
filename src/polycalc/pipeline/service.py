"""Orquestração do pipeline: validação → estruturas → pacote → execução (pacote, local ou cluster) → importação."""

from __future__ import annotations

import json
import logging
import math
import shlex
import shutil
import signal
import socket
import subprocess
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import object_session

from .. import __version__, platform
from ..files import atomic_write_text, is_within, spreadsheet_rows, write_spreadsheet_header
from ..chem import rdkit_version
from ..config import Settings
from ..db import Database, MonomerUnit, Oligomer, PipelineRun, Project, User
from ..db.models import utcnow
from ..parsers.common import ParseResult
from ..parsers.geometry import compare_formula, elements_from_xyz
from ..runners import JobContext, Runner
from ..services import access
from ..services import structures as S
from ..services import set_labels
from ..services.calculations import (VERSION_DIVERGENCE_PREFIX, software_from_metadata, store_parse_result,
                                     version_divergences)
from ..services.errors import NotFound, ServiceError
from . import environment as env
from . import admission, gates, inputs, notify, powershell, repro_gate, scratch, sizing
from . import patterns as CP
from . import rule_selection as RS
from . import characterization as CH
from . import identity as ID
from . import sensitivity as SENS
from .schema import STAGES, parameter_sources, validate_config

EXEC_STAGES = inputs.RUN_ORDER
SELECTION_CSV = "selecao.csv"  # tabela da seleção por regra, na raiz do pacote
CHARGE_STAGES: dict[str, tuple[str, str]] = {
    "xtb": ("charge", "uhf"),
    "dft": ("charge", "multiplicity"),
    "tddft": ("charge", "multiplicity"),
    "md": ("charge", "uhf"),
    "scan": ("charge", "uhf"),
}
TOOLS_BY_STAGE = {"xtb": ["XTB"], "stda": ["XTB4STDA", "STDA"], "dftb": ["DFTBPLUS"], "dft": ["ORCA"], "tddft": ["ORCA"],
                  "md": ["XTB"], "scan": ["XTB"]}
FINAL = ("completed", "completed_with_warnings", "failed")


def where_to_run(settings: Settings) -> dict:
    """Onde o botão Calcular roda o caminho padrão (espectro e orbitais: xTB + sTDA), sem o pesquisador escolher.

    Perfil marcado como padrão vence: quem instalou escolheu o computador de cálculo (e este pode não ser lugar de
    calcular). Sem marca: ``local`` se os programas estão neste computador; senão ``remote`` no primeiro perfil com os
    programas; senão ``none`` (a tela avisa já no passo 1 e oferece o pacote)."""
    tools = env.load_tools(settings)
    needed = sorted({t for sid in ("xtb", "stda") for t in TOOLS_BY_STAGE[sid]})
    missing = [tools[t]["label"] for t in needed if not tools[t]["found"]]
    profile = env.default_profile(settings)
    if profile and profile.get("default"):
        choice = "remote"
    else:
        choice = "local" if not missing else "remote" if profile else "none"
    return {"choice": choice, "profile": profile["name"] if profile else None, "missing_local": missing}


# --------------------------------------------------------------------------- #
# Serialização
# --------------------------------------------------------------------------- #

def _project_uid(p: PipelineRun) -> str | None:
    """UID do projeto do pipeline (UX v2, lote 2: a tela liga o pipeline aos gráficos do projeto). Só leitura."""
    s = object_session(p)
    if s is None or p.project_id is None:
        return None
    return s.scalar(select(Project.uid).where(Project.id == p.project_id))


def pipeline_dict(p: PipelineRun) -> dict:
    return {
        "uid": p.uid, "name": p.name, "mode": p.mode, "status": p.status, "config": p.config,
        "project_uid": _project_uid(p),
        "warnings": p.warnings or [], "errors": p.errors or [], "oligomer_uids": p.oligomer_uids or [],
        "molecule_dirs": p.molecule_dirs or {}, "stage_status": p.stage_status or {},
        "has_zip": bool(p.zip_path and Path(p.zip_path).is_file()), "package_dir": p.package_dir,
        "profile_name": p.profile_name, "remote_dir": p.remote_dir, "remote_job_id": p.remote_job_id,
        "job_uid": p.job_uid, "run_uids": p.run_uids or [], "parameter_sources": p.parameter_sources or [],
        "enabled_stages": [sid for sid, st in (p.config or {}).get("stages", {}).items() if st.get("enabled")],
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "finished_at": p.finished_at.isoformat() if p.finished_at else None,
    }


def follow_profiles(settings: Settings) -> dict[str, bool] | None:
    """Nome de cada perfil -> o vigia segue os envios dele sozinho (sem fila; R7, G1). Com fila, o fim vem pelo e-mail
    do escalonador ou pela consulta de reserva de Ambiente; a tela diz qual dos dois vale. ``None``: a lista de perfis
    não pôde ser lida (a tela trata como perfil não encontrado; Venustas, #57 r2)."""
    from .watcher import queued  # import tardio: o vigia usa este módulo

    try:
        profiles = env.list_profiles(settings)
    except (OSError, ValueError):
        return None
    return {str(p["name"]): not queued(p) for p in profiles}


def get_pipeline(s, uid: str) -> PipelineRun:
    p = s.scalar(select(PipelineRun).where(PipelineRun.uid == uid))
    if p is None:
        raise NotFound(f"Pipeline {uid} não encontrado.")
    return p


# Sprint leigo R4, item 2: o selo "Atenção" diz o motivo. Avisos conhecidos ganham frase simples e o que afetam; os
# outros aparecem como foram gravados. O texto original vem junto (detalhe técnico).
QUAD_ORIGIN_PLAIN = {
    "kind": "quad_origin",
    "text": "A geometria final do xTB ficou com o centro de massa fora da origem.",
    "affects": "Afeta só o quadrupolo (uma grandeza extra da tabela de features). λmax, espectro, HOMO, LUMO e gap não mudam.",
    # Venustas e Censor (#46 r2): com a opção ligada o aviso ainda aparece quando não dá para centrar; o texto cobre o caso.
    # R6: antes da coleta do quadrupolo, a execução remota padrão também voltava com o aviso; o texto cobre esse caso.
    "fix": "Cálculos novos já centram a molécula. Este aviso aparece em cálculo antigo, com “Quadrupolo na geometria "
           "centrada” desligado, ou quando não deu para centrar (ex.: elemento fora de H, B, C, N, O, F, Si, P, S, Cl, Se, "
           "Br, I; o motivo fica no xtb.err). Num cálculo feito no computador de cálculo, aparece também quando os "
           "resultados foram baixados por uma versão anterior do PolyCalc, que não trazia os arquivos do quadrupolo. "
           "Se você não usa o quadrupolo, não precisa fazer nada.",
}


MODULE_NAME = {"xtb": "xTB", "stda": "sTDA", "dft": "DFT", "tddft": "TD-DFT", "dftb": "DFTB+", "ff": "geometria", "md": "MD"}


def plain_warning(text: str) -> dict:
    """Frase simples para um aviso gravado numa execução (o original fica em ``detail``)."""
    if "centro de massa" in text and "quadrupolo" in text:
        return {**QUAD_ORIGIN_PLAIN, "detail": text}
    return {"kind": "other", "text": text, "affects": None, "fix": None, "detail": text}


def run_warnings(s, p: PipelineRun) -> list[dict]:
    """Avisos das execuções deste pipeline, agrupados pela frase simples: [{text, affects, fix, where: [...], details}]."""
    from ..db import CalculationRun

    uids = list(p.run_uids or [])
    if not uids:
        return []
    groups: dict[str, dict] = {}
    rows = s.execute(select(CalculationRun, Oligomer.n_units).join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
                     .where(CalculationRun.uid.in_(uids)).order_by(Oligomer.n_units, CalculationRun.module))
    for run, n_units in rows:
        for raw in run.warnings or []:
            item = plain_warning(str(raw))
            g = groups.setdefault(item["text"], {**item, "where": [], "details": []})
            g.pop("detail", None)
            place = f"{MODULE_NAME.get(run.module, run.module)} · {n_units} unidade{'s' if n_units != 1 else ''}"
            if place not in g["where"]:
                g["where"].append(place)
            if item["detail"] not in g["details"]:
                g["details"].append(item["detail"])
    return list(groups.values())


# Pedido 1350: a etapa herda o pior estado das suas execuções. O marcador do run.sh diz só que a etapa rodou; a leitura
# dos resultados pode ter levantado aviso (ou falha) no cálculo. Calculado na leitura, sem mexer no estado gravado.
RUN_RANK = {"completed": 0, "completed_with_warnings": 1, "failed": 2}
STAGE_RAN = ("completed", "done", "ok")
_STAGE_OF_DIR = {folder: sid for sid, folder in inputs.STAGE_DIRS.items()}


def _stage_of_run(source_dir: str | None) -> tuple[str, str] | None:
    """(pasta do oligômero, etapa) de uma execução importada de um pacote: ``.../<oligômero>/<NN_etapa>``."""
    parts = [x for x in str(source_dir or "").replace("\\", "/").split("/") if x]
    if len(parts) < 2 or parts[-1] not in _STAGE_OF_DIR:
        return None
    return parts[-2], _STAGE_OF_DIR[parts[-1]]


def stage_states(s, pipes: list[PipelineRun]) -> dict[str, dict[str, dict[str, dict]]]:
    """Etapas cujas execuções não terminaram limpas, por pipeline: {uid: {pasta: {etapa: {status, warnings}}}}.

    Vale só a importação mais recente de cada etapa: depois de um reenvio que deu certo, o cálculo antigo que falhou
    (na mesma pasta) não conta mais, nem o marcado como substituído. O sTDA "both" tem dois cálculos legítimos na
    mesma pasta (um por método): cada método vale pelo seu mais recente, e a etapa fica com o pior dos dois.
    ``status`` é o pior estado; ``warnings`` traz as frases simples (``plain_warning``), sem repetir, com o que afeta e
    o que fazer. Etapa sem aviso fica de fora (nada muda nela)."""
    from ..db import CalculationRun

    owner = {uid: p.uid for p in pipes for uid in (p.run_uids or [])}
    out: dict[str, dict[str, dict[str, dict]]] = {}
    if not owner:
        return out
    rows = s.execute(select(CalculationRun.uid, CalculationRun.status, CalculationRun.source_dir, CalculationRun.warnings,
                            CalculationRun.errors, CalculationRun.parameters)
                     .where(CalculationRun.uid.in_(list(owner)), CalculationRun.superseded.is_(False))
                     .order_by(CalculationRun.id))
    latest: dict[tuple, tuple] = {}
    for uid, status, source_dir, warnings, errors, params in rows:
        where = _stage_of_run(source_dir)
        if where is None:
            continue
        variant = (params or {}).get("method") if where[1] == "stda" else None
        latest[(owner[uid], where[0], where[1], variant)] = (status, warnings, errors)   # o id maior (mais recente) fica
    for (pipe_uid, mol, sid, _variant), (status, warnings, errors) in latest.items():
        if RUN_RANK.get(status, 0) == 0:
            continue
        slot = out.setdefault(pipe_uid, {}).setdefault(mol, {}).setdefault(sid, {"status": status, "warnings": []})
        if RUN_RANK[status] > RUN_RANK[slot["status"]]:
            slot["status"] = status
        for raw in [*(errors or []), *(warnings or [])]:
            item = plain_warning(str(raw))
            if all(w["text"] != item["text"] for w in slot["warnings"]):
                slot["warnings"].append({k: item[k] for k in ("text", "affects", "fix")})
    return out


def with_stage_states(d: dict, states: dict[str, dict[str, dict]]) -> dict:
    """``pipeline_dict`` com o estado de cada etapa já herdado das execuções e ``stage_warnings`` para a tela."""
    status = {mol: dict(st) for mol, st in (d.get("stage_status") or {}).items()}
    found: dict[str, dict[str, list]] = {}
    for mol, per in states.items():
        for sid, slot in per.items():
            if status.get(mol, {}).get(sid) in STAGE_RAN:
                status[mol][sid] = slot["status"]
                found.setdefault(mol, {})[sid] = slot["warnings"]
    return {**d, "stage_status": status, "stage_warnings": found}


# --------------------------------------------------------------------------- #
# Início
# --------------------------------------------------------------------------- #

def _stage_charge_mult(config: dict) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    for sid, (ckey, skey) in CHARGE_STAGES.items():
        st = config["stages"].get(sid) or {}
        if not st.get("enabled"):
            continue
        prm = st.get("params") or {}
        charge = _as_int(prm.get(ckey), 0, f"{sid}.{ckey}")
        mult = _as_int(prm.get(skey), 1, f"{sid}.{skey}") if skey == "multiplicity" else _as_int(prm.get(skey), 0, f"{sid}.{skey}") + 1
        out.append((sid, charge, mult))
    return out


def _as_int(value: Any, default: int, label: str) -> int:
    """Inteiro exato (carga, multiplicidade, uhf): recusa texto, booleano e frações em vez de truncar."""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"{label} precisa ser um número inteiro.")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            pass
    raise ValueError(f"{label} precisa ser um número inteiro (recebido: {value!r}).")


def _primary_charge(config: dict) -> int:
    stages = _stage_charge_mult(config)
    return stages[0][1] if stages else int(config.get("charge") or 0)


def _check_charge_and_electrons(payload: dict, config: dict, raw_config: dict) -> tuple[list[str], list[str]]:
    """Valida cargas formais no SMILES e paridade elétrons × multiplicidade antes de gerar o pacote."""
    smiles = (payload.get("smiles") or "").strip()
    if not smiles:
        return [], []
    try:
        from ..chem._rdkit import Chem
        from ..chem.oligomer import build_oligomer
        from ..chem.repeat_unit import repeat_unit_from_selection
        from ..chem.structure import (
            StructureError,
            count_wildcards,
            formal_charge_info,
            formal_charge_warnings,
            parse_smiles,
            smiles_electron_count,
        )
    except Exception:  # noqa: BLE001 - ambiente sem RDKit não impede validação de config pura
        return [], []

    try:
        mol = parse_smiles(smiles)
    except StructureError:
        return [], []

    errors: list[str] = []
    warnings: list[str] = []
    info = formal_charge_info(mol)
    # Só um sinal explícito do usuário conta como declaração: a tela manda a config completa, com carga e
    # multiplicidade pré-preenchidas, então a presença das chaves não diz que alguém as conferiu.
    declared = raw_config.get("charge_declared") is True
    active_q = [sid for sid in CHARGE_STAGES if config["stages"][sid]["enabled"]]

    if info["has_formal_charges"]:
        warnings.extend(formal_charge_warnings(mol))
        if not declared:
            titles = {st["id"]: st["title"] for st in STAGES}
            where = (f"em {', '.join(titles.get(sid, sid) for sid in active_q)}" if active_q else "na configuração")
            total = (f"carga formal total {info['formal_charge']:+d}" if info["formal_charge"] != 0
                     else "átomos com carga formal (soma 0)")
            errors.append(
                f"O SMILES tem {total}: confira a carga e a multiplicidade {where} e marque a confirmação "
                "para gerar o pacote."
            )

    raw_n = config["stages"]["oligomer"]["params"].get("n_units") or []
    if not isinstance(raw_n, (list, tuple)):
        raise ValueError("n_units precisa ser uma lista de inteiros.")
    n_list = [_as_int(n, 1, "n_units") for n in raw_n]
    oligomers_to_check: list[tuple[int, str]] = []
    n_wild = count_wildcards(mol)
    if n_wild == 2:
        for n in n_list:
            built = build_oligomer(smiles, n)
            if built.smiles:
                oligomers_to_check.append((n, built.smiles))
    elif n_wild == 0:
        if payload.get("tail_idx") is not None and payload.get("head_idx") is not None:
            try:
                tpl = repeat_unit_from_selection(smiles, int(payload["tail_idx"]), int(payload["head_idx"])).template_smiles
                for n in n_list:
                    built = build_oligomer(tpl, n)
                    if built.smiles:
                        oligomers_to_check.append((n, built.smiles))
            except (StructureError, ValueError, TypeError):
                oligomers_to_check.append((1, smiles))
        else:
            oligomers_to_check.append((1, smiles))

    checks = _stage_charge_mult(config) or [
        ("ff", _as_int(raw_config.get("charge"), 0, "charge"), _as_int(raw_config.get("multiplicity"), 1, "multiplicity"))
    ]
    for n, olig_smi in oligomers_to_check:
        olig_mol = Chem.MolFromSmiles(olig_smi)
        olig_q = int(Chem.GetFormalCharge(olig_mol)) if olig_mol is not None else 0
        for sid, charge, mult in checks:
            if info["has_formal_charges"] and olig_q != 0 and charge != olig_q:
                warnings.append(
                    f"N={n} ({sid}): carga declarada ({charge:+d}) difere da soma das cargas formais do oligômero ({olig_q:+d})."
                )
            n_elec = smiles_electron_count(olig_smi, charge)
            if n_elec is None:
                continue
            if n_elec % 2 == 1 and mult == 1:
                errors.append(
                    f"N={n} ({sid}): número ímpar de elétrons ({n_elec}) com carga {charge:+d} e multiplicidade 1 "
                    "(camada fechada) é inválido. Ajuste a carga ou a multiplicidade."
                )
            elif (n_elec % 2) != ((mult - 1) % 2):
                errors.append(
                    f"N={n} ({sid}): paridade incompatível entre {n_elec} elétrons (carga {charge:+d}) "
                    f"e multiplicidade {mult}."
                )
    return errors, warnings


def preflight(settings: Settings, payload: dict) -> dict:
    """Valida tudo sem gravar: configuração, modo, programas e perfil."""

    raw_config = payload.get("config") or {}
    config, errors, warnings = validate_config(raw_config)
    mode = payload.get("mode") or "package"
    enabled = [s for s in EXEC_STAGES if config["stages"][s]["enabled"]]
    if mode not in ("package", "local", "remote"):
        errors.append("Modo de execução inválido.")
    if mode == "local":
        tools = env.load_tools(settings)
        missing = sorted({t for s in enabled for t in TOOLS_BY_STAGE[s] if not tools[t]["found"]})
        if config["stages"]["xtb"]["enabled"] and config["stages"]["xtb"]["params"]["method"] == "gxtb" and not tools["GXTB"]["found"]:
            missing.append("GXTB")
        if missing:
            errors.append("Programas não encontrados para execução local: " + ", ".join(
                f"{tools[m]['label']}" for m in missing) + ". Configure em Ambiente → Programas.")
        if config["stages"]["lumerical"]["enabled"]:
            warnings.append("Lumerical: o script .lsf é gerado; rode-o no Lumerical FDTD (não é executado automaticamente).")
    if mode == "remote":
        try:
            if not payload.get("profile"):
                raise ValueError("Escolha um perfil de acesso ao computador de cálculo (ou cadastre um).")
            profile = env.get_profile(settings, payload["profile"])
            if not profile.get("remote_dir"):
                errors.append("O perfil de acesso precisa de uma pasta remota de trabalho.")
        except ValueError as exc:
            errors.append(str(exc))
    # Correção automática das falhas (E17): ligada a menos que o pesquisador desligue.
    config["auto_fix"] = bool(raw_config.get("auto_fix", True))
    # Geometrias de partida: reaproveita as salvas no estudo, a menos que se peça para regerar (e comparar).
    config["reuse_geometries"] = bool(raw_config.get("reuse_geometries", True))
    # Construção por unidades: por padrão para se algum N precisar trocar o confôrmero da série.
    config["allow_unit_conformer_switch"] = bool(raw_config.get("allow_unit_conformer_switch", False))
    if "xtb_gap_suspect_eV" in raw_config and raw_config["xtb_gap_suspect_eV"] is not None:
        raw_gap = raw_config["xtb_gap_suspect_eV"]
        if isinstance(raw_gap, bool) or not isinstance(raw_gap, (int, float)) or not math.isfinite(float(raw_gap)) or float(raw_gap) <= 0:
            errors.append("xtb_gap_suspect_eV precisa ser um número positivo (em eV).")
        else:
            config["xtb_gap_suspect_eV"] = float(raw_gap)
    if "geometry_check" in raw_config and raw_config["geometry_check"] is not None:
        gc_raw = raw_config["geometry_check"]
        if not isinstance(gc_raw, dict):
            errors.append("geometry_check precisa ser um objeto JSON de limiares.")
        else:
            gc_clean, gc_errors = _validate_geometry_check_config(gc_raw)
            errors.extend(gc_errors)
            if gc_clean:
                config["geometry_check"] = gc_clean
    if raw_config.get("selection") is not None:  # seleção por regra: a regra inteira fica guardada com o cálculo
        try:
            config["selection"] = RS.validate(raw_config["selection"])
            chosen = RS.evaluate(config["selection"])["selecionados"]
            if payload.get("name") and str(payload["name"]).strip() not in chosen:
                errors.append(f"'{payload['name']}' não está entre os selecionados pela regra. Para calculá-lo mesmo "
                              "assim, inclua-o em «manuais», com data e motivo.")
        except RS.SelectionError as exc:
            errors.append(f"Seleção por regra: {exc}")
    if not payload.get("name"):
        errors.append("Dê um nome/código ao material.")
    if not payload.get("smiles"):
        errors.append("Informe o SMILES.")
    if config["stages"]["ff"]["enabled"] is False and enabled:
        errors.append("As etapas quânticas precisam da geometria 3D gerada na pré-otimização.")
    try:
        charge_errors, charge_warnings = _check_charge_and_electrons(payload, config, raw_config)
    except (TypeError, ValueError) as exc:  # entrada malformada vira erro legível, nunca exceção (API → 500)
        charge_errors, charge_warnings = [f"Não foi possível conferir carga e elétrons: {exc}"], []
    errors.extend(charge_errors)
    warnings.extend(charge_warnings)
    return {"config": config, "errors": errors, "warnings": warnings, "parameter_sources": parameter_sources(config),
            "formal_charge": _has_formal_charge(payload)}


def _validate_geometry_check_config(raw: dict) -> tuple[dict[str, Any], list[str]]:
    float_keys = ("planarity_max_A", "ring_bond_delta_A", "hh_min_A", "heavy_h_min_A", "heavy_heavy_min_A")
    int_keys = ("short_contact_min_topo",)
    allowed = set(float_keys) | set(int_keys)
    clean: dict[str, Any] = {}
    errors: list[str] = []
    for key, val in raw.items():
        if key not in allowed:
            errors.append(f"Parâmetro desconhecido em geometry_check: '{key}'.")
            continue
        if val is None:
            continue
        if key in int_keys:
            if isinstance(val, bool) or not isinstance(val, int) or val < 1:
                errors.append(f"geometry_check.{key} precisa ser um inteiro >= 1.")
            else:
                clean[key] = int(val)
        else:
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) <= 0:
                errors.append(f"geometry_check.{key} precisa ser um número positivo.")
            else:
                clean[key] = float(val)
    return clean, errors


def _has_formal_charge(payload: dict) -> bool:
    """A tela mostra a confirmação de carga só quando o SMILES tem carga formal."""
    smiles = (payload.get("smiles") or "").strip()
    if not smiles:
        return False
    try:
        from ..chem.structure import formal_charge_info, parse_smiles

        return bool(formal_charge_info(parse_smiles(smiles))["has_formal_charges"])
    except Exception:  # noqa: BLE001 - SMILES inválido ou sem RDKit: o erro já sai por outro caminho
        return False


def _study_for_new_calculation(s: Any, name: str, owner_uid: str | None) -> Project:
    """Estudo com o nome da molécula (sprint leigo R1, item 6): reaproveita só o do próprio pesquisador com esse nome
    (sem login, o estudo sem dono). Estudo de outra pessoa com o mesmo nome, mesmo do laboratório, não recebe o
    cálculo: cria-se "<nome> (<pesquisador>)", com o pesquisador como dono."""
    same = list(s.scalars(select(Project).where(Project.name == name).order_by(Project.id)))
    for project in same:
        mine = project.owner.uid == owner_uid if (owner_uid and project.owner) else (not owner_uid and project.owner is None)
        if mine:
            return project
    if same and owner_uid:
        user = s.scalar(select(User).where(User.uid == owner_uid))
        name = f"{name} ({user.name})" if user else name
        for project in s.scalars(select(Project).where(Project.name == name).order_by(Project.id)):
            if project.owner and project.owner.uid == owner_uid:
                return project
    return S.create_project(s, {"name": name, "purpose": "Criado pelo Novo cálculo"}, owner_uid=owner_uid)


def start_pipeline(db: Database, settings: Settings, runner: Runner, payload: dict, *, cap: bool = True,
                   owner_uid: str | None = None) -> dict:
    """``cap=False``: o SMILES já chega na variante pedida (o lote capeia ou recebe a capeada do pesquisador).

    Sem ``project_uid``: com ``project_name``, o cálculo vai para o estudo com esse nome (o da molécula, na tela);
    sem os dois, para o projeto "Pipeline" do laboratório, como antes (API e scripts)."""
    check = preflight(settings, payload)
    if check["errors"]:
        raise ServiceError("Corrija a configuração antes de executar.", code="INVALID_PIPELINE",
                           detail=check["errors"])
    config = check["config"]
    with db.session() as s:
        if payload.get("project_uid"):
            project = S.get_project(s, payload["project_uid"])
        elif (payload.get("project_name") or "").strip():
            project = _study_for_new_calculation(s, payload["project_name"].strip(), owner_uid)
        else:
            project = access.default_pipeline_project(s) or S.create_project(
                s, {"name": "Pipeline", "purpose": "Estruturas criadas pela tela do pipeline"}, owner_uid=owner_uid)
        variant = payload.get("variant") or "full"
        if variant in S.CAP_BY_VARIANT and cap:  # "remover cadeias laterais" corta de verdade (antes só mudava o rótulo)
            payload = _capped_payload(payload, S.CAP_BY_VARIANT[variant])
        monomer = s.scalar(select(MonomerUnit).where(MonomerUnit.project_id == project.id,
                                                     MonomerUnit.name == payload["name"], MonomerUnit.variant == variant))
        if monomer is not None:
            t = monomer.templates[0]
            same = monomer.input_smiles == payload["smiles"] and (
                monomer.input_kind == "wildcard_smiles"
                or (t.input_tail_atom_idx == payload.get("tail_idx") and t.input_head_atom_idx == payload.get("head_idx")))
            if not same:
                raise ServiceError(f"Já existe '{payload['name']}' neste estudo com outra estrutura ou outros pontos "
                                   "de conexão. Dê outro nome a este material.")
        else:
            monomer = S.create_monomer(s, project, name=payload["name"], smiles=payload["smiles"],
                                       tail_idx=payload.get("tail_idx"), head_idx=payload.get("head_idx"),
                                       variant=variant, description=payload.get("description"))
        oligomers = S.generate_oligomers(s, monomer.templates[0], config["stages"]["oligomer"]["params"]["n_units"])
        failed = [o for o in oligomers if not o.smiles]
        if failed:
            raise ServiceError("Falha ao gerar oligômeros: " + "; ".join(f"N={o.n_units}: {o.message}" for o in failed))
        base = S.safe_name(f"{monomer.name}_{variant}" if variant != "full" else monomer.name)
        pipe = PipelineRun(
            project_id=project.id, monomer_id=monomer.id, name=monomer.name, mode=payload.get("mode") or "package",
            config=config, parameter_sources=check["parameter_sources"], warnings=check["warnings"],
            oligomer_uids=[o.uid for o in oligomers],
            molecule_dirs=CP.molecule_dirs(base, [(o.n_units, o.uid) for o in oligomers], CP.requested(config)),
            profile_name=payload.get("profile"), polycalc_version=__version__,
        )
        s.add(pipe)
        s.flush()
        uid = pipe.uid
        project_id = project.id
    job_uid = runner.submit("pipeline", task_pipeline(db, settings), {"pipeline_uid": uid}, project_id)
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        pipe.job_uid = job_uid
        return pipeline_dict(pipe)


def _capped_payload(payload: dict, cap: str = "CH3") -> dict:
    """Pedido com as cadeias laterais trocadas por ``cap`` (CH3 ou H); seleção por átomos vira SMILES com ``[*:1]``/``[*:2]``."""
    from ..chem.repeat_unit import repeat_unit_from_selection, repeat_unit_from_wildcard_smiles
    from ..chem.structure import StructureError

    smiles = (payload.get("smiles") or "").strip()
    try:
        if "[*" in smiles:
            template = repeat_unit_from_wildcard_smiles(smiles).template_smiles
        else:
            template = repeat_unit_from_selection(smiles, payload["tail_idx"], payload["head_idx"]).template_smiles
        capped = S.capped_template(template, cap)
    except (StructureError, ValueError, KeyError, TypeError) as exc:
        raise ServiceError(f"Não consegui remover as cadeias laterais: {exc}", code="CAPPING_FAILED") from exc
    return {**payload, "smiles": capped, "tail_idx": None, "head_idx": None}


def _prepare_polymer(s, project: Project, row: dict, variant: str) -> str:
    """Cria (ou reaproveita) a unidade completa e a capeada de um item da lista; devolve o SMILES da variante pedida."""
    from ..chem.capping import cap_side_chains
    from ..chem.repeat_unit import identify_wildcards
    from ..chem.structure import parse_smiles

    name = (row.get("name") or "").strip()
    smiles = (row.get("smiles") or "").strip()
    if not name:
        raise ServiceError("Dê um nome ao polímero.")
    try:
        identify_wildcards(parse_smiles(smiles))
    except Exception as exc:  # noqa: BLE001 - StructureError e ValueError dão motivos já em pt-BR
        raise ServiceError(f"SMILES recusado: {exc}") from exc
    by_variant = {"full": smiles}
    given = (row.get("capped_smiles") or "").strip()
    if variant == "truncated" or given:  # a capeada só nasce quando vai ser calculada (ou foi dada)
        by_variant["truncated"] = given or cap_side_chains(smiles, "CH3").smiles
    if variant == "truncated_h":  # capeada com H (sem a metila da variante "truncated")
        by_variant["truncated_h"] = cap_side_chains(smiles, "H").smiles
    for var, smi in by_variant.items():
        existing = s.scalar(select(MonomerUnit).where(MonomerUnit.project_id == project.id, MonomerUnit.name == name,
                                                      MonomerUnit.variant == var))
        if existing is None:
            S.create_monomer(s, project, name=name, smiles=smi, variant=var)
        elif existing.input_smiles != smi:
            raise ServiceError(f"Já existe '{name}' ({var}) neste projeto com outra estrutura. Use outro nome.")
    return by_variant[variant if variant in by_variant else "full"]


def start_batch(db: Database, settings: Settings, runner: Runner, payload: dict) -> dict:
    """Um pipeline por polímero na variante pedida, todos com a mesma configuração (E15-S03, E16-S01).

    ``polymers`` (lista de ``{name, smiles, capped_smiles?}``) cria as estruturas antes; sem ele, usa os polímeros
    que o projeto já tem, na variante pedida (todos, ou só os de ``names``)."""
    polymers = payload.get("polymers")
    variant = payload.get("variant") or ("truncated" if polymers is not None else "full")
    if polymers is not None and not polymers:
        raise ServiceError("A lista de polímeros está vazia.", code="NO_POLYMERS")
    created, failed = [], []
    with db.session() as s:
        project = S.get_project(s, payload["project_uid"])
        by_name: dict[str, tuple[str, str]] = {}
        if polymers is None:
            by_name = {m.name: (m.input_smiles, m.input_kind) for m in s.scalars(
                select(MonomerUnit).where(MonomerUnit.project_id == project.id, MonomerUnit.variant == variant)
                .order_by(MonomerUnit.name))}
            wanted = payload.get("names")
            wanted = list(by_name) if wanted is None else list(wanted)
            if not wanted:
                raise ServiceError(f"O projeto não tem polímeros na variante '{variant}'.", code="NO_POLYMERS")
            rows = [{"name": n} for n in wanted]
        else:
            rows = list(polymers)
        prepared: list[tuple[str, str]] = []
        for row in rows:
            name = (row.get("name") or "").strip()
            try:
                if polymers is None:
                    if name not in by_name:
                        raise ServiceError(f"Não há '{name}' na variante '{variant}' deste projeto.")
                    smiles, kind = by_name[name]
                    if kind != "wildcard_smiles":
                        raise ServiceError("Entrada sem pontos de conexão [*:1]/[*:2]; use a tela do pipeline.")
                else:
                    smiles = _prepare_polymer(s, project, row, variant)
                prepared.append((name, smiles))
            except ServiceError as exc:
                failed.append({"name": name, "reason": str(exc)})
    for name, smiles in prepared:
        try:
            created.append(start_pipeline(db, settings, runner, cap=False, payload={
                **{k: payload.get(k) for k in ("mode", "profile", "config", "project_uid")},
                "name": name, "smiles": smiles, "variant": variant}))
        except ServiceError as exc:
            failed.append({"name": name, "reason": "; ".join(str(d) for d in cast(list, exc.detail)) if getattr(exc, "detail", None) else str(exc)})
    return {"created": created, "failed": failed}


# --------------------------------------------------------------------------- #
# Conjuntos xtbopt / dftopt (E15-S03)
# --------------------------------------------------------------------------- #

def export_geometries(package: Path, dest: Path) -> dict:
    """Copia as geometrias otimizadas do pacote para ``dest/xtbopt`` e ``dest/dftopt``."""
    sets = {"xtbopt": "xtb", "dftopt": "dft"}
    folders = sorted(d for d in package.iterdir() if d.is_dir() and any((d / f).is_dir() for f in inputs.STAGE_DIRS.values()))
    report: dict[str, dict[str, list]] = {name: {"copied": [], "missing": []} for name in sets}
    for name, stage in sets.items():
        for d in folders:
            src = d / inputs.STAGE_DIRS[stage] / inputs.GEOMETRY_OUTPUT[stage]
            if src.is_file() and src.stat().st_size:
                (dest / name).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest / name / f"{d.name}.xyz")
                report[name]["copied"].append(d.name)
            else:
                report[name]["missing"].append(d.name)
    return report


# --------------------------------------------------------------------------- #
# Pacote
# --------------------------------------------------------------------------- #

def _ff_parse_result(report: dict, geom_path: Path) -> ParseResult:
    result = ParseResult(module="ff")
    result.add("ff_energy", report.get("energy"), report.get("energy_unit"), source_file=geom_path.name)
    result.add("n_atoms", report.get("n_atoms"), None, source_file=geom_path.name)
    result.metadata = {k: v for k, v in report.items() if k not in ("energy",)}
    result.warnings = list(report.get("warnings") or [])
    result.files.append(str(geom_path))
    return result


def _write_run_script(root: Path, uid: str, mode: str, created: str, config: dict, mols: list[str], charges: dict) -> None:
    # Execução local usa o shell do sistema (PowerShell no Windows); pacote para download e cluster são sempre bash (D17).
    if mode == "local" and platform.local_script_name() == "run.ps1":
        atomic_write_text(root / "run.ps1", powershell.run_script_ps1(uid, __version__, created, config, mols, charges))
    else:
        atomic_write_text(root / "run.sh", inputs.run_script(uid, __version__, created, config, mols, charges))
        (root / "run.sh").chmod(0o755)


def build_package(db: Database, settings: Settings, uid: str, ctx: JobContext | None = None) -> Path:
    from . import geometry_store as G
    from .geometry import (FreeValenceError, GeometryError, UnitConformerSwitchError, build_3d, from_saved,
                           rotate_between_units)
    from ..chem.structure import smiles_electron_count

    with db.session() as s:
        pipe = get_pipeline(s, uid)
        config, dirs, mode, profile_name = pipe.config, dict(pipe.molecule_dirs), pipe.mode, pipe.profile_name
        project_uid = s.get(Project, pipe.project_id).uid
        olig = {d: (o.uid, o.smiles, o.formula, o.inchikey, o.n_units)
                for d, ouid in dirs.items() for o in [S.get_oligomer(s, ouid)]}
        monomer = s.get(MonomerUnit, pipe.monomer_id)
        mon_info = {"name": monomer.name, "variant": monomer.variant, "input_smiles": monomer.input_smiles,
                    "template_smiles": monomer.templates[0].template_smiles, "uid": monomer.uid}
    # Segunda barreira de paridade de elétrons × multiplicidade sobre os oligômeros efetivos do pacote.
    stage_checks = _stage_charge_mult(config)
    for mol_dir, (_ouid, smiles, _formula, _inchikey, n) in olig.items():
        if not smiles:
            continue
        for sid, charge, mult in stage_checks:
            n_elec = smiles_electron_count(cast(str, smiles), charge)
            if n_elec is not None and n_elec % 2 == 1 and mult == 1:
                raise ServiceError(
                    f"{mol_dir} ({sid}): número ímpar de elétrons ({n_elec}) com carga {charge:+d} e multiplicidade 1 "
                    "(camada fechada) é inválido.",
                    code="INVALID_ELECTRON_PARITY",
                )
            if n_elec is not None and (n_elec % 2) != ((mult - 1) % 2):
                raise ServiceError(
                    f"{mol_dir} ({sid}): paridade incompatível entre {n_elec} elétrons (carga {charge:+d}) "
                    f"e multiplicidade {mult}.",
                    code="INVALID_ELECTRON_PARITY",
                )
    # Geometrias antes de qualquer arquivo: se a guarda de valência ou a trava de troca de confôrmero recusarem uma
    # delas, a exceção sobe daqui e nenhum pacote chega a existir. Outras falhas de geometria só marcam a etapa.
    geometries: dict = {}
    geo_records: dict[str, dict] = {}  # proveniência de cada geometria de partida (manifesto e 00_ff/)
    geo_warnings: list[str] = []
    primary_charge = _primary_charge(config)
    if config["stages"]["ff"]["enabled"]:
        ff_prm = config["stages"]["ff"]["params"]
        reuse = bool(config.get("reuse_geometries", True))
        allow_switch = bool(config.get("allow_unit_conformer_switch", False))
        env_now = G.environment()
        # Um grupo por padrão conformacional (pacote com anti e syn) ou um grupo só: cada padrão tem a sua receita, o
        # seu registro de geometrias salvas e o seu confôrmero da série. N = 1 de um pacote com os dois (sem ligação
        # entre unidades) vai com o 1º padrão, para a receita dele não ser gravada por dois grupos.
        both = CP.requested(config)
        groups: dict[str | None, list] = {}
        for item in olig.items():
            groups.setdefault(CP.dir_pattern(item[0], config) or (both[0] if both else None), []).append(item)
        to_save: list[dict] = []
        first_by_n: dict[int, tuple[str, Any]] = {}  # geometrias do 1º padrão, para o 2º que só gira o diedro
        for pattern, items in sorted(groups.items(), key=lambda kv: both.index(kv[0]) if kv[0] in both else 0):
            source_pattern = CP.rotated_from(pattern, config)
            prm = {**ff_prm, "dihedral": pattern} if pattern else ff_prm
            table = json.loads(prm.get("dihedral_table") or "{}") if prm.get("dihedral") == "tabela" else None
            series_conformer: int | None = None
            rec = G.recipe(mon_info["template_smiles"], prm)
            if source_pattern:
                rec["rotated_from"] = source_pattern
            can_save = True
            try:
                entry = G.load_entry(settings.home, project_uid, G.recipe_key(rec)) or G.new_entry(rec)
            except G.GeometryStoreError as exc:  # registro estragado: gera de novo, sem apagar o arquivo, e avisa
                geo_warnings.append(f"Geometrias salvas do estudo ignoradas: {exc}")
                entry = G.new_entry(rec)
                can_save = False
            dirty = False
            saved_unit = entry.get("unit") if reuse and prm.get("builder") == "units" else None
            # Maior N primeiro: o confôrmero da unidade que serve para a cadeia mais longa é reaproveitado nas outras (Ajuste 2).
            for mol_dir, (_ouid, smiles, _formula, _inchikey, n) in sorted(items, key=lambda kv: -(kv[1][4] or 0)):
                title = f"{mol_dir} PolyCalc {uid} {prm['method']}"
                saved = entry["oligomers"].get(str(int(n or 0)))
                parent_dir, parent = first_by_n.get(int(n or 0), ("", None)) if source_pattern else ("", None)
                try:
                    if source_pattern:  # nunca do arquivo: sempre da geometria do 1º padrão que está neste pacote
                        if parent is None or isinstance(parent, GeometryError):
                            raise GeometryError(f"sem a geometria {source_pattern} deste N, não há o que girar.")
                        if ctx:
                            ctx.log(f"{mol_dir}: diedros entre unidades de {parent_dir} girados para {pattern}")
                        geo = rotate_between_units(parent, cast(str, pattern), cast(str, smiles),
                                                   mon_info["template_smiles"], int(n or 0), title, charge=primary_charge)
                    elif reuse and saved is not None:
                        if ctx:
                            ctx.log(f"{mol_dir}: geometria de partida salva no estudo ({saved['sha256'][:12]})")
                        geo = from_saved(saved["xyz"], saved.get("report") or {}, cast(str, smiles), title,
                                         charge=primary_charge)
                    else:
                        if ctx:
                            ctx.log(f"{mol_dir}: geometria 3D ({prm['method']}, "
                                    + ("unidade salva no estudo)" if saved_unit else f"{prm['n_conformers']} conformeros)"))
                        geo = build_3d(
                            cast(str, smiles), prm["method"], prm["n_conformers"], prm["max_iters"], prm["seed"],
                            title=title, template=mon_info["template_smiles"],
                            n_units=n, builder=prm["builder"], dihedral=prm.get("dihedral") or "none", dihedral_table=table,
                            unit_conformer=series_conformer if prm.get("same_unit_conformer", True) else None,
                            fallback_uff=bool(prm.get("fallback_uff")), unit_coords=saved_unit,
                            allow_conformer_switch=allow_switch, charge=primary_charge)
                    geometries[mol_dir] = geo
                    if geo.unit_conformer_switched:
                        geo_warnings.append(
                            f"{mol_dir}: o confôrmero {geo.unit_conformer_requested} da unidade (o da série) não serviu em "
                            f"N={n}; usado o {geo.unit_conformer_id} (troca autorizada por allow_unit_conformer_switch)."
                        )
                    if series_conformer is None and geo.unit_conformer_id is not None and prm.get("same_unit_conformer", True):
                        series_conformer = geo.unit_conformer_id
                    saved_prov = (saved.get("provenance") or {}) if saved is not None else {}
                    saved_unit_sha = saved_prov.get("unit_sha256") or (entry.get("unit") or {}).get("sha256")
                    parent_prov = geo_records.get(parent_dir) or {}
                    prov = G.provenance(
                        geo, rec, int(n or 0), env=env_now,
                        unit_sha256=(parent_prov.get("unit_sha256") if source_pattern else
                                     saved_unit_sha if geo.source == "reutilizada" else None),
                        origin=saved_prov if geo.source == "reutilizada" and saved_prov else None,
                        parent_sha256=parent_prov.get("coords_sha256"),
                        parent_n_units=int(n or 0) if source_pattern else None,
                        derived_meta={"dihedral_target": pattern} if source_pattern else None,
                    )
                    if saved is not None and geo.source != "reutilizada":
                        cmp = G.compare(saved, geo.xyz, env_now)
                        prov["comparison"] = cmp
                        if cmp["divergent"]:
                            geo_warnings.append(G.divergence_message(mol_dir, cmp))
                    if saved is None:  # a primeira geometria de cada N fica como a de referência do estudo
                        G.set_oligomer(entry, int(n or 0), geo, prov)
                        dirty = True
                    if entry.get("unit") is None and geo.unit is not None and prm.get("builder") == "units":
                        G.set_unit(entry, geo.unit)
                        dirty = True
                    geo_records[mol_dir] = prov
                except (FreeValenceError, UnitConformerSwitchError):
                    raise
                except (GeometryError, G.GeometryStoreError) as exc:
                    geometries[mol_dir] = exc if isinstance(exc, GeometryError) else GeometryError(str(exc))
                if both and not source_pattern:
                    first_by_n[int(n or 0)] = (mol_dir, geometries[mol_dir])
            if dirty and can_save:
                to_save.append(entry)
        # Nenhum padrão pedido sai com zero cálculos: se um deles falhou em todos os N, nada é gravado.
        empty = CP.without_tasks([d for d, g in geometries.items() if not isinstance(g, GeometryError)], config)
        if empty:
            failures = "; ".join(f"{d}: {geometries[d]}" for d in olig
                                 if CP.dir_pattern(d, config) in empty and isinstance(geometries.get(d), GeometryError))
            which = (f"O padrão {empty[0]} ficou" if len(empty) == 1
                     else f"Os padrões {' e '.join(empty)} ficaram")
            turned = len(empty) == 1 and CP.rotated_from(empty[0], config)
            way_out = (f"Desligue a opção «Girar só o diedro na segunda conformação» para construir o {empty[0]} do zero"
                       if turned else "Troque a semente aleatória da pré-otimização")
            raise ServiceError(f"{which} sem nenhuma geometria de partida, e o pacote sairia sem cálculo "
                               f"{'desse padrão' if len(empty) == 1 else 'desses padrões'}. Nada foi gravado. "
                               f"Falhas: {failures or 'nenhuma pasta desse padrão'}. {way_out}"
                               f"{' ou escolha só o outro padrão' if len(empty) == 1 else ''}.",
                               code="PATTERN_WITHOUT_TASKS")
        for entry in to_save:
            try:
                G.save_entry(settings.home, project_uid, entry)
            except (OSError, G.GeometryStoreError) as exc:
                geo_warnings.append(f"Não consegui guardar as geometrias de partida no estudo: {exc}")
    root = settings.home / "pipelines" / uid
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    st = config["stages"]
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    stage_status: dict = {}
    run_uids: list[str] = []
    warnings: list[str] = list(geo_warnings)
    charges = {}

    for mol_dir, (ouid, smiles, formula, inchikey, n) in olig.items():
        base = root / mol_dir
        stage_status[mol_dir] = {}
        for sid, folder in inputs.STAGE_DIRS.items():
            if sid == "ff" or st[sid]["enabled"]:
                (base / folder).mkdir(parents=True, exist_ok=True)
        (base / ".polycalc_n").write_text(f"{int(n or 0)}\n")  # o run.sh decide por N (GFN-FF antes, --ohess, raízes)
        # 00_ff — geometria gerada acima, já aprovada pela guarda de valência
        if st["ff"]["enabled"]:
            prm = st["ff"]["params"]
            geo = geometries[mol_dir]
            if isinstance(geo, GeometryError):
                (base / "00_ff" / ".polycalc_status").write_text("failed\n")
                stage_status[mol_dir]["ff"] = "failed"
                warnings.append(f"{mol_dir}: pré-otimização falhou — {geo}")
            else:
                (base / "00_ff" / "geom.xyz").write_text(geo.xyz)
                (base / "00_ff" / "ff_report.json").write_text(json.dumps(geo.report(), indent=2))
                if mol_dir in geo_records:
                    (base / "00_ff" / "geom_provenance.json").write_text(
                        json.dumps(geo_records[mol_dir], indent=2, ensure_ascii=False), encoding="utf-8")
                (base / "00_ff" / ".polycalc_status").write_text("completed\n")
                stage_status[mol_dir]["ff"] = "completed"
                with db.session() as s:
                    o = S.get_oligomer(s, ouid)
                    run = store_parse_result(
                        s, settings, o, _ff_parse_result(geo.report(), base / "00_ff" / "geom.xyz"),
                        file_roles={"geometry_xyz": base / "00_ff" / "geom.xyz"},
                        parameters={"pipeline": uid, **prm, **_pattern_params(mol_dir, config, "ff")},
                        software={"name": "RDKit" if prm["method"] != "GAFF" else "Open Babel",
                                                                       "version": rdkit_version()},
                        source_dir=str(base / "00_ff"), copy_files=False, job_uid=ctx.job_uid if ctx else None,
                        structure_check=compare_formula(formula, elements_from_xyz(base / "00_ff" / "geom.xyz")),
                        mode="computed",
                    )
                    run_uids.append(run.uid)
        # Entradas das demais etapas
        elements = inputs.elements_of(formula or "")
        if st["xtb"]["enabled"] and st["xtb"]["params"]["method"] != "gxtb" and inputs.sensitivity_shift(st["xtb"]["params"]):
            start = geometries.get(mol_dir)
            listed = "" if start is None or isinstance(start, GeometryError) else SENS.torsion_lines(start.xyz)
            if listed:  # mesma ordem de átomos da geometria aceita: as torções valem para ela
                atomic_write_text(base / "01_xtb" / inputs.SENS_TORSIONS, listed)
            elif start is not None and not isinstance(start, GeometryError):
                warnings.append(f"{mol_dir}: teste de sensibilidade à partida sem torção entre anéis no esqueleto; "
                                "não roda.")
        if st["dftb"]["enabled"]:
            try:
                atomic_write_text(base / "03_dftb" / "dftb_in.hsd", inputs.dftb_hsd(st["dftb"]["params"], elements))
            except ValueError as exc:
                warnings.append(f"{mol_dir}: {exc}")
        if st["dft"]["enabled"]:
            atomic_write_text(base / "04_dft" / "dft.inp", inputs.orca_dft_input(st["dft"]["params"], n_units=n))
        if st["tddft"]["enabled"]:
            atomic_write_text(base / "05_tddft" / "tddft.inp", inputs.orca_tddft_input(st["tddft"]["params"], n_units=n))
        if st["md"]["enabled"]:
            atomic_write_text(base / "06_md" / "md.inp", inputs.xtb_md_input(st["md"]["params"]))
        if st["scan"]["enabled"] and int(n or 0) == 2:
            dihedrals = getattr(geometries.get(mol_dir), "dihedrals", None) or []
            if dihedrals:
                atomic_write_text(base / "07_scan" / "scan.inp", inputs.scan_input(dihedrals[0]["atoms"], st["scan"]["params"]))
                (base / "07_scan" / "dihedral.json").write_text(json.dumps(dihedrals[0], ensure_ascii=False))
            else:
                warnings.append(f"{mol_dir}: varredura torsional precisa da construção por unidades; etapa sem entrada.")
        for sid in EXEC_STAGES:
            if st[sid]["enabled"]:
                stage_status[mol_dir][sid] = "pending"
        charges[mol_dir] = st["xtb"]["params"]["charge"]

    (root / "tools").mkdir()
    (root / "tools" / "xyz2gen.py").write_text(inputs.XYZ2GEN)
    _write_run_script(root, uid, mode, created, config, list(olig), charges)
    if st["lumerical"]["enabled"]:
        (root / "lumerical").mkdir()
        (root / "lumerical" / "device.lsf").write_text(
            inputs.lumerical_script(st["device"]["params"], st["lumerical"]["params"], uid))
    if mode == "remote" and profile_name:
        profile = env.get_profile(settings, profile_name)
        scheduler = profile.get("scheduler") or "slurm"
        if scheduler in ("slurm", "pbs"):
            atomic_write_text(root / f"submit_{scheduler}.sh", inputs.submit_script(scheduler, uid, profile))
    selection = RS.evaluate(config["selection"]) if config.get("selection") else None
    if selection:
        atomic_write_text(root / SELECTION_CSV, RS.table_csv(selection))
    manifest = {
        "pipeline_uid": uid, "polycalc_version": __version__, "rdkit_version": rdkit_version(), "created": created,
        "mode": mode, "monomer": mon_info,
        "oligomers": [{"dir": d, "uid": v[0], "n_units": v[4], "smiles": v[1], "inchikey": v[3], "formula": v[2],
                       "conformer_pattern": CP.pattern_label(d, config)} for d, v in olig.items()],
        "conformer_patterns": list(CP.requested(config)),
        **({"selecao": selection} if selection else {}),  # a regra inteira está aqui, não se repete em config
        "config": {k: v for k, v in config.items() if k != "selection"}, "parameter_sources": parameter_sources(config),
        "stage_dirs": inputs.STAGE_DIRS,
        "geometries": {d: {"key": r["key"], "n_units": r["n_units"], "sha256": r["coords_sha256"], "source": r["source"],
                           **({"parent_sha256": r["parent_sha256"]} if r.get("parent_sha256") else {}),
                           "divergent": bool((r.get("comparison") or {}).get("divergent")),
                           "unit_conformer_requested": r.get("unit_conformer_requested"),
                           "unit_conformer_switched": bool(r.get("unit_conformer_switched"))}
                       for d, r in geo_records.items()},
    }
    atomic_write_text(root / "manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    (root / "LEIA-ME.txt").write_text(
        f"Pacote PolyCalc {uid}\n\nExecute:  bash run.sh\n"
        "Variáveis opcionais: XTB, GXTB, XTB4STDA, STDA, DFTBPLUS, ORCA (caminhos dos executáveis).\n"
        "Depois, na tela do PolyCalc, use 'Importar resultados' apontando para esta pasta.\n"
        "manifest.json registra a configuração e a origem de cada parâmetro.\n"
        + (f"\nAtenção: manifest.json e {SELECTION_CSV} levam os nomes e os valores de todos os casos da regra de seleção, "
           "inclusive os não selecionados. Confira antes de enviar ou publicar este pacote.\n" if selection else ""))
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        pipe.package_dir = str(root)
        pipe.stage_status = stage_status
        pipe.run_uids = run_uids
        pipe.warnings = [*(pipe.warnings or []), *warnings]
    return root


# --------------------------------------------------------------------------- #
# Leitura de status e importação
# --------------------------------------------------------------------------- #

def _pattern_params(mol_dir: str, config: dict, sid: str) -> dict:
    """Num pacote com os dois padrões, o da pasta entra nos parâmetros do cálculo guardado (e na assinatura do
    protocolo): anti e syn do mesmo oligômero ficam lado a lado, um não substitui o outro. Na pré-otimização, o
    diedro guardado é o usado na pasta."""
    pattern = CP.dir_pattern(mol_dir, config)
    if not pattern:
        return {}
    return {"dihedral": pattern, "conformer_pattern": pattern} if sid == "ff" else {"conformer_pattern": pattern}


def read_stage_status(root: Path, molecule_dirs: dict, config: dict) -> dict:
    out: dict[str, dict] = {}
    for mol_dir in molecule_dirs:
        out[mol_dir] = {}
        for sid, folder in inputs.STAGE_DIRS.items():
            if sid != "ff" and not config["stages"][sid]["enabled"]:
                continue
            f = root / mol_dir / folder / ".polycalc_status"
            out[mol_dir][sid] = f.read_text().strip() if f.is_file() else "pending"
    return out


def _charge_mult(inp: Path) -> tuple[int, int]:
    """Carga e multiplicidade pedidas no .inp do ORCA (linha ``* xyzfile c m``)."""
    import re

    m = re.search(r"^\*\s*xyzfile\s+(-?\d+)\s+(\d+)", inp.read_text(errors="replace") if inp.is_file() else "", re.M)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 1)


def _apply_gate(parsed: ParseResult, folder: Path, gate: dict) -> None:
    """Grava o portão no cálculo (metadados e gate.json); falha de portão vira erro: o cálculo sai das análises."""
    parsed.metadata.setdefault("gates", []).append(gate)
    for failure in gate["failures"]:
        parsed.errors.append(f"Portão {gate['gate']}: {failure}")
    parsed.warnings.extend(f"Portão {gate['gate']}: {w}" for w in gate.get("warnings") or [])
    try:
        (folder / f"gate_{gate['gate'].replace('/', '')}.json").write_text(json.dumps(gate, indent=2, ensure_ascii=False))
    except OSError:
        pass


def _parse_stda_both(folder: Path) -> list:
    """sTDA e sTD-DFT da mesma etapa: um cálculo para cada (o método fica nos parâmetros de cada um)."""
    from ..parsers import stda

    geom = folder / "geom.xyz"
    elements = elements_from_xyz(geom) if geom.is_file() else None
    out = []
    for method, dat, log in (("stda", "tda_stda.dat", "stda_tda.out"), ("rpa", "tda_rpa.dat", "stda_rpa.out")):
        roles = {k: folder / f for k, f in (("spectrum_dat", dat), ("stda_out", log)) if (folder / f).is_file()}
        if "spectrum_dat" not in roles:
            parsed = ParseResult(module="stda", errors=[f"Espectro {dat} não encontrado."])
        else:
            parsed = stda.parse_stda_run(roles["spectrum_dat"], roles.get("stda_out"))
        out.append((method, (parsed, roles, elements)))
    return out


def _number(value: Any, default: float) -> float:
    """Parâmetro numérico da leitura; vazio (pacote de antes do parâmetro) fica no padrão."""
    return default if value is None or value == "" else float(value)


def _parse_stage(sid: str, folder: Path, *, xtb_gap_suspect_eV: float | None = None,
                 params: dict | None = None) -> tuple[ParseResult, dict, Counter | None]:
    from ..parsers import dftb, orca, stda, xtb

    if sid == "xtb":
        roles = {"main_out": folder / "xtb.out", "props_out": folder / "props.out", "opt_xyz": folder / "xtbopt.xyz"}
        roles = {k: v for k, v in roles.items() if v.is_file()}
        solvent_props = {p.stem.removeprefix("props_alpb_"): p for p in sorted(folder.glob("props_alpb_*.out"))}
        gap_thr = xtb.BIRADICAL_GAP_EV if xtb_gap_suspect_eV is None else float(xtb_gap_suspect_eV)
        parsed = xtb.parse_xtb_run(roles.get("main_out"), roles.get("props_out"), roles.get("opt_xyz"),
                                   solvent_props=solvent_props, gap_suspect_eV=gap_thr)
        for solvent, path in solvent_props.items():
            roles[f"props_alpb_{solvent}"] = path
        if (folder / ".polycalc_attempts").is_file():  # pacote da rodada de produção: portão C
            _apply_gate(parsed, folder, gates.gate_xtb(folder, parsed.metadata, {p.key: p.value for p in parsed.properties}))
        return parsed, roles, ID.stage_elements(sid, folder)[0]
    if sid == "stda":
        found = stda.find_stda_files(folder)
        roles = {k: found[k] for k in ("spectrum_dat", "stda_out") if found.get(k)}
        if not found.get("spectrum_dat"):
            return ParseResult(module="stda", errors=["Nenhum espectro sTDA (tda.dat) encontrado."]), roles, None
        parsed = stda.parse_stda_run(found["spectrum_dat"], found.get("stda_out"))
        return parsed, roles, ID.stage_elements(sid, folder)[0]
    if sid == "dftb":
        parsed = dftb.parse_dftb_run(folder)
        roles = {k: folder / f for k, f in (("detailed_out", "detailed.out"), ("band_out", "band.out"), ("hsd", "dftb_in.hsd")) if (folder / f).is_file()}
        return parsed, roles, ID.stage_elements(sid, folder)[0]
    if sid == "dft":
        out = folder / "dft.out"
        roles = {k: v for k, v in (("orca_out", out), ("orca_inp", folder / "dft.inp"), ("geometry_xyz", folder / "dft.xyz")) if v.is_file()}
        if not out.is_file():
            return ParseResult(module="dft", errors=["dft.out não encontrado."]), roles, None
        parsed = orca.parse_orca_dft(out, orbital_table="last", geometry_xyz=roles.get("geometry_xyz"))
        _apply_gate(parsed, folder, gates.gate_dft(folder, *_charge_mult(folder / "dft.inp")))
        return parsed, roles, ID.stage_elements(sid, folder)[0]
    if sid == "tddft":
        out = folder / "tddft.out"
        roles = {k: v for k, v in (("tddft_out", out), ("tddft_inp", folder / "tddft.inp")) if v.is_file()}
        if not out.is_file():
            return ParseResult(module="tddft", errors=["tddft.out não encontrado."]), roles, None
        parsed = orca.parse_orca_tddft(out)
        _apply_gate(parsed, folder, gates.gate_tddft(folder, parsed.states, *_charge_mult(folder / "tddft.inp")))
        return parsed, roles, ID.stage_elements(sid, folder)[0]
    if sid == "scan":
        from ..parsers.scan import parse_xtb_scan

        roles = {k: folder / f for k, f in (("scan_log", "xtbscan.log"), ("scan_out", "scan.out"), ("scan_inp", "scan.inp"))
                 if (folder / f).is_file()}
        prm = params or {}
        parsed = parse_xtb_scan(folder, branch_threshold_deg=_number(prm.get("branch_switch_deg"), 0.0),
                                branch_sign_band_deg=_number(prm.get("branch_sign_band_deg"), 5.0),
                                temperature_K=_number(prm.get("boltzmann_T_K"), 298.15))
        return parsed, roles, ID.stage_elements(sid, folder)[0]
    if sid == "md":
        from ..parsers.md import parse_xtb_md

        roles = {k: folder / f for k, f in (("trajectory", "xtb.trj"), ("md_out", "md.out"), ("md_inp", "md.inp"))
                 if (folder / f).is_file()}
        return parse_xtb_md(folder), roles, ID.stage_elements(sid, folder)[0]
    raise ValueError(sid)


_OPT_GEOM_FILES = {"xtb": "xtbopt.xyz", "dft": "dft.xyz"}
_MAX_GEOM_BYTES = 20 * 1024 * 1024
_MAX_FF_REPORT_BYTES = 5 * 1024 * 1024


def _safe_read_within(root: Path, path: Path, max_bytes: int) -> str | None:
    if path.is_symlink() or not is_within(root, path) or not path.is_file():
        return None
    try:
        if path.stat().st_size > max_bytes:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _check_stage_geometry(
    root: Path,
    mol_dir: str,
    sid: str,
    folder: Path,
    smiles: str | None,
    config: dict,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Validação geométrica pós-otimização (planaridade, contatos curtos, ring piercing, grafo e diedros)."""
    from ..chem import geometry_check as GC

    fname = _OPT_GEOM_FILES.get(sid)
    if not fname:
        return None, []
    xyz_text = _safe_read_within(root, folder / fname, _MAX_GEOM_BYTES)
    if not xyz_text:
        return None, []

    ff_dir = root / mol_dir / inputs.STAGE_DIRS["ff"]
    ref_dihedrals: list[dict[str, Any]] | None = None
    ff_text = _safe_read_within(root, ff_dir / "ff_report.json", _MAX_FF_REPORT_BYTES)
    if ff_text:
        try:
            ff_doc = json.loads(ff_text)
            if isinstance(ff_doc, dict) and isinstance(ff_doc.get("dihedrals"), list):
                ref_dihedrals = ff_doc["dihedrals"]
        except ValueError:
            ref_dihedrals = None
    ref_xyz = _safe_read_within(root, ff_dir / "geom.xyz", _MAX_GEOM_BYTES)

    raw_gc = config.get("geometry_check")
    gc_cfg: dict[str, Any] = raw_gc if isinstance(raw_gc, dict) else {}
    kwargs: dict[str, Any] = {}
    for k in ("planarity_max_A", "hh_min_A", "heavy_h_min_A", "heavy_heavy_min_A", "short_contact_min_topo"):
        if k in gc_cfg and gc_cfg[k] is not None:
            kwargs[k] = gc_cfg[k]

    report = GC.check_optimized_geometry(
        xyz_text,
        smiles,
        reference_dihedrals=ref_dihedrals,
        reference_xyz=ref_xyz,
        **kwargs,
    )
    ring_bonds = report.pop("ring_bonds", [])
    report["n_ring_bonds"] = len(ring_bonds)
    return report, ring_bonds


ZIP_MAX_UPLOAD = 2 * 2**30      # .zip enviado pela tela
ZIP_MAX_UNPACKED = 8 * 2**30    # depois de descompactado (bytes de fato escritos)
ZIP_MAX_FILES = 50_000


def _package_root(base: Path, mol_dirs: list[str]) -> Path | None:
    """Pasta do pacote dentro do .zip: a que tem as pastas dos oligômeros (o zip de download traz uma pasta por cima)."""
    candidates = [base, *sorted(p for p in base.iterdir() if p.is_dir())]
    for folder in candidates:
        if any((folder / m).is_dir() for m in mol_dirs):
            return folder
    return None


def import_results_zip(db: Database, settings: Settings, uid: str, upload: Any) -> dict:
    """Recebe o .zip do pacote já executado (enviado pela tela), extrai com segurança e importa como ``import_results``.

    ``upload`` é um arquivo binário aberto. O .zip fica em ``pipelines/retornos/<uid>_<hora>/`` e é apagado depois de
    extraído; a pasta extraída fica (é a origem dos arquivos copiados para o banco, como na importação por caminho).
    """
    import zipfile

    from ..files import UnsafeArchive, safe_extract_zip

    with db.session() as s:
        pipe = get_pipeline(s, uid)
        mol_dirs = list((pipe.molecule_dirs or {}).keys())
        dirs, config = dict(pipe.molecule_dirs or {}), pipe.config
        # Extrai numa pasta com o nome do pacote: um .zip sem pasta por cima vira essa pasta, e o pacote refeito a
        # partir dela (reenvio, liberação) sai com o nome de sempre, não com um nome genérico (Censor, #68).
        inner = Path(pipe.package_dir or "").name or "conteudo"  # Censor (#69): raiz ou vazio
    target = settings.home / "pipelines" / "retornos" / f"{uid}_{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}"
    archive = target / "envio.zip"
    try:  # qualquer falha (inclusive de disco ou de arquivo e pasta com o mesmo nome) apaga a pasta de retorno
        target.mkdir(parents=True, exist_ok=True)
        size = 0
        with archive.open("wb") as out:
            while chunk := upload.read(1 << 20):
                size += len(chunk)
                if size > ZIP_MAX_UPLOAD:
                    raise ServiceError(f"O .zip passa de {ZIP_MAX_UPLOAD // 2**30} GB.")
                out.write(chunk)
        try:
            safe_extract_zip(archive, target / inner, max_bytes=ZIP_MAX_UNPACKED, max_files=ZIP_MAX_FILES)
        except zipfile.BadZipFile as exc:
            raise ServiceError("Este arquivo não é um .zip válido.") from exc
        except UnsafeArchive as exc:
            raise ServiceError(str(exc)) from exc
        finally:
            archive.unlink(missing_ok=True)
        root = _package_root(target / inner, mol_dirs)
        if root is None:
            raise ServiceError("Este .zip não tem as pastas deste cálculo (ex.: " + ", ".join(mol_dirs[:2])
                               + "). Escolha o .zip do pacote deste cálculo, depois de rodar o run.sh.")
        status = read_stage_status(root, dirs, config)
        if not any(st != "pending" for per_mol in status.values() for sid, st in per_mol.items() if sid != "ff"):
            # o pacote voltou como saiu (a geometria inicial já vem pronta): não marcar o cálculo como concluído
            raise ServiceError("Este .zip ainda não tem resultados. Rode `bash run.sh` dentro da pasta e compacte de novo.")
    except Exception as exc:
        shutil.rmtree(target, ignore_errors=True)
        if isinstance(exc, OSError):
            raise ServiceError("Não deu para guardar o .zip neste computador (disco cheio ou nomes repetidos dentro "
                               "do .zip). Nada foi importado.") from exc
        raise
    return import_results(db, settings, uid, root)


RETURNED_GONE = ("A pasta que voltou do cálculo não pode ser usada: sumiu deste computador, tem um atalho quebrado ou "
                 "que leva para fora dela, uma subpasta sem permissão de leitura ou arquivos demais. Por isso vale a "
                 "pasta original do pacote. Corrija a pasta ou traga o pacote de volta outra vez (.zip ou pasta).")

# O que é do pacote (Custos, #68 O5): o .zip refeito, a árvore e a leitura de arquivo só tocam nestes nomes do topo
# da pasta, mais as pastas dos oligômeros (``molecule_dirs``, que guardam também as ``tentativas/``). Um arquivo alheio
# deixado na pasta indicada (anotação, planilha, chave) não vai para o .zip nem aparece na tela.
PACKAGE_FILES = frozenset({"run.sh", "run.ps1", "run.log", "LEIA-ME.txt", "manifest.json", "manifesto_calculos.csv", SELECTION_CSV,
                           "submit_slurm.sh", "submit_pbs.sh", ".polycalc_status"})
PACKAGE_DIRS = frozenset({"tools", "lumerical"})
# Teto da varredura de uma pasta (Custos, #68 O2): arquivos e pastas; o .zip aceita ZIP_MAX_FILES itens, mais as
# pastas que eles criam.
FOLDER_MAX_ENTRIES = 2 * ZIP_MAX_FILES
FOLDER_TOO_BIG = f"A pasta tem mais de {FOLDER_MAX_ENTRIES // 1000} mil arquivos e pastas."
FOLDER_UNREADABLE = "Uma subpasta desta pasta não pode ser lida (sem permissão de leitura): confira as permissões."
FILE_UNREADABLE = "Um arquivo desta pasta não pode ser lido (sem permissão de leitura): confira as permissões."


class FolderScanError(Exception):
    """A varredura parou: subpasta que não se lê (Custos, #68 O3) ou entradas demais (O2). A mensagem vai para a tela."""


def walk_folder(root: Path, top: frozenset[str] | None = None, limit: int | None = None):
    """Entradas (``os.DirEntry``) de ``root`` e subpastas, sem seguir links de pasta e sem sair de ``root``.

    ``top``: só estes nomes do topo (lista branca). Subpasta que não se lê ou mais de ``limit`` entradas param a
    varredura com ``FolderScanError``: antes, ``os.walk`` pulava em silêncio a subpasta sem permissão (e um link lá
    dentro não era conferido) e percorria qualquer tamanho a cada diagnóstico."""
    import os

    limit = FOLDER_MAX_ENTRIES if limit is None else limit
    pending, seen = [root], 0
    while pending:
        here = pending.pop()
        try:
            with os.scandir(here) as it:
                entries = sorted(it, key=lambda e: e.name)  # ordem fixa: o mesmo .zip para a mesma pasta
        except OSError as exc:
            raise FolderScanError(FOLDER_UNREADABLE) from exc
        for entry in entries:
            if top is not None and here == root and entry.name not in top:
                continue
            seen += 1
            if seen > limit:
                raise FolderScanError(FOLDER_TOO_BIG)
            yield entry
            if entry.is_dir(follow_symlinks=False):
                pending.append(Path(entry.path))


def package_members(mol_dirs) -> frozenset[str]:
    """Nomes do topo da pasta que são do pacote (lista branca)."""
    return PACKAGE_FILES | PACKAGE_DIRS | frozenset(mol_dirs)


def scheduler_logs(root: Path) -> frozenset[str]:
    """Logs do agendador no topo de ``root`` (``diagnose.JOB_LOGS``: ``polycalc-<job>.log``, ``slurm-*.out``...): a
    busca remota os grava ao lado do run.sh. A árvore e a leitura de arquivo os mostram (Censor, #70 r1); o .zip
    refeito não os leva (são do job que passou, não do pacote)."""
    import os
    import re
    from fnmatch import fnmatchcase

    from . import diagnose as D

    def is_log(name: str) -> bool:  # "*.e[0-9]*" do PBS só como sufixo ".e<número>" (Custos, #70 O10)
        return any(re.search(r"\.e\d+$", name) if pattern == "*.e[0-9]*" else fnmatchcase(name, pattern)
                   for pattern in D.JOB_LOGS)

    try:
        with os.scandir(root) as it:
            return frozenset(e.name for e in it if e.is_file(follow_symlinks=False) and is_log(e.name))
    except OSError:
        return frozenset()


def check_package_folder(root: Path, members: frozenset[str]) -> None:
    """Antes de mexer em qualquer coisa no reenvio ou na liberação: se o .zip novo não poderia ser montado (subpasta
    sem leitura, entradas demais, arquivo sem leitura), recusa com o cálculo como estava (Venustas, #70 r1; Censor,
    #70 r2)."""
    import os

    try:
        for entry in walk_folder(root, members):
            if entry.is_file(follow_symlinks=False) and not os.access(entry.path, os.R_OK):
                raise FolderScanError(FILE_UNREADABLE)
    except FolderScanError as exc:
        raise ServiceError(f"{exc} O pacote não foi refeito; nada mudou no cálculo.") from exc


def _link_leaves(root: Path) -> bool:
    """Algum link simbólico dentro de ``root`` leva para fora dela (ou não se resolve)? Não segue links de pasta.

    A pasta inteira, não só a lista branca: nada lá dentro aponta para fora. Pasta que não se lê até o fim ou grande
    demais conta como insegura (não dá para conferir)."""
    try:
        for entry in walk_folder(root):
            if entry.is_symlink():
                try:
                    if not Path(entry.path).resolve(strict=True).is_relative_to(root):
                        return True
                except (OSError, RuntimeError):  # link quebrado (pode passar a levar para fora) ou laço de links
                    return True
    except FolderScanError:
        return True
    return False


def package_zip(settings: Settings, uid: str, root: Path, members: frozenset[str]) -> str:
    """Refaz ``pipelines/polycalc_<uid>.zip`` a partir de ``root`` só com ``members`` no topo (``package_members``:
    o que é do pacote; Custos, #68 O5).

    Mesmo formato do ``make_archive`` (uma pasta por cima com o nome de ``root``, permissões guardadas: o run.sh
    continua executável). Links não entram: o pacote do PolyCalc não tem links, e um link (mesmo para dentro) só
    serviria para levar ao .zip algo de fora da lista. Escreve ao lado, num nome só deste pedido (Custos, #70 O7), e
    troca no fim: um .zip pela metade ou misturado com outro pedido nunca fica no lugar do bom."""
    import os
    import tempfile
    import zipfile

    target = settings.home / "pipelines" / f"polycalc_{uid}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f"{target.name}.", suffix=".parcial", dir=target.parent)  # um por pedido
    os.close(fd)
    partial = Path(name)
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(root, root.name)
            for entry in walk_folder(root, members):
                path = Path(entry.path)
                if entry.is_dir(follow_symlinks=False) or entry.is_file(follow_symlinks=False):  # link não é nenhum dos dois
                    zf.write(path, str(PurePosixPath(root.name, *path.relative_to(root).parts)))
        os.replace(partial, target)
    except FolderScanError as exc:
        raise ServiceError(f"{exc} O pacote não foi refeito.") from exc
    except OSError as exc:  # arquivo que não se lê, disco cheio: erro na tela, não erro cru do servidor
        raise ServiceError(f"Não deu para montar o .zip do pacote ({exc.strerror or exc}). O pacote não foi refeito.") from exc
    finally:
        partial.unlink(missing_ok=True)
    return str(target)


def results_root(settings: Settings, pipe: PipelineRun) -> tuple[Path, str]:
    """Pasta que o diagnóstico, o reenvio e a liberação leem, e de onde ela veio.

    No modo pacote vale a última pasta trazida de volta (``returned_dir``), se o caminho guardado é absoluto e já
    resolvido, ainda existe, é pasta e nenhum link dentro dela leva para fora. Origem: ``zip`` (extraída em
    ``pipelines/retornos``), ``folder`` (outra pasta indicada), ``package`` (a ``package_dir``: outros modos, banco
    antigo ou pacote importado da própria pasta) ou ``gone`` (a guardada não serve mais; vale a ``package_dir``)."""
    package = Path(pipe.package_dir or "/nonexistent")
    if pipe.mode != "package" or not pipe.returned_dir:
        return package, "package"
    path = Path(pipe.returned_dir)
    if path.resolve() != path or not path.is_dir() or _link_leaves(path):  # relativo nunca é igual ao resolvido
        return package, "gone"
    returns = (settings.home / "pipelines" / "retornos").resolve()
    return path, "zip" if path.is_relative_to(returns) else "folder"


RETURNS_MIN_AGE_S = 24 * 3600  # a limpeza não toca num retorno recente (pode ser um .zip que ainda está chegando)


def _returns_base(settings: Settings) -> Path | None:
    """``pipelines/retornos`` resolvida, ou ``None`` se não existe ou é um link (a limpeza nunca sai dela)."""
    base = settings.home / "pipelines" / "retornos"
    return None if base.is_symlink() or not base.is_dir() else base.resolve()


def _unused_return(base: Path, folder: Path, used: list[Path]) -> bool:
    """``folder`` é uma pasta de retorno (filha direta de ``base``, pasta de verdade e não link) que nenhum pipeline
    usa: nenhuma ``returned_dir`` é ela ou fica dentro dela. "Filha direta" conferida no caminho resolvido, não só no
    texto: ``retornos/..`` não passa (Custos, #70 C1)."""
    return (folder.name not in {"", ".", ".."} and folder.parent == base and not folder.is_symlink()
            and folder.is_dir() and folder.resolve().parent == base
            and not any(u == folder or u.is_relative_to(folder) for u in used))


def _returns_in_use(db: Database) -> list[Path]:
    with db.session() as s:
        return [Path(p) for p in s.scalars(select(PipelineRun.returned_dir).where(PipelineRun.returned_dir.is_not(None)))]


def _tree_bytes(folder: Path) -> int:
    """Bytes dos arquivos de ``folder`` (sem seguir links: um link conta o próprio tamanho, não o do alvo)."""
    import os

    total = 0
    for here, _dirs, files in os.walk(folder):  # os.walk não entra em link de pasta
        for name in files:
            try:
                total += os.lstat(os.path.join(here, name)).st_size
            except OSError:
                pass
    return total


def unused_returns(db: Database, settings: Settings, *, min_age_s: float = RETURNS_MIN_AGE_S) -> list[tuple[Path, int]]:
    """Pastas de ``pipelines/retornos`` que nenhum pipeline usa, com mais de ``min_age_s`` segundos, e o tamanho."""
    base = _returns_base(settings)
    if base is None:
        return []
    used, now = _returns_in_use(db), time.time()
    return [(folder, _tree_bytes(folder)) for folder in sorted(base.iterdir())
            if _unused_return(base, folder, used) and now - folder.lstat().st_mtime >= min_age_s]


def remove_returns(db: Database, settings: Settings, folders: list[Path]) -> tuple[int, int]:
    """Apaga as pastas de retorno pedidas que, conferidas de novo agora, nenhum pipeline usa. Devolve quantas saíram e
    os bytes liberados.

    Só filhas diretas de ``pipelines/retornos`` (resolvida, não link); ``shutil.rmtree`` apaga os links lá dentro sem
    seguir para onde apontam."""
    base = _returns_base(settings)
    if base is None:
        return 0, 0
    used, removed, freed = _returns_in_use(db), 0, 0
    for folder in folders:
        if _unused_return(base, Path(folder), used):
            size = _tree_bytes(Path(folder))
            shutil.rmtree(folder)
            removed, freed = removed + 1, freed + size
    return removed, freed


def _drop_replaced_return(db: Database, settings: Settings, old: str) -> None:
    """Um retorno novo do mesmo pipeline substituiu ``old``: se ``old`` é um .zip extraído em ``pipelines/retornos`` e
    nenhum pipeline o usa mais, a pasta sai (o disco não enche a cada volta). Uma pasta indicada pela pessoa nunca sai."""
    base, path = _returns_base(settings), Path(old).resolve()  # um ".." no texto não passa (Custos, #70 C1)
    if base is None or path == base or not path.is_relative_to(base):
        return
    try:
        remove_returns(db, settings, [base / path.relative_to(base).parts[0]])
    except OSError as exc:  # a limpeza nunca derruba a importação
        logging.getLogger("polycalc.pipeline").warning("pasta de retorno antiga não foi apagada: %s", exc)


def _diagnosable(db: Database, settings: Settings, uid: str) -> bool:
    """O Diagnóstico deste pipeline mostra algo agora (a frase de etapa sem resultado só aponta para ele nesse caso)."""
    from . import diagnose as D

    with db.session() as s:
        pipe = get_pipeline(s, uid)
        if pipe.status not in ("failed", "completed_with_warnings"):
            return False
        (root, _source), config = results_root(settings, pipe), pipe.config
    return root.is_dir() and bool(D.diagnose(root, config, config.get("scheduler_state")))


NO_RESULT_NAME = {**MODULE_NAME, "scan": "varredura"}


def _release_stage(folder: Path, was: str) -> None:
    """Etapa sem resultado depois do fim do job: grava "failed" e o aviso que o diagnóstico reconhece (POLYCALC_NO_RESULT),
    para que o reenvio a rode de novo; antes ela ficava "pending"/"running" e o pipeline saía como concluído."""
    why = "nem começou" if was == "pending" else "começou e não terminou"
    (folder / inputs.NO_RESULT_LOG).write_text(
        f"POLYCALC_NO_RESULT: o job terminou, mas esta etapa {why} e não deixou o arquivo de resultado.\n")
    (folder / ".polycalc_status").write_text("failed\n")


NO_RESULT_MARK = "etapa(s) ficaram sem o arquivo de resultado ("


def no_result_message(stages: list[str], package_pending: bool = False) -> str:
    """``package_pending``: cálculo em modo pacote cujo Diagnóstico não tem o que mostrar (pacote ainda com etapa por
    rodar, ou a pasta que voltou não serve mais); o caminho é rodar o run.sh de novo e trazer de volta."""
    again = ("Para tentar de novo, rode `bash run.sh` e traga a pasta ou o .zip de volta." if package_pending
             else "Para tentar de novo, abra este cálculo e veja o Diagnóstico.")
    return (f"{len(stages)} {NO_RESULT_MARK}{', '.join(stages[:6])}"
            f"{', …' if len(stages) > 6 else ''}). Elas não contam como concluídas. {again}")


ABORTED_TEXT = "etapa(s) interrompida(s) por sinal antes do fim ("


def aborted_message(stages: list[str], package_pending: bool = False) -> str:
    """Etapas mortas por sinal (falta de memória, proteção contra superaquecimento, tempo esgotado, kill): pendência a
    refazer."""
    again = ("Para tentar de novo, rode `bash run.sh` e traga a pasta ou o .zip de volta." if package_pending
             else "Para tentar de novo, abra este cálculo e veja o Diagnóstico.")
    return (f"{len(stages)} {ABORTED_TEXT}{', '.join(stages[:6])}{', …' if len(stages) > 6 else ''}). Elas não "
            f"contam como concluídas e ficam para refazer. {again}")


def _end_messages(result: dict) -> list[str]:
    pending = bool(result.get("package_pending"))
    return [*([aborted_message(result["aborted"], pending)] if result.get("aborted") else []),
            *([no_result_message(result["no_result"], pending)] if result.get("no_result") else [])]


PACKAGE_STOPPED = "O run.sh foi interrompido"
# Consequência do aviso do run.sh interrompido; sai do aviso de fim quando a frase das etapas interrompidas já a diz.
STOPPED_CONSEQUENCE = " e o que faltou fica para refazer"
STATUS_READ_BYTES = 64  # o .polycalc_status tem uma palavra; ler mais que isso não serve para nada


def package_signal(root: Path, returncode: int | None = None) -> str | None:
    """Aviso quando o próprio run.sh foi encerrado por um sinal: código negativo (o Python viu o sinal), 129 a 192
    (128 + sinal, saída do aviso de aborto do run.sh) ou "aborted" no ``.polycalc_status`` da raiz."""
    sig = None
    if returncode is not None and returncode < 0:
        sig = -returncode
    elif returncode is not None and 128 < returncode <= 192:
        sig = returncode - 128
    try:
        with (root / ".polycalc_status").open("rb") as fh:
            head = fh.read(STATUS_READ_BYTES)
        marked = head.decode("utf-8", errors="replace").strip() == inputs.PACKAGE_ABORTED
    except OSError:
        marked = False
    if sig is None and not marked:
        return None
    return _stopped_text(sig)


def _stopped_text(sig: int | None) -> str:
    try:
        name = f" pelo sinal {signal.Signals(sig).name.removeprefix('SIG')}" if sig else " por um sinal"
    except ValueError:
        name = f" pelo sinal {sig}"
    return f"{PACKAGE_STOPPED}{name} antes do fim: o pacote não terminou{STOPPED_CONSEQUENCE}."


def _note_package_signal(db: Database, uid: str, result: dict, message: str | None) -> None:
    """O fim do pipeline nunca sai como "concluído" sem aviso quando o run.sh foi interrompido."""
    if not message:
        return
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        pipe.warnings = [*(w for w in pipe.warnings or [] if not str(w).startswith(PACKAGE_STOPPED)), message]
        if pipe.status == "completed":
            pipe.status = "completed_with_warnings"
        result["status"] = pipe.status
    result["package_signal"] = message


def end_text(result: dict) -> str | None:
    """Aviso de fim: o run.sh interrompido diz só o fato quando a frase das etapas interrompidas já diz o que fazer."""
    stopped = result.get("package_signal")
    if stopped and result.get("aborted"):
        stopped = stopped.replace(f"{STOPPED_CONSEQUENCE}.", ".")
    return " ".join([*([stopped] if stopped else []), *_end_messages(result)]) or None


def _finish(db: Database, settings: Settings, uid: str, result: dict) -> None:
    """Aviso de fim: "falhou" só quando nada voltou; com parte importada, o aviso de fim diz o que ficou sem resultado
    ou interrompido por sinal."""
    message = end_text(result)
    if result.get("status") == "failed":
        finalize(db, settings, uid, failure=message)
    else:
        # "ready": pacote trazido de volta com etapa ainda por rodar (import_results).
        finalize(db, settings, uid, note=message, still_to_run=result.get("status") == "ready")


SERIES_BOND_LABEL = "ligação intra-anel contra o vizinho da série"


def import_results(db: Database, settings: Settings, uid: str, root: Path | None = None,
                   ctx: JobContext | None = None, announce: bool = True,
                   *, xtb_gap_suspect_eV: float | None = None, job_ended: bool = False) -> dict:
    """Importa as etapas concluídas. ``job_ended``: o job já saiu (fila local ou remota); etapa que ainda está
    "pending" ou "running" não rodou até o fim e vira falha sem resultado (``no_result``), nunca sucesso."""
    from ..chem import geometry_check as GC
    from ..db import CalculationRun

    with db.session() as s:
        pipe = get_pipeline(s, uid)
        root = Path(cast("Path | str", root or pipe.package_dir))
        config, dirs, mode = pipe.config, dict(pipe.molecule_dirs), pipe.mode
        already, package = set(pipe.run_uids or []), pipe.package_dir
    if not root.is_dir():
        raise ServiceError(f"Pasta de resultados não encontrada: {root}")
    if mode == "package" and not (package and Path(package).resolve() == root.resolve()):
        # A pasta trazida de volta vira a lida e gravada depois: subpasta que não se lê ou pasta grande demais é
        # recusada já aqui, com o motivo, em vez de cair depois em "a pasta que voltou não serve" (Custos, #68 O2/O3).
        try:
            for _entry in walk_folder(root):
                pass
        except FolderScanError as exc:
            raise ServiceError(f"{exc} Indique só a pasta do pacote (a que tem o run.sh). Nada foi importado."
                               if str(exc) == FOLDER_TOO_BIG else f"{exc} Nada foi importado.") from exc
    gap_thr = xtb_gap_suspect_eV if xtb_gap_suspect_eV is not None else config.get("xtb_gap_suspect_eV")
    status = read_stage_status(root, dirs, config)
    # Depois de um reenvio (E17) só entram as etapas que rodaram de novo; as outras já foram importadas.
    rerun = ((config.get("corrections") or [{}])[-1]).get("rerun")
    new_runs, problems = [], 0
    no_result: list[str] = []
    aborted: list[str] = []
    # run.sh interrompido fora de uma etapa ("aborted" na raiz, sem marcador em etapa nenhuma): também é aviso de fim
    stopped = package_signal(root)
    geom_warnings: list[str] = []
    # Série por etapa e, num pacote com os dois padrões, por padrão (N = 1, sem ligação entre unidades, entra nas duas).
    series_ring_bonds: dict[tuple[str, str | None], list[dict[str, Any]]] = {}
    for mol_dir, ouid in dirs.items():
        for sid in EXEC_STAGES:
            if not config["stages"][sid]["enabled"]:
                continue
            if rerun is not None and f"{mol_dir}/{inputs.STAGE_DIRS[sid]}" not in rerun:
                problems += status[mol_dir].get(sid) in ("failed", "skipped")
                if status[mol_dir].get(sid) == "failed" and \
                        (root / mol_dir / inputs.STAGE_DIRS[sid] / inputs.ABORTED_LOG).is_file():
                    aborted.append(f"{mol_dir} · {NO_RESULT_NAME.get(sid, sid)}")  # segue interrompida
                elif status[mol_dir].get(sid) == "failed" and \
                        (root / mol_dir / inputs.STAGE_DIRS[sid] / inputs.NO_RESULT_LOG).is_file():
                    no_result.append(f"{mol_dir} · {NO_RESULT_NAME.get(sid, sid)}")  # segue sem resultado
                continue
            folder = root / mol_dir / inputs.STAGE_DIRS[sid]
            if (folder / ".not_applicable").is_file():
                continue
            if job_ended and status[mol_dir].get(sid) in ("pending", "running") and folder.is_dir():
                _release_stage(folder, status[mol_dir][sid])
                status[mol_dir][sid] = "failed"
                no_result.append(f"{mol_dir} · {NO_RESULT_NAME.get(sid, sid)}")
                problems += 1
                continue
            if status[mol_dir].get(sid) == "failed" and (folder / inputs.ABORTED_LOG).is_file():
                # Morta por sinal (marcador próprio do run.sh): nada dela é importado, nem o que ficou pela metade.
                aborted.append(f"{mol_dir} · {NO_RESULT_NAME.get(sid, sid)}")
                problems += 1
                continue
            if status[mol_dir].get(sid) == "failed" and (folder / inputs.NO_RESULT_LOG).is_file():
                # O run.sh já marcou: saiu sem o arquivo de resultado. Não é resultado importado (nem em .zip).
                no_result.append(f"{mol_dir} · {NO_RESULT_NAME.get(sid, sid)}")
                problems += 1
                continue
            if status[mol_dir].get(sid) in ("pending", "running", "skipped") or not folder.is_dir():
                if status[mol_dir].get(sid) == "skipped":
                    problems += 1
                continue
            variants = [(None, _parse_stage(sid, folder, xtb_gap_suspect_eV=gap_thr,
                                            params=config["stages"][sid]["params"]))]
            if sid == "stda" and config["stages"]["stda"]["params"].get("method") == "both":
                variants = _parse_stda_both(folder)
            provisional = provisional_geometry(root, mol_dir, sid, config)
            geo = CH.characterize(root, mol_dir, sid, config)   # rótulo da geometria: segue com toda propriedade
            for method_override, (parsed, roles, elements) in variants:
                if record := stage_execution(folder, sid, config["stages"][sid]["params"], parsed.metadata.get("execution")):
                    parsed.metadata["execution"] = record
                if status[mol_dir][sid] == "failed" and not parsed.errors:
                    parsed.warnings.append("O run.sh marcou esta etapa como falha; os valores lidos podem estar incompletos.")
                if geo:
                    parsed.metadata["geometry_characterization"] = geo
                    if note := CH.downstream_warning(geo, sid):
                        parsed.warnings.append(note)
                if sid == "xtb" and (sens := SENS.summarize(root, folder, config["stages"][sid]["params"])):
                    parsed.metadata["start_sensitivity"] = sens
                if provisional:
                    parsed.metadata["geometry_provisional"] = provisional
                    if gates.rejected_swap(folder) is None:  # na própria etapa, o portão C já avisa
                        parsed.warnings.append(f"Resultado provisório: {provisional}. Não use como definitivo sem refazer "
                                               "numa geometria nova.")
                params = {"pipeline": uid, **config["stages"][sid]["params"], **_pattern_params(mol_dir, config, sid)}
                if method_override:
                    params["method"] = method_override
                with db.session() as s:
                    o = S.get_oligomer(s, ouid)
                    ring_bonds: list[dict[str, Any]] = []
                    if sid in _OPT_GEOM_FILES:
                        try:
                            gcheck, ring_bonds = _check_stage_geometry(root, mol_dir, sid, folder, o.smiles, config)
                        except (ValueError, IndexError, OSError) as exc:
                            gcheck = None
                            parsed.warnings.append(f"Validação geométrica pós-otimização não concluída: {exc}")
                        if gcheck is not None:
                            parsed.metadata["geometry_check"] = gcheck
                            for w in gcheck.get("warnings") or []:
                                parsed.warnings.append(w)
                                geom_warnings.append(f"{mol_dir} ({sid}): {w}")
                    run = store_parse_result(
                        s, settings, o, parsed, file_roles=roles, parameters=params,
                        software=software_from_metadata(sid, parsed.metadata),
                        source_dir=str(folder), copy_files=True, job_uid=ctx.job_uid if ctx else None,
                        structure_check=compare_formula(o.formula, elements),
                        mode="computed" if mode in ("local", "remote") else "imported",
                    )
                    new_runs.append(run.uid)
                    if ring_bonds:
                        pattern = CP.dir_pattern(mol_dir, config)
                        for key in ([pattern] if pattern or not CP.requested(config) else CP.requested(config)):
                            series_ring_bonds.setdefault((sid, key), []).append({
                                "n_units": o.n_units, "label": mol_dir, "ring_bonds": ring_bonds, "run_uid": run.uid,
                            })
                    if run.status != "completed":
                        problems += 1
            if ctx:
                ctx.log(f"{mol_dir} · {sid}: {status[mol_dir][sid]} → importado ({run.uid})")

    raw_gc = config.get("geometry_check")
    gc_cfg: dict[str, Any] = raw_gc if isinstance(raw_gc, dict) else {}
    raw_delta = gc_cfg.get("ring_bond_delta_A")
    bond_delta_thr = GC.DEFAULT_RING_BOND_DELTA_A if raw_delta is None else raw_delta
    series_bond_alerts: list[dict[str, Any]] = []
    for (sid, pattern), items in series_ring_bonds.items():
        if len(items) < 2:
            continue
        where = f"{sid} ({pattern})" if pattern else sid
        by_n = {int(it["n_units"]): it["run_uid"] for it in items}
        # O alerta depende da série comparada: guarda os itens usados (o rótulo vira "recalcular" se ela mudar).
        compared = [{"n": n, "calculo": uid} for n, uid in sorted(by_n.items())]
        for alert in GC.compare_series_ring_bonds(items, max_delta_A=bond_delta_thr):
            alert = {**alert, "itens_comparados": compared}
            alert_rec = {"stage": sid, **alert, **({"conformer_pattern": pattern} if pattern else {})}
            series_bond_alerts.append(alert_rec)
            msg = f"{where}: {alert['message']}"
            geom_warnings.append(msg)
            target_uid = by_n.get(int(alert["suspect_n"]))
            if target_uid:
                with db.session() as s:
                    run_obj = s.scalar(select(CalculationRun).where(CalculationRun.uid == target_uid))
                    if run_obj is not None:
                        run_obj.warnings = [*(run_obj.warnings or []), alert["message"]]
                        meta = dict(run_obj.run_metadata or {})
                        gmeta = dict(meta.get("geometry_check") or {})
                        gmeta["neighbor_bond_deltas"] = [*(gmeta.get("neighbor_bond_deltas") or []), alert]
                        gmeta["ok"] = False
                        meta["geometry_check"] = gmeta
                        run_obj.run_metadata = meta
                        set_labels.attach(s, run_obj, f"{SERIES_BOND_LABEL}, etapa {where}", [it["run_uid"] for it in items])
                        if run_obj.status == "completed":
                            run_obj.status = "completed_with_warnings"
                            problems += 1

    with db.session() as s:
        pipe = get_pipeline(s, uid)
        pipe.stage_status = {**(pipe.stage_status or {}), **{m: {**(pipe.stage_status or {}).get(m, {}), **v}
                                                             for m, v in status.items()}}
        pipe.run_uids = [*already, *new_runs]
        if series_bond_alerts:
            pipe.warnings = [*(pipe.warnings or []), *(
                f"{a['stage']}{f' ({p})' if (p := a.get('conformer_pattern')) else ''}: {a['message']}"
                for a in series_bond_alerts)]
        # Versões no estudo todo (este pipeline e os outros): o aviso de uma importação anterior sai e entra o de agora.
        # O aviso de run.sh interrompido também vale só para esta importação (o de uma tentativa anterior sai).
        version_warnings = version_divergences(s, pipe.project_id)
        pipe.warnings = [*(w for w in pipe.warnings or []
                           if not str(w).startswith((VERSION_DIVERGENCE_PREFIX, PACKAGE_STOPPED))),
                         *version_warnings, *([stopped] if stopped else [])]
        # Pacote trazido de volta com etapas ainda por rodar: continua "pacote pronto: falta calcular" (a janela mantém
        # o passo de trazer resultados); só vira concluído quando nada falta.
        missing = [f"{m} · {sid}" for m, per in status.items() for sid, st in per.items() if sid != "ff" and st == "pending"]
        replaced = pipe.returned_dir
        if mode == "package":  # a pasta que voltou passa a ser a lida pelo diagnóstico, reenvio e liberação
            here = root.resolve()
            pipe.returned_dir = None if pipe.package_dir and Path(pipe.package_dir).resolve() == here else str(here)
        replaced = replaced if replaced and replaced != pipe.returned_dir else None
        if mode == "package" and missing:
            pipe.status = "ready"
        elif (no_result or aborted) and not new_runs:  # nada voltou: o job não é sucesso nem "com avisos"
            pipe.status, pipe.finished_at = "failed", utcnow()
        else:
            # Os avisos da admissão (núcleos acima dos da máquina) ficam visíveis, mas não mudam o estado final.
            noted = [w for w in pipe.warnings or [] if not str(w).startswith(admission.PREFIX)]
            pipe.status = "completed_with_warnings" if problems or noted else "completed"
            pipe.finished_at = utcnow()
        result: dict[str, Any] = {
            "missing": missing, "no_result": no_result, "aborted": aborted, "mode": mode, "package_pending": False,
            "imported": new_runs, "status": pipe.status, "geometry_warnings": geom_warnings,
            "neighbor_bond_deltas": series_bond_alerts, "version_warnings": version_warnings,
            **({"package_signal": stopped} if stopped else {}),
        }
        profile_name = pipe.profile_name
    if replaced:  # o retorno novo substitui o anterior: o .zip extraído antes sai, se nenhum pipeline o usa
        _drop_replaced_return(db, settings, replaced)
    # A frase vale para esta importação: a de uma importação anterior sai (a etapa pode ter dado certo agora). No modo
    # pacote, ela só manda ao Diagnóstico quando ele tem o que mostrar; senão, manda rodar o run.sh de novo.
    result["package_pending"] = mode == "package" and bool(no_result or aborted) and not _diagnosable(db, settings, uid)
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        errors = [e for e in pipe.errors or [] if NO_RESULT_MARK not in str(e) and ABORTED_TEXT not in str(e)]
        pipe.errors = [*errors, *_end_messages(result)]
    try:  # manifesto por cálculo: nunca derruba a importação
        profile = env.get_profile(settings, profile_name) if profile_name else None
        result["manifest"] = str(write_calc_manifest(root, config, dirs, profile=profile))
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("polycalc.pipeline").warning("manifesto_calculos.csv não foi gravado: %s", exc)
    if announce:
        _finish(db, settings, uid, result)
    return result


MANIFEST_INPUTS = {"xtb": "input.xyz", "stda": "geom.xyz", "dftb": "geom.gen", "dft": "geom.xyz", "tddft": "geom.xyz",
                   "md": "geom.xyz", "scan": "dimero.xyz"}
MANIFEST_COMMAND = {"xtb": "xtb.out", "dft": "dft.inp", "tddft": "tddft.inp", "stda": "stda.out", "md": "md.inp", "scan": "scan.inp"}
# Saída de cada etapa cujo cabeçalho traz os metadados de execução (a primeira que existir)
STAGE_OUTPUTS = {"xtb": ("xtb.out",), "stda": ("stda.out", "stda_tda.out", "stda_rpa.out"), "dftb": ("dftb.out",),
                 "dft": ("dft.out",), "tddft": ("tddft.out",), "md": ("md.out",), "scan": ("scan.out",)}
# Etapas que o run.sh lança sem mpirun e com OMP_NUM_THREADS = parâmetro "threads"
OPENMP_STAGES = frozenset({"xtb", "stda", "md", "scan"})


def stage_execution(folder: Path, sid: str, prm: dict, record: dict | None = None) -> dict:
    """Metadados de execução da etapa (``parsers.execution``): o cabeçalho da saída do programa (``record``, se o
    parser já leu), completado pelo registro do run.sh (máquina e sistema) e pelos parâmetros da etapa."""
    from ..parsers import execution
    from ..parsers.common import read_text

    if not record:
        out = next((folder / f for f in STAGE_OUTPUTS.get(sid, ()) if (folder / f).is_file()), None)
        record = execution.from_output(read_text(out)) if out else {}

    def job(name: str) -> str | None:
        path = folder / name
        return (read_text(path).strip() or None) if path.is_file() else None

    # Processos e threads saem dos parâmetros da etapa como estão na importação (não os de quando rodou).
    nprocs = prm.get("nprocs")
    single = not nprocs and (sid in OPENMP_STAGES or sid == "dftb")  # o run.sh lança sem mpirun: 1 processo
    return execution.complete(
        record, host=job(".polycalc_host"), os_name=job(".polycalc_os"),
        processes=int(nprocs) if nprocs else (1 if single else None),
        processes_source=execution.FROM_LAUNCH if single else execution.FROM_PARAMS,
        threads=int(prm.get("threads") or 1) if sid in OPENMP_STAGES else None)


def stability_columns(record: dict | None) -> dict:
    """Colunas do manifesto com o registro da análise de estabilidade do SCF: vazias sem análise; sem reinício, só
    ``estabilidade_reiniciou_scf``, o menor autovalor e ⟨S²⟩ com o ideal (as energias de antes e depois ficam vazias)."""

    record = record or {}
    return {"estabilidade_reiniciou_scf": record.get("restarted"),
            "estabilidade_menor_autovalor_Eh": record.get("first_lowest_eigenvalue_Eh"),
            "energia_antes_reinicio_Eh": record.get("energy_before_restart_Eh"),
            "energia_depois_reinicio_Eh": record.get("energy_after_restart_Eh"),
            "s2": record.get("s2"), "s2_ideal": record.get("s2_ideal")}


def stage_program(folder: Path, sid: str) -> dict:
    """Programa da etapa e a versão que a saída dele imprime (``None`` quando a saída não existe ou não diz)."""
    from ..parsers import execution
    from ..parsers.common import read_text

    name = execution.STAGE_PROGRAM.get(sid)
    out = next((folder / f for f in STAGE_OUTPUTS.get(sid, ()) if (folder / f).is_file()), None)
    return {"name": name, "version": execution.program_version(name, read_text(out)) if name and out else None}


def write_calc_manifest(root: Path, config: dict, dirs: dict, oligomers: dict | None = None,
                        profile: dict | None = None) -> Path:
    """``manifesto_calculos.csv``: uma linha por cálculo (oligômero × etapa) com identidade, entrada, execução e portões.

    É o dado da curva custo × acurácia (tempo de parede) e da exclusão pré-registrada (status dos portões)."""
    import csv
    import hashlib
    import re

    def sha(path: Path) -> str | None:
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None

    def read(path: Path) -> str:
        return path.read_text(errors="replace").strip() if path.is_file() else ""

    manifest = json.loads(read(root / "manifest.json") or "{}")
    olig = {o["dir"]: o for o in manifest.get("oligomers", [])} if not oligomers else oligomers
    monomer = manifest.get("monomer") or {}
    rows = []
    for mol_dir in dirs:
        info = olig.get(mol_dir, {})
        start = _safe_read_within(root, root / mol_dir / inputs.STAGE_DIRS["ff"] / "geom.xyz", _MAX_GEOM_BYTES)
        ref = CP.reference(start.encode()) if start else None   # a partida é lida uma vez por pasta
        start_torsions = CP.signed_torsions(ref) if ref else None
        for sid in ("ff", *EXEC_STAGES):
            if sid != "ff" and not config["stages"].get(sid, {}).get("enabled"):
                continue
            folder = root / mol_dir / inputs.STAGE_DIRS[sid]
            if not folder.is_dir() or (folder / ".not_applicable").is_file():
                continue
            prm = config["stages"][sid]["params"]
            gate_files = sorted(folder.glob("gate_*.json"))
            gate_info = [json.loads(read(g)) for g in gate_files]
            checks: dict = {}
            for g in gate_info:
                checks.update(g.get("checks") or {})
            command = ""
            cmd_file = folder / MANIFEST_COMMAND.get(sid, "")
            if sid == "xtb" and cmd_file.is_file():
                m = re.search(r"program call\s*:\s*(.+)", read(cmd_file))
                command = m.group(1).strip() if m else ""
            elif sid in ("dft", "tddft", "scan", "md") and cmd_file.is_file():
                command = " | ".join(line for line in read(cmd_file).splitlines() if line.strip())[:2000]
            elif sid == "ff":
                rep = json.loads(read(folder / "ff_report.json") or "{}")
                command = f"{rep.get('builder')} · {rep.get('method_used') or rep.get('method')} · confôrmero {rep.get('unit_conformer_id')}"
                checks.update({"connectivity_preserved": rep.get("connectivity_ok"), "electrons_even": rep.get("electrons_even")})
            cores = prm.get("nprocs") or prm.get("threads")
            run_info = stage_execution(folder, sid, prm) if sid != "ff" else {}
            # A geometria de partida (00_ff) é do próprio PolyCalc: a versão é a que gerou o pacote.
            program = stage_program(folder, sid) if sid != "ff" else \
                {"name": "PolyCalc", "version": manifest.get("polycalc_version")}
            rows.append({
                "polimero": monomer.get("name"), "variante": monomer.get("variant"), "n": info.get("n_units"),
                "inchikey": info.get("inchikey"), "smiles": info.get("smiles"),
                "sha256_csv_smiles": (config.get("provenance") or {}).get("csv_sha256"),
                "etapa": sid, "status": read(folder / ".polycalc_status") or None,
                "geometria_origem": prm.get("geometry") or ("00_ff" if sid in ("xtb", "scan") else None),
                "sha256_xyz_entrada": sha(folder / MANIFEST_INPUTS.get(sid, "geom.xyz")) if sid != "ff" else sha(folder / "geom.xyz"),
                "carga": prm.get("charge"), "multiplicidade": prm.get("multiplicity") or (None if "uhf" not in prm else int(prm["uhf"]) + 1),
                "programa": program["name"], "versao_programa": program["version"],
                "comando_ou_input": command, "maquina": run_info.get("host") or read(folder / ".polycalc_host") or None,
                "sistema_operacional": run_info.get("os"), "biblioteca_numerica": run_info.get("numeric_library"),
                "processos": run_info.get("processes"), "threads_por_processo": run_info.get("threads_per_process"),
                "perfil": (profile or {}).get("name"), "nucleos": cores, "memoria": (profile or {}).get("mem"),
                "tempo_parede_s": checks.get("walltime_s") or (float(read(folder / ".polycalc_wall_s"))
                                                              if read(folder / ".polycalc_wall_s").isdigit() else None),
                "portao": ",".join(g.get("gate", "") for g in gate_info) or None,
                "portao_passou": all(g.get("passed") for g in gate_info) if gate_info else None,
                "falhas_portao": " | ".join(f for g in gate_info for f in g.get("failures", [])) or None,
                "gradiente_final": checks.get("final_gradient_Eh_bohr"), "ciclos": checks.get("cycles"),
                "fechamento_otimizacao": checks.get("opt_closure"), "residuos_ultimo_ciclo": checks.get("opt_residuals"),
                "tentativas": checks.get("attempts"), "hessiana": checks.get("hessian"),
                "imaginarias_alem_da_tolerancia": checks.get("imaginary_count"),
                "carater_modos_imaginarios": checks.get("imaginary_character"),
                "liberacao_manual_motivo": (checks.get("freq_release") or {}).get("reason"),
                "geometria_provisoria": provisional_geometry(root, mol_dir, sid, config),
                "caracterizacao_geometria": (CH.characterize(root, mol_dir, sid, config) or {}).get("label"),
                "n_raizes": checks.get("n_roots"), "raiz_mais_alta_eV": checks.get("highest_root_eV"),
                "gap_ks_Eh": checks.get("ks_gap_Eh"), "orbitais_spin": checks.get("orbitais"), "scf_estavel": checks.get("scf_stable"),
                "funcao_de_onda": checks.get("wavefunction"),
                "scf_partida": checks.get("scf_start"), "solvente_implicito": checks.get("solvation"), **stability_columns(checks.get("scf_stability")),
                "conectividade_ok": checks.get("connectivity_preserved"),
                "padrao_conformacional": CP.pattern_label(mol_dir, config), "diedros_partida": start_torsions,
                "diedros_finais": _final_torsions(root, folder, sid, ref, start_torsions),
                # o próprio arquivo declara a base dos átomos: lido na base 0, cada diedro sairia errado
                "base_indices_diedros": 1 if start_torsions else None,
            })
    out = root / "manifesto_calculos.csv"
    keys = list(rows[0]) if rows else ["polimero"]
    with open(out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=keys)
        write_spreadsheet_header(writer)
        writer.writerows(spreadsheet_rows(rows))  # máquina, comando, motivo etc. vêm de fora: nada vira fórmula
    return out


def _final_torsions(root: Path, folder: Path, sid: str, ref: CP.Reference | None,
                    start_torsions: str | None) -> str | None:
    """Torções entre anéis com sinal depois da otimização da etapa, nas posições da geometria de partida: a própria
    ``00_ff/geom.xyz`` na pré-otimização, a geometria otimizada no xTB e no DFT; vazio nas outras etapas."""
    if sid == "ff":
        return start_torsions
    fname = _OPT_GEOM_FILES.get(sid)
    final = _safe_read_within(root, folder / fname, _MAX_GEOM_BYTES) if fname and ref else None
    return CP.signed_torsions(ref, final.encode()) if ref and final else None


PARTIAL_NOT_FETCHED = "(e não consegui baixar os resultados parciais)"


def finalize(db: Database, settings: Settings, uid: str, failure: str | None = None, note: str | None = None,
             still_to_run: bool = False) -> None:
    """Fim do pipeline: tabela consolidada do polímero e aviso (E16-S02). Nunca derruba a importação.

    ``still_to_run``: pacote trazido de volta com etapa ainda por rodar; o título não diz que os cálculos terminaram."""
    from ..modules.registry import MODULES
    from ..services import datasets as D
    from ..db import CalculationRun, RepeatUnitTemplate

    with db.session() as s:
        pipe = get_pipeline(s, uid)
        project = s.get(Project, pipe.project_id)
        name, project_uid, project_id = pipe.name, project.uid, project.id
        monomer_uids = [m.uid for m in s.scalars(select(MonomerUnit).where(
            MonomerUnit.project_id == project_id, MonomerUnit.name == pipe.name))]
        modules = sorted({r.module for r in s.scalars(
            select(CalculationRun).join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
            .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
            .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id).where(
                MonomerUnit.uid.in_(monomer_uids), CalculationRun.superseded.is_(False)))
            if r.module in MODULES and MODULES[r.module].mode != "planned"})
        # A geometria inicial (pré-otimização, "ff") é gravada ao montar o pacote: não é resultado que voltou.
        n_runs = len(s.scalars(select(CalculationRun.uid).where(
            CalculationRun.uid.in_(list(pipe.run_uids or [])), CalculationRun.module != "ff")).all())
        # Sem o caminho remoto: ele traz o usuário do cluster (/home/<usuário>/…) e iria para a tela, para a central
        # de avisos e para o e-mail do vigia. Basta o perfil e o nome da pasta do pacote.
        # Venustas (#47 r2): se nem os parciais vieram, não dizer que "vieram os arquivos pequenos".
        fetched = "" if failure and PARTIAL_NOT_FETCHED in failure else "; para cá vieram só os arquivos pequenos, usados nos resultados"
        where = (f" Os arquivos completos continuam no computador de cálculo{f' “{pipe.profile_name}”' if pipe.profile_name else ''}, "
                 f"na pasta {PurePosixPath(pipe.remote_dir).name}{fetched}."
                 if pipe.mode == "remote" and pipe.remote_dir else "")
    table = ""
    if modules:
        try:
            with db.session() as s:
                D.export_dataset(s, settings, project_uid, f"{name} (automático {datetime.now().strftime('%d-%m %H:%M')})",
                                 {"mode": "oligomer", "modules": [{"module": m} for m in modules],
                                  "monomer_uids": monomer_uids})
            table = " Tabela consolidada criada em Datasets."
        except Exception as exc:  # noqa: BLE001 - a tabela é um extra; os resultados já estão importados
            table = f" Não consegui montar a tabela automática ({exc})."
    link = f"#/p/{project_uid}"
    if failure:
        notify.add(settings, "failed", f"{name}: o cálculo falhou", f"{failure} {n_runs} resultado(s) importado(s).{table}{where}",
                   project_uid=project_uid, pipeline_uid=uid, link=link)
    else:
        title = "cálculos terminaram"
        if still_to_run:  # Venustas (#69 r1): com 0 resultado, não diz que voltou parte
            title = f"{'parte dos resultados voltou' if n_runs else 'nenhum resultado voltou'}, falta calcular"
        notify.add(settings, "finished", f"{name}: {title}",
                   f"{note + ' ' if note else ''}{n_runs} resultado(s) importado(s).{table}{where}",
                   project_uid=project_uid, pipeline_uid=uid, link=link)


# --------------------------------------------------------------------------- #
# Tarefa principal
# --------------------------------------------------------------------------- #

def _set(db: Database, uid: str, **fields) -> None:
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        for k, v in fields.items():
            setattr(pipe, k, v)


def run_descriptors(db: Database, settings: Settings, uid: str, ctx: JobContext) -> None:
    """Etapa "Descritores": RDKit/Mordred da cadeia completa, em N = os do pipeline (E16-S01)."""
    from ..services.calculations import task_descriptors

    with db.session() as s:
        pipe = get_pipeline(s, uid)
        stage = pipe.config["stages"].get("desc") or {}
        modules = [m for m in (stage.get("params") or {}).get("modules", []) if m in ("rdkit", "mordred")]
        if not stage.get("enabled") or not modules:
            return
        monomer = s.get(MonomerUnit, pipe.monomer_id)
        full = monomer if monomer.variant == "full" else s.scalar(select(MonomerUnit).where(
            MonomerUnit.project_id == monomer.project_id, MonomerUnit.name == monomer.name, MonomerUnit.variant == "full"))
        if full is None:
            pipe.warnings = [*(pipe.warnings or []), "Descritores não calculados: o projeto não tem a cadeia completa "
                             f"de {monomer.name}. Os descritores usam sempre a cadeia completa."]
            return
        n_units = pipe.config["stages"]["oligomer"]["params"]["n_units"]
        try:
            oligomers = S.generate_oligomers(s, full.templates[0], n_units)
        except ServiceError as exc:  # descritores não derrubam o pipeline
            pipe.warnings = [*(pipe.warnings or []), f"Descritores não calculados: {exc}"]
            return
        uids = [o.uid for o in oligomers if o.smiles]
    try:
        task_descriptors(db, settings)(ctx, {"oligomer_uids": uids, "modules": modules})
    except Exception as exc:  # noqa: BLE001 - descritores não derrubam o pipeline
        with db.session() as s:
            pipe = get_pipeline(s, uid)
            pipe.warnings = [*(pipe.warnings or []), f"Descritores não calculados: {exc}"]


_PREP_SLOTS: dict[int, threading.BoundedSemaphore] = {}
_PREP_LOCK = threading.Lock()


def prep_slots(workers: int) -> threading.BoundedSemaphore:
    """Vagas para a parte do pipeline antes do cálculo (montar o pacote, descritores, envio por SSH). Os pipelines
    rodam em threads próprias (até 64, para a espera pela vaga não prender as tarefas curtas); esta parte continua
    limitada a ``workers`` de cada vez, como antes: sem dezenas de montagens 3D na máquina nem de logins SSH no
    computador de cálculo ao mesmo tempo (Custos #102 r3 C2)."""
    with _PREP_LOCK:
        return _PREP_SLOTS.setdefault(max(1, int(workers)), threading.BoundedSemaphore(max(1, int(workers))))


def task_pipeline(db: Database, settings: Settings):
    def run(ctx: JobContext, payload: dict) -> str:
        uid = payload["pipeline_uid"]
        try:
            with prep_slots(settings.workers):
                root = build_package(db, settings, uid, ctx)
                run_descriptors(db, settings, uid, ctx)
                with db.session() as s:
                    pipe = get_pipeline(s, uid)
                    mode, dirs, config, profile_name = (pipe.mode, dict(pipe.molecule_dirs), pipe.config,
                                                        pipe.profile_name)
                if mode == "package":
                    zip_base = settings.home / "pipelines" / f"polycalc_{uid}"
                    zip_path = shutil.make_archive(str(zip_base), "zip", root.parent, root.name)
                    _set(db, uid, zip_path=zip_path, status="ready")
                    ctx.log(f"Pacote pronto: {Path(zip_path).name}")
                    return "completed"
                if mode == "remote":
                    return _submit_remote(db, settings, uid, root, profile_name, ctx)
                if mode != "local":
                    raise ServiceError(f"Modo desconhecido: {mode}")
            # Fora das vagas de preparo: a espera pela admissão e o cálculo local podem levar dias.
            return _run_local(db, settings, uid, root, dirs, config, ctx)
        except Exception as exc:
            # Mensagens já escritas para a pessoa (serviço, envio) vão sem o nome da classe; erro inesperado mantém.
            text = str(exc) if isinstance(exc, (ServiceError, env.RemoteError)) else f"{type(exc).__name__}: {exc}"
            _set(db, uid, status="failed", errors=[text], finished_at=utcnow())
            _notify_start_failure(db, settings, uid, text)
            raise

    return run


def _notify_start_failure(db: Database, settings: Settings, uid: str, text: str) -> None:
    """R6 (L-11): a falha antes de o cálculo começar (montar o pacote, enviar) também vira aviso; antes a central dizia
    "Nenhum aviso" ao lado de "Falhou". O texto passa pelo mesmo filtro do vigia (sem pasta remota, usuário e host)."""
    try:
        with db.session() as s:
            pipe = get_pipeline(s, uid)
            name, mode, profile_name = pipe.name, pipe.mode, pipe.profile_name
            project_uid = s.get(Project, pipe.project_id).uid
        title = f"{name}: problema no envio ao computador de cálculo" if mode == "remote" else f"{name}: o cálculo falhou"
        notify.add(settings, "failed", title, env.scrub_remote(text, _profile(settings, profile_name)),
                   project_uid=project_uid, pipeline_uid=uid, link=f"#/p/{project_uid}")
    except Exception:  # noqa: BLE001 - o aviso é um extra; a falha já está gravada na execução
        logging.getLogger("polycalc.pipeline").warning("aviso da falha de %s não gravado", uid, exc_info=True)


def _run_local(db, settings, uid, root, dirs, config, ctx) -> str:
    limits = sizing.load_local_config(settings.home)
    # Admissão (pedido 0830, item 3a): espera a vez se já há cálculo local rodando ou a máquina está quente.
    with admission.admitted(uid, cores=admission.requested_cores(config, EXEC_STAGES), max_local=limits.max_local,
                            max_temp_C=limits.max_temp_C, log=ctx.log) as adm:
        if adm.warnings:
            _warn_once(db, uid, adm.warnings)
        _set(db, uid, status="running")
        script = platform.local_script_name()
        ctx.log(f"Executando {script} localmente…")
        log = (root / "run.log").open("w")
        proc = subprocess.Popen(platform.script_command(root / script), cwd=root, stdout=log, stderr=subprocess.STDOUT,
                                env=env.tool_env(settings))
        total = sum(1 for _ in dirs) * sum(1 for s in EXEC_STAGES if config["stages"][s]["enabled"])
        ctx.set_total(total)
        while proc.poll() is None:
            time.sleep(2)
            status = read_stage_status(root, dirs, config)
            done = sum(1 for m in status.values() for sid, v in m.items()
                       if sid != "ff" and v in ("completed", "failed", "skipped"))
            _set(db, uid, stage_status=status)
            ctx.progress(done)
        log.close()
    stopped = package_signal(root, proc.returncode)
    if stopped:
        ctx.log(stopped)
    elif proc.returncode:
        ctx.log(f"{script} saiu com o código {proc.returncode}.")
    status = read_stage_status(root, dirs, config)
    _set(db, uid, stage_status=status, status="collecting")
    result = import_results(db, settings, uid, root, ctx, announce=False, job_ended=True)
    _note_package_signal(db, uid, result, stopped)
    if result["status"] != "completed" and (_has_failures(status) or result["no_result"]) \
            and _auto_retry(db, settings, uid, ctx=ctx):
        with db.session() as s:  # o reenvio rodou aqui mesmo e já avisou o fim
            return "completed" if get_pipeline(s, uid).status == "completed" else "completed_with_warnings"
    _finish(db, settings, uid, result)
    return {"completed": "completed", "failed": "failed"}.get(result["status"], "completed_with_warnings")


def _warn_once(db: Database, uid: str, lines: list[str]) -> None:
    """Avisos da admissão na execução, sem repetir os que já estão lá (o reenvio automático passa de novo aqui)."""
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        old = list(pipe.warnings or [])
        new = [f"{admission.PREFIX} {w}" for w in lines if f"{admission.PREFIX} {w}" not in old]
        if new:
            pipe.warnings = [*old, *new]


def _preflight_remote(settings, root, scheduler: str, profile: dict, conn, log) -> None:
    """Checagem de memória e de nó antes do envio: bloqueia (``PreflightError``) pedido acima do limite da RAM,
    input incoerente com o script de fila e quando nenhum nó está apto (down, excluído ou pequeno demais)."""
    config = sizing.load_local_config(settings.home)
    command = sizing.node_state_command(scheduler, profile.get("partition"))
    node_text = None
    if command:
        try:
            code, out, _err = conn.run(f"{inputs.SCHEDULER_ENV}{command}")
            node_text = out if code == 0 else None
        except Exception as exc:  # noqa: BLE001 - sem o estado dos nós, só a coerência local é checada
            log(f"Estado dos nós indisponível: {exc}")
    remote_parent = str(profile.get("remote_dir") or "").rstrip("/")
    free_text = None
    if remote_parent:
        try:
            code, out, _err = conn.run(scratch.free_space_command(remote_parent))
            free_text = out if code == 0 else None
        except Exception as exc:  # noqa: BLE001 - sem o df, o scratch estimado só vira aviso
            log(f"Espaço livre da pasta do pacote indisponível: {exc}")
    try:
        node_scratch = any(name == "POLYCALC_SCRATCH" for name, _ in inputs.parse_env_exports(profile.get("env_exports")))
    except ValueError:
        node_scratch = False
    report = sizing.check_package(root, scheduler, node_text=node_text, config=config, free_text=free_text,
                                  free_path=remote_parent or None, node_scratch=node_scratch)
    for line in report.lines():
        log(line)
    if not report.ok:
        raise sizing.PreflightError("Envio bloqueado pela checagem de memória/nó: " + " | ".join(report.errors),
                                       code="PREFLIGHT", detail=report.lines())


def nohup_command(q: str, profile: dict, *, gated: bool = False) -> str:
    """Linha que inicia o run.sh sem fila. Os programas e as variáveis do perfil (env_exports, ex.:
    POLYCALC_OMP_STACKSIZE) vão nela; env_exports entre aspas duplas, como no submit_slurm/pbs (pode citar $HOME).

    R6 (Venustas): o comando não voltava em 120 s e o cálculo ficava "Falhou" com o pacote enviado. Para o ssh
    devolver na hora, o run.sh sai com entrada, saída e erro redirecionados (o ssh espera quem segura o canal), e só
    ele vai para o fundo (antes, "cd && nohup … &" punha a lista inteira num subshell). Tudo dentro de ``sh -c``: o
    shell de login do usuário pode ser csh/tcsh, onde ``2>&1`` não existe."""
    exports = " ".join([*(f"{k}={shlex.quote(v)}" for k, v in (profile.get("binaries") or {}).items()),
                        *(f'{k}="{v}"' for k, v in inputs.parse_env_exports(profile.get("env_exports")))])
    # Portão de reprodutibilidade (pedido 0830, item 1): sem fila, o job 0 roda antes e o run.sh só começa se passar.
    script = f"{repro_gate.JOB0}/gate_then_run.sh" if gated else "run.sh"
    launch = f"cd {q} || exit 1; {exports}{' ' if exports else ''}nohup bash {script} > run.log 2>&1 < /dev/null & echo $!"
    return f"sh -c {shlex.quote(launch)}"


def _launch(conn, command: str, q: str, *, queued: bool, profile_name: str, log) -> tuple[int, str, str]:
    """Roda o comando que inicia o cálculo. Se ele não voltar a tempo, confere se o pacote começou antes de declarar
    falha (R6): sem fila, ``.polycalc_status`` já existe quando o run.sh começa; com fila, o job pode ter sido aceito."""
    try:
        return conn.run(command)
    except subprocess.TimeoutExpired as exc:
        logging.getLogger("polycalc.pipeline").warning("início do cálculo sem resposta: %s", exc)
        try:
            # "cat" sai com 0 (arquivo lido) ou 1 (sem arquivo: a máquina respondeu e o pacote não começou). Outro
            # código (ex.: 255 do ssh com a conexão caída) não é resposta da máquina (Censor, #51 r2).
            code, out, _err = conn.run(f"cat {q}/.polycalc_status 2>/dev/null", timeout=30)
            checked = code in (0, 1)
        except (subprocess.TimeoutExpired, OSError, env.RemoteError):
            code, out, checked = 1, "", False
        started = code == 0 and bool(out.strip())
        if started and not queued:
            log("O início não respondeu a tempo, mas o pacote já começou no computador de cálculo.")
            return 0, "", ""
        # R6 (Venustas, condições do #51): o pacote já foi copiado; nenhuma destas mensagens diz "não foi enviado", e
        # quando a conferência não respondeu a mensagem diz que não deu para confirmar (o cálculo pode estar rodando).
        if queued:
            raise env.RemoteError(
                f"Não consegui confirmar o início em {profile_name}: o pacote foi copiado, mas a fila não respondeu em "
                "2 minutos e o job pode ter sido aceito. Confira a fila (squeue ou qstat) antes de enviar de novo, "
                "para não rodar duas vezes.") from exc
        if not checked:
            raise env.RemoteError(
                f"Não consegui confirmar o início em {profile_name}: o pacote foi copiado, mas a máquina não respondeu "
                "em 2 minutos e o cálculo pode estar rodando. Confira antes de enviar de novo, para não rodar duas "
                "vezes.") from exc
        raise env.RemoteError(
            f"{profile_name} recebeu o pacote, mas o cálculo não começou em 2 minutos. Confira a conexão e envie "
            "de novo.") from exc


def _submit_remote(db, settings, uid, root, profile_name, ctx, conn=None) -> str:
    profile = env.get_profile(settings, profile_name)
    log = ctx.log if ctx else (lambda _msg: None)
    remote_parent = profile["remote_dir"].rstrip("/")
    remote_dir = f"{remote_parent}/{root.name}"
    log(f"Conectando a {profile['username']}@{profile['host']}…")
    # Rede: tempo esgotado, conexão recusada ou caída, nome que não resolve (socket do paramiko, na conexão por senha).
    # Outro OSError (ex.: arquivo da chave ausente) só é "fora do ar" se a mensagem for de rede (o "Unable to connect"
    # do paramiko é um OSError comum); senão passa como está.
    offline = (env.RemoteError, subprocess.TimeoutExpired, OSError)
    network = (subprocess.TimeoutExpired, TimeoutError, ConnectionError, socket.gaierror)

    def _offline(exc: BaseException) -> bool:
        return isinstance(exc, network) or env.is_offline(str(exc))

    try:
        conn = conn or env.connect(profile)
    except offline as exc:  # máquina desligada também na conexão por senha: mesma mensagem, sem host
        if _offline(exc):
            raise env.RemoteError(env.offline_message(cast(str, profile_name))) from exc
        raise
    scheduler = profile.get("scheduler") or "slurm"
    _preflight_remote(settings, root, scheduler, profile, conn, log)
    reference = repro_gate.plan(settings.home, profile)
    if reference is not None:
        repro_gate.write_job0(root, reference, scheduler, uid, profile)
        log("Portão de reprodutibilidade: primeiro lote neste perfil (ou programa/ambiente novo); o job 0 roda o "
            "cálculo de referência antes, e o lote só começa se ele passar.")
    try:
        conn.put_dir(root, remote_parent)
    except offline as exc:  # máquina sem resposta: mensagem clara, sem host
        if _offline(exc):
            raise env.RemoteError(env.offline_message(cast(str, profile_name))) from exc
        raise
    log(f"Pacote enviado para {remote_dir}")
    _set(db, uid, remote_dir=remote_dir)  # R6: o pacote já está lá; o diagnóstico sabe onde olhar mesmo se o início falhar
    q = shlex.quote(remote_dir)
    depends, gate_job = "", None
    if reference is not None:  # veredito de um envio anterior na mesma pasta não vale para este
        conn.run(f"rm -f {q}/{repro_gate.JOB0}/{repro_gate.VERDICT} {q}/{repro_gate.JOB0}/portao.txt")
    if reference is not None and scheduler in ("slurm", "pbs"):
        gate_job = _submit_job0(conn, q, scheduler, cast(str, profile_name))
        depends = repro_gate.dependency_args(scheduler, gate_job) + " "
        log(f"Job 0 (referência) na fila: {gate_job}; o lote depende dele.")
    if reference is not None:
        _merge_config(db, uid, repro_gate=repro_gate.gate_config(reference, profile, gate_job))
    if scheduler == "slurm":
        code, out, err = _launch(conn, f"{inputs.SCHEDULER_ENV}cd {q} && sbatch {depends}submit_slurm.sh", q,
                                 queued=True, profile_name=cast(str, profile_name), log=log)
        job_id = out.strip().split()[-1] if code == 0 and out.strip() else None
    elif scheduler == "pbs":
        code, out, err = _launch(conn, f"{inputs.SCHEDULER_ENV}cd {q} && qsub {depends}submit_pbs.sh", q, queued=True,
                                 profile_name=cast(str, profile_name), log=log)
        job_id = out.strip() if code == 0 else None
    else:
        code, out, err = _launch(conn, nohup_command(q, profile, gated=reference is not None), q, queued=False,
                                 profile_name=cast(str, profile_name), log=log)
        # PID lido; se o início só foi confirmado pelo status (sem PID), "iniciado" — a tela continua acompanhando.
        job_id = (out.strip() or "iniciado") if code == 0 else None
    # Venustas (#51 r3): o ssh caiu no próprio início (255); Censor (#53 r3): na conexão por senha (paramiko) o canal
    # fechado sem status de saída devolve -1. Nos dois casos o comando pode ter rodado.
    if code == 255 or code < 0:
        raise env.RemoteError(f"{UNCONFIRMED_START} em {profile_name}: o pacote foi copiado, mas a conexão caiu durante o "
                              "início e o cálculo pode estar rodando. Confira antes de enviar de novo, para não rodar "
                              "duas vezes.")
    if code != 0:
        raise env.RemoteError(f"Falha na submissão: {err.strip() or out.strip()}")
    _set(db, uid, status="submitted", remote_dir=remote_dir, remote_job_id=job_id)
    log(f"Submetido ({scheduler}): {job_id}")
    return "completed"


def _merge_config(db: Database, uid: str, **fields) -> None:
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        pipe.config = {**(pipe.config or {}), **fields}


def _submit_job0(conn, q: str, scheduler: str, profile_name: str) -> str:
    """Envia o job 0 do portão de reprodutibilidade e devolve o número dele na fila (o lote depende dele)."""
    sub = "sbatch submit_slurm.sh" if scheduler == "slurm" else "qsub submit_pbs.sh"
    code, out, err = conn.run(f"{inputs.SCHEDULER_ENV}cd {q}/{repro_gate.JOB0} && {sub}")
    words = out.strip().split()
    if code != 0 or not words:
        raise env.RemoteError(f"Falha ao enviar o job 0 (portão de reprodutibilidade) em {profile_name}: "
                              f"{(err.strip() or out.strip())[:300]}. O lote não foi enviado.")
    return words[-1]


def _check_repro_gate(db: Database, settings: Settings, uid: str, conn, profile: dict, profile_name: str,
                      remote_dir: str, config: dict) -> dict | None:
    """Portão de reprodutibilidade pendente: lê o veredito do job 0. Passou: registra o perfil e segue. Não passou
    (ou o job 0 saiu da fila sem veredito): tira o lote da fila e encerra o pipeline com o motivo. Devolve a resposta
    do andamento quando o pipeline acabou aqui; ``None`` para seguir com a consulta normal."""
    gate = config.get("repro_gate")
    if not isinstance(gate, dict) or gate.get("estado") != repro_gate.STATE_PENDING:
        return None
    verdict = repro_gate.read_verdict(conn, remote_dir)
    unreadable = verdict is not None and bool(verdict.get("ilegivel"))
    if (verdict is None or unreadable) and gate.get("job"):
        from . import watcher  # import tardio: o vigia usa este módulo

        state = watcher.scheduler_state(conn, profile, gate.get("job"))
        if watcher.is_failure(state):
            verdict = repro_gate.read_verdict(conn, remote_dir) or {  # pode ter gravado entre as duas leituras
                "passou": False, "motivos": ["o job 0 saiu da fila sem gravar o resultado da comparação"]}
        elif unreadable:
            # Lido no meio da escrita? Só é falha depois que o job 0 terminou; até lá, espera a próxima consulta.
            if not (state or "").startswith("COMPLETED"):
                return None
            verdict = repro_gate.read_verdict(conn, remote_dir)
    if verdict is None:
        return None
    if verdict["passou"]:
        entry = repro_gate.record_pass(settings.home, profile_name, gate, verdict, uid)
        _merge_config(db, uid, repro_gate={**gate, "estado": repro_gate.STATE_PASSED,
                                           "versao_programa": entry.get("versao_programa")})
        logging.getLogger("polycalc.pipeline").info("portão de reprodutibilidade de %s: passou", uid)
        return None
    reason = repro_gate.failure_text(verdict)
    _merge_config(db, uid, repro_gate={**gate, "estado": repro_gate.STATE_FAILED})
    with db.session() as s:
        job_id = get_pipeline(s, uid).remote_job_id
    cancel = repro_gate.cancel_command(profile.get("scheduler") or "slurm", job_id)
    if cancel:
        try:
            conn.run(cancel)
        except (env.RemoteError, subprocess.TimeoutExpired, OSError) as exc:  # o Slurm/PBS também tira o lote sozinho
            logging.getLogger("polycalc.pipeline").warning("lote %s não saiu da fila: %s", uid, exc)
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        pipe.status, pipe.errors, pipe.finished_at = "failed", [reason], utcnow()
    finalize(db, settings, uid, failure=reason)
    return {"overall": "failed", "status": "failed", "repro_gate": repro_gate.STATE_FAILED}


def _remote_status(conn, remote_dir: str, dirs: dict, config: dict) -> tuple[str, dict]:
    """Lê do cluster o status do pacote (``overall``) e o de cada etapa de cada oligômero."""
    q = shlex.quote(remote_dir)
    code, out, err = conn.run(
        f"cd {q} && cat .polycalc_status 2>/dev/null; for f in */*/.polycalc_status; do echo \"$f $(cat $f)\"; done")
    if code:
        raise env.RemoteError(err.strip() or "Não foi possível ler o status remoto.")
    lines = out.strip().splitlines()
    overall = lines[0].strip() if lines and "/" not in lines[0] else "pending"
    status = {m: dict(v) for m, v in read_stage_status(Path("/nonexistent"), dirs, config).items()}
    folder_to_stage = {v: k for k, v in inputs.STAGE_DIRS.items()}
    for line in lines:
        parts = line.split()
        if len(parts) == 2 and parts[0].count("/") == 2:
            mol, folder, _ = parts[0].split("/")
            if mol in status and folder in folder_to_stage:
                status[mol][folder_to_stage[folder]] = parts[1]
    return overall, status


ENDED = ("completed", inputs.PACKAGE_ABORTED)  # status da raiz de um pacote que não roda mais
_REFRESHING: set[str] = set()
_REFRESHING_LOCK = threading.Lock()


def refresh_remote(db: Database, settings: Settings, uid: str, conn=None) -> dict:
    """Consulta o cluster; quando o pacote termina, baixa e importa os resultados. ``conn``: conexão já aberta (vigia).

    Falha de conexão ou de leitura vira ``RemoteError`` em português, sem usuário, host nem IP (a tela mostra o texto;
    o original fica no log local).

    R7 (G1): com o vigia seguindo os envios sem fila, a janela aberta e o vigia podem consultar o mesmo envio ao mesmo
    tempo. Uma consulta por envio: a segunda volta na hora com ``busy`` (a primeira baixa e importa uma vez só)."""
    with _REFRESHING_LOCK:
        if uid in _REFRESHING:
            return {"busy": True}
        _REFRESHING.add(uid)
    try:
        return _refresh_remote_scrubbed(db, settings, uid, conn)
    finally:
        with _REFRESHING_LOCK:
            _REFRESHING.discard(uid)


def _refresh_remote_scrubbed(db: Database, settings: Settings, uid: str, conn=None) -> dict:
    try:
        return _refresh_remote(db, settings, uid, conn)
    except (env.RemoteError, subprocess.TimeoutExpired, OSError) as exc:
        with db.session() as s:
            name = get_pipeline(s, uid).profile_name or "o computador de cálculo"
        logging.getLogger("polycalc.pipeline").warning("consulta do andamento de %s falhou: %s", uid, exc)
        raise env.RemoteError(env.status_error_message(exc, name)) from exc
    except ValueError as exc:  # Venustas (#57 r2): perfil apagado virava "Erro 500"; a frase pronta diz o que fazer
        if not str(exc).startswith("Perfil de cluster"):
            raise
        with db.session() as s:
            name = get_pipeline(s, uid).profile_name or "o computador de cálculo"
        raise env.RemoteError(env.status_error_message(exc, name)) from exc


UNCONFIRMED_START = "Não consegui confirmar o início"  # começo das mensagens de _launch sem resposta (a tela usa o mesmo)


def _unconfirmed_send(pipe: PipelineRun) -> bool:
    """Envio cujo início ficou sem resposta: o pacote pode estar no computador de cálculo e o cálculo, rodando (R6).
    Censor (#53 r1): só as mensagens de início sem resposta (e a exceção crua das versões anteriores); uma recusa da
    fila é falha comum e não é "recuperada"."""
    return (pipe.mode == "remote" and pipe.status == "failed" and not pipe.remote_job_id and bool(pipe.package_dir)
            and any(str(e).startswith((UNCONFIRMED_START, "TimeoutExpired")) for e in pipe.errors or []))


def _queued_job_id(conn, profile: dict, uid: str) -> str | None:
    """Número do job na fila pelo nome que o submit_*.sh dá (Censor, #53 r1): sem ele, o vigia não vê o job morrer."""
    scheduler = profile.get("scheduler") or "slurm"
    if scheduler == "slurm":
        name = shlex.quote(f"polycalc-{uid}")
        commands = [f"{inputs.SCHEDULER_ENV}squeue -h -n {name} -o %i", f"{inputs.SCHEDULER_ENV}sacct -n -X --name {name} -o JobID"]
    elif scheduler == "pbs":
        commands = [f"{inputs.SCHEDULER_ENV}qselect -N {shlex.quote(f'pc-{uid[-8:]}')}"]
    else:
        return None
    for command in commands:
        code, out, _err = conn.run(command)
        ids = [w.strip() for w in out.split() if w.strip()] if code == 0 else []
        if ids:
            return ids[-1]  # o mais recente
    return None


def _send_answer(db: Database, uid: str, message: str, code: str, *, remote_dir: str | None) -> None:
    """Grava a resposta da máquina na execução (a tela relida mostra o motivo, não só um aviso de 12 s) e a devolve.
    Venustas (#53 r1): com ``remote_dir=None`` a execução vira "não começou"; mensagens que começam por
    UNCONFIRMED_START continuam "não confirmado"."""
    _set(db, uid, errors=[message], remote_dir=remote_dir)
    raise ServiceError(message, code=code)


def _recover_send(db: Database, uid: str, remote_dir: str, overall: str, profile: dict, profile_name: str,
                  job_id: str | None = None) -> None:
    """R6 (L-5, L-6): execução marcada "Falhou" no envio. Se o pacote está lá e começou, ela volta a ser acompanhada sem
    enviar de novo; se não está ou não começou, continua "Falhou" e a resposta da máquina fica gravada."""
    queued = (profile.get("scheduler") or "slurm") in ("slurm", "pbs")
    if overall == "missing":
        _send_answer(db, uid, f"O pacote não está em {profile_name}: este cálculo não começou. Para tentar de novo, "
                     "volte a Novo cálculo e clique em Calcular.", "NOT_SENT", remote_dir=None)
    if overall == "pending":
        if queued:
            _send_answer(db, uid, f"{UNCONFIRMED_START} em {profile_name}: o pacote está lá, mas o cálculo ainda não "
                         "começou. Se o job entrou na fila, ele começa sozinho: confira a fila (squeue ou qstat) antes "
                         "de enviar de novo e clique em Atualizar andamento mais tarde.", "NOT_STARTED",
                         remote_dir=remote_dir)
        _send_answer(db, uid, f"O pacote está em {profile_name}, mas o cálculo não começou. Para tentar de novo, volte a "
                     "Novo cálculo e clique em Calcular.", "NOT_STARTED", remote_dir=None)
    if queued and not job_id and overall not in ENDED:
        # Com fila e sem o número, o vigia não veria o job morrer (walltime, memória): fica "Falhou", com o motivo.
        _send_answer(db, uid, f"{UNCONFIRMED_START} em {profile_name}: o cálculo começou, mas não achei o job na fila "
                     "para acompanhar. Confira a fila (squeue ou qstat); quando ele terminar, clique em Atualizar "
                     "andamento de novo.", "JOB_NOT_FOUND", remote_dir=remote_dir)
    # Começou: volta a ser acompanhada. Sem fila (ou já concluído), "iniciado", como no início confirmado pelo status.
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        pipe.remote_dir, pipe.remote_job_id, pipe.errors, pipe.finished_at = remote_dir, job_id or "iniciado", [], None
    logging.getLogger("polycalc.pipeline").info("envio de %s recuperado: o pacote começou no computador de cálculo", uid)


def _refresh_remote(db: Database, settings: Settings, uid: str, conn=None) -> dict:
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        recovering = _unconfirmed_send(pipe)
        if pipe.mode != "remote" or not (pipe.remote_dir or recovering):
            raise ServiceError("Este pipeline não foi enviado a um computador de cálculo.")
        if pipe.status == "failed" and not pipe.remote_job_id and not recovering:
            # Falha definitiva antes de virar job (ex.: fila recusou): nada a acompanhar; não volta a "enviado".
            raise ServiceError("Este cálculo falhou antes de começar no computador de cálculo; não há o que acompanhar. "
                               "Para tentar de novo, volte a Novo cálculo e clique em Calcular.", code="NOT_STARTED")
        profile_name = cast(str, pipe.profile_name)
        profile = env.get_profile(settings, profile_name)
        dirs, config, root = dict(pipe.molecule_dirs), pipe.config, Path(cast(str, pipe.package_dir))
        # Versões anteriores só gravavam a pasta remota depois do início: ela é a pasta-base do perfil + a do pacote.
        remote_dir = pipe.remote_dir or f"{str(profile['remote_dir']).rstrip('/')}/{root.name}"
    if conn is not None:  # conexão de quem chamou (vigia): quem abriu fecha
        return _refresh_on(db, settings, uid, conn, profile, profile_name, recovering, remote_dir, dirs, config, root)
    conn = env.connect(profile)
    try:  # Custos (#57 r1): a janela consulta a cada 30 s; cada consulta fecha a conexão que abriu
        return _refresh_on(db, settings, uid, conn, profile, profile_name, recovering, remote_dir, dirs, config, root)
    finally:
        env.close(conn)


def _refresh_on(db: Database, settings: Settings, uid: str, conn, profile: dict, profile_name: str, recovering: bool,
                remote_dir: str, dirs: dict, config: dict, root: Path) -> dict:
    if recovering:
        code, _out, _err = conn.run(f"test -d {shlex.quote(remote_dir)}")
        if code not in (0, 1):  # Venustas (#53 r1): 255 do ssh caído não é "pasta ausente"
            raise ServiceError(f"{UNCONFIRMED_START} em {profile_name}: não consegui falar com a máquina para conferir. "
                               "Confira a conexão de rede (e a VPN, se ela for necessária) e clique em Atualizar "
                               "andamento de novo; não envie de novo antes de conferir.", code="CHECK_FAILED")
        overall = "missing" if code else _remote_status(conn, remote_dir, dirs, config)[0]
        job_id = _queued_job_id(conn, profile, uid) if overall in ("running", *ENDED) else None
        _recover_send(db, uid, remote_dir, overall, profile, profile_name, job_id)
    ended = _check_repro_gate(db, settings, uid, conn, profile, profile_name, remote_dir, config)
    if ended is not None:
        return ended
    overall, status = _remote_status(conn, remote_dir, dirs, config)
    _set(db, uid, stage_status=status, status="running" if overall == "running" else "submitted")
    if overall != "completed":
        from . import watcher  # import tardio: o vigia usa este módulo

        with db.session() as s:
            job_id = get_pipeline(s, uid).remote_job_id
        state = watcher.scheduler_state(conn, profile, job_id)
        if watcher.is_failure(state):
            # O job pode ter terminado bem entre as duas consultas: o status do pacote é quem decide.
            overall, status = _remote_status(conn, remote_dir, dirs, config)
            _set(db, uid, stage_status=status)
        if overall != "completed" and watcher.is_failure(state):  # saiu da fila sem terminar: falha, com o que já existe
            _set(db, uid, status="collecting")
            scheduler_state = state
            try:
                conn.get_results(remote_dir, root.parent, config.get("fetch", "summary"))
                _fetch_diagnosis(conn, remote_dir, root)
                import_results(db, settings, uid, root, announce=False)
            except Exception as exc:  # noqa: BLE001 - o motivo da falha é o que importa
                # Venustas (#47 r1): o erro cru traz o stderr do cd/tar com a pasta remota (/home/<usuário>/…). O aviso
                # diz só o que aconteceu; o original fica no log local.
                logging.getLogger("polycalc.pipeline").warning("coleta parcial de %s falhou: %s", uid, exc)
                state = f"{state} {PARTIAL_NOT_FETCHED}"
            what = ("não está mais na fila do computador de cálculo e o pacote não terminou" if cast(str, state).startswith("NOT_IN_QUEUE")
                    else f"saiu do computador de cálculo sem concluir: {state}")
            reason = f"O job {job_id} {what}."
            with db.session() as s:
                pipe = get_pipeline(s, uid)
                pipe.status, pipe.errors, pipe.finished_at = "failed", [reason], utcnow()
                pipe.config = {**pipe.config, "scheduler_state": scheduler_state}  # o diagnóstico usa (E17)
            if _auto_retry(db, settings, uid, conn=conn):
                return {"overall": "failed", "status": "submitted", "scheduler_state": state, "retried": True}
            finalize(db, settings, uid, failure=reason)
            return {"overall": "failed", "status": "failed", "scheduler_state": state}
    if overall in ENDED:  # "aborted": o run.sh foi interrompido por sinal e não roda mais; coleta o que terminou
        _set(db, uid, status="collecting")
        conn.get_results(remote_dir, root.parent, config.get("fetch", "summary"))
        if _has_failures(status) or any(v == "pending" for st in status.values() for sid, v in st.items() if sid != "ff"):
            _fetch_diagnosis(conn, remote_dir, root)
        result = import_results(db, settings, uid, root, announce=False, job_ended=True)
        _note_package_signal(db, uid, result, _stopped_text(None) if overall == inputs.PACKAGE_ABORTED else None)
        if result["status"] != "completed" and (_has_failures(status) or result["no_result"]) \
                and _auto_retry(db, settings, uid, conn=conn):
            return {"overall": overall, "imported": result["imported"], "status": "submitted", "retried": True}
        _finish(db, settings, uid, result)
        return {"overall": overall, "imported": result["imported"], "status": result["status"]}
    return {"overall": overall, "status": "running" if overall == "running" else "submitted"}


# --------------------------------------------------------------------------- #
# Diagnóstico e reenvio com correção (E17)
# --------------------------------------------------------------------------- #

def _has_failures(status: dict) -> bool:
    return any(v in ("failed", "running") for stages in status.values() for sid, v in stages.items() if sid != "ff")


def _fetch_diagnosis(conn, remote_dir: str, root: Path) -> None:
    """Logs de erro do cluster (pequenos). Falhar aqui não atrapalha a importação."""
    try:
        conn.get_results(remote_dir, root.parent, "diagnosis")
    except Exception:  # noqa: BLE001 - sem os logs, o diagnóstico só fica menos preciso
        pass


def _profile(settings: Settings, name: str | None) -> dict:
    try:
        return env.get_profile(settings, name) if name else {}
    except ValueError:
        return {}


def correction_text(record: dict) -> str:
    """O que um reenvio do histórico corrigiu, em palavras da tela: o título de cada regra (não o nome interno) e, na
    liberação à mão, a etapa e o motivo escrito (Venustas, #67)."""
    from . import diagnose as D

    release = record.get("release")
    if isinstance(release, dict):
        return (f"geometria liberada à mão ({release.get('mol_dir')} · {release.get('stage')}), "
                f"motivo: {str(release.get('reason') or '').strip()}")
    rules = record.get("rules") or []
    return "; ".join(D.RULES_BY_ID[r].title if r in D.RULES_BY_ID else str(r) for r in rules)


def diagnosis(db: Database, settings: Settings, uid: str) -> dict:
    """O que deu errado em cada etapa e o que a correção automática faria (nada é alterado)."""
    from . import diagnose as D

    with db.session() as s:
        pipe = get_pipeline(s, uid)
        config, profile_name = pipe.config, pipe.profile_name
        root, source = results_root(settings, pipe)
    found = D.diagnose(root, config, config.get("scheduler_state"))
    profile = _profile(settings, profile_name)
    plan = D.plan(config, found, profile)
    autos = sum(1 for c in config.get("corrections") or [] if c.get("auto"))
    from ..manuals import excerpts_for

    items = []
    for d in found:
        item = d.as_dict()
        if d.rule in ("freq_reject", "swap_reject") and d.mol_dir and d.stage in RELEASE_STAGES:
            item["releasable"] = _rejected_gate(root / d.mol_dir / inputs.STAGE_DIRS[d.stage]) is not None
            if item["releasable"]:  # o texto só aponta o formulário quando ele aparece
                item["fix"] = f"{item['fix']} {SWAP_RELEASE_HINT if d.rule == 'swap_reject' else RELEASE_HINT}"
        # Trechos dos manuais: as linhas de erro (em inglês, como nos manuais) pesam mais que o título.
        evidence = "\n".join(str(d.evidence).splitlines()[-8:])
        item["manual"] = excerpts_for(settings.home, d.stage, f"{evidence}\n{d.rule.replace('_', ' ')}",
                                      scheduler=(profile or {}).get("scheduler"))
        items.append(item)
    return {"diagnoses": items, "plan": plan.as_dict(), "source": source,
            "corrections": [{**c, "what": correction_text(c)} for c in config.get("corrections") or []],
            "auto_fix": config.get("auto_fix", True),
            "auto_left": max(0, D.MAX_AUTO_RETRIES - autos)}


def _clear_remote_status(conn, remote_dir: str, rerun: list[str], label: str) -> None:
    """No cluster, guarda a tentativa que falhou e apaga o status do pacote e o das etapas que rodam de novo."""
    from . import diagnose as D

    targets = " ".join(shlex.quote(f"{p}/.polycalc_status") for p in ["."] + list(rerun))
    code, _out, err = conn.run(f"cd {shlex.quote(remote_dir)} && {D.archive_command(rerun, label)} && rm -f {targets}")
    if code:
        raise env.RemoteError(f"Não consegui limpar o status remoto: {err.strip()}")


def retry_pipeline(db: Database, settings: Settings, uid: str, *, auto: bool = False, runner: Runner | None = None,
                   conn=None, ctx: JobContext | None = None) -> dict:
    """Aplica as correções automáticas, regrava as entradas das etapas que falharam e reenvia só essas etapas."""
    import copy

    from . import diagnose as D

    with db.session() as s:
        pipe = get_pipeline(s, uid)
        if pipe.status not in ("failed", "completed_with_warnings"):
            raise ServiceError("Só dá para corrigir um pipeline que terminou com falha.", code="NOT_FAILED")
        config, dirs, mode = copy.deepcopy(pipe.config), dict(pipe.molecule_dirs), pipe.mode
        (root, source), profile_name, project_id = results_root(settings, pipe), pipe.profile_name, pipe.project_id
    if not root.is_dir():
        raise ServiceError("O pacote deste pipeline não está neste computador.")
    profile = _profile(settings, profile_name)
    plan = D.plan(config, D.diagnose(root, config, config.get("scheduler_state")), profile)
    rerun = D.reset_failed_stages(root, dirs, plan.config, dry_run=True)
    if auto and not (rerun and D.should_auto_retry(config, plan)):
        return {"retried": False, "plan": plan.as_dict()}
    if not plan.fixed or not rerun:
        raise ServiceError("Nenhuma correção automática para estes erros; veja o diagnóstico."
                           + (f" {RETURNED_GONE}" if source == "gone" else ""), code="NO_FIX",
                           detail=[f"{d.title}: {d.fix}" for d in plan.manual])
    new = plan.config
    label = f"{datetime.now():%Y-%m-%d_%H%M}_t{len(config.get('corrections') or []) + 1}"
    if mode == "package":
        check_package_folder(root, package_members(dirs))
    D.archive_attempt(root, rerun, label)  # antes de apagar o status e regravar as entradas
    rerun = D.reset_failed_stages(root, dirs, new)
    folder_stage = {v: k for k, v in inputs.STAGE_DIRS.items()}
    writers = {"dft": ("dft.inp", inputs.orca_dft_input), "tddft": ("tddft.inp", inputs.orca_tddft_input),
               "md": ("md.inp", inputs.xtb_md_input)}
    for item in rerun:  # só as entradas das etapas que rodam de novo; as concluídas guardam o input que usaram
        mol, folder = item.split("/")
        sid = folder_stage[folder]
        if sid in writers:
            name, write = writers[sid]
            prm = new["stages"][sid]["params"]
            if sid in ("dft", "tddft"):  # o input depende do N (Freq em N pequeno, base e raízes da cadeia maior)
                n_file = root / mol / ".polycalc_n"
                n_val = int(n_file.read_text().strip()) if n_file.is_file() and n_file.read_text().strip().isdigit() else None
                orca_writer = inputs.orca_dft_input if sid == "dft" else inputs.orca_tddft_input
                atomic_write_text(root / mol / folder / name, orca_writer(prm, n_units=n_val))
            else:
                atomic_write_text(root / mol / folder / name, write(prm))
    new.pop("scheduler_state", None)
    record: dict[str, Any] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "auto": auto,
              "rules": sorted({d.rule for d in plan.fixed}), "manual": sorted({d.rule for d in plan.manual}),
              "changes": plan.changes, "rerun": rerun, "attempt": label}
    new["corrections"] = [*(new.get("corrections") or []), record]
    what = "; ".join(f"{c['stage'] or 'fila'}: {c['param']} {c['before']} → {c['after']}" for c in plan.changes) \
        or ("sem mudança de parâmetro (falha do nó)" if record["rules"] == ["node_failure"] else "sem mudança de parâmetro")
    _resend(db, settings, uid, root=root, dirs=dirs, mode=mode, new=new, record=record, profile=profile,
            profile_name=profile_name, project_id=project_id, runner=runner, conn=conn, ctx=ctx,
            title=f"reenviado com correção{' automática' if auto else ''}",
            body=f"{correction_text(record)}. {what}. "
                 + (f"Falta calcular {len(rerun)} etapa(s): baixe o pacote novo e rode `bash run.sh`"
                    if mode == "package" else f"Rodam de novo: {len(rerun)} etapa(s)")
                 + f"; a tentativa anterior fica em {D.ATTEMPTS_DIR}/{label}.")
    return {"retried": True, "record": record, "plan": plan.as_dict()}


def _resend(db: Database, settings: Settings, uid: str, *, root: Path, dirs: dict, mode: str, new: dict, record: dict,
            profile: dict, profile_name: str | None, project_id: int, runner: Runner | None, conn, ctx: JobContext | None,
            title: str, body: str) -> None:
    """Regrava o run.sh, avisa e reenvia só as etapas de ``record["rerun"]`` (já arquivadas e sem status)."""
    rerun, label = record["rerun"], record["attempt"]
    charges = {m: new["stages"]["xtb"]["params"]["charge"] for m in dirs}
    _write_run_script(root, uid, mode, record["at"], new, list(dirs), charges)
    # só o que é do pacote, não tudo o que está na pasta; antes de mudar o estado e avisar
    zip_path = package_zip(settings, uid, root, package_members(dirs)) if mode == "package" else None
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        pipe.config, pipe.errors, pipe.finished_at, pipe.status = new, [], None, "preparing"
        pipe.warnings = [w for w in pipe.warnings or [] if not str(w).startswith(PACKAGE_STOPPED)]  # era da tentativa anterior
        pipe.stage_status = read_stage_status(root, dirs, new)
        name, project_uid = pipe.name, s.get(Project, pipe.project_id).uid
    notify.add(settings, "retried", f"{name}: {title}", body,
               project_uid=project_uid, pipeline_uid=uid, link=f"#/p/{project_uid}")
    if mode == "package":
        _set(db, uid, zip_path=zip_path, status="ready")
    elif mode == "local":
        if ctx is not None:
            _run_local(db, settings, uid, root, dirs, new, ctx)
        elif runner is not None:
            def task(job_ctx, _payload):
                return _run_local(db, settings, uid, root, dirs, new, job_ctx)

            _set(db, uid, job_uid=runner.submit("pipeline", task, {"pipeline_uid": uid}, project_id))
        else:
            raise ServiceError("Execução local sem executor de tarefas.")
    else:
        conn = conn or env.connect(profile)
        with db.session() as s:
            remote_dir = get_pipeline(s, uid).remote_dir or f"{profile['remote_dir'].rstrip('/')}/{root.name}"
        _clear_remote_status(conn, remote_dir, rerun, label)
        scheduler = profile.get("scheduler") or "slurm"
        if scheduler in ("slurm", "pbs"):
            atomic_write_text(root / f"submit_{scheduler}.sh",
                              inputs.submit_script(scheduler, uid, {**profile, **(new.get("resubmit") or {})}))
        _submit_remote(db, settings, uid, root, profile_name, ctx, conn=conn)


def _read_status(folder: Path) -> str:
    f = folder / ".polycalc_status"
    return f.read_text().strip() if f.is_file() else ""


def _rejected_gate(folder: Path) -> dict | None:
    """Registro do portão de frequências de uma etapa que falhou por reprovação (o que a liberação à mão aceita).

    Vale também a troca de geometria recusada (``swap_guard``): o portão passou, mas a etapa parou na geometria
    anterior à espera da decisão; liberar é seguir com ela."""
    gate = folder / ".polycalc_freq_gate"
    if _read_status(folder) != "failed" or not gate.is_file():
        return None
    raw = dict(line.split("=", 1) for line in gate.read_text(errors="replace").splitlines() if "=" in line)
    verdict = raw.get("verdict", "").strip()
    return raw if verdict == "reject" or (verdict == "pass" and gates.rejected_swap(folder)) else None


def provisional_geometry(root: Path, mol_dir: str, sid: str, config: dict) -> str | None:
    """Por que o resultado da etapa é provisório: ela (ou a etapa de onde vem a geometria dela, subindo a cadeia) ficou
    na geometria anterior a uma troca recusada. None quando a cadeia não tem troca recusada."""
    try:
        deps = inputs.stage_dependencies(config)
    except (KeyError, TypeError):  # configuração antiga sem a origem da geometria: só a própria etapa
        deps = {}
    by_dir = {folder: stage for stage, folder in inputs.STAGE_DIRS.items()}
    seen: set[str] = set()
    cur: str | None = sid
    while cur is not None and cur in inputs.STAGE_DIRS and cur not in seen:
        seen.add(cur)
        why = gates.rejected_swap(root / mol_dir / inputs.STAGE_DIRS[cur])
        if why:
            return f"geometria anterior a uma troca recusada na etapa “{_stage_title(cur)}” ({why})"
        cur = by_dir.get(deps.get(cur, ""))
    return None


def _stage_title(sid: str) -> str:
    """Nome da etapa como na tela (o título do esquema), não o da pasta."""
    return next((str(s["title"]) for s in STAGES if s.get("id") == sid), sid)


RELEASE_STAGES = ("xtb", "dft")
RELEASE_REASON_MIN = 10
RELEASE_REASON_MAX = 500


RELEASE_HINT = ("Se o protocolo mantém esta geometria de propósito, use “Liberar esta geometria mesmo assim”, logo "
                "abaixo, e escreva o motivo.")
SWAP_RELEASE_HINT = ("Se o protocolo aceita seguir com a geometria anterior, use “Seguir com a geometria anterior mesmo "
                     "assim”, logo abaixo, e escreva o motivo.")


def _release_body(reason: str, mode: str, skipped: int, attempt: str) -> str:
    """Aviso da liberação: no modo pacote nada roda aqui; nos outros, só a etapa liberada reaproveita o cálculo."""
    from . import diagnose as D

    if mode == "package":
        then = "Falta calcular: baixe o pacote novo e rode `bash run.sh`; o que já foi calculado é aproveitado."
    else:
        then = "A etapa liberada aproveita o cálculo já feito" + (
            "; a etapa que tinha sido pulada vai rodar agora." if skipped == 1
            else f"; as {skipped} etapas que tinham sido puladas vão rodar agora." if skipped else ".")
    return f"Motivo: {reason.rstrip('.')}. {then} A tentativa anterior fica em {D.ATTEMPTS_DIR}/{attempt}."


def release_geometry(db: Database, settings: Settings, uid: str, *, mol_dir: str, stage: str, reason: str,
                     runner: Runner | None = None, conn=None, ctx: JobContext | None = None) -> dict:
    """Libera à mão a geometria que o portão de frequências reprovou, com motivo escrito, e segue o pipeline.

    Vale para um oligômero e uma etapa, e só para os modos imaginários que o portão reprovou (o run.sh confere os
    valores). Não há liberação por configuração. O motivo fica em ``.polycalc_freq_release``, no histórico de
    reenvios, nos metadados do cálculo, no manifesto e na exportação. Rodam de novo a etapa (reaproveitando a
    otimização e as frequências já feitas) e as que foram puladas por causa dela; no modo pacote, no próximo run.sh.
    O ``.polycalc_freq_release`` fica na pasta da etapa até a próxima liberação: a etapa liberada termina "completed" e o
    reenvio comum só refaz as que falharam, então ela não roda de novo com outros parâmetros."""
    import copy
    import re

    from . import diagnose as D

    text = re.sub(r"\s+", " ", re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(reason or ""))).strip()
    if len(text) < RELEASE_REASON_MIN:
        raise ServiceError(f"Escreva o motivo da liberação (pelo menos {RELEASE_REASON_MIN} caracteres).",
                           code="REASON_REQUIRED")
    if len(text) > RELEASE_REASON_MAX:
        raise ServiceError(f"O motivo passa de {RELEASE_REASON_MAX} caracteres.", code="REASON_TOO_LONG")
    if stage not in RELEASE_STAGES:
        raise ServiceError("Só a geometria das etapas xTB e DFT passa pelo portão de frequências.", code="BAD_STAGE")
    with db.session() as s:
        pipe = get_pipeline(s, uid)
        if pipe.status not in ("failed", "completed_with_warnings"):
            raise ServiceError("Só dá para liberar uma geometria de um pipeline que terminou com falha ou com avisos.",
                               code="NOT_FAILED")
        config, dirs, mode = copy.deepcopy(pipe.config), dict(pipe.molecule_dirs), pipe.mode
        (root, source), profile_name, project_id = results_root(settings, pipe), pipe.profile_name, pipe.project_id
    if mol_dir not in dirs:
        raise ServiceError("Oligômero desconhecido neste pipeline.", code="BAD_MOLECULE")
    if not root.is_dir():
        raise ServiceError("O pacote deste pipeline não está neste computador.")
    folder = root / mol_dir / inputs.STAGE_DIRS[stage]
    raw = _rejected_gate(folder)
    if raw is None:
        raise ServiceError("Esta etapa não tem uma geometria reprovada pelo portão de frequências."
                           + (f" {RETURNED_GONE}" if source == "gone" else ""), code="NOT_REJECTED")
    values = raw.get("imaginary_cm", "").strip()
    profile = _profile(settings, profile_name)
    stage_dir = f"{mol_dir}/{inputs.STAGE_DIRS[stage]}"
    rerun = [stage_dir] + [f"{mol_dir}/{inputs.STAGE_DIRS[sid]}" for sid in inputs.RUN_ORDER
                           if config["stages"][sid]["enabled"] and sid != stage
                           and _read_status(root / mol_dir / inputs.STAGE_DIRS[sid]) == "skipped"]
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    label = f"{datetime.now():%Y-%m-%d_%H%M}_t{len(config.get('corrections') or []) + 1}"
    if mode == "package":
        check_package_folder(root, package_members(dirs))
    D.archive_attempt(root, rerun, label)
    atomic_write_text(folder / gates.RELEASE_FILE, f"at={at}\nimaginary_cm={values}\nreason={text}\n")
    for item in rerun:
        (root / item / ".polycalc_status").unlink(missing_ok=True)
    (root / ".polycalc_status").unlink(missing_ok=True)
    config.pop("scheduler_state", None)
    record: dict[str, Any] = {"at": at, "auto": False, "rules": ["freq_release"], "manual": [], "changes": [],
                              "rerun": rerun, "attempt": label,
                              "release": {"mol_dir": mol_dir, "stage": stage, "imaginary_cm": values, "reason": text}}
    config["corrections"] = [*(config.get("corrections") or []), record]
    _resend(db, settings, uid, root=root, dirs=dirs, mode=mode, new=config, record=record, profile=profile,
            profile_name=profile_name, project_id=project_id, runner=runner, conn=conn, ctx=ctx,
            title=f"geometria liberada à mão ({mol_dir} · {stage})",
            body=_release_body(text, mode, len(rerun) - 1, label))
    return {"released": True, "record": record}


def _auto_retry(db: Database, settings: Settings, uid: str, conn=None, ctx: JobContext | None = None) -> bool:
    """Reenvio automático quando todas as falhas têm correção segura; nunca derruba quem chamou."""
    try:
        return retry_pipeline(db, settings, uid, auto=True, conn=conn, ctx=ctx)["retried"]
    except Exception as exc:  # noqa: BLE001 - sem reenvio, o pipeline fica como falha e o pesquisador decide
        if ctx:
            ctx.log(f"Correção automática não aplicada: {exc}")
        return False
