"""Portão de reprodutibilidade antes do primeiro lote numa máquina ou versão de programa novas (pedido 0830, item 1).

Antes do primeiro lote num perfil de computador de cálculo (ou depois de mudar o ORCA, os módulos ou as variáveis do
perfil), o PolyCalc envia junto do pacote um **job 0**: roda um cálculo de referência pequeno e compara a saída com o
resultado conhecido (energia, geometria por RMSD e frequências), com tolerâncias configuráveis. O lote depende do
job 0 no escalonador (``afterok``): só começa se a comparação passar. Sem fila, o ``run.sh`` só roda depois do job 0
ter passado.

A referência é do laboratório e fica fora do git, na pasta de dados do PolyCalc (``$POLYCALC_HOME``)::

    referencia_reprodutibilidade/
        referencia.json   # resultado conhecido e tolerâncias (veja ``polycalc portao referencia``)
        ref.inp           # entrada do ORCA, com as coordenadas dentro do arquivo

Sem essa pasta o portão fica desligado e nada muda no envio. Cada combinação de perfil e referência que já passou
fica registrada em ``portao_reprodutibilidade.json`` (na mesma pasta de dados): o lote seguinte nesse perfil não roda
o job 0 de novo. A chave do perfil é um hash do que muda o programa que roda (endereço, escalonador, caminhos dos
programas, módulos e variáveis); o registro não guarda nem o endereço nem o usuário.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shlex
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..files import atomic_write_text
from ..services.errors import ServiceError
from . import inputs
from . import repro_compare as RC

REF_DIR = "referencia_reprodutibilidade"
REF_FILE = "referencia.json"
REGISTRY = "portao_reprodutibilidade.json"
JOB0 = "job0"
VERDICT = "portao.json"
MAX_INPUT_BYTES = 1024 * 1024
MAX_EXPECTED_BYTES = 5 * 1024 * 1024
MAX_VERDICT_BYTES = 1024 * 1024
TOLERANCE_LIMITS = {"energia_Eh": (1e-10, 1e-2), "rmsd_A": (1e-6, 1.0), "frequencia_cm1": (1e-3, 100.0)}
_INPUT_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}\.inp$")
# A entrada vai sozinha para o job 0: nada que leia outro arquivo (geometria, orbitais, base externa).
_EXTERNAL = re.compile(r"(?im)^\s*\*\s*(xyzfile|gzmtfile|pdbfile)\b|%moinp|%pointcharges|GTOName|InHessName")
_SLURM_JOB = re.compile(r"^\d+$")
_PBS_JOB = re.compile(r"^[A-Za-z0-9_.\-\[\]]{1,128}$")
_LOCK = threading.Lock()

STATE_PENDING, STATE_PASSED, STATE_FAILED = "pendente", "passou", "não passou"


@dataclass(frozen=True)
class Reference:
    folder: Path
    input_name: str
    input_text: str
    expected: dict
    sha256: str

    @property
    def tolerances(self) -> dict[str, float]:
        return RC.tolerances(self.expected)


def coverage(expected: dict) -> tuple[list[str], list[str]]:
    """O que o portão confere e o que fica de fora, para o relatório (pedido: "diz o que cobre e o que não cobre")."""
    where = "no nível de teoria da entrada de referência, com o ORCA e o ambiente deste perfil"
    covers = [f"energia do estado fundamental {where}"]
    leaves = ["estados excitados (TD-DFT, sTDA): o job 0 não roda nenhum"]
    if expected.get("geometria"):
        covers.append("geometria final (RMSD depois do alinhamento)")
    else:
        leaves.append("geometria: a referência não traz geometria")
    if expected.get("frequencias_cm1"):
        covers.append("frequências harmônicas")
    else:
        leaves.append("frequências: a referência não traz frequências")
    leaves += [
        "xtb, CREST, sTDA e DFTB+",
        "outros funcionais, bases, solventes e tamanhos de molécula",
        "diferenças entre nós da mesma fila (o job 0 roda num nó só)",
        "ORCA trocado no mesmo caminho sem mudar o perfil (use 'polycalc portao esquecer')",
    ]
    return covers, leaves


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check_tolerances(given: Any) -> dict[str, float]:
    if given is None:
        return {}
    if not isinstance(given, dict):
        raise ServiceError("Referência do portão: 'tolerancias' precisa ser um objeto.")
    out: dict[str, float] = {}
    for key, value in given.items():
        if key not in TOLERANCE_LIMITS:
            raise ServiceError(f"Referência do portão: tolerância desconhecida '{str(key)[:40]}' "
                               f"(use {', '.join(TOLERANCE_LIMITS)}).")
        low, high = TOLERANCE_LIMITS[key]
        if not _finite(value) or not low <= float(value) <= high:
            raise ServiceError(f"Referência do portão: {key} precisa ser um número entre {low:g} e {high:g}.")
        out[key] = float(value)
    return out


def _check_expected(data: Any) -> dict:
    if not isinstance(data, dict):
        raise ServiceError("Referência do portão: referencia.json precisa ser um objeto.")
    if not _finite(data.get("energia_Eh")):
        raise ServiceError("Referência do portão: falta 'energia_Eh' (número).")
    geo = data.get("geometria")
    if geo is not None:
        ok = isinstance(geo, list) and geo and all(
            isinstance(r, list) and len(r) == 4 and isinstance(r[0], str) and r[0].isalpha() and len(r[0]) <= 3
            and all(_finite(x) for x in r[1:]) for r in geo)
        if not ok:
            raise ServiceError("Referência do portão: 'geometria' precisa ser uma lista de [elemento, x, y, z] em Å.")
    freqs = data.get("frequencias_cm1")
    if freqs is not None and not (isinstance(freqs, list) and freqs and all(_finite(v) for v in freqs)):
        raise ServiceError("Referência do portão: 'frequencias_cm1' precisa ser uma lista de números.")
    _check_tolerances(data.get("tolerancias"))
    return data


def _check_input(name: Any, folder: Path) -> tuple[str, str]:
    if not isinstance(name, str) or not _INPUT_NAME.match(name):
        raise ServiceError("Referência do portão: 'entrada' precisa ser só o nome de um arquivo .inp da mesma pasta.")
    path = folder / name
    if path.is_symlink() or not path.is_file():
        raise ServiceError(f"Referência do portão: a entrada {name} não está na pasta da referência "
                           "(atalhos não valem).")
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise ServiceError(f"Referência do portão: a entrada {name} passa de 1 MB.")
    text = path.read_text(encoding="utf-8", errors="replace")
    if _EXTERNAL.search(text):
        raise ServiceError("Referência do portão: a entrada lê outro arquivo (xyzfile, %moinp, Hessiana, "
                           "cargas pontuais ou base externa). "
                           "Ponha as coordenadas e a base dentro do .inp: ele vai sozinho para o job 0.")
    if not re.search(r"(?m)^\s*\*\s*xyz\b", text, re.IGNORECASE):
        raise ServiceError("Referência do portão: a entrada não traz as coordenadas ('* xyz carga multiplicidade').")
    return name, text


def load_reference(home: Path) -> Reference | None:
    """A referência instalada, conferida; ``None`` quando não há referência (portão desligado)."""
    folder = Path(home) / REF_DIR
    meta = folder / REF_FILE
    if not folder.exists() and not meta.exists():
        return None
    if folder.is_symlink() or meta.is_symlink() or not meta.is_file():
        raise ServiceError(f"Referência do portão incompleta: falta {REF_FILE} em {REF_DIR} (atalhos não valem). "
                           "Crie com 'polycalc portao referencia' ou apague a pasta para desligar o portão.")
    if meta.stat().st_size > MAX_EXPECTED_BYTES:
        raise ServiceError(f"Referência do portão: {REF_FILE} passa de 5 MB.")
    raw = meta.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ServiceError(f"Referência do portão: {REF_FILE} não é JSON válido.") from exc
    expected = _check_expected(data)
    name, text = _check_input(expected.get("entrada"), folder)
    sha = hashlib.sha256(raw + b"\0" + text.encode("utf-8")).hexdigest()
    return Reference(folder=folder, input_name=name, input_text=text, expected=expected, sha256=sha)


def make_reference(home: Path, input_path: Path, output_path: Path, tolerances: dict[str, float] | None = None,
                   *, replace: bool = False, description: str | None = None) -> Reference:
    """Cria a referência a partir de um cálculo de referência que o laboratório já conferiu (entrada + saída do ORCA)."""
    folder = Path(home) / REF_DIR
    staging = folder.with_name(REF_DIR + ".novo")
    for p in (folder, staging):
        # Um atalho aqui apontaria para uma pasta de fora (ex.: a referência comum do laboratório): nada é apagado.
        if p.is_symlink() or (p.exists() and not p.is_dir()):
            raise ServiceError(f"{p.name} em POLYCALC_HOME é um atalho (symlink) ou não é uma pasta; nada foi apagado. "
                               "Use uma pasta comum (copie a referência para dentro dela).")
    if folder.exists() and not replace:
        raise ServiceError("Já existe uma referência do portão; use --substituir para trocar "
                           "(o registro de perfis aprovados passa a valer só para a nova).")
    input_path, output_path = Path(input_path), Path(output_path)
    for p in (input_path, output_path):
        if p.is_symlink() or not p.is_file():
            raise ServiceError(f"{p.name}: arquivo não encontrado (atalhos não valem).")
    if output_path.stat().st_size > RC.MAX_OUTPUT_BYTES:
        raise ServiceError(f"{output_path.name}: saída grande demais para um cálculo de referência.")
    observed = RC.parse_orca(output_path.read_text(encoding="utf-8", errors="replace"))
    if not observed["terminou_normalmente"] or observed["energia_Eh"] is None:
        raise ServiceError(f"{output_path.name}: a saída não terminou normalmente ou não traz a energia final.")
    name = input_path.name if _INPUT_NAME.match(input_path.name) else "ref.inp"
    data: dict[str, Any] = {
        "formato": RC.FORMAT,
        "programa": "ORCA",
        "entrada": name,
        "versao_referencia": observed["versao"],
        "energia_Eh": observed["energia_Eh"],
        "geometria": observed["geometria"],
        "frequencias_cm1": observed["frequencias_cm1"],
        "tolerancias": {**RC.DEFAULT_TOLERANCES, **_check_tolerances(tolerances or {})},
    }
    if description:
        data["descricao"] = description[:200]
    data = {k: v for k, v in data.items() if v is not None}
    text = input_path.read_text(encoding="utf-8", errors="replace")
    if staging.exists():
        _remove_tree(staging)
    staging.mkdir(parents=True)
    (staging / name).write_text(text, encoding="utf-8")
    (staging / REF_FILE).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    _check_input(name, staging)  # a entrada precisa servir sozinha antes de trocar a referência
    if folder.exists():
        _remove_tree(folder)
    staging.rename(folder)
    ref = load_reference(home)
    assert ref is not None
    return ref


def _remove_tree(folder: Path) -> None:
    """Apaga a pasta e o que há dentro, sem seguir atalhos: um atalho é removido, o destino dele fica."""
    if folder.is_symlink():
        raise ServiceError(f"{folder.name} é um atalho (symlink); nada foi apagado.")
    for child in folder.iterdir():
        if child.is_dir() and not child.is_symlink():
            _remove_tree(child)
        else:
            child.unlink()
    folder.rmdir()


# --------------------------------------------------------------------------- #
# Registro dos perfis que já passaram
# --------------------------------------------------------------------------- #

def machine_key(profile: dict) -> str:
    """Hash do que define o programa que roda num perfil. Mudou o ORCA, um módulo ou uma variável: chave nova."""
    fields = {k: profile.get(k) for k in ("host", "port", "username", "scheduler", "partition", "binaries", "modules",
                                          "env_exports")}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]


def _registry_path(home: Path) -> Path:
    return Path(home) / REGISTRY


def load_registry(home: Path) -> list[dict]:
    path = _registry_path(home)
    if not path.is_file() or path.is_symlink():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = data.get("aprovados") if isinstance(data, dict) else None
    return [e for e in entries or [] if isinstance(e, dict)]


def _save_registry(home: Path, entries: list[dict]) -> None:
    atomic_write_text(_registry_path(home), json.dumps({"formato": 1, "aprovados": entries}, indent=2,
                                                       ensure_ascii=False))


def cleared(home: Path, profile: dict, ref: Reference) -> dict | None:
    key = machine_key(profile)
    return next((e for e in load_registry(home) if e.get("chave") == key and e.get("referencia") == ref.sha256), None)


def record_pass(home: Path, profile_name: str, gate: dict, verdict: dict, uid: str) -> dict:
    entry = {"perfil": profile_name, "chave": gate["chave"], "referencia": gate["referencia"],
             "versao_programa": verdict.get("versao_programa"), "pipeline": uid,
             "quando": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with _LOCK:
        entries = [e for e in load_registry(home)
                   if not (e.get("chave") == entry["chave"] and e.get("referencia") == entry["referencia"])]
        _save_registry(home, [*entries, entry])
    return entry


def forget(home: Path, profile_name: str | None = None) -> int:
    """Tira do registro um perfil (ou todos): o próximo lote nele roda o job 0 de novo."""
    with _LOCK:
        entries = load_registry(home)
        keep = [e for e in entries if profile_name is not None and e.get("perfil") != profile_name]
        _save_registry(home, keep)
    return len(entries) - len(keep)


def plan(home: Path, profile: dict) -> Reference | None:
    """Referência a rodar antes deste lote; ``None`` sem referência ou com o perfil já aprovado para ela."""
    ref = load_reference(home)
    if ref is None or cleared(home, profile, ref):
        return None
    return ref


# --------------------------------------------------------------------------- #
# Job 0 no pacote
# --------------------------------------------------------------------------- #

RUN_REF = """#!/bin/bash
# Job 0 do PolyCalc: cálculo de referência e comparação com o resultado conhecido (portão de reprodutibilidade).
# Sai com 0 só se a comparação passar; o lote depende disto no escalonador.
case "$0" in */*) cd "${{0%/*}}" || exit 1 ;; esac
rm -f portao.json portao.txt portao.json.tmp portao.txt.tmp
"${{ORCA:-orca}}" {inp} > ref.out 2> ref.err
if command -v python3 >/dev/null 2>&1; then
  python3 comparar.py ref.out esperado.json portao.json
  rc=$?
else
  rc=1
fi
if [ ! -s portao.json ]; then
  echo '{{"formato": 1, "passou": false, "motivos": ["a comparação não rodou: python3 ausente ou com erro neste computador"]}}' > portao.json.tmp \
    && mv -f portao.json.tmp portao.json
  rc=1
fi
exit $rc
"""

GATE_THEN_RUN = """#!/bin/bash
# Sem fila: o run.sh só começa depois de o job 0 passar.
case "$0" in */*) cd "${0%/*}" || exit 1 ;; esac
bash run_ref.sh > run_ref.log 2>&1 || exit 3
cd .. && exec bash run.sh
"""


def job0_name(scheduler: str, uid: str) -> str:
    """Nome do job 0 na fila: diferente do nome do lote, para a recuperação por nome (_queued_job_id) não confundir."""
    return f"polycalc0-{uid}" if scheduler == "slurm" else f"p0-{uid[-8:]}"


def write_job0(root: Path, ref: Reference, scheduler: str, uid: str, profile: dict) -> Path:
    folder = Path(root) / JOB0
    folder.mkdir(exist_ok=True)
    covers, leaves = coverage(ref.expected)
    expected = {**ref.expected, "tolerancias": ref.tolerances, "cobre": covers, "nao_cobre": leaves}
    atomic_write_text(folder / ref.input_name, ref.input_text)
    atomic_write_text(folder / "esperado.json", json.dumps(expected, indent=2, ensure_ascii=False))
    atomic_write_text(folder / "comparar.py", Path(RC.__file__).read_text(encoding="utf-8"))
    atomic_write_text(folder / "run_ref.sh", RUN_REF.format(inp=shlex.quote(ref.input_name)))
    if scheduler in ("slurm", "pbs"):
        atomic_write_text(folder / f"submit_{scheduler}.sh",
                          inputs.submit_script(scheduler, uid, profile, entry="run_ref.sh",
                                               job_name=job0_name(scheduler, uid)))
    else:
        atomic_write_text(folder / "gate_then_run.sh", GATE_THEN_RUN)
    tol = ref.tolerances
    atomic_write_text(folder / "LEIA-ME.txt", "\n".join([
        "Job 0 do PolyCalc: portão de reprodutibilidade antes do primeiro lote neste perfil.",
        "",
        "Roda o cálculo de referência e compara com o resultado conhecido; o lote só começa se passar.",
        f"Tolerâncias: energia {tol['energia_Eh']:g} Eh; RMSD {tol['rmsd_A']:g} Å; frequências "
        f"{tol['frequencia_cm1']:g} cm⁻¹.",
        "Cobre: " + "; ".join(covers) + ".",
        "Não cobre: " + "; ".join(leaves) + ".",
        "Resultado: portao.json e portao.txt nesta pasta.",
        "",
    ]))
    return folder


def gate_config(ref: Reference, profile: dict, job_id: str | None) -> dict:
    return {"estado": STATE_PENDING, "job": job_id, "chave": machine_key(profile), "referencia": ref.sha256}


def dependency_args(scheduler: str, job_id: str) -> str:
    """Opções que prendem o lote ao job 0. Slurm: com --kill-on-invalid-dep o lote sai da fila se o job 0 falhar."""
    if scheduler == "slurm":
        if not _SLURM_JOB.match(job_id):
            raise ServiceError(f"Número do job 0 inesperado: {job_id[:40]!r}.")
        return f"--dependency=afterok:{job_id} --kill-on-invalid-dep=yes"
    if not _PBS_JOB.match(job_id):
        raise ServiceError(f"Número do job 0 inesperado: {job_id[:40]!r}.")
    return f"-W depend=afterok:{job_id}"


def cancel_command(scheduler: str, job_id: str | None) -> str | None:
    job = str(job_id or "").strip()
    if scheduler == "slurm" and _SLURM_JOB.match(job):
        return f"{inputs.SCHEDULER_ENV}scancel {job}"
    if scheduler == "pbs" and _PBS_JOB.match(job):
        return f"{inputs.SCHEDULER_ENV}qdel {shlex.quote(job)}"
    return None


def read_verdict(conn, remote_dir: str) -> dict | None:
    """Veredito do job 0 no computador de cálculo; ``None`` enquanto ele não terminou (ou sem resposta clara)."""
    path = shlex.quote(f"{remote_dir}/{JOB0}/{VERDICT}")
    code, out, _err = conn.run(f"head -c {MAX_VERDICT_BYTES} {path} 2>/dev/null")
    if code != 0 or not out.strip():
        return None
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if not isinstance(data, dict):  # quem decide se é falha é o andamento, pelo estado do job 0 na fila
        return {"passou": False, "ilegivel": True, "motivos": ["o resultado do job 0 (portao.json) está ilegível"]}
    data["passou"] = data.get("passou") is True
    return data


def failure_text(verdict: dict) -> str:
    reasons = [str(r)[:300] for r in verdict.get("motivos") or []][:6] or ["sem motivo informado"]
    return ("O portão de reprodutibilidade não passou: o cálculo de referência (job 0) não reproduziu o resultado "
            "conhecido neste computador de cálculo, e o lote não foi iniciado. Motivo: " + "; ".join(reasons) + ". "
            "Confira o ORCA e o ambiente do perfil (job0/portao.txt na pasta do pacote) antes de enviar de novo.")
