#!/usr/bin/env python3
"""Atualização do PolyCalc instalado a partir do repositório (público ou privado), por tags assinadas.

Só biblioteca padrão. Vai com o runtime para ``~/PolyCalc/bin/`` e fica FORA das atualizações: é a âncora de
confiança, junto com ``~/PolyCalc/trust/allowed_signers``. Nenhum código da versão nova é importado ou
executado antes de a tag passar por todas as checagens (revisão de segurança B2).

Layout::

    ~/PolyCalc/repo.git            espelho bare (só tags v*; ninguém edita)
    ~/PolyCalc/trust/allowed_signers   chave PÚBLICA de assinatura do mantenedor (600; namespaces="git")
    ~/PolyCalc/versions/vX.Y.Z/    git worktree --detach no commit da tag
    ~/PolyCalc/state/tags.json     tag → commit de toda tag já vista (tag movida = recusa)

Regras:
- busca só ``refs/tags/v*`` (sem ramos); o git recusa mover uma tag que já existe localmente;
- tag válida = nome ``vMAJOR.MINOR.PATCH``, ref apontando para objeto TAG (anotada), campo ``tag`` do objeto
  igual ao nome da ref (revisão de segurança M3), assinatura SSH conferida com ``allowed_signers`` passado por ``-c`` (M1/M2);
- só avança: versão maior que a ativa e que a maior já aplicada, e commit descendente do ativo;
- ``min_runtime`` é lido como dado (``git show``), nunca importando o código novo.

CLI (o servidor do PolyCalc chama por subprocesso; saída em JSON)::

    lab_git.py --root ~/PolyCalc check [--current-commit C --current-version V --highest V]
    lab_git.py --root ~/PolyCalc prepare --tag vX.Y.Z [--current-commit C --current-version V --highest V]
    lab_git.py --root ~/PolyCalc bootstrap --url https://github.com/<dono>/polycalc.git

A URL pode ser HTTPS (repositório público; nenhuma chave no computador) ou SSH (``git@host:dono/repo.git``,
``ssh://``). ``http://``, ``git://`` e transportes externos são recusados. A confiança vem da assinatura da tag,
não do transporte.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from pathlib import Path

TAG_RE = re.compile(r"^v(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})$")
TIMEOUT = 120
PROOF = ".polycalc-install.json"


class LabGitError(Exception):
    def __init__(self, message: str, code: str = "UPDATE_REFUSED"):
        super().__init__(message)
        self.code = code


def parse_tag(name: str) -> tuple[int, int, int]:
    m = TAG_RE.match(name or "")
    if not m:
        raise LabGitError(f"Tag fora do formato vMAJOR.MINOR.PATCH: {name!r}.", "UPDATE_INVALID")
    return tuple(int(x) for x in m.groups())  # type: ignore[return-value]


def version_key(v: str | None) -> tuple[int, int, int] | None:
    if not v:
        return None
    return parse_tag(v if v.startswith("v") else "v" + v)


def _env() -> dict:
    """Ambiente isolado: sem config global/do sistema do usuário, sem prompts, host do GitHub conferido."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "SSH_ASKPASS"}  # nunca abre janela de senha
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes")
    return env


SAFE = ["-c", "core.hooksPath=" + os.devnull, "-c", "protocol.allow=never", "-c", "protocol.ssh.allow=always",
        "-c", "protocol.https.allow=always", "-c", "protocol.file.allow=always", "-c", "credential.helper="]

# Usuário e host começam por letra ou dígito (nada que o git ou o ssh leiam como opção).
URL_RE = re.compile(r"^(https://[A-Za-z0-9][A-Za-z0-9.-]*(:\d+)?/[A-Za-z0-9._/-]+"
                    r"|ssh://([A-Za-z0-9][A-Za-z0-9._-]*@)?[A-Za-z0-9][A-Za-z0-9.-]*(:\d+)?/[A-Za-z0-9._/-]+"
                    r"|[A-Za-z0-9][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9.-]*:[A-Za-z0-9._/-]+)$")


def check_url(url: str) -> str:
    """Só HTTPS, SSH ou uma pasta local (testes e espelho em pen drive); nada de http://, git:// ou ext::."""
    if URL_RE.match(url or "") or (url and os.path.isabs(url) and Path(url).is_dir()):
        return url
    raise LabGitError("Endereço do repositório não aceito: use https://... ou git@host:dono/repo.git.", "UPDATE_INVALID")


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(["git", *SAFE, "-C", str(repo), *args], capture_output=True, text=True, timeout=TIMEOUT,
                          env=_env())
    if check and proc.returncode != 0:
        raise LabGitError(f"git {args[0]} falhou: {(proc.stderr or proc.stdout).strip()[-300:]}", "UPDATE_FAILED")
    return proc


