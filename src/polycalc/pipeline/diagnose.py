"""Diagnóstico das saídas de um pacote e plano de correção (E17-S01).

``diagnose`` lê as saídas das etapas que falharam (``.out``, ``.err``, logs) e o log do Slurm/PBS na raiz do pacote,
e devolve um ``Diagnosis`` por erro reconhecido. ``plan`` transforma os diagnósticos numa configuração nova.

Regra de ouro: só é automática a correção que não muda o resultado convergido — ajuda numérica (SCF, ciclos de
otimização, retomada da última geometria) ou recurso (memória, núcleos, tempo de fila). O que muda o modelo
(multiplicidade, base, funcional) ou depende do ambiente (programa ausente, disco cheio) fica para o pesquisador.

Mensagens reconhecidas: ORCA 5/6, xtb 6, OpenMPI, Slurm (slurmstepd) e PBS/Torque.
"""

from __future__ import annotations

import copy
import re
import shlex
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..files import is_within
from ..parsers.execution import clean_text
from . import inputs
from .schema import STABILITY_DROP_PARAM, STABILITY_DROP_REASON, drop_message_errors, drop_messages

MAX_AUTO_RETRIES = 2          # o terceiro reenvio é sempre do pesquisador
WALLTIME_CEILING_H = 168.0    # uma semana: acima disso nenhuma fila dos clusters do lab aceita
TAIL_BYTES = 256_000          # os erros ficam no fim das saídas; não lê arquivos de centenas de MB inteiros
ORCA_STAGES = ("dft", "tddft")
RERUN = ("failed", "running", "skipped")


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    category: str                      # scf | memoria | otimizacao | fila | ambiente | entrada | modelo | etapa
    pattern: str
    explanation: str
    fix: str                           # o que a correção faz (ou o que o pesquisador deve fazer)
    auto: bool
    stages: tuple[str, ...] | None = None   # None = qualquer etapa; () = só no log do job (raiz do pacote)
    states: tuple[str, ...] = ()            # estados do escalonador que também disparam a regra
    extract: str | None = None              # número a guardar em ``Diagnosis.data`` (grupo 1)
    context: int = 0                        # linhas seguintes que entram na evidência


# Arquivos lidos em cada etapa quebrada; hess*/ é o --ohess do xTB (um SCC que não converge ali também tem correção)
STAGE_LOGS = ("*.out", "*.err", "*.log", "hess*/hess.out", "hess*/hess.err")

# Frases do ORCA para "o SCF não convergiu" (aplicadas sem diferenciar maiúsculas); a conferência "mesma função de
# onda" usa a mesma constante, sem depender do nome da regra.
ORCA_SCF_FAILED = r"SCF NOT CONVERGED|wavefunction IS NOT (FULLY )?CONVERGED|The SCF did not converge"

