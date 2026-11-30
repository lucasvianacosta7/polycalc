#!/usr/bin/env python3
"""Auditoria de conteúdo do PolyCalc (revisão de segurança B5). Só biblioteca padrão.

Roda antes de cada ``git push`` no PC de quem mantém o PolyCalc sobre **todos os commits a enviar**
(``--pre-push`` ou ``--range BASE..HEAD``) e, antes de publicar uma árvore nova, sobre **todos os arquivos**
(``--tree``), bloqueando ``presets/``, ``*_golden.json``, ``tests/reference/`` com dados, segredos e
dados/resultados. As regras com vocabulário de um laboratório ficam num arquivo privado fora do git
(``--private-rules`` ou ``POLYCALC_AUDIT_PRIVATE``); ``--pre-push`` e ``--tree`` recusam rodar sem ele.

    python installer/audit_release.py --private-rules ~/caminho/audit_privado.json --install-hook
    python installer/audit_release.py --private-rules ~/caminho/audit_privado.json --tree
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

PATTERNS = Path(__file__).resolve().with_name("audit_patterns.json")
PRIVATE_ENV = "POLYCALC_AUDIT_PRIVATE"
ZERO_SHA = "0" * 40


class PrivateRulesMissing(RuntimeError):
    """``--pre-push``/``--tree`` sem o arquivo de regras privadas: não há como provar que nada do laboratório vaza."""


def load_rules(path: Path = PATTERNS, private: Path | None = None) -> dict:
    """Regras públicas do repositório + (opcional) regras privadas de ``private`` ou ``POLYCALC_AUDIT_PRIVATE``."""
    rules = json.loads(path.read_text(encoding="utf-8"))
    if private is None and os.environ.get(PRIVATE_ENV):
        private = Path(os.environ[PRIVATE_ENV])
    rules["private_loaded"] = False
    if private is not None:
        extra = json.loads(Path(private).read_text(encoding="utf-8"))
        for group in ("forbidden_paths", "repo_forbidden_paths", "block", "warn"):
            rules.setdefault(group, []).extend(dict(r, private=True) for r in extra.get(group, []))
        rules["private_loaded"] = True
    for group in ("forbidden_paths", "repo_forbidden_paths", "block", "warn"):
        for rule in rules.get(group, []):
            rule["re"] = re.compile(rule["regex"])
            rule["allow_re"] = [re.compile(x) for x in rule.get("allow", [])]
    rules["allowed_re"] = [re.compile(r) for r in rules["allowed_paths"]]
    return rules


def _require_private(rules: dict) -> None:
    if not rules.get("private_loaded"):
        raise PrivateRulesMissing("regras privadas ausentes: use --private-rules ou POLYCALC_AUDIT_PRIVATE")


def _scan_lines(name: str, numbered_lines: list[tuple[int, str]], rules: dict, blocks: list[dict], warns: list[dict],
                *, commit: str | None = None) -> None:
    for lineno, line in numbered_lines:
        for group, out in (("block", blocks), ("warn", warns)):
            for rule in rules[group]:
                for m in rule["re"].finditer(line):
                    if any(a.search(m.group(0)) for a in rule["allow_re"]):
                        continue  # exemplo de interface aceito (ex.: voce@instituicao.br)
                    entry = {"id": rule["id"], "path": name, "line": lineno, "match": m.group(0)[:80], "why": rule["why"]}
                    if commit:
                        entry["commit"] = commit[:12]
                    out.append(entry)
                    break


def _scan_text(name: str, text: str, rules: dict, blocks: list[dict], warns: list[dict], *, commit: str | None = None) -> None:
    _scan_lines(name, list(enumerate(text.splitlines(), 1)), rules, blocks, warns, commit=commit)


def audit_files(files: list[tuple[str, bytes]], rules: dict | None = None) -> dict:
    """``files``: (caminho dentro do pacote, conteúdo). Devolve o relatório."""
    rules = rules or load_rules()
    blocks, warns, listing = [], [], []
    for name, data in sorted(files):
        listing.append({"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        if not any(r.search(name) for r in rules["allowed_re"]):
            blocks.append({"id": "fora_do_pacote", "path": name, "why": "arquivo fora de polycalc/ e do dist-info"})
        for rule in rules["forbidden_paths"]:
            if rule["re"].search(name):
                blocks.append({"id": rule["id"], "path": name, "why": "tipo de arquivo que não pode ser publicado"})
        ext = Path(name).suffix.lower()
        if ext not in rules["allowed_extensions"] and not name.endswith(("METADATA", "WHEEL", "RECORD", "top_level.txt",
                                                                        "entry_points.txt")):
            blocks.append({"id": "extensao", "path": name, "why": f"extensão não permitida: {ext}"})
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            blocks.append({"id": "binario", "path": name, "why": "arquivo binário: não auditável por texto"})
            continue
        _scan_text(name, text, rules, blocks, warns)
    return {"ok": not blocks, "files": len(listing), "blocks": blocks, "warnings": warns, "listing": listing}


def audit_text(text: str, label: str = "texto", rules: dict | None = None) -> list[dict]:
    """Bloqueios num texto livre (ex.: notas de versão)."""
    report = audit_files([(f"polycalc/{label}.txt", text.encode("utf-8"))], rules)
    return report["blocks"]


def audit_wheel(path: Path, rules: dict | None = None) -> dict:
    with zipfile.ZipFile(path) as zf:
        files = [(i.filename, zf.read(i)) for i in zf.infolist() if not i.is_dir()]
    report = audit_files(files, rules)
    data = Path(path).read_bytes()
    report.update(wheel=Path(path).name, wheel_sha256=hashlib.sha256(data).hexdigest(), wheel_size=len(data))
    return report


# --------------------------------------------------------------------------- #
# Auditoria pré-push (revisão de segurança B5)
# --------------------------------------------------------------------------- #

def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)


def _commits_in_ranges(repo: Path, ranges: list[tuple[str, str]]) -> list[str]:
    seen: list[str] = []
    seen_set: set[str] = set()
    for old_sha, new_sha in ranges:
        if not new_sha or new_sha == ZERO_SHA:
            continue
        if not old_sha or old_sha == ZERO_SHA:
            args = ["rev-list", new_sha, "--not", "--remotes"]
        else:
            args = ["rev-list", f"{old_sha}..{new_sha}"]
        out = _git(repo, *args).stdout.decode("utf-8", errors="replace")
        for sha in reversed(out.splitlines()):
            sha = sha.strip()
            if sha and sha not in seen_set:
                seen_set.add(sha)
                seen.append(sha)
    return seen


def _changed_paths(repo: Path, commit: str) -> list[str]:
    raw = _git(repo, "diff-tree", "--no-commit-id", "--name-status", "-r", "--root", "-z", commit).stdout
    tokens = raw.split(b"\0")
    paths: list[str] = []
    i = 0
    while i < len(tokens):
        status = tokens[i].decode("utf-8", errors="replace")
        if not status:
            i += 1
            continue
        code = status[0]
        if code in ("R", "C"):
            if i + 2 < len(tokens):
                paths.append(tokens[i + 2].decode("utf-8", errors="replace"))
            i += 3
        else:
            if i + 1 < len(tokens) and code != "D":
                paths.append(tokens[i + 1].decode("utf-8", errors="replace"))
            i += 2
    return paths


def _rules_for(path: str, rules: dict) -> dict:
    """Em tests/ não valem as regras de exemplos falsos de segredo; no próprio JSON de regras, só as privadas."""
    if path == "installer/audit_patterns.json":
        keep = lambda r: r.get("private")  # noqa: E731
    elif path.startswith("tests/"):
        keep = lambda r: not r.get("synthetic_in_tests")  # noqa: E731
    else:
        return rules
    return {**rules, "block": [r for r in rules["block"] if keep(r)], "warn": [r for r in rules["warn"] if keep(r)]}


def audit_tree(repo: Path, rules: dict | None = None) -> dict:
    """Todos os arquivos versionados (``git ls-files``), testes inclusive: caminhos proibidos e conteúdo."""
    rules = rules or load_rules()
    _require_private(rules)
    files = [f for f in _git(repo, "ls-files", "-z").stdout.decode("utf-8").split("\0") if f]
    blocks: list[dict] = []
    warns: list[dict] = []
    for rel in files:
        for rule in rules.get("repo_forbidden_paths", []):
            if rule["re"].search(rel) and not any(a.search(rel) for a in rule["allow_re"]):
                blocks.append({"id": rule["id"], "path": rel, "why": "caminho proibido no repositório"})
        try:
            text = (Path(repo) / rel).read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            blocks.append({"id": "binario", "path": rel, "why": "arquivo binário: não auditável por texto"})
            continue
        _scan_text(rel, text, _rules_for(rel, rules), blocks, warns)
    return {"ok": not blocks, "commits": 0, "files": len(files), "blocks": blocks, "warnings": warns}


_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _added_lines(repo: Path, commit: str, rel: str) -> list[tuple[int, str]] | None:
    """Devolve ``[(lineno, line)]`` só das linhas adicionadas neste commit (``None`` se o arquivo for binário)."""
    raw = _git(repo, "diff-tree", "--no-commit-id", "-p", "-U0", "--no-ext-diff", "--root", "-m", "--first-parent",
               commit, "--", rel).stdout
    if b"\nBinary files " in raw or raw.startswith(b"Binary files "):
        return None
    text = raw.decode("utf-8", errors="strict")
    out: list[tuple[int, str]] = []
    lineno = 0
    in_hunk = False
    for line in text.splitlines():
        m = _HUNK_RE.match(line)
        if m:
            lineno = int(m.group(1))
            in_hunk = True
        elif in_hunk and line.startswith("+"):
            out.append((lineno, line[1:]))
            lineno += 1
        elif line.startswith("diff --git "):
            in_hunk = False
    return out


def audit_repo_commits(repo: Path, ranges: list[tuple[str, str]], rules: dict | None = None) -> dict:
    """Audita todos os arquivos e linhas adicionadas nos commits a enviar (revisão de segurança B5)."""
    rules = rules or load_rules()
    _require_private(rules)
    commits = _commits_in_ranges(repo, ranges)
    blocks, warns = [], []
    files_checked = 0
    for commit in commits:
        for rel in _changed_paths(repo, commit):
            files_checked += 1
            for rule in rules.get("repo_forbidden_paths", []):
                if rule["re"].search(rel) and not any(a.search(rel) for a in rule["allow_re"]):
                    blocks.append({"id": rule["id"], "path": rel, "commit": commit[:12],
                                   "why": "caminho proibido no repositório"})
            try:
                added = _added_lines(repo, commit, rel)
            except UnicodeDecodeError:
                continue  # binários de UI/documentação que não estão em repo_forbidden_paths
            if added:
                _scan_lines(rel, added, _rules_for(rel, rules), blocks, warns, commit=commit)
    return {"ok": not blocks, "commits": len(commits), "files": files_checked, "blocks": blocks, "warnings": warns}


def parse_pre_push_lines(lines: list[str]) -> list[tuple[str, str]]:
    """Lê a entrada padrão do hook ``pre-push`` do git: ``<local_ref> <local_sha> <remote_ref> <remote_sha>``."""
    ranges = []
    for line in lines:
        parts = line.strip().split()
        if len(parts) >= 4:
            _, local_sha, _, remote_sha = parts[:4]
            if local_sha != ZERO_SHA:
                ranges.append((remote_sha, local_sha))
    return ranges


def install_pre_push_hook(repo: Path, private: Path | None = None) -> Path:
    """Instala ``.git/hooks/pre-push`` no clone local (PC do mantenedor) chamando este script com ``--pre-push``.
    O caminho das regras privadas (fora do git) fica gravado no hook."""
    git_dir = Path(_git(repo, "rev-parse", "--git-dir").stdout.decode("utf-8").strip())
    if not git_dir.is_absolute():
        git_dir = (Path(repo) / git_dir).resolve()
    hooks = git_dir / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / "pre-push"
    script = Path(__file__).resolve()
    hook.write_text(
        f'#!/bin/sh\nset -eu\nexec "{sys.executable}" "{script}" --repo "{Path(repo).resolve()}" --pre-push'
        + (f' --private-rules "{Path(private).resolve()}"' if private else "") + "\n",
        encoding="utf-8",
    )
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return hook


def _print_repo_report(report: dict, report_path: Path | None) -> int:
    if report_path:
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Auditoria: {report['commits']} commit(s), {report['files']} arquivo(s), "
          f"{len(report['blocks'])} bloqueio(s), {len(report['warnings'])} aviso(s)")
    for b in report["blocks"]:
        loc = f"{b['path']}:{b['line']}" if "line" in b else b["path"]
        print(f"  BLOQUEIA {b['id']} ({b.get('commit', '')}): {loc} {b.get('match', '')} — {b['why']}")
    return 0 if report["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("wheel", nargs="?", type=Path, help="arquivo .whl para auditoria pontual")
    ap.add_argument("--repo", type=Path, default=Path.cwd(), help="raiz do repositório git (padrão: diretório atual)")
    ap.add_argument("--pre-push", action="store_true", help="lê linhas do hook pre-push via stdin")
    ap.add_argument("--range", dest="commit_range", help="intervalo git BASE..HEAD a auditar")
    ap.add_argument("--install-hook", action="store_true", help="instala .git/hooks/pre-push neste clone")
    ap.add_argument("--tree", action="store_true", help="audita todos os arquivos versionados (antes de publicar)")
    ap.add_argument("--private-rules", type=Path, help=f"regras privadas fora do git (ou {PRIVATE_ENV})")
    ap.add_argument("--report", type=Path, help="relatório JSON completo")
    ap.add_argument("--list", type=Path, help="lista de conteúdo da wheel (caminho, bytes, sha256)")
    args = ap.parse_args(argv)

    if args.install_hook:
        if not args.private_rules or not args.private_rules.is_file():
            print("Recusado: informe --private-rules com o arquivo de regras privadas.", file=sys.stderr)
            return 2
        hook = install_pre_push_hook(args.repo, args.private_rules)
        print(f"Hook pre-push instalado em {hook}")
        return 0

    rules = load_rules(private=args.private_rules)
    try:
        if args.tree:
            return _print_repo_report(audit_tree(args.repo, rules), args.report)
        if args.pre_push:
            ranges = parse_pre_push_lines(sys.stdin.read().splitlines())
            return _print_repo_report(audit_repo_commits(args.repo, ranges, rules), args.report)
        if args.commit_range:
            old_sha, _, new_sha = args.commit_range.partition("..")
            ranges = [(old_sha or ZERO_SHA, new_sha or "HEAD")]
            return _print_repo_report(audit_repo_commits(args.repo, ranges, rules), args.report)
    except PrivateRulesMissing as exc:
        print(f"Recusado: {exc}", file=sys.stderr)
        return 2

    if args.wheel is None:
        ap.error("informe um arquivo .whl ou use --pre-push / --range BASE..HEAD / --install-hook")

    report = audit_wheel(args.wheel, rules)
    if args.report:
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.list:
        args.list.write_text("".join(f"{f['path']}\t{f['size']}\t{f['sha256']}\n" for f in report["listing"]),
                             encoding="utf-8")
    print(f"{report['wheel']}: {report['files']} arquivos, {len(report['blocks'])} bloqueio(s), "
          f"{len(report['warnings'])} aviso(s)")
    for b in report["blocks"]:
        print(f"  BLOQUEIA {b['id']}: {b['path']}{':' + str(b['line']) if 'line' in b else ''} {b.get('match', '')}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
