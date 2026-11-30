"""Repositório "GitHub" de teste com tags assinadas por SSH. Tudo em diretório temporário.

As chaves são geradas por ``ssh-keygen`` dentro do ``tmp_path`` de cada teste e nunca entram no repositório.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HAS_TOOLS = bool(shutil.which("git") and shutil.which("ssh-keygen"))


def load_lab_git():
    spec = importlib.util.spec_from_file_location("lab_git", ROOT / "installer" / "lab_git.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(cwd: Path, *args: str, env_extra: dict | None = None) -> str:
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.org", "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, **(env_extra or {})}
    return subprocess.run(list(args), cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout.strip()


class Origin:
    """Repositório de origem (papel do GitHub) + chave de assinatura de teste."""

    def __init__(self, tmp: Path, name: str = "origin"):
        self.dir = tmp / name
        self.dir.mkdir(parents=True)
        run(self.dir, "git", "init", "-q", "-b", "main")
        self.keys = tmp / f"{name}-keys"
        self.keys.mkdir(mode=0o700)
        self.key = self.new_key("assinatura")

    def new_key(self, label: str) -> Path:
        key = self.keys / label
        run(self.keys, "ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", label, "-f", str(key))
        return key

    def allowed_signers(self, key: Path | None = None) -> str:
        pub = Path(str(key or self.key) + ".pub").read_text().split()
        return f'mantenedor@teste namespaces="git" {pub[0]} {pub[1]}\n'

    def commit_version(self, version: str, behavior: str = "ok", runtime: int = 1, extra: dict | None = None) -> str:
        pkg = self.dir / "src" / "polycalc"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text(f'__version__ = "{version}"\nBEHAVIOR = "{behavior}"\n')
        (self.dir / "installer").mkdir(exist_ok=True)
        (self.dir / "installer" / "runtime.json").write_text(json.dumps({"runtime": runtime}))
        for rel, text in (extra or {}).items():
            p = self.dir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        run(self.dir, "git", "add", "-A")
        run(self.dir, "git", "commit", "-q", "-m", f"versão {version}")
        return run(self.dir, "git", "rev-parse", "HEAD")

    def tag(self, name: str, *, sign: bool = True, key: Path | None = None, annotated: bool = True,
            ref: str = "HEAD") -> None:
        if not annotated:
            run(self.dir, "git", "tag", name, ref)
        elif sign:
            run(self.dir, "git", "-c", "gpg.format=ssh", "-c", f"user.signingkey={key or self.key}",
                "tag", "-s", name, "-m", name, ref)
        else:
            run(self.dir, "git", "tag", "-a", name, "-m", name, ref)

    def release(self, version: str, **kw) -> str:
        commit = self.commit_version(version.lstrip("v"), **{k: v for k, v in kw.items()
                                                             if k in ("behavior", "runtime", "extra")})
        self.tag(version, **{k: v for k, v in kw.items() if k in ("sign", "key", "annotated")})
        return commit


def make_lab(tmp: Path, origin: Origin, *, runtime: int = 1, trust: str | None = None):
    """~/PolyCalc de teste: runtime declarado, trust/allowed_signers (600) e espelho bare apontando para a origem."""
    lab_git = load_lab_git()
    root = tmp / "PolyCalc"
    (root / "runtime").mkdir(parents=True)
    (root / "runtime" / "polycalc-runtime.json").write_text(json.dumps({"runtime": runtime}))
    (root / "trust").mkdir(mode=0o700)
    trust_file = root / "trust" / "allowed_signers"
    trust_file.write_text(trust if trust is not None else origin.allowed_signers())
    trust_file.chmod(0o600)
    return lab_git, lab_git.Lab(root), str(origin.dir)