RULES: tuple[Rule, ...] = (
    Rule("orca_scf", "SCF do ORCA não convergiu", "scf", ORCA_SCF_FAILED,
         "O ciclo autoconsistente não chegou ao critério de convergência. Comum em sistemas conjugados "
         "doador–aceitador com gap pequeno.",
         "Liga SlowConv e MaxIter 500; se falhar de novo, VerySlowConv, MaxIter 1000 e DIIS maior. "
         "Só muda o caminho até a convergência, não o resultado.", True, ORCA_STAGES),
    Rule("orca_memory", "ORCA sem memória", "memoria",
         r"not enough memory|increase MaxCore|Not enough memory available",
         "A memória por núcleo (%maxcore) não basta para esta etapa.",
         "Metade dos núcleos com o dobro de MaxCore: a memória total do nó fica a mesma.", True, ORCA_STAGES),
    Rule("orca_geom", "Otimização do ORCA não convergiu", "otimizacao",
         r"did not converge but reached the maximum number of\s*(optimization cycles)?",
         "A otimização de geometria esgotou os ciclos antes de convergir.",
         "Aumenta o MaxIter da geometria (200, depois 500) e recomeça da última geometria (dft.xyz).", True,
         ("dft",)),
    Rule("mpi_slots", "Mais processos MPI que núcleos pedidos", "fila",
         r"not enough slots available",
         "O %pal nprocs pede mais processos do que os núcleos reservados no job.",
         "Ajusta o nprocs ao número de núcleos do perfil de acesso.", True, ORCA_STAGES),
    Rule("orca_multiplicity", "Multiplicidade impossível", "modelo",
         r"multiplicity \(\d+\) is (odd|even) and number of electrons \(\d+\) is (odd|even)",
         "Carga, multiplicidade e número de elétrons não combinam. Num oligômero neutro de camada fechada isso "
         "costuma indicar átomos a menos na geometria: confira a guarda de valência e a fórmula.",
         "Confira a geometria e só então a carga/multiplicidade. Não é corrigido sozinho: muda o modelo.", False,
         ORCA_STAGES),
    Rule("orca_keyword", "Palavra-chave desconhecida no input do ORCA", "entrada",
         r"UNRECOGNIZED OR DUPLICATED KEYWORD|INPUT ERROR",
         "O ORCA recusou uma palavra da linha '!' ou de um bloco '%' (erro de digitação ou repetida).",
         "Corrija as palavras-chave extras da etapa.", False, ORCA_STAGES, context=2),
    Rule("xtb_opt", "Otimização do xTB não convergiu", "otimizacao",
         r"FAILED TO CONVERGE GEOMETRY OPTIMIZATION|geometry optimization did not converge",
         "A otimização esgotou os ciclos. Oligômeros longos e flexíveis costumam precisar de mais.",
         "Dobra os ciclos de otimização e recomeça da última geometria (xtblast.xyz).", True, ("xtb",),
         extract=r"max\. optcycles\s+(\d+)"),
    Rule("xtb_scc", "SCC do xTB não convergiu", "scf",
         r"Self consistent charge iterator did not converge|SCC (is )?not converged",
         "As cargas autoconsistentes não convergiram nas iterações permitidas.",
         "Dobra as iterações do SCC (até 5000). Subir a temperatura eletrônica muda o resultado e fica para você.",
         True, ("xtb", "md")),
    Rule("stda_params", "Parâmetros do xtb4stda não encontrados", "ambiente",
         r"param_stda[12]\.xtb",
         "O xtb4stda não achou os arquivos .param_stda1.xtb/.param_stda2.xtb.",
         "Instale os parâmetros e aponte XTB4STDAHOME (Ambiente → Instalação).", False, ("stda",)),
    Rule("dftb_sk", "Arquivos Slater–Koster não encontrados", "ambiente",
         r"\.skf",
         "O DFTB+ não achou um arquivo .skf do conjunto escolhido.",
         "Confira a pasta dos arquivos .skf da etapa.", False, ("dftb",)),
    Rule("dftb_scc", "SCC do DFTB+ não convergiu", "scf",
         r"SCC is NOT converged",
         "O ciclo SCC do DFTB+ esgotou as iterações.",
         "Aumente MaxSccIterations ou a temperatura de Fermi no dftb_in.hsd.", False, ("dftb",)),
    Rule("walltime", "Tempo da fila esgotado", "fila",
         r"DUE TO TIME LIMIT|walltime \d+ exceeded limit|job killed: walltime",
         "O job passou do tempo pedido ao escalonador e foi interrompido.",
         "Dobra o tempo pedido (teto de 168 h). O que já terminou não roda de novo.", True, (),
         states=("TIMEOUT", "DEADLINE")),
    Rule("node_memory", "Memória do nó esgotada", "memoria",
         r"oom-kill|Out Of Memory|exceeded (memory|mem) limit|job killed: (mem|vmem|pmem)",
         "O processo passou da memória do nó e o escalonador o encerrou. O ORCA usa mais que o %maxcore.",
         "Reduz o MaxCore das etapas do ORCA para 75%.", True, (), states=("OUT_OF_MEMORY",)),
    Rule("node_failure", "Falha do nó ou preempção", "fila",
         r"DUE TO NODE FAILURE|DUE TO PREEMPTION",
         "O nó caiu ou o job foi preemptado; o cálculo em si não errou.",
         "Reenvia sem mudar nada.", True, (), states=("NODE_FAIL", "PREEMPTED", "BOOT_FAIL")),
    Rule("busy", "Computador de cálculo ocupado", "fila",
         r"POLYCALC_BUSY",
         "O computador de cálculo continuou ocupado e este cálculo não rodou (o programa esperou a vez e saiu com o "
         "código 75). O cálculo em si não errou.",
         "Tenta de novo sem mudar nada; o que já terminou não roda de novo.", True, None),
    Rule("freq_reject", "Geometria reprovada no portão de frequências", "otimizacao",
         r"POLYCALC_FREQ_REJECT",
         "A análise de frequências achou mais modos imaginários do que esta etapa aceita. A geometria não foi usada nas "
         "etapas seguintes.",
         "Abra o cálculo importado: a mensagem que começa com “Portão C” (xTB) ou “Portão D” (DFT) mostra os valores e o "
         "caráter de cada modo. Reenviar sem mudar nada dá o mesmo resultado: faça um novo cálculo partindo de outra "
         "geometria ou, se o seu critério permitir, com outro limite em Avançado.", False, ("xtb", "dft")),
    # Troca de geometria recusada (pipeline.swap_guard): a etapa voltou para a geometria anterior. Quando o portão também
    # reprova, vale esta: a decisão pedida é sobre a troca.
    Rule("swap_reject", "Troca de geometria recusada", "otimizacao",
         r"POLYCALC_SWAP_REJECT",
         "Depois da reotimização a partir da geometria distorcida, a geometria nova não passou numa das conferências "
         "(mesmas ligações, torções entre anéis do mesmo lado, energia final não mais alta que a anterior). Ela não "
         "substituiu a anterior: a etapa parou na geometria anterior, e a nova ficou na pasta troca_recusada para conferir.",
         "A linha acima diz qual conferência falhou. Reenviar sem mudar nada dá o mesmo resultado. O que rodar na "
         "geometria anterior sai marcado como provisório até ser refeito numa geometria nova.", False, ("xtb",)),
    # Sem frequências na saída: o programa parou antes. Quando outra regra explica a parada (memória, SCF, SCC), ela vale.
    Rule("freq_missing", "Frequências não gravadas", "otimizacao",
         r"POLYCALC_FREQ_MISSING",
         "A análise de frequências foi pedida, mas a saída não trouxe as frequências: o programa parou antes de gravá-las. "
         "A geometria não foi usada nas etapas seguintes.",
         "Veja o fim dos arquivos .out e .err desta etapa (no xTB, os da pasta hess ou hess2) para saber por que o programa "
         "parou.", False, ("xtb", "dft")),
    Rule("no_result", "Etapa terminou sem resultado", "fila",
         r"POLYCALC_NO_RESULT",
         "Esta etapa não deixou o arquivo de resultado (o programa saiu sem gravá-lo, ou a etapa não chegou ao fim). "
         "Ela não conta como concluída.",
         "Roda a etapa de novo sem mudar nada; o que já terminou não roda de novo. Se voltar a acontecer, leia as "
         "últimas linhas da saída da etapa.", True, None),
    # Marcador de aborto do run_stage: a etapa foi morta por um sinal (código 129 a 192). Cede à causa do job (tempo da
    # fila, memória do nó) e a qualquer outra regra da etapa que explique a parada.
    Rule("aborted", "Etapa interrompida por sinal", "etapa",
         r"POLYCALC_ABORTED",
         "O programa desta etapa foi encerrado por um sinal antes do fim: falta de memória, proteção contra "
         "superaquecimento da máquina, tempo esgotado ou alguém o interrompeu (kill, Ctrl+C). O que ela gravou ficou pela metade e não conta como "
         "concluído: a etapa fica para refazer.",
         "Roda a etapa de novo sem mudar nada; o que já terminou não roda de novo. No pacote, rode `bash run.sh` outra "
         "vez. Se a interrupção se repetir, resolva a causa antes (memória, temperatura ou tempo da máquina).", True, None),
    # Aviso do run_stage: a etapa saiu com erro depois de gravar o resultado principal. É a regra mais genérica: cede a
    # qualquer outra da etapa que explique a parada. A evidência é a última linha útil das saídas, não o aviso.
    Rule("step_failed", "A etapa parou no meio", "etapa",
         r"POLYCALC_STEP_FAILED",
         "A etapa saiu com erro depois de já ter gravado o arquivo de resultado: um passo seguinte dentro dela falhou "
         "(por exemplo, o IP/EA vertical depois da otimização do xTB) ou o programa foi interrompido no meio (tempo "
         "esgotado, falta de memória). Ela não conta como concluída. A última linha útil das saídas está abaixo.",
         "Esta falha não tem correção automática, por isso não há botão de reenvio. Leia a última linha e o fim do "
         "arquivo indicado para saber o que parou. Se foi um passo opcional (como o IP/EA vertical), desligue-o ao "
         "criar o próximo pipeline. No pacote, depois de resolver a causa, rode `bash run.sh` outra vez: roda só esta "
         "etapa e as puladas; o que já terminou não roda de novo.",
         False, None),
    Rule("missing_program", "Programa não encontrado", "ambiente",
         r"command not found|cannot open shared object file",
         "O executável (ou uma biblioteca dele) não está no PATH do nó.",
         "Confira os módulos e os caminhos dos programas no perfil de acesso.", False),
    Rule("disk_full", "Disco cheio ou cota excedida", "ambiente",
         r"No space left on device|Disk quota exceeded",
         "O cálculo não conseguiu gravar arquivos.",
         "Libere espaço na pasta de trabalho do computador de cálculo (os .gbw e .tmp costumam ser os maiores).", False),
    Rule("segfault", "Programa abortou (falha de segmentação)", "ambiente",
         r"Segmentation fault|SIGSEGV|forrtl: severe",
         "O programa abortou. Em xTB/ORCA costuma ser pilha (stack) ou memória insuficiente.",
         "Confira a memória pedida ao nó e os limites de pilha (OMP_STACKSIZE, ulimit -s).", False),
)
# Retirar a análise de estabilidade só com uma mensagem literal da lista que o pesquisador escreveu na etapa
# (``stability_drop_messages``): o código de saída não basta, e a regra fica fora de RULES porque não tem padrão fixo.
STABILITY_DROP = Rule(
    "stability_drop", "Análise de estabilidade retirada pela mensagem da saída", "scf", r"$^",
    "A saída trouxe, palavra por palavra, uma das mensagens que você listou na etapa para retirar a análise de "
    "estabilidade do SCF.",
    "Repete a etapa sem a análise de estabilidade, a partir da entrada original (não da última geometria), e guarda a "
    "mensagem nos parâmetros do cálculo (stability_dropped_because).", True, ORCA_STAGES)
