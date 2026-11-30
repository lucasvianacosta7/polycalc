"""Download, extração, índice e busca dos manuais (ver ``__init__``)."""

from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
import sqlite3
import threading
import time
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Iterable

CATALOG_FILE = Path(__file__).with_name("catalog.json")
INDEX_NAME = "indice.sqlite"
CHUNK_MAX = 1800
USER_AGENT = "PolyCalc (biblioteca de manuais)"
TIMEOUT_S = 120

# Programas cujo manual responde por cada etapa do pipeline. "cluster" = log do job (escalonador e MPI).
STAGE_PROGRAMS: dict[str, tuple[str, ...]] = {
    "oligomer": ("rdkit",), "desc": ("rdkit",), "ff": ("rdkit", "openbabel"),
    "xtb": ("xtb", "gxtb"), "md": ("xtb",), "scan": ("xtb",),
    "stda": ("stda", "xtb4stda", "xtb"), "dft": ("orca", "openmpi"), "tddft": ("orca", "openmpi"),
    "dftb": ("dftbplus",), "cluster": ("torque", "openpbs", "slurm", "openmpi"),
}

_LOCK = threading.Lock()
_PROGRESS: dict[str, dict] = {}  # andamento dos downloads desta sessão (a tela consulta)

# Palavras comuns que só diluem a busca (mensagens de erro em inglês e perguntas em português).
STOPWORDS = set("""a an and are as at be been but by can could did do does for from had has have how if in into is it its
may might must no not of on or our please should so than that the their then there these this those to was were what
when where which while who why will with would you your error erro the um uma o os as de da do das dos e em no na nos
nas por para com sem que se ao aos à às é ser foi está como mais menos meu minha seu sua""".split())

# Termos da tela em português → termos dos manuais (que são em inglês).
GLOSSARY = {
    "convergência": "convergence", "convergencia": "convergence", "convergiu": "converged", "otimização": "optimization",
    "otimizacao": "optimization", "geometria": "geometry", "memória": "memory", "memoria": "memory",
    "frequência": "frequency", "frequências": "frequencies", "imaginária": "imaginary", "imaginárias": "imaginary",
    "raízes": "roots", "raizes": "roots", "estados": "states", "excitados": "excited", "excitação": "excitation",
    "solvente": "solvent", "solvatação": "solvation", "base": "basis", "estabilidade": "stability", "carga": "charge",
    "multiplicidade": "multiplicity", "espectro": "spectrum", "absorção": "absorption", "fila": "queue",
    "núcleos": "cores", "nucleos": "cores", "paralelo": "parallel", "tempo": "time", "limite": "limit",
    "ciclos": "cycles", "iterações": "iterations", "iteracoes": "iterations", "restrição": "constrain",
    "varredura": "scan", "diedro": "dihedral", "dinâmica": "dynamics", "temperatura": "temperature",
    "funcional": "functional", "dispersão": "dispersion", "orbitais": "orbitals", "naturais": "natural",
    "transição": "transition", "disco": "disk", "falhou": "failed", "abortou": "aborted",
}


# --------------------------------------------------------------------------- #
# Catálogo e pastas
# --------------------------------------------------------------------------- #

def catalog() -> list[dict]:
    return json.loads(CATALOG_FILE.read_text(encoding="utf-8"))["entries"]


def library_dir(home: Path) -> Path:
    return Path(home) / "manuais"


