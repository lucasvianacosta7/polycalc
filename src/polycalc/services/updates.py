"""Atualizações do PolyCalc e dos pacotes (E20).

Programa:
- clone do git (desenvolvimento): ``git fetch`` e comparação com o ramo que ele segue no GitHub;
  atualizar é ``git pull --ff-only`` e só acontece com a árvore sem mudanças nos arquivos versionados. Este modo
  **confia no ramo do GitHub** (não confere assinatura): para computadores de uso diário, use o modo instalado;
- instalado (``POLYCALC_APP_ROOT`` definido pelo lançador): tags assinadas do repositório,
  buscadas e conferidas por ``bin/lab_git.py`` (:mod:`.lab_update`). Atualização automática fica
  desligada nesse modo: atualizar é sempre uma ação explícita de quem mantém o PolyCalc.

Pacotes: versões instaladas contra a última publicada (PyPI ou conda-forge). Só informa; o RDKit é fixado de
propósito (os InChIKeys e SMILES canônicos dos notebooks de referência dependem da versão).

Nada é enviado além do nome do pacote/repositório; as credenciais do git são as do próprio computador.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import urllib.request
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

from .. import __version__
from ..config import Settings
from . import lab_update
from .errors import ServiceError

REPO = "lucasvianacosta7/polycalc"
USER_AGENT = f"PolyCalc/{__version__}"
TIMEOUT = 20
# (nome mostrado, distribuição Python, fonte da versão publicada, nota)
PACKAGES = [
    ("RDKit", "rdkit", ("pypi", "rdkit"), "fixado em 2025.09.3 de propósito: SMILES canônicos e InChIKeys dos notebooks"),
    ("Mordred", "mordredcommunity", ("pypi", "mordredcommunity"), None),
    ("NumPy", "numpy", ("pypi", "numpy"), None),
    ("pandas", "pandas", ("pypi", "pandas"), None),
    ("openpyxl", "openpyxl", ("pypi", "openpyxl"), None),
    ("FastAPI", "fastapi", ("pypi", "fastapi"), None),
    ("Uvicorn", "uvicorn", ("pypi", "uvicorn"), None),
    ("SQLAlchemy", "sqlalchemy", ("pypi", "sqlalchemy"), None),
    ("Alembic", "alembic", ("pypi", "alembic"), "o PolyCalc aceita só a série 1.x"),
    ("paramiko", "paramiko", ("pypi", "paramiko"), None),
    ("xTB", None, ("conda", "xtb"), None),
    ("Open Babel", None, ("conda", "openbabel"), None),
]
_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# Programa
# --------------------------------------------------------------------------- #

def _git(root: Path, *args: str, timeout: int = TIMEOUT) -> tuple[int, str, str]:
    proc = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def source_root() -> Path | None:
    """Raiz do clone do git onde este PolyCalc roda, ou ``None`` (instalado pelo instalador ou por wheel)."""
    here = Path(__file__).resolve().parent
    if shutil.which("git") is None:
        return None
    try:
        code, out, _ = _git(here, "rev-parse", "--show-toplevel", timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    root = Path(out) if code == 0 and out else None
    return root if root and (root / "pyproject.toml").is_file() else None


def _maintainers_file(settings: Settings) -> Path:
    return settings.home / "maintainers.json"


def maintainers(settings: Settings) -> set[str]:
    """Pesquisadores que podem atualizar o programa pela tela (marcados só pelo terminal: ``polycalc user maintainer``)."""
    try:
        return set(json.loads(_maintainers_file(settings).read_text()))
    except (OSError, ValueError):
        return set()


def set_maintainer(settings: Settings, user_uid: str, on: bool = True) -> set[str]:
    current = maintainers(settings)
    current = current | {user_uid} if on else current - {user_uid}
    _maintainers_file(settings).write_text(json.dumps(sorted(current)))
    return current


def is_maintainer(settings: Settings, user_uid: str | None) -> bool:
    return bool(user_uid) and user_uid in maintainers(settings)


def public_status(status: dict, maintainer: bool) -> dict:
    """Para quem não mantém o PolyCalc: se há atualização, sem a pasta do código nem os arquivos locais."""
    if maintainer:
        return {**status, "maintainer": True}
    hidden = {k: v for k, v in status.items() if k not in ("root", "dirty_files")}
    return {**hidden, "can_update": False, "maintainer": False}


def _settings_file(settings: Settings) -> Path:
    return settings.home / "updates.json"


def load_settings(settings: Settings) -> dict:
    cfg = {"auto": False, "last_check": None}
    try:
        cfg.update(json.loads(_settings_file(settings).read_text()))
    except (OSError, ValueError):
        pass
    return cfg


def save_settings(settings: Settings, values: dict) -> dict:
    cfg = load_settings(settings)
    if "auto" in values:
        cfg["auto"] = bool(values["auto"])
    _settings_file(settings).write_text(json.dumps(cfg, indent=2))
    return cfg


def _dirty_files(root: Path) -> list[str]:
    _, out, _ = _git(root, "status", "--porcelain", "--untracked-files=no")
    return [line.split(maxsplit=1)[1] for line in out.splitlines() if line.strip()]  # "M a.py" (o strip come o 1º espaço)


def program_status(settings: Settings, *, fetch: bool = True, root: Path | None = None) -> dict:
    layout = lab_update.Layout.from_env() if root is None else None
    if layout is not None:  # o lançador do instalador define POLYCALC_APP_ROOT: vale mais que um clone por perto
        return _installed_status(settings, layout, fetch=fetch)
    root = root or source_root()
    if root is None:
        return _release_status()
    out = {"kind": "git", "current": __version__, "root": str(root), "can_update": False}
    _, branch, _ = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    code_u, upstream, _ = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    _, head, _ = _git(root, "rev-parse", "--short", "HEAD")
    out.update(branch=branch, commit=head, upstream=upstream if code_u == 0 else None)
    if code_u != 0:
        out["message"] = f"O ramo {branch} não segue nenhum ramo do GitHub; não há como comparar."
        return out
    if fetch:
        code_f, _, err = _git(root, "fetch", "--quiet", upstream.split("/", 1)[0], timeout=60)
        if code_f != 0:
            out["message"] = f"Não consegui consultar o GitHub: {err.splitlines()[-1] if err else code_f}."
            return out
    _, counts, _ = _git(root, "rev-list", "--left-right", "--count", f"HEAD...{upstream}")
    ahead, behind = (int(x) for x in counts.split())
    _, log, _ = _git(root, "log", "--format=%h %s (%cr)", f"HEAD..{upstream}", "-n", "10")
    dirty = _dirty_files(root)
    out.update(ahead=ahead, behind=behind, new_commits=log.splitlines() if log else [], dirty_files=dirty)
    with _LOCK:
        cfg = load_settings(settings)
        cfg["last_check"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _settings_file(settings).write_text(json.dumps(cfg, indent=2))
    if behind == 0:
        out["message"] = "O PolyCalc está na versão mais nova deste ramo."
    elif dirty:
        out["message"] = (f"Há {behind} atualização(ões) no GitHub, mas existem mudanças locais sem commit em "
                          f"{len(dirty)} arquivo(s). Faça commit (ou guarde) antes de atualizar.")
    elif ahead:
        out["message"] = f"Há {behind} atualização(ões), mas este computador também tem {ahead} commit(s) próprios: junte à mão (git pull)."
    else:
        out["message"] = f"Há {behind} atualização(ões) no GitHub."
        out["can_update"] = True
    return out


def _installed_status(settings: Settings, layout: "lab_update.Layout", *, fetch: bool = True) -> dict:
    out = {"kind": "lab", **lab_update.status(layout), "can_update": False}
    if not fetch:
        out["message"] = "Clique em Verificar para consultar o repositório."
        return out
    try:
        info = lab_update.check(layout)
    except ServiceError as exc:
        out["message"] = str(exc)
        out["refused_code"] = exc.code
        return out
    except Exception as exc:  # noqa: BLE001 - sem rede, repositório fora do ar
        out["message"] = f"Não consegui consultar o repositório ({type(exc).__name__})."
        return out
    out.update(latest=info["latest"], can_update=info["newer"])
    out["message"] = (f"Versão {info['latest']} disponível (assinatura conferida)." if info["newer"]
                      else "O PolyCalc está na versão mais nova publicada.")
    return out


def apply_update(settings: Settings, root: Path | None = None) -> dict:
    layout = lab_update.Layout.from_env() if root is None else None
    if layout is not None:
        return lab_update.apply(layout)
    root = root or source_root()
    if root is None:
        raise ServiceError("Este PolyCalc veio pelo instalador: baixe o instalador novo na página de releases do GitHub.",
                           code="NOT_A_CLONE")
    status = program_status(settings, root=root)
    if not status.get("can_update"):
        raise ServiceError(status.get("message") or "Nada a atualizar.", code="CANNOT_UPDATE",
                           detail=status.get("dirty_files") or None)
    code, out, err = _git(root, "pull", "--ff-only", "--quiet", timeout=120)
    if code != 0:
        raise ServiceError(f"A atualização falhou: {err or out}", code="UPDATE_FAILED")
    _, head, _ = _git(root, "rev-parse", "--short", "HEAD")
    return {"updated": True, "commit": head, "pulled": status["new_commits"],
            "message": "Atualizado. Reinicie o PolyCalc para usar a versão nova (o banco é migrado na abertura, com backup)."}


def _fetch_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 - URLs fixas, https
        return json.loads(resp.read().decode())


def _release_status() -> dict:
    out = {"kind": "installed", "current": __version__, "can_update": False}
    try:
        latest = _fetch_json(f"https://api.github.com/repos/{REPO}/releases/latest")
    except Exception as exc:  # noqa: BLE001 - sem rede, repositório inacessível, limite da API
        out["message"] = f"Não consegui consultar as releases no GitHub ({type(exc).__name__})."
        return out
    tag = str(latest.get("tag_name") or "").lstrip("v")
    out.update(latest=tag, url=latest.get("html_url"))
    out["message"] = (f"Versão {tag} disponível: baixe o instalador novo." if tag and tag != __version__
                      else "O PolyCalc está na versão mais nova publicada.")
    return out


def startup_check(settings: Settings, notify_fn=None) -> dict | None:
    """Na abertura, com a atualização automática ligada: atualiza sozinho quando é seguro, senão só avisa."""
    if lab_update.Layout.from_env() is not None:
        return None  # D3: no modo instalado (PC compartilhado) atualizar é sempre uma ação explícita
    if not load_settings(settings).get("auto"):
        return None
    try:
        status = program_status(settings)
        if status.get("can_update"):
            result = apply_update(settings)
            if notify_fn:
                notify_fn("Atualizado sozinho", f"{len(result['pulled'])} mudança(s) do GitHub. Reinicie o PolyCalc para usar.")
            return result
        if status.get("behind") and notify_fn:
            notify_fn("Atualização disponível", status["message"])
        return status
    except Exception:  # noqa: BLE001 - atualização nunca impede o PolyCalc de abrir
        return None


# --------------------------------------------------------------------------- #
# Pacotes
# --------------------------------------------------------------------------- #

def _installed(dist: str | None, label: str) -> str | None:
    if dist:
        try:
            return metadata.version(dist)
        except metadata.PackageNotFoundError:
            return None
    if label == "xTB":
        exe = shutil.which("xtb")
        if not exe:
            return None
        try:
            text = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        import re

        m = re.search(r"xtb version (\d+\.\d+\.\d+)", text)
        return m.group(1) if m else None
    if label == "Open Babel":
        exe = shutil.which("obabel")
        if not exe:
            return None
        try:
            text = subprocess.run([exe, "-V"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        parts = text.split()
        return parts[2] if len(parts) > 2 else None
    return None


def _latest(source: tuple[str, str]) -> str | None:
    kind, name = source
    if kind == "pypi":
        return _fetch_json(f"https://pypi.org/pypi/{name}/json")["info"]["version"]
    return _fetch_json(f"https://api.anaconda.org/package/conda-forge/{name}").get("latest_version")


def _newer(latest: str | None, current: str | None) -> bool:
    if not latest or not current:
        return False
    def key(v: str):
        return tuple(int(p) if p.isdigit() else 0 for p in v.replace("-", ".").split(".")[:4])
    return key(latest) > key(current)


def package_status(fetch=_latest) -> list[dict]:
    rows = []
    for label, dist, source, note in PACKAGES:
        current = _installed(dist, label)
        try:
            latest = fetch(source)
            error = None
        except Exception as exc:  # noqa: BLE001 - um pacote sem resposta não impede os outros
            latest, error = None, type(exc).__name__
        rows.append({"name": label, "installed": current, "latest": latest, "update": _newer(latest, current),
                     "note": note, "error": error, "source": source[0]})
    return rows
