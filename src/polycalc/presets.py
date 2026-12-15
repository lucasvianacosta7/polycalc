"""Pacote de padrões do laboratório (seção 5.1).

O código (e o repositório git) traz só padrões neutros (``pipeline/schema.py``). Os padrões do laboratório —
valores, proveniência, funcionais recomendados e textos de ajuda — ficam num arquivo JSON privado que **nunca
entra no git**: o mantenedor o leva a cada computador (pen drive ou ``scp``) e ``polycalc presets install`` o copia para
``<home>/presets/presets.json`` (pasta 700) depois de validar a forma.

Ordem de carregamento (:func:`load`):

1. ``<home>/presets/presets.json`` (PC do lab).
2. ``POLYCALC_PRESETS_FILE`` (PC do mantenedor e testes) ou uma cópia local ``presets/presets.json`` no clone,
   que o ``.gitignore`` mantém fora do git.
3. Nenhum dos dois: padrões neutros.

Arquivo malformado → nada é aplicado e o motivo fica em :func:`status`.

O pacote só pode mudar ``default``, ``source``, ``help`` e ``options`` de parâmetros que já existem, a base
padrão, o grupo de funcionais recomendados e os critérios de comparação de padrões conformacionais
(``torsion_patterns``, lidos por :func:`torsion_patterns` sem aplicar nada). Etapa ou parâmetro desconhecido invalida o
pacote inteiro.

Opcional: ``spectral_flags`` (``{"s1_distance_limit_eV": <número ≥ 0>}``), o limite da distância entre cada máximo do
espectro alargado e o S₁ nas tabelas do estágio 7 (``services/estagio7.py``), lido por :func:`spectral_s1_limit` sem
aplicar nada. Sem ele, a distância sai e a bandeira fica vazia.

Opcional: ``experimental_target_scale`` (``{"escala_referencia": "<rótulo>", "ref_vs_vacuo_eV": <número < 0>}``), a
escala-alvo para comparar HOMO/LUMO experimentais absolutos (``services/experimental.py``). Sem ela, nada é convertido.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import threading
from copy import deepcopy
from pathlib import Path


FORMAT = "polycalc-presets/1"
FILENAME = "presets.json"
PARAM_FIELDS = {"default", "source", "help", "options"}
TOP_FIELDS = {"format", "name", "version", "description", "default_basis", "functionals", "params",
              "experimental_target_scale", "torsion_patterns", "spectral_flags"}
SCALE_FIELDS = {"escala_referencia", "ref_vs_vacuo_eV"}
# Comparação de padrões conformacionais (``chem.conformer_patterns``): padrões genéricos e faixas aceitas no pacote.
# threshold_deg: |Δφ| acima disso, a torção mudou; band_deg: φ a até isso de 0°/±180° (ou de 90°) não tem lado (ou
# quadrante), então +178° → -178° não conta como troca de sinal.
TORSION_PATTERNS_NEUTRAL = {"threshold_deg": 30.0, "band_deg": 5.0}
TORSION_PATTERNS_RANGE = {"threshold_deg": (0.0, 180.0, False), "band_deg": (0.0, 45.0, True)}  # (mín, máx, aceita mín)
# Bandeiras dos descritores do espectro alargado (``services.estagio7``): só o limite da distância ao S₁, sem padrão.
SPECTRAL_FLAGS_FIELDS = {"s1_distance_limit_eV"}
MAX_SIZE = 2 * 1024 * 1024
# Valor de opção vindo do pacote: as mesmas regras de um valor de diretiva do escalonador (revisão de segurança B4), sem
# espaço nem quebra de linha, para nunca chegar cru a um #SBATCH/#PBS ou a um .inp.
OPTION_VALUE = re.compile(r"^[A-Za-z0-9_.:@+/()-]{1,64}$")

_LOCK = threading.Lock()
_NEUTRAL: dict | None = None
_TARGET_SCALE: dict | None = None
_STATUS: dict = {"active": False, "origin": "neutral", "message": "Padrões neutros (nenhum pacote de padrões carregado)."}
log = logging.getLogger("polycalc")


class PresetsError(ValueError):
    """Pacote de padrões malformado ou incompatível com esta versão."""


def _schema():
    from .pipeline import schema

    return schema


def _neutral() -> dict:
    """Cópia dos padrões neutros, tirada na primeira chamada (antes de qualquer pacote ser aplicado)."""
    global _NEUTRAL
    if _NEUTRAL is None:
        s = _schema()
        _NEUTRAL = {"STAGES": deepcopy(s.STAGES), "DEFAULT_BASIS": s.DEFAULT_BASIS,
                    "DEFAULT_BASIS_SOURCE": s.DEFAULT_BASIS_SOURCE}
    return _NEUTRAL


def validate(doc: dict) -> None:
    """Confere a forma do pacote contra as etapas e parâmetros desta versão. Lança :class:`PresetsError`."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise PresetsError(f"Formato do pacote de padrões não reconhecido (esperado {FORMAT}).")
    unknown = set(doc) - TOP_FIELDS
    if unknown:
        raise PresetsError(f"Campos desconhecidos no pacote de padrões: {', '.join(sorted(unknown))}.")
    stages = {s["id"]: {p["key"]: p for p in s["params"]} for s in _neutral()["STAGES"]}
    params = doc.get("params", {})
    if not isinstance(params, dict):
        raise PresetsError("'params' deve ser um objeto.")
    for ref, fields in params.items():
        stage_id, _, key = ref.partition(".")
        if stage_id not in stages or key not in stages[stage_id]:
            raise PresetsError(f"Parâmetro desconhecido nesta versão: {ref}.")
        if not isinstance(fields, dict) or not fields or set(fields) - PARAM_FIELDS:
            raise PresetsError(f"{ref}: só são aceitos {', '.join(sorted(PARAM_FIELDS))}.")
        if "source" in fields and not (fields["source"] is None or isinstance(fields["source"], str)):
            raise PresetsError(f"{ref}: 'source' deve ser texto.")
        if "help" in fields and not isinstance(fields["help"], str):
            raise PresetsError(f"{ref}: 'help' deve ser texto.")
        if "options" in fields:
            opts = fields["options"]
            if not isinstance(opts, list) or not all(isinstance(o, dict) and "value" in o for o in opts):
                raise PresetsError(f"{ref}: 'options' deve ser uma lista de opções.")
            for o in opts:
                v = o["value"]
                if isinstance(v, bool) or isinstance(v, (int, float)):
                    continue
                if not isinstance(v, str) or not OPTION_VALUE.match(v):
                    raise PresetsError(f"{ref}: valor de opção não permitido: {str(v)[:40]!r}.")
    funcs = doc.get("functionals")
    if funcs is not None:
        known = {o["value"] for o in _schema()._functionals()}
        rec = funcs.get("recommended") if isinstance(funcs, dict) else None
        if not isinstance(rec, list) or not all(isinstance(v, str) and v in known for v in rec):
            raise PresetsError("'functionals.recommended' deve listar funcionais do catálogo.")
        if not isinstance(funcs.get("group"), str):
            raise PresetsError("'functionals.group' deve ser texto.")
    basis = doc.get("default_basis")
    if basis is not None and not (isinstance(basis, dict) and isinstance(basis.get("value"), str)):
        raise PresetsError("'default_basis' deve ter 'value' (texto) e 'source'.")
    if doc.get("experimental_target_scale") is not None:
        _target_scale(doc["experimental_target_scale"])
    if "torsion_patterns" in doc:
        _validate_torsion_patterns(doc["torsion_patterns"])
    if "spectral_flags" in doc:
        _validate_spectral_flags(doc["spectral_flags"])