RULES_BY_ID = {r.id: r for r in (*RULES, STABILITY_DROP)}
# Uma destas causas na mesma etapa (ou a memória do nó no log do job) para a escada do SCF: o término anormal não foi
# falha de convergência, e descer de degrau só esconderia a causa.
LADDER_STOPPERS = ("orca_memory", "orca_keyword", "orca_multiplicity", "disk_full", "node_memory", "missing_program",
                   "segfault")
UNKNOWN = Rule("unknown", "Falha sem assinatura conhecida", "desconhecido", r"$^",
               "Nenhuma mensagem de erro conhecida apareceu nas saídas. As últimas linhas estão abaixo.",
               "Leia as últimas linhas; a consulta à IA pode ajudar a interpretar.", False)
JOB_LOGS = ("run.log", "polycalc-*.log", "slurm-*.out", "pc-*.o*", "*.e[0-9]*")


@dataclass
class Diagnosis:
    rule: str
    title: str
    category: str
    stage: str | None
    mol_dir: str | None
    file: str | None
    evidence: str
    explanation: str
    fix: str
    auto: bool
    targets: list[str] = field(default_factory=list)   # etapas que a correção altera
    data: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return asdict(self)


def _tail(path: Path) -> str:
    try:
        with path.open("rb") as fh:
            size = path.stat().st_size
            fh.seek(max(0, size - TAIL_BYTES))
            return fh.read().decode(errors="replace")
    except OSError:
        return ""