class Lab:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.repo = self.root / "repo.git"
        self.trust = self.root / "trust" / "allowed_signers"
        self.versions = self.root / "versions"
        self.state = self.root / "state"

    # ------------------------------------------------------------ registro de tags vistas
    def _pins(self) -> dict:
        try:
            return json.loads((self.state / "tags.json").read_text())
        except (OSError, ValueError):
            return {}

    def _save_pins(self, pins: dict) -> None:
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.state / f".tags.{secrets.token_hex(4)}.tmp"
        tmp.write_text(json.dumps(pins, indent=2, sort_keys=True))
        os.replace(tmp, self.state / "tags.json")

    # ------------------------------------------------------------ busca e listagem
    def fetch(self) -> None:
        proc = git(self.repo, "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head",
                   "origin", "refs/tags/v*:refs/tags/v*", check=False)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()
            if "would clobber existing tag" in err or "rejected" in err:
                raise LabGitError("O repositório tentou MOVER uma tag já conhecida: atualização recusada. "
                                  "Avise o mantenedor.", "UPDATE_TAG_MOVED")
            raise LabGitError(f"Não consegui buscar as versões: {err[-300:]}", "UPDATE_FETCH_FAILED")

    def tags(self) -> dict[str, dict]:
        """Tags v* com o que é preciso para validar (sem confiar em nada ainda)."""
        out = git(self.repo, "for-each-ref", "refs/tags/v*",
                  "--format=%(refname:strip=2)%00%(objecttype)%00%(tag)%00%(*objecttype)%00%(*objectname)").stdout
        tags = {}
        for line in out.splitlines():
            name, otype, tagfield, ptype, commit = (line.split("\x00") + [""] * 5)[:5]
            tags[name] = {"type": otype, "tag_field": tagfield, "peeled_type": ptype, "commit": commit}
        pins = self._pins()
        for name, info in tags.items():
            if name in pins and info["commit"] and pins[name] != info["commit"]:
                raise LabGitError(f"A tag {name} aponta para outro commit do que da última vez: recusado.",
                                  "UPDATE_TAG_MOVED")
        return tags

    # ------------------------------------------------------------ checagens de uma tag
    def _check_trust_file(self) -> None:
        try:
            st = self.trust.stat()
        except FileNotFoundError as exc:
            raise LabGitError("Sem chave de assinatura confiável configurada (trust/allowed_signers): "
                              "nada é aceito.", "UPDATE_NO_TRUST") from exc
        if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077:
            raise LabGitError("trust/allowed_signers precisa ser um arquivo com permissão 600.", "UPDATE_NO_TRUST")

    def verify(self, name: str, info: dict) -> str:
        """Devolve o commit da tag se ela for válida e assinada pela chave confiável; senão, LabGitError."""
        parse_tag(name)
        if info.get("type") != "tag" or info.get("peeled_type") != "commit":
            raise LabGitError(f"A tag {name} não é anotada (precisa ser tag anotada e assinada).", "UPDATE_UNSIGNED")
        if info.get("tag_field") != name:
            raise LabGitError(f"A tag {name} foi criada com outro nome ({info.get('tag_field')!r}): recusada.",
                              "UPDATE_TAG_RENAMED")
        self._check_trust_file()
        proc = git(self.repo, "-c", "gpg.format=ssh", "-c", "gpg.ssh.program=ssh-keygen", "-c", "gpg.minTrustLevel=fully",
                   "-c", f"gpg.ssh.allowedSignersFile={self.trust}", "verify-tag", name, check=False)
        if proc.returncode != 0:
            raise LabGitError(f"A assinatura da tag {name} não confere com a chave confiável: recusada.",
                              "UPDATE_BAD_SIGNATURE")
        return info["commit"]

    def min_runtime(self, commit: str) -> int:
        proc = git(self.repo, "show", f"{commit}:installer/runtime.json", check=False)
        if proc.returncode != 0:
            return 0
        try:
            return int(json.loads(proc.stdout)["runtime"])
        except (ValueError, KeyError, TypeError) as exc:
            raise LabGitError("installer/runtime.json ilegível na versão nova.", "UPDATE_INVALID") from exc

    def runtime_version(self) -> int:
        try:
            return int(json.loads((self.root / "runtime" / "polycalc-runtime.json").read_text())["runtime"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    def is_ancestor(self, old: str, new: str) -> bool:
        return git(self.repo, "merge-base", "--is-ancestor", old, new, check=False).returncode == 0

    # ------------------------------------------------------------ escolha e preparo
    def check(self, *, current_commit: str | None, current_version: str | None, highest: str | None,
              fetch: bool = True) -> dict:
        if fetch:
            self.fetch()
        tags = self.tags()
        floor = max([k for k in (version_key(current_version), version_key(highest)) if k], default=None)
        newer = sorted((n for n in tags if TAG_RE.match(n) and (floor is None or parse_tag(n) > floor)),
                       key=parse_tag, reverse=True)
        pins = self._pins()
        pins.update({n: i["commit"] for n, i in tags.items() if TAG_RE.match(n) and i["commit"]})
        self._save_pins(pins)
        if not newer:
            return {"newer": False, "latest": max((n for n in tags if TAG_RE.match(n)), key=parse_tag, default=None)}
        name = newer[0]
        commit = self.verify(name, tags[name])
        if current_commit and not self.is_ancestor(current_commit, commit):
            raise LabGitError(f"A versão {name} não continua o histórico da versão ativa (histórico reescrito?): "
                              "recusada.", "UPDATE_NOT_FAST_FORWARD")
        need = self.min_runtime(commit)
        if need > self.runtime_version():
            raise LabGitError(f"A versão {name} precisa do instalador completo (runtime {need}). Nada foi alterado.",
                              "UPDATE_NEEDS_RUNTIME")
        return {"newer": True, "latest": name, "tag": name, "commit": commit, "min_runtime": need}

    def prepare(self, tag: str, **kw) -> dict:
        info = self.check(fetch=False, **kw)
        if not info.get("newer") or info["tag"] != tag:
            raise LabGitError(f"A versão {tag} não é a próxima versão válida.", "UPDATE_REFUSED")
        commit = info["commit"]
        self.versions.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = self.versions / tag
        n = 1
        while target.exists():  # reaplicação depois de voltar: pasta nova; a antiga fica
            n += 1
            target = self.versions / f"{tag}-{n}"
        git(self.repo, "worktree", "add", "--detach", str(target), commit)
        proof = {"version": tag[1:], "tag": tag, "commit": commit, "verified": "ssh-tag",
                 "alembic_head": alembic_head(target)}
        (target / PROOF).write_text(json.dumps(proof, indent=2))
        check_worktree(target, commit)
        return {"target": str(target), **proof}

    def bootstrap(self, url: str) -> dict:
        """Primeira instalação: espelho bare só com tags e a versão mais nova válida."""
        url = check_url(url)
        if not self.repo.exists():
            self.repo.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", *SAFE, "init", "-q", "--bare", str(self.repo)], check=True, env=_env(),
                           capture_output=True, timeout=TIMEOUT)
            git(self.repo, "remote", "add", "origin", url)
        self.fetch()
        current = self.root / "current"
        if current.exists() or current.is_symlink():
            raise LabGitError("Já existe uma versão ativa: use o botão Atualizar.", "UPDATE_REFUSED")
        info = self.check(current_commit=None, current_version=None, highest=None, fetch=False)
        if not info.get("newer"):
            raise LabGitError("Nenhuma versão (tag v*) encontrada no repositório.", "UPDATE_REFUSED")
        out = self.prepare(info["tag"], current_commit=None, current_version=None, highest=None)
        tmp = self.root / f".current.{secrets.token_hex(4)}"
        os.symlink(out["target"], tmp, target_is_directory=True)
        os.replace(tmp, current)  # troca atômica, como no supervisor
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        (self.state / "highest.json").write_text(json.dumps({"version": out["version"]}))
        return out


def alembic_head(tree: Path) -> str | None:
    """Revisão final das migrações, lida dos arquivos como texto (sem importar o código)."""
    revs, downs = set(), set()
    for f in (Path(tree) / "src" / "polycalc" / "db" / "migrations" / "versions").glob("*.py"):
        text = f.read_text(encoding="utf-8", errors="replace")
        r = re.search(r'^revision\s*(?::\s*str)?\s*=\s*["\']([^"\']+)', text, re.M)
        d = re.search(r'^down_revision\s*(?::[^=]+)?=\s*["\']([^"\']+)', text, re.M)
        if r:
            revs.add(r.group(1))
        if d:
            downs.add(d.group(1))
    heads = revs - downs
    return heads.pop() if len(heads) == 1 else None


def check_worktree(target: Path, commit: str) -> None:
    """revisão de segurança B4: a pasta está exatamente no commit verificado e sem arquivo rastreado modificado."""
    head = git(Path(target), "rev-parse", "HEAD", check=False)
    if head.returncode != 0 or head.stdout.strip() != commit:
        raise LabGitError(f"{target} não está no commit verificado.", "UPDATE_REFUSED")
    dirty = git(Path(target), "status", "--porcelain", "--untracked-files=no", check=False).stdout.strip()
    if dirty:
        raise LabGitError(f"{target} tem arquivos modificados à mão: {dirty.splitlines()[:5]}", "UPDATE_DIRTY")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Atualização do PolyCalc por tags assinadas")
    ap.add_argument("--root", required=True, type=Path)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "prepare"):
        p = sub.add_parser(name)
        p.add_argument("--current-commit")
        p.add_argument("--current-version")
        p.add_argument("--highest")
        if name == "prepare":
            p.add_argument("--tag", required=True)
    b = sub.add_parser("bootstrap")
    b.add_argument("--url", required=True)
    args = ap.parse_args(argv)
    lab = Lab(args.root)
    try:
        if args.cmd == "bootstrap":
            out = lab.bootstrap(args.url)
        else:
            kw = dict(current_commit=args.current_commit, current_version=args.current_version, highest=args.highest)
            out = lab.check(**kw) if args.cmd == "check" else lab.prepare(args.tag, **kw)
    except LabGitError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, **out}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