def _validate_spectral_flags(sf: object) -> None:
    if not isinstance(sf, dict) or set(sf) - SPECTRAL_FLAGS_FIELDS:
        raise PresetsError(f"'spectral_flags' só aceita {', '.join(sorted(SPECTRAL_FLAGS_FIELDS))}.")
    for key, value in sf.items():
        try:   # inteiro do JSON grande demais para float: recusar, nunca derrubar
            number = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else math.nan
        except OverflowError:
            number = math.nan
        if not (math.isfinite(number) and number >= 0):
            raise PresetsError(f"'spectral_flags.{key}' deve ser um número em eV, zero ou maior.")


def _validate_torsion_patterns(tp: object) -> None:
    if not isinstance(tp, dict) or set(tp) - set(TORSION_PATTERNS_RANGE):
        raise PresetsError(f"'torsion_patterns' só aceita {', '.join(sorted(TORSION_PATTERNS_RANGE))}.")
    for key, value in tp.items():
        low, high, closed = TORSION_PATTERNS_RANGE[key]
        try:   # um inteiro do JSON grande demais para float lança OverflowError: recusar, nunca derrubar
            number = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else math.nan
        except OverflowError:
            number = math.nan
        ok = math.isfinite(number) and (low <= number if closed else low < number) and number <= high
        if not ok:
            raise PresetsError(f"'torsion_patterns.{key}' deve ser um número entre {low:g} e {high:g} graus"
                               f"{'' if closed else f' (maior que {low:g})'}.")