def _match(rule: Rule, text: str) -> tuple[str, dict] | None:
    m = re.search(rule.pattern, text, re.I)
    if not m:
        return None
    lines = text.split("\n")   # só "\n" quebra linha, como na contagem abaixo (um "\r" solto não desloca a evidência)
    start = text.count("\n", 0, m.start())
    evidence = " / ".join(l.strip() for l in lines[start:start + 1 + rule.context] if l.strip())[:300]
    data = {}
    if rule.extract:
        found = re.search(rule.extract, text, re.I)
        if found:
            data["value"] = int(found.group(1))
    return evidence, data


def _status(root: Path, mol: str, sid: str) -> str:
    f = root / mol / inputs.STAGE_DIRS[sid] / ".polycalc_status"
    return f.read_text().strip() if f.is_file() else "pending"


def _make(rule: Rule, stage, mol, file, evidence, targets, data=None) -> Diagnosis:
    return Diagnosis(rule.id, rule.title, rule.category, stage, mol, file, evidence, rule.explanation, rule.fix,
                     rule.auto, list(targets), dict(data or {}))


def _last_lines(folder: Path, root: Path) -> tuple[str | None, str]:
    files = sorted(folder.glob("*.err"), key=lambda p: -p.stat().st_size) + sorted(folder.glob("*.out"))
    for f in files:
        lines = [l for l in _tail(f).splitlines() if l.strip()]
        if lines:
            return f.relative_to(root).as_posix(), "\n".join(lines[-15:])
    return None, "(nenhuma saída escrita: o programa pode nem ter começado)"


