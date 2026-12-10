"""Programas externos (execução local) e perfis de acesso a clusters.

Segurança:
- os perfis ficam em ``$POLYCALC_HOME/credentials.json`` com permissão 600;
- **credenciais (senha ou frase da chave) nunca são gravadas**: nem nesse arquivo, nem no chaveiro do sistema.
  Ficam só na memória do servidor, por perfil, até o PolyCalc fechar ou o pesquisador sair (``lock_all``);
- a API nunca devolve credenciais, apenas ``unlocked``; mensagens e logs não as contêm.
- autenticação recomendada: chave SSH (``ssh``/``scp`` do sistema, BatchMode). Senha, ou chave com frase,
  exige o pacote opcional ``paramiko``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

from ..config import Settings
from ..logs import register_secret
from ..platform import os_name, restrict_permissions

TOOLS = {
    "XTB": ("xtb", "xTB (GFN-xTB)"),
    "GXTB": ("gxtb", "g-xTB"),
    "XTB4STDA": ("xtb4stda", "xtb4stda"),
    "STDA": ("stda", "stda (std2)"),
    "DFTBPLUS": ("dftb+", "DFTB+"),
    "ORCA": ("orca", "ORCA (caminho absoluto)"),
    "OBABEL": ("obabel", "Open Babel"),
    "LUMERICAL": ("fdtd-solutions", "Lumerical FDTD"),
}


def _tools_file(settings: Settings) -> Path:
    return settings.home / "tools.json"


# Achado pelo nome no PATH, um ``orca`` pode ser outro programa (no Mac do lab era o app Orca, em Electron).
# O ORCA de química sempre traz os módulos na mesma pasta do executável; sem eles, não é o ORCA.
ORCA_MODULES = ("orca_scf", "orca_scf.exe", "orca_scf_mpi", "orca_scf_mpi.exe")


def _not_orca(path: str) -> bool:
    folder = Path(path).resolve().parent
    return not any((folder / name).exists() for name in ORCA_MODULES)


def bundled_path() -> str:
    """Pastas de programas do próprio ambiente do PolyCalc (instalador stand-alone ou conda).

    Vêm antes do PATH: os programas que o instalador traz têm versão fixa, e o mesmo cálculo dá o mesmo
    resultado em qualquer máquina. Funciona sem ``conda activate`` (atalho do menu, duplo clique)."""
    prefix = Path(sys.prefix)
    folders = [Path(sys.executable).parent, prefix / "bin", prefix / "Library" / "bin", prefix / "Scripts"]
    return os.pathsep.join(dict.fromkeys(str(f) for f in folders if f.is_dir()))


def load_tools(settings: Settings) -> dict:
    path = _tools_file(settings)
    configured = json.loads(path.read_text()) if path.is_file() else {}
    bundled = bundled_path()
    out = {}
    for key, (binary, label) in TOOLS.items():
        value = configured.get(key) or ""
        resolved = shutil.which(value) if value else (shutil.which(binary, path=bundled) or shutil.which(binary))
        if value and not resolved and Path(value).is_file() and os.access(value, os.X_OK):
            resolved = value
        note = None
        # Só na busca automática: o caminho escolhido em Ambiente → Programas é decisão do pesquisador.
        if key == "ORCA" and resolved and not value and _not_orca(resolved):
            note = (f"{resolved} não é o ORCA de química: a pasta dele não tem os módulos do ORCA (orca_scf…). "
                    "Informe o caminho do ORCA em Ambiente → Programas.")
            resolved = None
        out[key] = {"label": label, "configured": value, "default_binary": binary, "resolved": resolved,
                    "found": bool(resolved), "note": note}
    return out


# Programas que só existem em alguns sistemas (o resto presume-se disponível; "faltando" é só não achar no PATH).
TOOL_SYSTEMS = {"GXTB": ("linux",)}


def tool_report(settings: Settings, system: str) -> list[dict]:
    """Programas por sistema: encontrado (com caminho), não encontrado, ou indisponível neste sistema."""
    out = []
    for key, info in load_tools(settings).items():
        if system not in TOOL_SYSTEMS.get(key, (system,)):
            state, path = "unavailable", None
        elif info["found"]:
            state, path = "found", info["resolved"]
        else:
            state, path = "missing", None
        out.append({"key": key, "label": info["label"], "state": state, "path": path,
                    "only_on": TOOL_SYSTEMS.get(key), "note": info["note"]})
    return out


def save_tools(settings: Settings, values: dict) -> dict:
    current = json.loads(_tools_file(settings).read_text()) if _tools_file(settings).is_file() else {}
    for key, value in values.items():
        if key in TOOLS:
            current[key] = (value or "").strip()
    _tools_file(settings).write_text(json.dumps(current, indent=2))
    return load_tools(settings)


def tool_env(settings: Settings) -> dict:
    env = dict(os.environ)
    for key, info in load_tools(settings).items():
        if info["resolved"]:
            env[key] = info["resolved"]
    params = Path(sys.prefix) / "share" / "stda"  # parâmetros do xtb4stda que o instalador do Linux traz
    if "XTB4STDAHOME" not in env and params.is_dir():
        env["XTB4STDAHOME"] = str(params)
    return env


# --------------------------------------------------------------------------- #
# Perfis de cluster
# --------------------------------------------------------------------------- #

PROFILE_FIELDS = ("name", "host", "port", "username", "auth", "key_path", "scheduler", "partition", "account",
                  "ntasks", "walltime", "mem", "remote_dir", "modules", "binaries", "notify_email", "env_exports",
                  "default")
_SESSION_SECRETS: dict[str, str] = {}  # o único lugar onde uma credencial existe: memória deste processo
_LOCK = threading.Lock()

try:  # pragma: no cover - opcional
    import paramiko  # type: ignore

    PARAMIKO = True
except ImportError:  # pragma: no cover
    paramiko = None
    PARAMIKO = False


def _cred_file(settings: Settings) -> Path:
    return settings.home / "credentials.json"


def _read_profiles(settings: Settings) -> dict:
    path = _cred_file(settings)
    return json.loads(path.read_text()) if path.is_file() else {}


def _write_profiles(settings: Settings, data: dict) -> None:
    path = _cred_file(settings)
    path.write_text(json.dumps(data, indent=2))
    restrict_permissions(path)


def get_password(name: str) -> str | None:
    return _SESSION_SECRETS.get(name)


def unlock(name: str, secret: str) -> None:
    """Guarda a credencial na memória, só para esta sessão. Nunca vai a disco, banco, chaveiro ou log."""
    if not secret:
        raise ValueError("Informe a senha (ou a frase da chave).")
    register_secret(secret)
    with _LOCK:
        _SESSION_SECRETS[name] = secret


def lock(name: str) -> None:
    with _LOCK:
        _SESSION_SECRETS.pop(name, None)


def lock_all() -> None:
    with _LOCK:
        _SESSION_SECRETS.clear()


def public_profile(profile: dict) -> dict:
    data = {k: profile.get(k) for k in PROFILE_FIELDS}
    data["unlocked"] = profile["name"] in _SESSION_SECRETS
    return data


def list_profiles(settings: Settings) -> list[dict]:
    return [public_profile(p) for p in _read_profiles(settings).values()]


def save_profile(settings: Settings, data: dict) -> dict:
    name = (data.get("name") or "").strip()
    if not name:
        raise ValueError("Dê um nome ao perfil.")
    if not data.get("host") or not data.get("username"):
        raise ValueError("Informe host e usuário.")
    profile = {k: data.get(k) for k in PROFILE_FIELDS}
    profile["name"] = name
    profile["port"] = int(data.get("port") or 22)
    profile["auth"] = data.get("auth") or "key"
    profile["scheduler"] = data.get("scheduler") or "slurm"
    profile["binaries"] = {k: v for k, v in (data.get("binaries") or {}).items() if k in TOOLS and v}
    from .inputs import valid_email  # import tardio: inputs não depende deste módulo

    profile["notify_email"] = (data.get("notify_email") or "").strip() or None
    if profile["notify_email"] and not valid_email(profile["notify_email"]):
        raise ValueError("E-mail de aviso inválido.")
    from .inputs import scheduler_value  # import tardio: inputs não depende deste módulo

    for key, label in (("partition", "Partição/fila"), ("account", "Conta"), ("walltime", "Tempo máximo")):
        profile[key] = scheduler_value(label, profile.get(key))
    from .inputs import scheduler_mem  # import tardio: inputs não depende deste módulo

    if "mem" not in data:  # cliente que não conhece o campo (tela antiga, script) não apaga a memória gravada
        profile["mem"] = (_read_profiles(settings).get(name) or {}).get("mem")
    profile["mem"] = scheduler_mem(profile.get("mem"))  # "64gb": vai no #PBS -l mem=
    from .inputs import parse_env_exports  # import tardio: inputs não depende deste módulo

    profile["env_exports"] = (data.get("env_exports") or "").strip() or None
    parse_env_exports(profile["env_exports"])  # recusa já ao gravar (ValueError vira mensagem na tela)
    with _LOCK:
        profiles = _read_profiles(settings)
        # "default": computador de cálculo do botão Calcular. Cliente que não manda o campo não muda a marca gravada;
        # marcar um perfil tira a marca dos outros (no máximo um padrão).
        profile["default"] = bool(data["default"]) if "default" in data else bool((profiles.get(name) or {}).get("default"))
        if profile["default"]:
            for other in profiles.values():
                other["default"] = False
        profiles[name] = profile
        _write_profiles(settings, profiles)
    if data.get("password"):  # digitada agora: vale só nesta sessão
        unlock(name, data["password"])
    return public_profile(profile)


def delete_profile(settings: Settings, name: str) -> None:
    with _LOCK:
        profiles = _read_profiles(settings)
        profiles.pop(name, None)
        _write_profiles(settings, profiles)
    lock(name)


CALC_BINARIES = ("XTB", "XTB4STDA", "STDA")  # o caminho padrão (espectro e orbitais): xTB + sTDA


def default_profile(settings: Settings) -> dict | None:
    """Computador de cálculo do botão Calcular: o perfil marcado como padrão; sem marca, o primeiro (por nome) com os
    programas do caminho padrão (xTB, xtb4stda e sTDA) apontados."""
    profiles = sorted(_read_profiles(settings).values(), key=lambda p: str(p.get("name")))
    marked = [p for p in profiles if p.get("default")]
    if marked:
        return marked[0]
    for p in profiles:
        if all((p.get("binaries") or {}).get(b) for b in CALC_BINARIES):
            return p
    return None


# Saída do ssh/scp quando a máquina não responde (rede, VPN, máquina desligada): vira "fora do ar", sem host na tela.
_OFFLINE = re.compile(r"could not resolve hostname|connection timed out|operation timed out|no route to host|"
                      r"connection refused|network is unreachable|connection closed by|kex_exchange_identification|"
                      r"host is down|unable to connect to port", re.IGNORECASE)


def is_offline(text: str) -> bool:
    return bool(_OFFLINE.search(text or ""))


_DENIED = re.compile(r"permission denied|authentication failed|auth.*fail|host key|too many authentication", re.IGNORECASE)


def scrub_remote(text: str, profile: dict | None) -> str:
    """Tira de um texto de erro (stderr do cd/tar, exceção) o que identifica a conta no cluster antes de ele ir para um
    aviso: a pasta-base do perfil (que costuma trazer /home/<usuário>), o usuário e o host. O original fica no log local."""
    if not profile:
        return text
    base = str(profile.get("remote_dir") or "").rstrip("/")
    if len(base) > 1:
        text = text.replace(base, "<pasta remota>")
    for key, neutral in (("username", "<usuário>"), ("host", "<computador de cálculo>")):
        value = str(profile.get(key) or "").strip()
        if value:
            text = re.sub(rf"(?<![\w.-]){re.escape(value)}(?![\w-])", neutral, text)
    return text


def status_error_message(exc: BaseException, profile_name: str) -> str:
    """Falha ao consultar o andamento de um job já enviado, em português e sem usuário, host ou IP (o texto do ssh vai
    só para o log local). O cálculo continua na máquina: não sugere trocar de perfil."""
    text = str(exc)
    # Avisos próprios do PolyCalc que pedem uma ação: frase própria, sem host (a original pode citar usuário@host).
    still = " O cálculo continua lá."
    if text.startswith("Informe a senha") or text.startswith("Autenticação por senha requer o pacote 'paramiko'"):
        return text + still  # sem host: desbloquear em Ambiente / instalar o paramiko
    if text.startswith("Perfil de cluster") and "não encontrado" in text:
        return text + still + " Recrie o perfil com o mesmo nome em Ambiente para acompanhar."
    if re.search(r"mudou desde a última conexão|REMOTE HOST IDENTIFICATION HAS CHANGED", text, re.IGNORECASE):
        return (f"A chave do computador de cálculo {profile_name} mudou desde a última conexão. Pode ser um servidor "
                "falso: não conectei e nenhuma senha foi enviada. Confirme com a administração da máquina antes de "
                "corrigir o known_hosts." + still)
    if re.search(r"ainda não é conhecida|not found in known_hosts|host key verification failed", text, re.IGNORECASE):
        # Sem a conferência da impressão digital, "confirme pelo terminal" vira um "yes" às cegas (servidor falso).
        return (f"A chave do computador de cálculo {profile_name} ainda não é conhecida neste computador (nenhuma "
                "senha foi enviada). Antes de aceitar, peça à administração da máquina a impressão digital "
                "(fingerprint) da chave, conecte uma vez pelo terminal (ssh), confira se é a mesma e só então "
                "responda 'yes'; depois tente de novo." + still)
    if isinstance(exc, (subprocess.TimeoutExpired, TimeoutError, ConnectionError, socket.gaierror)) or is_offline(text):
        return (f"Computador de cálculo fora do ar: não consegui falar com {profile_name} para ver o andamento. "
                "Confira a conexão de rede (e a VPN, se ela for necessária); o cálculo continua lá.")
    if _DENIED.search(text):
        return (f"O computador de cálculo {profile_name} recusou o acesso (chave ou senha). Confira o perfil em "
                "Ambiente; o cálculo continua lá.")
    return f"Não consegui ler o andamento em {profile_name}; o cálculo continua lá. Tente de novo em alguns minutos."


def offline_message(profile_name: str) -> str:
    return (f"Computador de cálculo fora do ar: não consegui falar com {profile_name}. Confira a conexão de rede "
            "(e a VPN, se ela for necessária) e tente de novo. Para usar outro computador, escolha outro perfil em "
            "Outras formas de executar.")


def get_profile(settings: Settings, name: str) -> dict:
    profile = _read_profiles(settings).get(name)
    if not profile:
        raise ValueError(f"Perfil de cluster '{name}' não encontrado.")
    return profile


# --------------------------------------------------------------------------- #
# Transporte SSH
# --------------------------------------------------------------------------- #

class RemoteError(RuntimeError):
    pass


# Busca de resultados: os arquivos completos (.gbw, densidades, cubos, temporários) ficam no cluster. O nível
# padrão ("summary") traz só o que os parsers leem; "important" soma entradas, logs e geometrias; "full" traz tudo.
# O PC da estação é pequeno, por isso o padrão é o menor. Teto por arquivo nos dois primeiros níveis.
FETCH_PATTERNS = {
    "summary": (".polycalc_*", ".not_applicable", "NOT_CONVERGED", "xtb.out", "props.out", "props_alpb_*.out", "xtbopt.xyz",
                "dft.out", "dft.xyz", "geom.xyz", "tddft.out", "*.nto", "*stda.out", "stda_*.out", "*spectrum.dat", "tda.dat", "tda_*.dat",
                "detailed.out", "band.out", "dftb.out", "md.out", "md.inp", "xtb.trj", "xtbscan.log", "dihedral.json",
                # R6 (Venustas): o quadrupolo na geometria centrada (#46) é lido de quad.out e conferido em
                # quad/input.xyz; o motivo de não ter centrado fica no xtb.err. Sem os três, o cálculo remoto padrão
                # voltava com o aviso de origem.
                "quad.out", "quad/input.xyz", "xtb.err",
                # Portão de frequências: o caráter de cada modo imaginário é lido da saída da hessiana do xtb.
                "g98.out",
                # Reotimização deslocada: a partida que o xtb gravou, para o RMSD partida × fim do portão C.
                "hess/xtbhess.xyz",
                # Teste de sensibilidade à partida: a lista de torções; sens/*/xtb.out e xtbopt.xyz já vêm pelo nome.
                "sens_torsions.txt"),
    "important": (".polycalc_*", ".not_applicable", "NOT_CONVERGED", "*.out", "*.err", "*.log", "*.xyz", "*.inp", "*.dat",
                  "*.hsd", "*.trj", "*.json", "sens_torsions.txt"),
    "full": None,
}
# Só depois de uma falha (E17), e não é escolha do usuário: logs de erro do programa e do escalonador.
# hess*/hess.out: onde o --ohess do xTB diz por que parou (SCC, memória); só vem depois de uma falha.
DIAGNOSIS_PATTERNS = (".polycalc_status", "*.err", "*.log", "slurm-*.out", "pc-*.o*", "hess/hess.out", "hess2/hess.out")
RESULT_MAX_MB = 20


def fetch_results(conn, remote: str, local_parent: Path, level: str = "summary", max_mb: int = RESULT_MAX_MB) -> int:
    """Baixa de ``remote`` (um tar.gz montado no cluster) para ``local_parent`` o que o nível pede; devolve os bytes."""
    import io
    import tarfile

    levels = {**FETCH_PATTERNS, "diagnosis": DIAGNOSIS_PATTERNS}
    if level not in levels:
        raise ValueError(f"Nível de extração desconhecido: {level}")
    remote_path = Path(remote)
    patterns = levels[level]
    if patterns is None:
        pack = f"tar czf - {shlex.quote(remote_path.name)}"
    else:
        # Padrão com "/" casa o fim do caminho (-path), não só o nome: "quad/input.xyz" não traz os outros input.xyz.
        names = " -o ".join(f"-path {shlex.quote('*/' + p)}" if "/" in p else f"-name {shlex.quote(p)}" for p in patterns)
        pack = (f"find {shlex.quote(remote_path.name)} -type f \\( {names} \\) -size -{max_mb * 1024}k -print0 "
                "| tar czf - --null -T -")
    code, data, err = conn.run_bytes(f"cd {shlex.quote(str(remote_path.parent))} && {pack}")
    if code:
        raise RemoteError(f"Falha ao buscar resultados: {err.strip() or code}")
    local_parent.mkdir(parents=True, exist_ok=True)
    base = local_parent.resolve()
    # filter="data" (Python 3.10.12+, 3.11.4+, 3.12): o próprio tarfile recusa caminho absoluto, fora da pasta e
    # link, e tira setuid e escrita de grupo/outros. Fica junto da conferência abaixo, que vale também onde não há
    # o filtro (Custos, #69).
    data_filter = hasattr(tarfile, "data_filter")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile() or not (base / member.name).resolve().is_relative_to(base):
                continue  # só arquivos comuns, e nunca fora da pasta de destino
            if data_filter:
                tar.extract(member, local_parent, filter="data")
            else:  # pragma: no cover - Python 3.10/3.11 sem a correção de segurança do tarfile
                tar.extract(member, local_parent)
    return len(data)


class SystemSSH:
    """ssh/scp do sistema com chave (sem senha, BatchMode)."""

    def __init__(self, profile: dict):
        self.p = profile
        self.target = f"{profile['username']}@{profile['host']}"
        # yes, não accept-new: servidor desconhecido é recusado; a primeira chave é confirmada pelo terminal (revisão de segurança A4)
        self.base = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=20"]
        if profile.get("key_path"):
            self.base += ["-i", os.path.expanduser(profile["key_path"])]
        if os_name() != "windows":  # vários comandos seguidos usam uma conexão só (o OpenSSH do Windows não tem isso)
            self.base += ["-o", "ControlMaster=auto", "-o", "ControlPath=/tmp/polycalc-ssh-%C", "-o", "ControlPersist=120"]

    def run(self, command: str, timeout: int = 120) -> tuple[int, str, str]:
        proc = subprocess.run(["ssh", "-p", str(self.p["port"]), *self.base, self.target, command],
                              capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr

    def put_dir(self, local: Path, remote_parent: str) -> None:
        code, _, err = self.run(f"mkdir -p {shlex.quote(remote_parent)}")
        if code:
            raise RemoteError(f"Não foi possível criar {remote_parent}: {err.strip()}")
        proc = subprocess.run(["scp", "-r", "-P", str(self.p["port"]), *self.base, str(local),
                               f"{self.target}:{remote_parent}/"], capture_output=True, text=True, timeout=3600)
        if proc.returncode:
            raise RemoteError(f"Falha no envio (scp): {proc.stderr.strip()}")

    def run_bytes(self, command: str, timeout: int = 3600) -> tuple[int, bytes, str]:
        proc = subprocess.run(["ssh", "-p", str(self.p["port"]), *self.base, self.target, command],
                              capture_output=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr.decode(errors="replace")

    def get_results(self, remote: str, local_parent: Path, level: str = "summary") -> int:
        return fetch_results(self, remote, local_parent, level)


class ParamikoSSH:  # pragma: no cover - depende de paramiko
    """Autenticação por senha (ou chave com senha) via paramiko."""

    def __init__(self, profile: dict, password: str | None):
        # A chave do servidor é conferida no known_hosts do computador antes de a senha sair (E11-S05, AC-11-6):
        # sem isso, um servidor falso na rede receberia a senha do cluster.
        host, port, user = profile["host"], int(profile["port"]), profile["username"]
        self.client = paramiko.SSHClient()
        known = os.path.expanduser("~/.ssh/known_hosts")
        if os.path.isfile(known):
            self.client.load_host_keys(known)
        self.client.set_missing_host_key_policy(paramiko.RejectPolicy())
        try:
            self.client.connect(host, port=port, username=user, password=password,
                                key_filename=os.path.expanduser(profile["key_path"]) if profile.get("key_path") else None,
                                timeout=20, allow_agent=False, look_for_keys=False)
        except paramiko.BadHostKeyException as exc:
            raise RemoteError(f"A chave do servidor {host} mudou desde a última conexão. Pode ser um servidor falso: "
                              "não conectei e a senha não foi enviada. Confirme com a administração do computador de cálculo antes "
                              "de corrigir o known_hosts.") from exc
        except paramiko.SSHException as exc:
            if "not found in known_hosts" not in str(exc):
                raise
            raise RemoteError(f"A chave do servidor {host} ainda não é conhecida neste computador (a senha não foi "
                              f"enviada). Confirme uma vez pelo terminal: ssh -p {port} {user}@{host} , confira a "
                              "impressão digital, responda 'yes' e tente de novo no PolyCalc.") from exc
        self.sftp = self.client.open_sftp()

    def run(self, command: str, timeout: int = 120):
        _, stdout, stderr = self.client.exec_command(command, timeout=timeout)
        code = stdout.channel.recv_exit_status()
        return code, stdout.read().decode(), stderr.read().decode()

    def put_dir(self, local: Path, remote_parent: str) -> None:
        self.run(f"mkdir -p {shlex.quote(remote_parent)}")
        for path in sorted(local.rglob("*")):
            rel = path.relative_to(local.parent).as_posix()
            target = f"{remote_parent}/{rel}"
            if path.is_dir():
                self.run(f"mkdir -p {shlex.quote(target)}")
            else:
                self.run(f"mkdir -p {shlex.quote(str(Path(target).parent))}")
                self.sftp.put(str(path), target)

    def run_bytes(self, command: str, timeout: int = 3600) -> tuple[int, bytes, str]:
        _, stdout, stderr = self.client.exec_command(command, timeout=timeout)
        data = stdout.read()
        return stdout.channel.recv_exit_status(), data, stderr.read().decode(errors="replace")

    def get_results(self, remote: str, local_parent: Path, level: str = "summary") -> int:
        return fetch_results(self, remote, local_parent, level)

    def close(self) -> None:
        """Custos (#57 r1): o paramiko não fecha sozinho; sem isto, cada consulta deixava uma sessão SSH e SFTP aberta."""
        for part in (self.sftp, self.client):
            try:
                part.close()
            except Exception:  # noqa: BLE001 - conexão já caída: nada a fechar
                pass


def close(conn) -> None:
    """Fecha a conexão quando ela tem ``close`` (paramiko). O ssh do sistema fecha sozinho (ControlPersist)."""
    closer = getattr(conn, "close", None)
    if callable(closer):
        try:
            closer()
        except Exception as exc:  # noqa: BLE001 - fechar não pode derrubar quem consultou
            logging.getLogger("polycalc.pipeline").warning("falha ao fechar a conexão: %s", exc)


def connect(profile: dict):
    secret = get_password(profile["name"])
    if profile.get("auth") == "password":
        if not secret:
            raise RemoteError(f"Informe a senha do perfil '{profile['name']}' nesta sessão (Ambiente → perfis → desbloquear). "
                              "Ela fica só na memória e não é gravada.")
        if not PARAMIKO:
            raise RemoteError("Autenticação por senha requer o pacote 'paramiko' (pip install paramiko). "
                              "Recomendado: usar chave SSH.")
        return ParamikoSSH(profile, secret)
    if secret and PARAMIKO:  # chave protegida por frase: a frase digitada nesta sessão abre a chave
        return ParamikoSSH(profile, secret)
    return SystemSSH(profile)


# --------------------------------------------------------------------------- #
# Guia de instalação (tela "Instalação"; Linux primeiro)
# --------------------------------------------------------------------------- #

# v1: macOS e Linux. O suporte a Windows (run.ps1) fica guardado, fora da tela.
GUIDE_SYSTEMS = ("linux", "macos")


def _step(text: str, command: str | None = None) -> dict:
    return {"text": text, "command": command}


_CONDA = "No terminal, com o ambiente do PolyCalc ativo (conda activate polycalc):"
_PATH_HINT = "Se o programa ficar fora do PATH, informe o caminho completo em Ambiente → Programas."

BASE_GUIDE = {
    "linux": [
        _step("Instale o Miniforge (conda) para o seu usuário: https://github.com/conda-forge/miniforge"),
        _step("Na pasta do PolyCalc, crie o ambiente (fixa o RDKit 2025.09.3 de referência):",
              "conda env create -f environment.yml"),
        _step("Ative o ambiente e instale o PolyCalc:", 'conda activate polycalc && pip install -e ".[dev]"'),
        _step("Confira o que foi encontrado neste computador:", "polycalc check"),
        _step("Inicie e abra http://127.0.0.1:8765 no navegador:", "polycalc serve"),
    ],
    "macos": [
        _step("Mesmos passos do Linux, com o Miniforge para macOS (Apple Silicon ou Intel)."),
        _step("Crie o ambiente, instale e inicie:",
              'conda env create -f environment.yml && conda activate polycalc && pip install -e ".[dev]" && polycalc serve'),
    ],
}

# Fontes: páginas oficiais de cada programa. Os comandos de conda usam o canal conda-forge.
PROGRAM_GUIDE: dict[str, dict] = {
    "XTB": {
        "used_for": "Otimização de geometria, IP/EA verticais e dinâmica molecular.",
        "stages": ["xtb", "md"], "license": "Livre (LGPL).", "check": "xtb --version",
        "steps": {
            "linux": [_step(_CONDA, "conda install -c conda-forge xtb"), _step(_PATH_HINT)],
            "macos": [_step(_CONDA, "conda install -c conda-forge xtb")],
        },
    },
    "XTB4STDA": {
        "used_for": "Função de onda sTDA-xTB, primeiro passo dos estados excitados sTDA.",
        "stages": ["stda"], "license": "Livre (LGPL).", "check": "xtb4stda --version",
        "steps": {
            "linux": [
                _step("Baixe o executável xtb4stda em https://github.com/grimme-lab/stda/releases e torne-o executável:",
                      "chmod +x xtb4stda"),
                _step("Copie os arquivos de parâmetros .param_stda1.xtb e .param_stda2.xtb (mesma página) para a sua pasta pessoal."),
                _step("Aponte a variável XTB4STDAHOME para a pasta dos parâmetros:", 'export XTB4STDAHOME="$HOME"'),
                _step(_PATH_HINT),
            ],
            "macos": [_step("Não há executável oficial para macOS: rode esta etapa no Linux ou no computador de cálculo.")],
        },
    },
    "STDA": {
        "used_for": "Espectro de excitações sTDA / sTD-DFT (segundo passo, depois do xtb4stda).",
        "stages": ["stda"], "license": "Livre (LGPL).", "check": "stda -h",
        "steps": {
            "linux": [
                _step("Baixe o executável stda em https://github.com/grimme-lab/stda/releases e torne-o executável:",
                      "chmod +x stda"),
                _step(_PATH_HINT),
            ],
            "macos": [_step("Não há executável oficial para macOS: rode esta etapa no Linux ou no computador de cálculo.")],
        },
    },
    "DFTBPLUS": {
        "used_for": "Cálculo tight-binding DFTB (molécula ou célula periódica).",
        "stages": ["dftb"], "license": "Livre (LGPL).", "check": "dftb+ --version",
        "steps": {
            "linux": [
                _step(_CONDA, "conda install -c conda-forge dftbplus"),
                _step("Baixe o conjunto Slater–Koster (ex.: 3ob-3-1) em https://dftb.org/parameters e informe a pasta "
                      "no campo 'Pasta dos arquivos .skf' da etapa."),
            ],
            "macos": [_step(_CONDA, "conda install -c conda-forge dftbplus"),
                      _step("Baixe o conjunto Slater–Koster em https://dftb.org/parameters.")],
        },
    },
    "ORCA": {
        "used_for": "DFT e TD-DFT.",
        "stages": ["dft", "tddft"], "license": "Gratuito para uso acadêmico, com cadastro.", "check": "orca (mostra a ajuda)",
        "steps": {
            "linux": [
                _step("Cadastre-se e baixe o ORCA 6 para Linux em https://orcaforum.kofo.mpg.de (instituição acadêmica)."),
                _step("Descompacte numa pasta sua, por exemplo ~/programas/orca."),
                _step("Para rodar em paralelo, instale a versão do OpenMPI indicada nas notas da versão do ORCA."),
                _step("Em Ambiente → Programas, informe o caminho completo do executável (o ORCA paralelo exige isso)."),
            ],
            "macos": [_step("Baixe o ORCA 6 para macOS no mesmo site e informe o caminho completo em Ambiente → Programas.")],
        },
    },
    "OBABEL": {
        "used_for": "Só para o campo de força GAFF na pré-otimização. Opcional.",
        "stages": ["ff"], "license": "Livre (GPL).", "check": "obabel -V", "optional": True,
        "steps": {s: [_step(_CONDA, "conda install -c conda-forge openbabel")] for s in GUIDE_SYSTEMS},
    },
    "GXTB": {
        "used_for": "Método g-xTB na etapa xTB. Opcional; só existe para Linux.",
        "stages": ["xtb"], "license": "Livre para uso acadêmico.", "check": "gxtb -h", "optional": True,
        "steps": {
            "linux": [
                _step("Baixe o executável em https://github.com/grimme-lab/g-xtb e torne-o executável:", "chmod +x gxtb"),
                _step("Copie os arquivos de parâmetros para a sua pasta pessoal, como descrito no README do g-xTB."),
                _step(_PATH_HINT),
            ],
        },
    },
}


def install_guide(settings: Settings, system: str) -> dict:
    """Programas de cálculo, para que servem, se foram encontrados aqui e como instalar em cada sistema."""
    programs = [{**row, **PROGRAM_GUIDE[row["key"]], "optional": PROGRAM_GUIDE[row["key"]].get("optional", False)}
                for row in tool_report(settings, system) if row["key"] in PROGRAM_GUIDE]
    shown = system if system in GUIDE_SYSTEMS else GUIDE_SYSTEMS[0]  # sistema fora da v1: mostra o guia do Linux
    return {"os": shown, "systems": list(GUIDE_SYSTEMS), "base": BASE_GUIDE, "programs": programs,
            "cluster": "Para enviar cálculos a um computador de cálculo, este computador precisa do cliente SSH (já vem no Linux e no macOS) "
                       "e, se o acesso exigir, da VPN conectada. Os acessos ficam em Ambiente → Perfis de acesso."}