def _target_scale(raw) -> dict:
    """Confere a escala-alvo do pacote e devolve ``{"label", "ref_eV"}`` (a forma de ``services/experimental``)."""
    from .services.experimental import scale_label, valid_ref

    if not isinstance(raw, dict) or set(raw) != SCALE_FIELDS:
        raise PresetsError("'experimental_target_scale' deve ter só 'escala_referencia' e 'ref_vs_vacuo_eV'.")
    label, ref = raw["escala_referencia"], raw["ref_vs_vacuo_eV"]
    if not isinstance(label, str) or not scale_label(label) or scale_label(label) != label.strip():
        raise PresetsError("'experimental_target_scale.escala_referencia' deve ser um texto curto (até 60 caracteres).")
    try:  # True/False viram 1/0 (nunca negativos); inteiro enorme estoura o float
        number = float(ref) if isinstance(ref, (int, float)) else None
    except OverflowError:
        number = None
    ref_eV = valid_ref(number)
    if ref_eV is None:
        raise PresetsError("'experimental_target_scale.ref_vs_vacuo_eV' deve ser um número negativo em eV, acima de −1000 (nível contra o vácuo).")
    return {"label": label.strip(), "ref_eV": ref_eV}


def target_scale() -> dict | None:
    """Escala-alvo do pacote ativo (``{"label", "ref_eV"}``) ou ``None``: sem ela, nenhum valor é convertido."""
    return dict(_TARGET_SCALE) if _TARGET_SCALE else None


def apply(doc: dict) -> None:
    """Aplica o pacote sobre os padrões neutros, no lugar (quem importou ``STAGES`` vê a mudança)."""
    validate(doc)
    s = _schema()
    with _LOCK:
        neutral = _neutral()
        stages = deepcopy(neutral["STAGES"])
        funcs = doc.get("functionals")
        functionals = s._functionals(funcs["recommended"], funcs["group"]) if funcs else s._functionals()
        for stage in stages:
            for prm in stage["params"]:
                if prm.get("options") is not None and prm["key"] == "functional":
                    prm["options"] = deepcopy(functionals)
                fields = doc.get("params", {}).get(f"{stage['id']}.{prm['key']}")
                if fields:
                    prm.update(deepcopy(fields))
        _install(s, stages, functionals, doc.get("default_basis"))
        global _TARGET_SCALE
        raw = doc.get("experimental_target_scale")
        _TARGET_SCALE = _target_scale(raw) if raw is not None else None


def reset() -> None:
    """Volta aos padrões neutros."""
    s = _schema()
    global _STATUS, _TARGET_SCALE
    with _LOCK:
        _TARGET_SCALE = None
        neutral = _neutral()
        _install(s, deepcopy(neutral["STAGES"]), s._functionals(),
                 {"value": neutral["DEFAULT_BASIS"], "source": neutral["DEFAULT_BASIS_SOURCE"]})
        _STATUS = {"active": False, "origin": "neutral", "message": "Padrões neutros (nenhum pacote de padrões carregado)."}


def _install(s, stages: list, functionals: list, basis: dict | None) -> None:
    s.STAGES[:] = stages
    s.STAGES_BY_ID.clear()
    s.STAGES_BY_ID.update({st["id"]: st for st in s.STAGES})
    s.FUNCTIONALS[:] = functionals
    if basis is not None:
        s.DEFAULT_BASIS = basis.get("value")
        s.DEFAULT_BASIS_SOURCE = basis.get("source")
    else:
        s.DEFAULT_BASIS = _neutral()["DEFAULT_BASIS"]
        s.DEFAULT_BASIS_SOURCE = _neutral()["DEFAULT_BASIS_SOURCE"]


def _read(path: Path) -> tuple[bytes, dict]:
    return _parse(path.read_bytes())


def _parse(data: bytes) -> tuple[bytes, dict]:
    if len(data) > MAX_SIZE:
        raise PresetsError("Pacote de padrões grande demais.")
    try:
        return data, json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PresetsError("Pacote de padrões não é um JSON válido.") from exc