# Saídas onde procurar a última linha útil de um passo que falhou (os avisos do próprio PolyCalc ficam de fora).
STEP_LOGS = ("*.err", "*.out", "*.log", "*/*.err", "*/*.out")
USEFUL = re.compile(r"[^\W_]")   # linha com ao menos uma letra ou um número (molduras de "*" e "-" não contam)
STEP_ORDER = re.compile(r"^saidas:(.*)$", re.M)
STEP_NAME = re.compile(r"^(?:[A-Za-z0-9_.-]+/)?[A-Za-z0-9_.-]+$")   # "props.out" ou "hess2/hess.err", nada além


def _step_outputs(folder: Path, notice: str) -> list[Path]:
    """Saídas da etapa, da mais recente para a mais antiga.

    A ordem vem do aviso do run.sh (as datas dos arquivos se perdem no .zip). O aviso volta do computador de cálculo,
    então cada nome é conferido: nome simples (ou numa subpasta), sem ``..``, arquivo que, seguidos os links, fica dentro
    da pasta da etapa. Sem a lista (ou para os que não estão nela), vale a data do arquivo aqui.
    """
    def ok(path: Path) -> bool:
        return not path.name.startswith("polycalc_") and path.is_file() and is_within(folder, path)

    listed = STEP_ORDER.search(notice)
    ordered: list[Path] = []
    for name in (listed.group(1).split() if listed else []):
        path = folder / name
        if STEP_NAME.match(name) and ".." not in name.split("/") and ok(path) and path not in ordered:
            ordered.append(path)
    rest = {p for pattern in STEP_LOGS for p in folder.glob(pattern) if ok(p)}
    return ordered + sorted(rest - set(ordered), key=lambda p: (-p.stat().st_mtime_ns, p.relative_to(folder).as_posix()))


def _last_useful_line(folder: Path, root: Path, notice: str) -> tuple[str | None, str]:
    """Última linha útil da saída escrita por último (molduras e linhas em branco não contam)."""
    for f in _step_outputs(folder, notice):
        lines = [l.strip() for l in _tail(f).splitlines() if USEFUL.search(l)]
        if lines:
            return f.relative_to(root).as_posix(), lines[-1][:300]
    return None, "(nenhuma linha escrita nas saídas desta etapa)"


def _skipped_after(root: Path, mol: str, sid: str, config: dict, enabled: list[str]) -> list[str]:
    """Etapas puladas porque dependiam, direta ou indiretamente, de ``sid`` (o run.sh roda na ordem de RUN_ORDER)."""
    deps = inputs.stage_dependencies(config)
    blocked, skipped = {inputs.STAGE_DIRS[sid]}, []
    for s in enabled:
        if deps[s] in blocked and _status(root, mol, s) == "skipped":
            skipped.append(s)
            blocked.add(inputs.STAGE_DIRS[s])
    return skipped


def _stability_drop(folder: Path, root: Path, prm: dict) -> tuple[str, str, str] | None:
    """(arquivo, linha, mensagem) da primeira mensagem literal da lista achada nas saídas da etapa.

    Só com a análise ligada e a lista válida. Comparação literal, com maiúsculas e espaços como escritos: nada de
    expressão regular vinda da tela.
    """
    messages = drop_messages(prm.get(STABILITY_DROP_PARAM))
    if not prm.get("stability") or not messages or drop_message_errors(prm.get(STABILITY_DROP_PARAM)):
        return None
    for f in sorted(p for pattern in STAGE_LOGS for p in folder.glob(pattern)):
        text = _tail(f)
        for message in messages:
            at = text.find(message)
            if at >= 0:
                start = text.rfind("\n", 0, at) + 1
                end = text.find("\n", at)
                line = clean_text(text[start:end if end >= 0 else len(text)]) or message   # sem ANSI nem controle
                return f.relative_to(root).as_posix(), line[:300], message
    return None