def _entry_dir(home: Path, entry_id: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", entry_id):
        raise ValueError(f"Identificador de manual inválido: {entry_id!r}")
    return library_dir(home) / entry_id


def _read_meta(folder: Path) -> dict | None:
    meta = folder / "manifest.json"
    return json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else None


def _entries_with_local(home: Path) -> list[dict]:
    """Catálogo + manuais importados pelo usuário (``local-*``)."""
    entries = list(catalog())
    root = library_dir(home)
    if root.is_dir():
        for folder in sorted(root.glob("local-*")):
            meta = _read_meta(folder)
            if meta and meta.get("entry"):
                entries.append(meta["entry"])
    return entries


# --------------------------------------------------------------------------- #
# Download
# --------------------------------------------------------------------------- #

def _fetch(url: str) -> bytes:
    if not url.startswith("https://"):
        raise ValueError(f"Só fontes https são aceitas: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310 - https conferido acima
        return resp.read()


def _format_of(path: str, default: str | None = None) -> str:
    ext = path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
    return {"pdf": "pdf", "md": "md", "rst": "rst", "adoc": "adoc", "html": "html", "htm": "html", "php": "html",
            "txt": "text", "tex": "tex"}.get(ext, default or "text")


def _safe_name(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", path.strip("/"))[:180] or "arquivo"


def _plan_files(entry: dict) -> list[dict]:
    """Lista de arquivos a baixar: ``{url, format, path, link}``."""
    src = entry["source"]
    if src["type"] == "file":
        return [{"url": src["url"], "format": src.get("format") or _format_of(src["url"]),
                 "path": _safe_name(src["url"].rsplit("/", 1)[-1]), "link": src["url"]}]
    if src["type"] == "files":
        return [{"url": f["url"], "format": f.get("format") or _format_of(f["url"]),
                 "path": _safe_name(f["url"].rsplit("/", 1)[-1]), "link": f["url"]} for f in src["files"]]
    if src["type"] == "github":
        repo, ref = src["repo"], src["ref"]
        tree = json.loads(_fetch(f"https://api.github.com/repos/{repo}/git/trees/{ref}?recursive=1"))
        pattern = re.compile(src["include"])
        return [{"url": f"https://raw.githubusercontent.com/{repo}/{ref}/{item['path']}",
                 "format": src.get("format") or _format_of(item["path"]), "path": _safe_name(item["path"]),
                 "link": f"https://github.com/{repo}/blob/{ref}/{item['path']}"}
                for item in tree.get("tree", []) if item.get("type") == "blob" and pattern.search(item["path"])]
    if src["type"] == "crawl":  # site de documentação (Sphinx): percorre os links internos a partir do índice
        return _crawl(src)
    raise ValueError(f"Tipo de fonte desconhecido: {src['type']}")


def _crawl(src: dict) -> list[dict]:
    import urllib.parse

    base, include = src["base"], re.compile(src["include"])
    queue: list[str] = [src["start"]]
    seen: set[str] = set()
    out: list[dict] = []
    limit = int(src.get("max_pages", 1000))
    while queue and len(out) < limit:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        data = _fetch(url)
        rel = url[len(base):]
        out.append({"url": url, "format": "html", "path": _safe_name(rel or "index.html"), "link": url, "_data": data})
        for href in re.findall(r'href="([^"#?]+)', data.decode("utf-8", "replace")):
            nxt = urllib.parse.urljoin(url, href)
            if nxt.startswith(base) and include.search(nxt[len(base):]) and nxt not in seen:
                queue.append(nxt)
        time.sleep(float(src.get("delay_s", 0.2)))  # educado com o servidor da documentação
    return out


def download(home: Path, ids: Iterable[str] | None = None, *, progress: Callable[[str, str], None] | None = None,
             index: bool = True) -> list[dict]:
    """Baixa (e indexa) os manuais pedidos; sem ``ids``, todos do catálogo. Um manual que falha não para os outros."""
    wanted = set(ids or [])
    results = []
    for entry in catalog():
        if wanted and entry["id"] not in wanted:
            continue
        eid = entry["id"]
        _PROGRESS[eid] = {"state": "baixando", "at": time.time()}
        if progress:
            progress(eid, "baixando")
        try:
            files = _plan_files(entry)
            folder = _entry_dir(home, eid)
            tmp = folder.with_name(folder.name + ".tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            stored = []
            for f in files:
                data = f.pop("_data", None) or _fetch(f["url"])
                (tmp / f["path"]).write_bytes(data)
                stored.append({**f, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            meta = {"entry": entry, "files": stored, "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            (tmp / "manifest.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
            with _LOCK:
                shutil.rmtree(folder, ignore_errors=True)
                tmp.rename(folder)
            n_chunks = index_entry(home, eid) if index else None
            _PROGRESS[eid] = {"state": "pronto", "at": time.time()}
            results.append({"id": eid, "ok": True, "files": len(stored), "bytes": sum(f["bytes"] for f in stored),
                            "chunks": n_chunks})
        except Exception as exc:  # noqa: BLE001 - rede, HTTP, disco: o motivo vai para a tela
            _PROGRESS[eid] = {"state": "falhou", "error": str(exc)[:300], "at": time.time()}
            results.append({"id": eid, "ok": False, "error": str(exc)[:300]})
        if progress:
            progress(eid, _PROGRESS[eid]["state"])
    return results


def import_file(home: Path, path: str | Path, program: str, name: str | None = None, version: str | None = None) -> dict:
    """Manual que o usuário já tem (PDF, HTML, Markdown, texto): copia para a biblioteca e indexa."""
    src = Path(path).expanduser()
    if not src.is_file():
        raise ValueError(f"Arquivo não encontrado: {src}")
    program = re.sub(r"[^a-z0-9]+", "", program.lower()) or "outro"
    eid = f"local-{program}-{re.sub(r'[^a-z0-9]+', '-', src.stem.lower()).strip('-')[:40] or 'manual'}"
    folder = _entry_dir(home, eid)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / _safe_name(src.name)
    shutil.copyfile(src, target)
    data = target.read_bytes()
    entry = {"id": eid, "program": program, "name": name or src.name, "version": version or "", "stages": [],
             "license": "arquivo do próprio usuário", "redistribute": False, "home": None,
             "source": {"type": "local", "format": _format_of(src.name)}}
    meta = {"entry": entry, "files": [{"path": target.name, "format": _format_of(src.name), "link": None,
                                       "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}],
            "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (folder / "manifest.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"id": eid, "chunks": index_entry(home, eid)}


# --------------------------------------------------------------------------- #
# Extração de texto
# --------------------------------------------------------------------------- #

def _split(section: str, location: str, text: str) -> list[tuple[str, str, str]]:
    """Trechos de até CHUNK_MAX caracteres, cortados em parágrafos."""
    text = re.sub(r"[ \t]+\n", "\n", text).strip()
    if not text:
        return []
    out, buf = [], ""
    for para in re.split(r"\n\s*\n", text):
        if buf and len(buf) + len(para) > CHUNK_MAX:
            out.append((section, location, buf.strip()))
            buf = ""
        while len(para) > CHUNK_MAX:
            out.append((section, location, para[:CHUNK_MAX]))
            para = para[CHUNK_MAX:]
        buf += para + "\n\n"
    if buf.strip():
        out.append((section, location, buf.strip()))
    return out


def looks_like_index(text: str) -> bool:
    """Página de índice remissivo ("SCF Convergence,48") ou de sumário (linhas pontilhadas até o número da página)."""
    return len(re.findall(r"[A-Za-z)],\s?\d{1,4}\b", text)) > 25 or len(re.findall(r"(?:\.\s?){6,}", text)) > 8


def extract_pdf(path: Path) -> list[tuple[str, str, str]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # opcional, como o paramiko: pip install pypdf (ou pip install polycalc[manuais])
        raise RuntimeError("Ler PDF precisa do pacote 'pypdf' (pip install pypdf).") from exc
    reader = PdfReader(str(path))
    out: list[tuple[str, str, str]] = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - página malformada não derruba o manual inteiro
            continue
        if looks_like_index(text):
            continue  # índice remissivo ou sumário: só número de página, atrapalha a busca
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        # Cabeçalho da página: a primeira linha "de título" (curta, sem ponto final) serve de seção
        section = next((ln for ln in lines[:4] if 3 < len(ln) < 90 and not ln.endswith(".") and not ln.isdigit()), "")
        out += _split(section, f"p. {i}", "\n".join(lines))
    return out


_HEADING = {
    "md": re.compile(r"^(#{1,4})\s+(.+?)\s*#*$"),
    "adoc": re.compile(r"^(={1,4})\s+(.+)$"),
}


def extract_text_markup(text: str, fmt: str) -> list[tuple[str, str, str]]:
    """Markdown, AsciiDoc, reStructuredText e LaTeX: um trecho por seção."""
    lines = text.splitlines()
    sections: list[tuple[str, list[str]]] = [("", [])]
    for i, line in enumerate(lines):
        title = None
        if fmt in _HEADING and (m := _HEADING[fmt].match(line)):
            title = m.group(2)
        elif fmt == "rst" and i + 1 < len(lines) and line.strip() and re.fullmatch(r"([=\-~^\"'*#+])\1{2,}", lines[i + 1].strip()) \
                and len(lines[i + 1].strip()) >= len(line.strip()) - 2:
            title = line.strip()
        elif fmt == "tex" and (m := re.match(r"\\(?:sub)*section\*?\{(.+?)\}", line.strip())):
            title = m.group(1)
        if title:
            sections.append((title.strip(), []))
            continue
        if fmt == "rst" and re.fullmatch(r"([=\-~^\"'*#+])\1{2,}", line.strip()):
            continue
        sections[-1][1].append(line)
    out: list[tuple[str, str, str]] = []
    for title, body in sections:
        out += _split(title, title, "\n".join(body))
    return out


class _HTMLText(HTMLParser):
    SKIP = {"script", "style", "nav", "header", "footer", "noscript", "aside", "form", "svg"}

    def __init__(self) -> None:
        super().__init__()
        self.sections: list[tuple[str, list[str]]] = [("", [])]
        self.skip = 0
        self.in_heading = False
        self.heading: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("h1", "h2", "h3", "h4"):
            self.in_heading, self.heading = True, []
        elif tag in ("p", "br", "li", "tr", "pre", "dt", "dd", "div"):
            self.sections[-1][1].append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in ("h1", "h2", "h3", "h4") and self.in_heading:
            self.in_heading = False
            self.sections.append((" ".join("".join(self.heading).replace("¶", "").split()), []))
        elif tag in ("p", "li", "pre", "dd"):
            self.sections[-1][1].append("\n\n")

    def handle_data(self, data):
        if self.skip:
            return
        (self.heading if self.in_heading else self.sections[-1][1]).append(data)


def extract_html(text: str) -> list[tuple[str, str, str]]:
    parser = _HTMLText()
    parser.feed(text)
    out: list[tuple[str, str, str]] = []
    for title, parts in parser.sections:
        body = re.sub(r"\n{3,}", "\n\n", html.unescape("".join(parts)))
        out += _split(title, title, body)
    return out


def extract_troff(text: str) -> list[tuple[str, str, str]]:
    """Páginas de manual (man): .SH vira seção, outras macros saem, \\fB e afins somem."""
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in text.splitlines():
        if line.startswith((".\\\"", "'\\\"")):
            continue
        if m := re.match(r"^\.S[HS]\s+(.*)$", line):
            sections.append((m.group(1).strip('"'), []))
            continue
        if line.startswith(".") or line.startswith("'"):
            m = re.match(r"^\.(?:B|I|BI|IB|BR|RB|IR|RI|TP|IP|TQ)\s+(.*)$", line)
            if m:
                sections[-1][1].append(m.group(1).replace('"', ""))
            elif re.match(r"^\.(PP|LP|P|sp|br)\b", line):
                sections[-1][1].append("")
            continue
        sections[-1][1].append(line)
    out: list[tuple[str, str, str]] = []
    for title, body in sections:
        text_body = re.sub(r"\\f[BIRP]|\\f\(..|\\&|\\\(..", "", "\n".join(body)).replace("\\-", "-").replace("\\e", "\\")
        out += _split(title, title, text_body)
    return out


def extract(path: Path, fmt: str) -> list[tuple[str, str, str]]:
    if fmt == "pdf":
        return extract_pdf(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    if fmt == "html":
        return extract_html(text)
    if fmt == "troff":
        return extract_troff(text)
    if fmt in ("md", "rst", "adoc", "tex"):
        return extract_text_markup(text, fmt)
    return _split("", "", text)


# --------------------------------------------------------------------------- #
# Índice
# --------------------------------------------------------------------------- #

def _connect(home: Path) -> sqlite3.Connection:
    root = library_dir(home)
    root.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(root / INDEX_NAME, timeout=30)
    con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(body, section, title, entry UNINDEXED, "
                "program UNINDEXED, location UNINDEXED, link UNINDEXED, local UNINDEXED, "
                "tokenize='porter unicode61 remove_diacritics 2')")
    con.execute("CREATE TABLE IF NOT EXISTS indexed (entry TEXT PRIMARY KEY, n INTEGER, at TEXT)")
    return con


def index_entry(home: Path, entry_id: str) -> int:
    folder = _entry_dir(home, entry_id)
    meta = _read_meta(folder)
    if not meta:
        raise ValueError(f"Manual {entry_id} não está baixado.")
    entry = meta["entry"]
    rows = []
    for f in meta["files"]:
        path = folder / f["path"]
        if not path.is_file():
            continue
        for section, location, body in extract(path, f["format"]):
            link = f.get("link")
            page = re.match(r"p\. (\d+)$", location)
            if link and page:
                link = f"{link}#page={page.group(1)}"
            # HTML de terceiros não é servido como página (rodaria scripts na origem do PolyCalc): só o link oficial
            local = None if f["format"] == "html" else (f"{f['path']}#page={page.group(1)}" if page else f["path"])
            rows.append((body, section, entry["name"], entry_id, entry["program"], location, link, local))
    with _LOCK:
        con = _connect(home)
        try:
            con.execute("DELETE FROM chunks WHERE entry = ?", (entry_id,))
            con.executemany("INSERT INTO chunks (body, section, title, entry, program, location, link, local) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            con.execute("INSERT OR REPLACE INTO indexed VALUES (?, ?, ?)",
                        (entry_id, len(rows), datetime.now(timezone.utc).isoformat(timespec="seconds")))
            con.commit()
        finally:
            con.close()
    return len(rows)


def rebuild_index(home: Path) -> dict[str, int]:
    out = {}
    root = library_dir(home)
    for folder in sorted(root.iterdir()) if root.is_dir() else []:
        if folder.is_dir() and (folder / "manifest.json").is_file():
            out[folder.name] = index_entry(home, folder.name)
    return out


def remove(home: Path, entry_id: str) -> None:
    folder = _entry_dir(home, entry_id)
    with _LOCK:
        con = _connect(home)
        try:
            con.execute("DELETE FROM chunks WHERE entry = ?", (entry_id,))
            con.execute("DELETE FROM indexed WHERE entry = ?", (entry_id,))
            con.commit()
        finally:
            con.close()
        shutil.rmtree(folder, ignore_errors=True)


def status(home: Path) -> list[dict]:
    root = library_dir(home)
    counts: dict[str, int] = {}
    if (root / INDEX_NAME).is_file():
        con = _connect(home)
        try:
            counts = dict(con.execute("SELECT entry, n FROM indexed").fetchall())
        finally:
            con.close()
    out = []
    for entry in _entries_with_local(home):
        meta = _read_meta(root / entry["id"]) if root.is_dir() else None
        out.append({**{k: entry.get(k) for k in ("id", "program", "name", "version", "stages", "license", "redistribute", "home")},
                    "downloaded": bool(meta), "downloaded_at": (meta or {}).get("downloaded_at"),
                    "files": len((meta or {}).get("files", [])), "bytes": sum(f.get("bytes", 0) for f in (meta or {}).get("files", [])),
                    "chunks": counts.get(entry["id"], 0), "progress": _PROGRESS.get(entry["id"])})
    return out


# --------------------------------------------------------------------------- #
# Busca
# --------------------------------------------------------------------------- #

def query_terms(text: str, max_terms: int = 24) -> list[str]:
    """Termos úteis de uma pergunta ou de linhas de erro: sem números soltos, caminhos e palavras vazias."""
    terms: list[str] = []
    for raw in re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9_+-]{1,40}", text or ""):
        word = raw.strip("-_+").lower()
        word = GLOSSARY.get(word, word)
        if len(word) < 2 or word in STOPWORDS or word in terms:
            continue
        terms.append(word)
        if len(terms) >= max_terms:
            break
    return terms


def _fts(terms: list[str], op: str) -> str:
    return f" {op} ".join('"' + t.replace('"', "") + '"' for t in terms)


def search(home: Path, query: str, programs: Iterable[str] | None = None, limit: int = 8) -> list[dict]:
    """Trechos mais relevantes. Pergunta curta: todos os termos (E); se nada vier, qualquer termo (OU)."""
    terms = query_terms(query)
    if not terms or not (library_dir(home) / INDEX_NAME).is_file():
        return []
    progs = [p for p in (programs or []) if p]
    where = f" AND program IN ({','.join('?' * len(progs))})" if progs else ""
    sql = ("SELECT entry, program, title, section, location, link, local, "
           "snippet(chunks, 0, '[[', ']]', ' … ', 40), bm25(chunks, 1.0, 4.0, 0.5) AS score "
           f"FROM chunks WHERE chunks MATCH ?{where} ORDER BY score LIMIT ?")
    con = _connect(home)
    try:
        rows: list = []
        for op in (("AND", "OR") if len(terms) <= 6 else ("OR",)):
            try:
                rows = con.execute(sql, (_fts(terms, op), *progs, int(limit))).fetchall()
            except sqlite3.OperationalError:
                rows = []
            if rows:
                break
    finally:
        con.close()
    return [{"entry": r[0], "program": r[1], "title": r[2], "section": r[3], "location": r[4], "link": r[5],
             "local": f"/api/manuals/file/{r[0]}/{r[6]}" if r[6] else None, "snippet": r[7], "score": round(-r[8], 3)}
            for r in rows]


SCHEDULER_PROGRAMS = {"pbs": ("torque", "openpbs", "openmpi"), "slurm": ("slurm", "openmpi")}


def excerpts_for(home: Path, stage: str | None, text: str, limit: int = 3, scheduler: str | None = None) -> list[dict]:
    """Trechos dos manuais dos programas da etapa (``None`` = log do job no escalonador) para um texto de erro.

    ``scheduler`` (do perfil do cluster) restringe o log do job ao manual do escalonador que de fato rodou."""
    programs = STAGE_PROGRAMS.get(stage or "cluster", ())
    if not stage and scheduler in SCHEDULER_PROGRAMS:
        programs = SCHEDULER_PROGRAMS[scheduler]
    try:
        return search(home, text, programs, limit)
    except Exception:  # noqa: BLE001 - a biblioteca é ajuda: nunca derruba o diagnóstico
        return []


def full_text(home: Path, entry_id: str, location: str) -> str | None:
    """Texto completo de um trecho (para a consulta à IA, que recebe mais que o resumo da busca)."""
    if not (library_dir(home) / INDEX_NAME).is_file():
        return None
    con = _connect(home)
    try:
        row = con.execute("SELECT body FROM chunks WHERE entry = ? AND location = ? LIMIT 1", (entry_id, location)).fetchone()
    finally:
        con.close()
    return row[0] if row else None


def local_file(home: Path, entry_id: str, rel: str) -> Path:
    """Caminho de um arquivo da biblioteca, sem sair da pasta do manual."""
    folder = _entry_dir(home, entry_id).resolve()
    path = (folder / rel).resolve()
    if not path.is_relative_to(folder) or not path.is_file() or path.name == "manifest.json":
        raise FileNotFoundError(rel)
    return path