def _activate(path: Path, origin: str, data: bytes, doc: dict) -> dict:
    global _STATUS
    apply(doc)
    _STATUS = {"active": True, "origin": origin, "name": doc.get("name"), "version": doc.get("version"),
               "sha256": hashlib.sha256(data).hexdigest(), "path": str(path),
               "message": f"Padrões '{doc.get('name')}' {doc.get('version')} ativos."}
    return _STATUS


def _fail(path: Path, reason: str) -> dict:
    global _STATUS
    reset()
    _STATUS = {"active": False, "origin": "neutral", "path": str(path),
               "message": f"Pacote de padrões recusado: {reason} Usando padrões neutros."}
    log.warning("pacote de padrões recusado (%s): %s", path, reason)
    return _STATUS


def _active_file(home: Path, repo_root: Path | None) -> tuple[Path, str] | None:
    """O arquivo que vale, na ordem do módulo, e a origem (``home`` ou ``repo``); ``None`` sem pacote."""
    installed = Path(home) / "presets" / FILENAME
    if installed.exists():
        return installed, "home"
    env_file = os.environ.get("POLYCALC_PRESETS_FILE")
    candidates = [Path(env_file)] if env_file else []
    if repo_root is not None:  # cópia local no clone de desenvolvimento (ignorada pelo git)
        candidates.append(Path(repo_root) / "presets" / FILENAME)
    for dev in candidates:
        if dev.is_file():
            return dev, "repo"
    return None


def load(home: Path, *, repo_root: Path | None = None) -> dict:
    """Carrega o pacote conforme a ordem do módulo e devolve o estado. Nunca impede o PolyCalc de abrir."""
    found = _active_file(home, repo_root)
    if found is None:
        reset()
        return status()
    path, origin = found
    try:
        data, doc = _read(path)
        return _activate(path, origin, data, doc)
    except (PresetsError, OSError) as exc:
        return _fail(path, str(exc))


def torsion_patterns(home: Path, *, repo_root: Path | None = None) -> tuple[dict[str, float], str, str | None]:
    """Limiar e faixa plana da comparação de padrões conformacionais: os do pacote que vale (sem aplicar nada nem criar
    pastas) por cima dos genéricos. Devolve ``(valores, origem, nota)``: origem ``pacote`` ou ``generico``; nota só
    quando o pacote foi recusado (aí valem os genéricos)."""
    values = dict(TORSION_PATTERNS_NEUTRAL)
    found = _active_file(home, repo_root)
    if found is None:
        return values, "generico", None
    try:
        _, doc = _read(found[0])
        validate(doc)
    except (PresetsError, OSError) as exc:
        return values, "generico", f"Pacote de padrões recusado: {exc} Usando os critérios genéricos de comparação."
    given = doc.get("torsion_patterns") or {}
    values.update({k: float(v) for k, v in given.items()})
    return values, ("pacote" if given else "generico"), None


def spectral_s1_limit(home: Path, *, repo_root: Path | None = None) -> tuple[float | None, str, str | None]:
    """Limite da distância ao S₁ das bandeiras do espectro alargado: o do pacote que vale (sem aplicar nada nem criar
    pastas) ou nenhum. Devolve ``(limite, origem, nota)``: origem ``pacote`` ou ``nenhum``; nota só quando o pacote foi
    recusado (aí não há limite: a distância sai e a bandeira fica vazia)."""
    found = _active_file(home, repo_root)
    if found is None:
        return None, "nenhum", None
    try:
        _, doc = _read(found[0])
        validate(doc)
    except (PresetsError, OSError) as exc:
        return None, "nenhum", f"Pacote de padrões recusado: {exc} Sem limite de distância ao S₁."
    value = (doc.get("spectral_flags") or {}).get("s1_distance_limit_eV")
    return (None, "nenhum", None) if value is None else (float(value), "pacote", None)


def install(src: Path, home: Path) -> dict:
    """Copia o pacote de padrões para ``<home>/presets/`` (700/600) depois de validar a forma. Lê a origem uma vez
    e grava exatamente esses bytes (pen drive). Não aplica sozinho: vale na próxima abertura."""
    data, doc = _read(Path(src))
    validate(doc)
    dest = Path(home) / "presets"
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(dest, 0o700)
    tmp = dest / (FILENAME + ".tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o600)
    tmp.replace(dest / FILENAME)
    return {"name": doc.get("name"), "version": doc.get("version"), "sha256": hashlib.sha256(data).hexdigest()}


def status() -> dict:
    return dict(_STATUS)