def diagnose(root: Path, config: dict, scheduler_state: str | None = None) -> list[Diagnosis]:
    """Um diagnóstico por erro reconhecido; etapas que falharam sem erro reconhecido viram ``unknown``."""
    root = Path(root)
    enabled = [s for s in inputs.RUN_ORDER if config["stages"][s]["enabled"]]
    mols = sorted(d.name for d in root.iterdir()
                  if d.is_dir() and any((d / f).is_dir() for f in inputs.STAGE_DIRS.values())) if root.is_dir() else []
    broken = {(m, s): _status(root, m, s) for m in mols for s in enabled}
    broken = {k: v for k, v in broken.items() if v in ("failed", "running")}
    stage_targets = sorted({sid for _mol, sid in broken})
    found: list[Diagnosis] = []

    # Log do job (raiz do pacote) e estado do escalonador: valem para todas as etapas interrompidas.
    job_text = "\n".join(_tail(p) for pattern in JOB_LOGS for p in sorted(root.glob(pattern)) if p.is_file()) \
        if root.is_dir() else ""
    state = (scheduler_state or "").split()[0].upper() if scheduler_state else ""
    for rule in RULES:
        if rule.stages not in ((), None):
            continue
        hit = _match(rule, job_text)
        if hit is None and state and state in rule.states:
            hit = (f"estado do escalonador: {scheduler_state}", {})
        if hit and (rule.stages == () or stage_targets):
            found.append(_make(rule, None, None, None, hit[0], stage_targets, hit[1]))
    job_level = {d.rule for d in found}

    for (mol, sid), status in sorted(broken.items()):
        folder = root / mol / inputs.STAGE_DIRS[sid]
        hits, covered = 0, status == "running" and bool(job_level)
        for f in sorted(p for pattern in STAGE_LOGS for p in folder.glob(pattern)):
            text = _tail(f)
            for rule in RULES:
                if rule.stages == () or (rule.stages is not None and sid not in rule.stages) or rule.id in job_level:
                    continue
                if any(d.rule == rule.id and d.stage == sid and d.mol_dir == mol for d in found):
                    continue
                hit = _match(rule, text)
                if hit and rule.id == "step_failed":
                    code = re.search(r"código (\d+)", hit[0])
                    file, line = _last_useful_line(folder, root, text)
                    found.append(_make(rule, sid, mol, file, line, [sid],
                                       {"code": int(code.group(1)) if code else None,
                                        "skipped": _skipped_after(root, mol, sid, config, enabled)}))
                    hits += 1
                elif hit:
                    found.append(_make(rule, sid, mol, f.relative_to(root).as_posix(), hit[0], [sid], hit[1]))
                    hits += 1
        if sid in ORCA_STAGES:
            dropped = _stability_drop(folder, root, config["stages"][sid]["params"])
            if dropped is not None:
                found.append(_make(STABILITY_DROP, sid, mol, dropped[0], dropped[1], [sid], {"message": dropped[2]}))
                hits += 1
        if any(d.rule == "swap_reject" and d.stage == sid and d.mol_dir == mol for d in found):
            kept = [d for d in found if not (d.rule == "freq_reject" and d.stage == sid and d.mol_dir == mol)]
            hits -= len(found) - len(kept)
            found[:] = kept
        # Os avisos genéricos são consequência: a causa achada por outra regra da etapa decide. Primeiro cede a "falha no
        # meio", depois "frequências não gravadas".
        if job_level and any(d.rule == "aborted" and d.stage == sid and d.mol_dir == mol for d in found):
            # A causa do job (tempo da fila, memória do nó) já explica o sinal: a etapa fica coberta por ela.
            found[:] = [d for d in found if not (d.rule == "aborted" and d.stage == sid and d.mol_dir == mol)]
            hits, covered = hits - 1, True
        for generic in ("aborted", "step_failed", "freq_missing"):
            if hits > 1:
                kept = [d for d in found if not (d.rule == generic and d.stage == sid and d.mol_dir == mol)]
                hits -= len(found) - len(kept)
                found[:] = kept
        if not hits and not covered:
            file, tail = _last_lines(folder, root)
            found.append(_make(UNKNOWN, sid, mol, file, tail, [sid]))
    if state and not broken and not found:
        found.append(_make(UNKNOWN, None, None, None, f"estado do escalonador: {scheduler_state}", []))
    return found


# --------------------------------------------------------------------------- #
# Plano de correção
# --------------------------------------------------------------------------- #

def _set_block(text: str, name: str, body: list[str]) -> str:
    """Troca (ou acrescenta) o bloco ``%name ... end`` gerado pela correção automática."""
    block = "\n".join([f"%{name}", *(f"  {line}" for line in body), "end"])
    pattern = re.compile(rf"^%{name}\b.*?^end\s*$", re.S | re.M | re.I)
    if pattern.search(text or ""):
        return pattern.sub(block, text, count=1)
    return "\n".join(t for t in (text or "", block) if t)


def _block_value(text: str, name: str, key: str) -> int:
    m = re.search(rf"^%{name}\b.*?{key}\s+(\d+).*?^end", text or "", re.S | re.M | re.I)
    return int(m.group(1)) if m else 0


def _hms(hours: float) -> str:
    minutes = round(hours * 60)
    return f"{minutes // 60}:{minutes % 60:02d}:00"


def _fix(rule: str, prm: dict, sid: str, d: Diagnosis, profile: dict) -> dict | None:
    """Mudanças nos parâmetros de uma etapa; ``None`` = esta regra não tem mais correção automática aqui."""
    if rule == "orca_scf":
        step = {"": ("SlowConv", ["MaxIter 500"]),
                "SlowConv": ("VerySlowConv", ["MaxIter 1000", "DIISMaxEq 15", "directresetfreq 1"])}
        current = (prm.get("auto_keywords") or "").strip()
        if current not in step:
            return None
        word, body = step[current]
        return {"auto_keywords": word, "auto_blocks": _set_block(prm.get("auto_blocks", ""), "scf", body)}
    if rule == "stability_drop":
        if not prm.get("stability"):
            return None
        # recomeça da entrada original: a última geometria da tentativa anterior não entra
        return {"stability": False, STABILITY_DROP_REASON: d.data.get("message"), "restart_from_last": False}
    if rule == "orca_memory":
        n = int(prm.get("nprocs") or 1)
        return None if n <= 1 else {"nprocs": n // 2, "maxcore": int(prm["maxcore"]) * 2}
    if rule == "orca_geom":
        nxt = {0: 200, 200: 500}.get(_block_value(prm.get("auto_blocks", ""), "geom", "MaxIter"))
        if nxt is None:
            return None
        return {"auto_blocks": _set_block(prm.get("auto_blocks", ""), "geom", [f"MaxIter {nxt}"]), "restart_from_last": True}
    if rule == "mpi_slots":
        cores = int(profile.get("ntasks") or 0)
        return {"nprocs": cores} if 0 < cores < int(prm.get("nprocs") or 1) else None
    if rule == "xtb_opt":
        base = max(int(d.data.get("value") or 0), int(prm.get("cycles") or 0))
        cycles = 2 * base if base else 2000
        return None if cycles > 20000 else {"cycles": cycles, "restart_from_last": True}
    if rule == "xtb_scc":
        it = int(prm.get("iterations") or 250)
        return None if it >= 5000 else {"iterations": min(2 * it, 5000)}
    if rule == "node_memory":
        if sid not in ORCA_STAGES:
            return None
        core = int(int(prm["maxcore"]) * 0.75)
        return None if core < 500 else {"maxcore": core}
    return None


def _walltime(profile: dict, resubmit: dict) -> str | None:
    from .watcher import walltime_hours  # tardio: o vigia importa o serviço, que importa este módulo

    hours = walltime_hours(resubmit.get("walltime") or profile.get("walltime") or "24:00:00")
    return None if hours >= WALLTIME_CEILING_H else _hms(min(2 * hours, WALLTIME_CEILING_H))


@dataclass
class Plan:
    config: dict
    changes: list[dict]
    fixed: list[Diagnosis]
    manual: list[Diagnosis]

    @property
    def can_auto(self) -> bool:
        return bool(self.fixed) and not self.manual

    def as_dict(self) -> dict:
        return {"changes": self.changes, "fixed": [d.as_dict() for d in self.fixed],
                "manual": [d.as_dict() for d in self.manual], "can_auto": self.can_auto,
                "resubmit": self.config.get("resubmit", {})}


def plan(config: dict, diagnoses: list[Diagnosis], profile: dict | None = None) -> Plan:
    """Nova configuração com as correções automáticas. Não altera ``config``."""
    profile = profile or {}
    new = copy.deepcopy(config)
    resubmit = dict(new.get("resubmit") or {})
    changes: list[dict] = []
    fixed: list[Diagnosis] = []
    manual: list[Diagnosis] = []
    done: set[tuple[str, str]] = set()
    job_stop = any(d.stage is None and d.rule in LADDER_STOPPERS for d in diagnoses)
    for d in diagnoses:
        if not d.auto:
            manual.append(d)
            continue
        if d.rule == "orca_scf" and (job_stop or any(
                o.rule in LADDER_STOPPERS and o.stage == d.stage and o.mol_dir == d.mol_dir for o in diagnoses)):
            manual.append(d)   # término anormal por outra causa: a escada do SCF não desce
            continue
        if d.rule in ("node_failure", "busy", "no_result", "aborted"):  # nada a corrigir: só reenviar
            fixed.append(d)
            continue
        if d.rule == "walltime":
            if ("walltime", "") not in done:
                value = _walltime(profile, resubmit)
                if value is None:
                    manual.append(d)
                    continue
                changes.append({"stage": None, "param": "walltime",
                                "before": resubmit.get("walltime") or profile.get("walltime"), "after": value,
                                "rule": d.rule})
                resubmit["walltime"] = value
                done.add(("walltime", ""))
            fixed.append(d)
            continue
        ok = False
        for sid in d.targets:
            if (d.rule, sid) in done:
                ok = True
                continue
            prm = new["stages"][sid]["params"]
            update = _fix(d.rule, prm, sid, d, profile)
            if update is None:
                continue
            for key, value in update.items():
                changes.append({"stage": sid, "param": key, "before": prm.get(key), "after": value, "rule": d.rule})
                prm[key] = value
            done.add((d.rule, sid))
            ok = True
        (fixed if ok else manual).append(d)
    # Retirada da estabilidade parte da entrada original, mesmo que outra correção da mesma etapa peça a última geometria.
    for sid in sorted({sid for rule, sid in done if rule == "stability_drop"}):
        prm = new["stages"][sid]["params"]
        if prm.get("restart_from_last"):
            changes.append({"stage": sid, "param": "restart_from_last", "before": True, "after": False,
                            "rule": "stability_drop"})
            prm["restart_from_last"] = False
    if resubmit:
        new["resubmit"] = resubmit
    return Plan(new, changes, fixed, manual)


def should_auto_retry(config: dict, p: Plan) -> bool:
    autos = sum(1 for c in config.get("corrections") or [] if c.get("auto"))
    return bool(config.get("auto_fix", True)) and p.can_auto and autos < MAX_AUTO_RETRIES


def reset_failed_stages(root: Path, mol_dirs, config: dict, dry_run: bool = False) -> list[str]:
    """Apaga o status das etapas que vão rodar de novo (o ``run.sh`` pula as ``completed``) e o do pacote."""
    reset = []
    for mol in mol_dirs:
        for sid in inputs.RUN_ORDER:
            if not config["stages"][sid]["enabled"]:
                continue
            f = Path(root) / mol / inputs.STAGE_DIRS[sid] / ".polycalc_status"
            if f.is_file() and f.read_text().strip() in RERUN:
                if not dry_run:
                    f.unlink()
                    # Aviso da tentativa anterior (gravado aqui na importação): não pode reaparecer no próximo diagnóstico.
                    (f.parent / inputs.NO_RESULT_LOG).unlink(missing_ok=True)
                    (f.parent / inputs.STEP_FAILED_LOG).unlink(missing_ok=True)
                    # marcador de sinal da tentativa anterior: uma nova falha sem sinal não pode passar por interrompida
                    (f.parent / inputs.ABORTED_LOG).unlink(missing_ok=True)
                reset.append(f"{mol}/{inputs.STAGE_DIRS[sid]}")
    if reset and not dry_run:
        (Path(root) / ".polycalc_status").unlink(missing_ok=True)
    return reset


ATTEMPTS_DIR = "tentativas"


def archive_attempt(root: Path, rerun: list[str], label: str) -> list[Path]:
    """Guarda cada etapa que vai rodar de novo em ``<etapa>/tentativas/<label>/`` antes do reenvio.

    Copia em vez de mover: a retomada lê a última geometria da tentativa anterior (``xtblast.xyz``, ``dft.xyz``).
    """
    # wize-debt: a cópia dobra o espaço das etapas que falharam (uma cópia por tentativa). Se a cota do cluster
    # apertar, mover os binários grandes do ORCA (*.gbw, *.tmp) em vez de copiá-los.
    saved = []
    for item in rerun:
        stage = Path(root) / item
        target = stage / ATTEMPTS_DIR / label
        target.mkdir(parents=True, exist_ok=True)
        for path in stage.iterdir():
            if path.name == ATTEMPTS_DIR:
                continue
            if path.is_dir() and not path.is_symlink():
                shutil.copytree(path, target / path.name, symlinks=True, dirs_exist_ok=True)
            else:
                shutil.copy2(path, target / path.name, follow_symlinks=False)
        saved.append(target)
    return saved


def archive_command(rerun: list[str], label: str) -> str:
    """O mesmo arquivamento como comando de shell, para rodar no cluster a partir da pasta do pacote."""
    parts = []
    for item in rerun:
        target = shlex.quote(f"{item}/{ATTEMPTS_DIR}/{label}")
        parts.append(f"mkdir -p {target} && find {shlex.quote(item)} -mindepth 1 -maxdepth 1 "
                     f"! -name {ATTEMPTS_DIR} -exec cp -pR {{}} {target}/ \\;")
    return " && ".join(parts)
