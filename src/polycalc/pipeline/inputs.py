"""Geração dos arquivos de entrada de cada programa a partir da configuração validada.

Layout do pacote (um diretório por oligômero):

    PIPE-XXXX/
      manifest.json         configuração, origem de cada parâmetro, estruturas, versões
      selecao.csv           (com seleção por regra) medida, limiar, valor e situação de cada caso
      run.sh                executa todas as etapas ligadas, em ordem, para todos os oligômeros
      submit_slurm.sh / submit_pbs.sh   (modo cluster)
      tools/xyz2gen.py      conversor XYZ → GEN (DFTB+)
      <POLÍMERO>_N<n>/
        00_ff/geom.xyz      gerada pelo PolyCalc (RDKit/Open Babel)
        01_xtb/  02_stda/  03_dftb/  04_dft/  05_tddft/  06_md/
      lumerical/device.lsf

Cada etapa grava ``.polycalc_status`` (running | completed | failed | skipped) e o
``run.sh`` pula etapas cujo pré-requisito falhou. Etapa morta por sinal fica "failed" com o marcador próprio
``polycalc_aborted.log``; o run.sh interrompido por sinal grava "aborted" no ``.polycalc_status`` da raiz.
"""

from __future__ import annotations

import math
import re
import shlex
from typing import cast

from ..constants import ELEMENTARY_CHARGE_C, PLANCK_J_S
from .swap_guard import (DISPLACED_FILE, OLD_DIR, REJECTED_DIR, SWAP_FILE, SWAP_GUARD_PY, SWAP_LOG, displaced_rmsd_min,
                         swap_dihedral_band, swap_energy_tol)

STAGE_DIRS = {"ff": "00_ff", "xtb": "01_xtb", "stda": "02_stda", "dftb": "03_dftb", "dft": "04_dft", "tddft": "05_tddft",
              "md": "06_md", "scan": "07_scan"}
# Ordem de execução: o sTDA vem depois do DFT para poder usar a geometria do DFT.
RUN_ORDER = ("xtb", "dftb", "dft", "stda", "tddft", "md", "scan")

# Arquivo de geometria produzido por cada etapa, relativo à pasta da etapa
GEOMETRY_OUTPUT = {"ff": "geom.xyz", "xtb": "xtbopt.xyz", "dft": "dft.xyz"}

# 3ob-3-1: derivadas de Hubbard e momento angular máximo (documentação do conjunto 3ob)
HUBBARD_3OB = {"H": -0.1857, "C": -0.1492, "N": -0.1535, "O": -0.1575, "F": -0.1623, "P": -0.14,
               "S": -0.11, "Cl": -0.0697, "Br": -0.0573, "I": -0.0433}
MAX_ANGULAR = {"H": "s", "C": "p", "N": "p", "O": "p", "F": "p", "Si": "p", "P": "d", "S": "d", "Cl": "d",
               "Br": "d", "I": "d"}


def elements_of(formula: str) -> list[str]:
    return sorted(set(re.findall(r"([A-Z][a-z]?)", re.sub(r"[+-]\d*$", "", formula or ""))))


# --------------------------------------------------------------------------- #
# xTB
# --------------------------------------------------------------------------- #

# Comandos do escalonador (sbatch, qsub, squeue, qstat...) rodam por ssh sem shell de login; em clusters que só põem
# o escalonador no PATH pelo /etc/profile.d (ex.: Torque em /opt/torque/bin), o comando não existiria.
SCHEDULER_ENV = "[ -r /etc/profile ] && . /etc/profile >/dev/null 2>&1; "


# Sem IP/EA verticais: GFN-FF não tem níveis eletrônicos; o --vipea do xtb não foi validado com o g-xTB (--gxtb).
NO_VIPEA_METHODS = ("gfnff", "gxtb_tblite")

# Código 75 (EX_TEMPFAIL): o programa (ou o lançador do computador de cálculo) esperou a vez e saiu sem rodar. A etapa
# roda com set -e (o run_stage chama a função fora de qualquer "if" ou "||", senão o bash o ignoraria): um comando que
# falha para a etapa com o código dele. Falha que pode seguir é explícita e comentada na própria linha: BUSY_OR_GO (só o
# 75 para a etapa) ou "|| true". BUSY_OR_FAIL mantém o código da falha e repassa o 75.
# Código 129 a 192 (128 + número do sinal): o programa foi morto (falta de memória, proteção contra superaquecimento, tempo esgotado,
# kill). Nem o BUSY_OR_GO segue: a etapa para com esse código e o run_stage a marca como interrompida (ABORTED_LOG).
BUSY_OR_GO = '|| { r=$?; [ "$r" = 75 ] && exit 75; [ "$r" -gt 128 ] && [ "$r" -le 192 ] && exit "$r"; true; }'
BUSY_OR_FAIL = '|| { r=$?; [ "$r" = 75 ] && exit 75; (exit "$r"); }'
# Guarda o código em rc para repassar depois (o 75 e o de sinal sobem só após trazer a saída e limpar o scratch).
BUSY_OR_KEEP = "|| rc=$?"
# O computador de cálculo pode não deixar mudar o limite da pilha; a etapa segue com o limite que houver.
STACK_UNLIMITED = "ulimit -s unlimited 2>/dev/null || true  # pode falhar: segue com o limite de pilha que houver"


def xtb_args(prm: dict, *, opt: bool) -> list[str]:
    """Argumentos do xTB como tokens literais (cada shell cita do seu jeito)."""
    method = prm["method"]
    parts: list[str] = []
    if method == "gfnff":
        parts.append("--gfnff")
    elif method in ("gfn0", "gfn1", "gfn2"):
        parts += ["--gfn", method[-1]]
    elif method == "gxtb_tblite":  # g-xTB dentro do próprio xtb (6.7.1+ com tblite): mesmo fluxo do GFN2
        parts.append("--gxtb")
    if opt:
        parts += ["--opt", prm["opt_level"]]
    parts += ["--chrg", str(int(prm["charge"])), "--uhf", str(int(prm["uhf"]))]
    if method != "gfnff":
        parts += ["--etemp", f"{prm['etemp']:g}"]
    if prm.get("solvation") and prm["solvation"] != "none":
        parts += [f"--{prm['solvation']}", prm.get("solvent") or ""]
    if prm.get("acc") not in (None, "", 1, 1.0):
        parts += ["--acc", f"{prm['acc']:g}"]
    if opt:
        parts += ["--iterations", str(int(prm["iterations"]))]
        parts += xtb_cycles(prm)
    # Texto livre do usuário: vira tokens, um a um (nunca expande $(), ;, crases...).
    parts += shlex.split(prm.get("extra_args") or "")
    return parts


QUAD_METHODS = ("gfn2", "gxtb_tblite")  # os que imprimem "molecular quadrupole" no xtb

# Centra no centro de massa e alinha os eixos principais de inércia (menor momento em x, como center_xyz_block), com
# sinal fixo: x e y apontam para onde o terceiro momento de massa é positivo; z = x × y. Python puro (sem numpy), porque
# roda no nó do cluster.
CENTER_XYZ_PY = r'''import math, sys
M = {"H": 1.008, "B": 10.81, "C": 12.011, "N": 14.007, "O": 15.999, "F": 18.998, "Si": 28.085, "P": 30.974,
     "S": 32.06, "Cl": 35.45, "Se": 78.971, "Br": 79.904, "I": 126.904}
L = open(sys.argv[1]).read().splitlines(); n = int(L[0].split()[0])
el = [l.split()[0] for l in L[2:2 + n]]; X = [[float(v) for v in l.split()[1:4]] for l in L[2:2 + n]]
m = [M[e.capitalize()] for e in el]; tm = sum(m)
c = [sum(mi * x[k] for mi, x in zip(m, X)) / tm for k in range(3)]
Y = [[x[k] - c[k] for k in range(3)] for x in X]
I = [[sum(mi * ((sum(y[t] ** 2 for t in range(3)) if a == b else 0.0) - y[a] * y[b]) for mi, y in zip(m, Y)) for b in range(3)] for a in range(3)]
V = [[1.0 if a == b else 0.0 for b in range(3)] for a in range(3)]
A = [row[:] for row in I]
for _ in range(100):  # Jacobi
    p, q = max(((0, 1), (0, 2), (1, 2)), key=lambda t: abs(A[t[0]][t[1]]))
    if abs(A[p][q]) < 1e-12:
        break
    th = 0.5 * math.atan2(2 * A[p][q], A[q][q] - A[p][p]); cs, sn = math.cos(th), math.sin(th)
    for k in range(3):
        akp, akq = A[k][p], A[k][q]; A[k][p], A[k][q] = cs * akp - sn * akq, sn * akp + cs * akq
    for k in range(3):
        apk, aqk = A[p][k], A[q][k]; A[p][k], A[q][k] = cs * apk - sn * aqk, sn * apk + cs * aqk
    for k in range(3):
        vkp, vkq = V[k][p], V[k][q]; V[k][p], V[k][q] = cs * vkp - sn * vkq, sn * vkp + cs * vkq
order = sorted(range(3), key=lambda i: A[i][i]); ax = [[V[k][i] for k in range(3)] for i in order]
for i in (0, 1):
    pr = [sum(y[k] * ax[i][k] for k in range(3)) for y in Y]
    s3 = sum(mi * v ** 3 for mi, v in zip(m, pr))
    if abs(s3) < 1e-6:
        s3 = next((v for v in pr if abs(v) > 1e-3), 1.0)
    if s3 < 0:
        ax[i] = [-v for v in ax[i]]
a, b = ax[0], ax[1]; ax[2] = [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
print(n); print("centrado: centro de massa na origem, eixos principais de inercia (PolyCalc)")
for e, y in zip(el, Y):
    r = [sum(y[k] * ax[i][k] for k in range(3)) for i in range(3)]
    print("%-2s %15.8f %15.8f %15.8f" % (e, *[0.0 if abs(v) < 5e-9 else v for v in r]))
'''


# Teste de sensibilidade à partida (pedido 0320, item 7): as torções entre anéis do esqueleto (escritas no build, em
# SENS_TORSIONS: "a b c d : átomos que giram", base 0) são deslocadas do mesmo ângulo a partir da geometria aceita, e a
# cópia deslocada é reotimizada ao lado de um controle (a geometria aceita reotimizada, na mesma máquina e versão).
SENS_TORSIONS = "sens_torsions.txt"
SENS_DIR = "sens"
SENS_SHIFT_MAX_DEG = 90.0


def sensitivity_shift(prm: dict) -> float:
    """Deslocamento das torções do teste de sensibilidade, em graus (0 desliga; valor fora de (0, 90] também)."""
    try:
        shift = float(prm.get("sensitivity_shift_deg") or 0)
    except (TypeError, ValueError):
        return 0.0
    return shift if math.isfinite(shift) and 0 < shift <= SENS_SHIFT_MAX_DEG else 0.0


# Gira, em torno da ligação b→c de cada torção, os átomos do lado de c (rotação de Rodrigues). A 1ª linha do arquivo
# declara a base 0 dos índices (pedido 0320, item 8; sem ela, não gira nada); depois, uma torção por linha, na ordem do
# esqueleto. O lado que gira contém os anéis seguintes inteiros, então as outras torções não mudam. Python puro (sem
# numpy), porque roda no nó do cluster. Sai com erro se o arquivo de torções não serve para este XYZ.
SHIFT_TORSIONS_PY = r'''import math, sys
L = open(sys.argv[1]).read().splitlines(); n = int(L[0].split()[0])
el = [l.split()[0] for l in L[2:2 + n]]; X = [[float(v) for v in l.split()[1:4]] for l in L[2:2 + n]]
th = math.radians(float(sys.argv[3])); cs, sn = math.cos(th), math.sin(th); k = 0
assert len(X) == n and all(len(x) == 3 and all(math.isfinite(v) for v in x) for x in X)
T = open(sys.argv[2]).read().splitlines()
assert T and T[0].startswith("# indices base 0 ")
for line in T[1:]:
    head, sep, rest = line.partition(":")
    a, b, c, d = (int(t) for t in head.split()); mv = [int(t) for t in rest.split()]
    assert sep and mv and b not in mv and c in mv and all(0 <= i < n for i in [a, b, c, d, *mv])
    ax = [X[c][i] - X[b][i] for i in range(3)]; r = math.sqrt(sum(v * v for v in ax)); u = [v / r for v in ax]
    for j in mv:
        v = [X[j][i] - X[b][i] for i in range(3)]; dot = sum(u[i] * v[i] for i in range(3))
        w = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
        X[j] = [X[b][i] + v[i] * cs + w[i] * sn + u[i] * dot * (1 - cs) for i in range(3)]
    k += 1
assert k > 0
print(n); print("partida deslocada: %d torcoes do esqueleto, %s graus (PolyCalc)" % (k, sys.argv[3]))
for e, x in zip(el, X):
    print("%-2s %15.8f %15.8f %15.8f" % (e, *x))
'''


def xtb_cycles(prm: dict) -> list[str]:
    """``--cycles N`` só quando o usuário fixa um limite; 0 deixa o xtb decidir (200 a 10000, pelos graus de liberdade)."""
    cycles = int(prm.get("cycles") or 0)
    return ["--cycles", str(cycles)] if cycles > 0 else []


def xtb_vipea_args(prm: dict) -> list[str]:
    """Argumentos do cálculo de IP/EA verticais na geometria final.

    ``ipea``: GFN1 com a parametrização IPEA-xTB, que é para o que o ``--vipea`` foi feito (documentação do xtb).
    ``same``: o mesmo método da otimização (``--gfn 2 ... --vipea``).
    """
    if prm.get("vipea_method") == "ipea":
        prm = {**prm, "method": "gfn1"}
    return xtb_args(prm, opt=False) + ["--vipea"]


def xtb_flags(prm: dict, *, opt: bool) -> str:
    return " ".join(shlex.quote(token) for token in xtb_args(prm, opt=opt))


def _start_geometry(prm: dict, last: str, source: str, target: str) -> str:
    """Geometria inicial da etapa; no reenvio de uma otimização que não convergiu, recomeça da última (E17)."""
    if prm.get("restart_from_last"):
        return f"if [ -s {last} ]; then cp {last} {target}; else cp {source} {target}; fi"
    return f"cp {source} {target}"


def _solvent_list(value) -> list[str]:
    return [x.strip().lower() for x in str(value or "").split(",") if re.fullmatch(r"[A-Za-z0-9]+", x.strip() or "-")]


XTB_IMAG_TOL_CM = 5.0   # o corte do próprio xtb para gravar a geometria distorcida (xtbhess.xyz)
ORCA_IMAG_TOL_CM = 0.0  # o ORCA marca como imaginária qualquer frequência negativa
IMAG_TOL_MAX_CM = 1000.0  # teto do que chega ao run.sh (valor fora disso não é tolerância, é engano de digitação)
IMAG_COUNT_MAX = 1000


def _imag_limits(prm: dict, default_tol: float) -> str:
    """Tolerância (cm⁻¹) e número de modos imaginários aceitos, do pacote de padrões; sem eles, o critério do programa."""
    def finite(value) -> float | None:
        try:
            out = float(value)
        except (TypeError, ValueError):
            return None
        return out if math.isfinite(out) else None

    tol = finite(prm.get("imag_tol_cm"))
    count = finite(prm.get("imag_max_count"))
    tol = default_tol if tol is None else min(max(0.0, tol), IMAG_TOL_MAX_CM)
    n = 0 if count is None else min(max(0, int(count)), IMAG_COUNT_MAX)
    return f"{tol:g} {n}"


def xtb_stage_script(prm: dict) -> str:
    """Etapa xTB: (GFN-FF antes, para N grande) → otimização com reinício até convergir → --ohess (N pequeno) → IP/EA.

    Portão C no próprio script: só sai "completed" com "GEOMETRY OPTIMIZATION CONVERGED" na última tentativa e sem o
    arquivo NOT_CONVERGED. Cada tentativa fica em ``xtb_<i>.out``; ``xtb.out`` é a última (a que o PolyCalc lê).
    """
    lines = [f'export OMP_NUM_THREADS={int(prm.get("threads") or 1)}', "export OMP_STACKSIZE=${POLYCALC_OMP_STACKSIZE:-4G}", STACK_UNLIMITED,
             f"rm -f .polycalc_freq_gate polycalc_freq.log {SWAP_LOG}"]
    start = _start_geometry(prm, "xtblast.xyz", "../00_ff/geom.xyz", "input.xyz")
    # Registro de troca de uma rodada anterior não vale para esta (fica só no reaproveitamento da liberação à mão)
    clean_swap = f"rm -rf {OLD_DIR} {REJECTED_DIR}; rm -f {SWAP_FILE}"
    if prm["method"] == "gxtb":
        lines += [
            clean_swap,
            start,
            "rm -f .polycalc_hessian",
            f'echo {int(prm["charge"])} > .CHRG',
            f'echo {int(prm["uhf"])} > .UHF',
            " ".join(['"$XTB" input.xyz --driver "$GXTB -grad -c xtbdriver.xyz" --opt', shlex.quote(prm["opt_level"]),
                      *xtb_cycles(prm), "> xtb.out 2> xtb.err", BUSY_OR_FAIL]),
            f'"$GXTB" -c xtbopt.xyz > gxtb_final.out 2>> xtb.err {BUSY_OR_GO}  # ponto final extra; vale o xtbopt.xyz',
            "test -s xtbopt.xyz",
        ]
        return "\n".join(lines)
    chrg = int(prm["charge"])
    hess_max = int(prm.get("hessian_max_n") or 0)
    hessian = hess_max > 0 and prm["method"] in ("gfn0", "gfn1", "gfn2", "gfnff", "gxtb_tblite")
    lines.append('N="$(cat ../.polycalc_n 2>/dev/null || echo 0)"')
    if hessian:  # geometria liberada à mão: a otimização e a hessiana já feitas valem; não refaz
        lines += [
            "reuse=0",
            "if [ -s .polycalc_freq_release ] && [ -s xtbopt.xyz ] && [ -s .polycalc_hessian ]; then",
            '  reuse=1; echo "xTB: geometria liberada à mão; reaproveitando a otimização e a hessiana"; stage_reused',
            "fi",
            'if [ "$reuse" != 1 ]; then',
        ]
    lines += [f"rm -f .polycalc_hessian {DISPLACED_FILE}", clean_swap, start]
    gfnff_min = int(prm.get("gfnff_preopt_min_n") or 0)
    if gfnff_min > 0 and prm["method"] != "gfnff":
        lines += [
            f'if [ "$N" -ge {gfnff_min} ]; then',
            "  mkdir -p gfnff; cp input.xyz gfnff/input.xyz",
            f'  ( cd gfnff && "$XTB" input.xyz --gfnff --opt normal --chrg {chrg} > gfnff.out 2> gfnff.err ) {BUSY_OR_GO}'
            "  # opcional: se falhar, segue da geometria do campo de força",
            '  if [ -s gfnff/xtbopt.xyz ]; then cp gfnff/xtbopt.xyz input.xyz; echo "GFN-FF antes: ok"; '
            'else echo "GFN-FF antes: falhou; seguindo da geometria do campo de força"; fi',
            "fi",
        ]
    attempts = max(1, int(prm.get("max_restarts") or 1))
    lines += [
        "inp=input.xyz; ok=0; : > xtb.err",
        f"for i in $(seq 1 {attempts}); do",
        "  rm -f NOT_CONVERGED xtbopt.xyz",
        f'  "$XTB" "$inp" {xtb_flags(prm, opt=True)} > "xtb_$i.out" 2> "xtb_$i.err" {BUSY_OR_GO}'
        "  # sem convergir, a próxima tentativa recomeça da última geometria",
        '  cp "xtb_$i.out" xtb.out; cat "xtb_$i.err" >> xtb.err; echo "$i" > .polycalc_attempts',
        '  if grep -q "GEOMETRY OPTIMIZATION CONVERGED" "xtb_$i.out" && [ ! -e NOT_CONVERGED ]; then ok=1; break; fi',
        '  if [ -s xtbopt.xyz ]; then cp xtbopt.xyz "restart_$i.xyz"; elif [ -s xtblast.xyz ]; then cp xtblast.xyz "restart_$i.xyz"; '
        "else break; fi",
        '  inp="restart_$i.xyz"',
        "done",
        'if [ "$ok" != 1 ]; then echo "xTB: otimização sem convergir após $(cat .polycalc_attempts) tentativa(s)"; exit 1; fi',
        "test -s xtbopt.xyz",
    ]
    if hessian:
        method_flags = " ".join(shlex.quote(t) for t in xtb_args({**prm, "solvation": "none", "extra_args": ""}, opt=False))
        lines += [
            "fi",
            "swap=",
            f'if [ "$N" -le {hess_max} ]; then',
            ' if [ "$reuse" != 1 ]; then',
            "  rm -rf hess hess2; mkdir -p hess; cp xtbopt.xyz hess/input.xyz",
            f'  ( cd hess && "$XTB" input.xyz {method_flags} --ohess tight > hess.out 2> hess.err ) {BUSY_OR_GO}'
            "  # conferida abaixo pelo portão de frequências",
            "  if [ -s hess/xtbhess.xyz ]; then",  # o xtb grava a geometria distorcida só quando há frequência imaginária
            "    mkdir -p hess2; cp hess/xtbhess.xyz hess2/input.xyz",
            # limiar do aviso "não andou" do portão C, que compara hess/xtbhess.xyz com hess2/xtbopt.xyz
            f"    echo rmsd_min_A={displaced_rmsd_min(prm):g} > {DISPLACED_FILE}",
            f'    ( cd hess2 && "$XTB" input.xyz {method_flags} --ohess tight > hess.out 2> hess.err ) {BUSY_OR_GO}'
            "  # conferida logo abaixo e pelo portão",
            "    if [ -s hess2/xtbhess.xyz ] || [ ! -s hess2/xtbopt.xyz ]; then echo imaginary > .polycalc_hessian; else",
            # A geometria de antes (e as saídas dela) fica guardada: a troca só vale se as três guardas passarem.
            f'      mkdir {OLD_DIR}; for f in *; do if [ -f "$f" ]; then cp -p "$f" {OLD_DIR}/; fi; done',
            # reotimização da geometria do hess2: se falhar, a etapa falha (o xtbopt.xyz de antes é o que o hess reprovou)
            f'      "$XTB" hess2/xtbopt.xyz {xtb_flags(prm, opt=True)} > xtb.out 2>> xtb.err {BUSY_OR_FAIL}',
            f"      if python3 -I - {OLD_DIR}/xtbopt.xyz {OLD_DIR}/xtb.out xtbopt.xyz xtb.out {swap_energy_tol(prm):g} "
            f"{swap_dihedral_band(prm):g} > {SWAP_FILE} 2>> xtb.err <<'POLYCALC_SWAP'",
            SWAP_GUARD_PY.rstrip("\n"),
            "POLYCALC_SWAP",
            f"      then echo reoptimized > .polycalc_hessian; rm -rf {OLD_DIR}",
            "      else",  # não troca: volta a geometria de antes e pede a decisão do pesquisador
            f"        grep -q '^verdict=' {SWAP_FILE} || printf 'verdict=reject\\nfailed=não deu para conferir (python3 "
            f"não rodou)\\n' >> {SWAP_FILE}",
            f"        rm -rf {REJECTED_DIR}; mkdir {REJECTED_DIR}; for f in xtbopt.xyz xtb.out xtb.err; do "
            f'if [ -e "$f" ]; then mv "$f" {REJECTED_DIR}/; fi; done; cp -p {OLD_DIR}/* .',
            "        echo imaginary > .polycalc_hessian; swap=reject",
            f'        echo "POLYCALC_SWAP_REJECT: troca de geometria recusada: $(sed -n \'s/^failed=//p\' {SWAP_FILE}). '
            f'Ficou a geometria anterior; a nova está em {REJECTED_DIR}/." | tee {SWAP_LOG}',
            "      fi",
            "    fi",
            "  else echo ok > .polycalc_hessian; fi",
            " fi",
            # Portão de liberação: a geometria semeada é a do hess (ok/imaginary) ou a do hess2 (reoptimized)
            '  if [ "$(cat .polycalc_hessian)" = reoptimized ]; then hd=hess2; else hd=hess; fi',
            f'  freq_gate "$hd/g98.out" g98 {_imag_limits(prm, XTB_IMAG_TOL_CM)} || exit 1',  # sai sozinho, sem depender do set -e
            '  if [ "$swap" = reject ]; then exit 1; fi',  # troca recusada: a decisão é do pesquisador (liberação à mão)
            "fi",
        ]
    if shift := sensitivity_shift(prm):
        lines += [
            "# Teste de sensibilidade à partida (opção sensitivity_shift_deg): extra, não muda a geometria nem o "
            "resultado da etapa",
            f"rm -rf {SENS_DIR}",
            f"if [ -s {SENS_TORSIONS} ]; then",
            f"  mkdir -p {SENS_DIR}/control {SENS_DIR}/shifted; cp xtbopt.xyz {SENS_DIR}/control/input.xyz",
            f"  if python3 -I - xtbopt.xyz {SENS_TORSIONS} {shift:g} > {SENS_DIR}/shifted/input.xyz 2>> xtb.err "
            "<<'POLYCALC_SHIFT'",
            SHIFT_TORSIONS_PY.rstrip("\n"),
            "POLYCALC_SHIFT",
            "  then",
            "    for d in control shifted; do",
            # extra: sem convergir, o teste sai incompleto
            f'      ( cd {SENS_DIR}/"$d" && "$XTB" input.xyz {xtb_flags(prm, opt=True)} > xtb.out 2> xtb.err ) {BUSY_OR_GO}',
            "    done",
            f'  else echo "sensibilidade à partida: python3 indisponível ou torções que não servem para esta geometria; '
            f'teste não rodou" >> xtb.err; rm -rf {SENS_DIR}; fi',
            "fi",
        ]
    if prm.get("vipea") and prm["method"] not in NO_VIPEA_METHODS:
        vipea = " ".join(shlex.quote(token) for token in xtb_vipea_args(prm))
        lines.append(f'"$XTB" xtbopt.xyz {vipea} > props.out 2>> xtb.err {BUSY_OR_FAIL}')
        for solvent in _solvent_list(prm.get("vipea_solvents")):
            solv = " ".join(shlex.quote(t) for t in xtb_vipea_args({**prm, "solvation": "alpb", "solvent": solvent}))
            lines.append(f'"$XTB" xtbopt.xyz {solv} > props_alpb_{solvent}.out 2>> xtb.err {BUSY_OR_FAIL}')
    if prm.get("quad_centered") and prm["method"] in QUAD_METHODS:
        sp = " ".join(shlex.quote(t) for t in [*xtb_args(prm, opt=False), "--iterations", str(int(prm["iterations"]))])
        lines += [
            "# Quadrupolo referido ao centro de massa: cópia centrada e alinhada, ponto único numa subpasta (opção quad_centered)",
            "rm -rf quad quad.out; mkdir -p quad",
            "if python3 -I - xtbopt.xyz > quad/input.xyz <<'POLYCALC_CENTER'",
            CENTER_XYZ_PY.rstrip("\n"),
            "POLYCALC_CENTER",
            "then",
            f'  ( cd quad && "$XTB" input.xyz {sp} > ../quad.out 2> xtb.err ) {BUSY_OR_GO}'
            "  # extra: sem ele, fica o quadrupolo da otimização",
            '  grep -q "molecular quadrupole" quad.out 2>/dev/null || echo "quadrupolo centrado: o xtb não imprimiu o quadrupolo" >> xtb.err',
            'else echo "quadrupolo centrado: python3 indisponível, XYZ ilegível ou elemento sem massa na tabela do '
            'centrador (H, B, C, N, O, F, Si, P, S, Cl, Se, Br, I); quadrupolo fica o da otimização" >> xtb.err; fi',
        ]
    lines.append("test -s xtbopt.xyz")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Dinâmica molecular (xtb --md)
# --------------------------------------------------------------------------- #

def xtb_md_input(prm: dict) -> str:
    """Bloco ``$md`` do xtb (documentação do xtb, "Molecular Dynamics"): tempos em ps e fs."""
    keys = [("temp", f"{prm['temperature']:g}"), ("time", f"{prm['time_ps']:g}"), ("dump", f"{prm['dump_fs']:g}"),
            ("step", f"{prm['step_fs']:g}"), ("hmass", f"{prm['hmass']:g}"), ("shake", str(int(prm["shake"]))),
            ("nvt", "true" if prm.get("nvt") else "false")]
    return "$md\n" + "".join(f"  {k}={v}\n" for k, v in keys) + "$end\n"


def xtb_md_args(prm: dict) -> list[str]:
    engine = prm["engine"]
    parts = ["geom.xyz", "--md", "--input", "md.inp"]
    parts += ["--gfnff"] if engine == "gfnff" else ["--gfn", engine[-1]]
    parts += ["--chrg", str(int(prm["charge"])), "--uhf", str(int(prm["uhf"]))]
    if prm.get("solvation") and prm["solvation"] != "none":
        parts += [f"--{prm['solvation']}", prm.get("solvent") or ""]
    return parts


def md_stage_script(prm: dict) -> str:
    geom = f"../{STAGE_DIRS[prm['geometry']]}/{GEOMETRY_OUTPUT[prm['geometry']]}"
    return "\n".join([
        f'export OMP_NUM_THREADS={int(prm.get("threads") or 1)}', "export OMP_STACKSIZE=${POLYCALC_OMP_STACKSIZE:-4G}",
        STACK_UNLIMITED,
        f"cp {geom} geom.xyz",
        f'"$XTB" {" ".join(shlex.quote(t) for t in xtb_md_args(prm))} > md.out 2> md.err {BUSY_OR_FAIL}',
        "test -s xtb.trj",
    ])


# --------------------------------------------------------------------------- #
# Varredura torsional do dímero (estágio 2b)
# --------------------------------------------------------------------------- #

def scan_input(atoms_0based: list[int], prm: dict) -> str:
    """Bloco $constrain/$scan do xtb para o diedro entre as duas unidades do dímero (índices do xtb começam em 1).

    Sintaxe da documentação do xtb ("Detailed Input", restrições e varreduras): a varredura ``1:`` percorre a primeira
    restrição de ``start`` a ``end`` em ``steps`` pontos, otimizando o resto da molécula em cada ponto.
    """
    a, b, c, d = (int(i) + 1 for i in atoms_0based)
    start, end, steps = float(prm.get("start_deg", 0.0)), float(prm.get("end_deg", 180.0)), int(prm.get("steps", 19))
    return ("$constrain\n"
            f"   force constant={float(prm.get('force_constant', 0.5)):g}\n"
            f"   dihedral: {a},{b},{c},{d},{start:.1f}\n"
            "$scan\n"
            f"   1: {start:.1f},{end:.1f},{steps}\n"
            "$end\n")


def scan_stage_script(prm: dict) -> str:
    """Só o dímero (N = 2) tem varredura; nos outros N a etapa só registra que não se aplica."""
    method = " ".join(shlex.quote(t) for t in xtb_args({**prm, "opt_level": prm.get("opt_level") or "normal",
                                                        "solvation": "none", "extra_args": "", "cycles": 0}, opt=True))
    return "\n".join([
        f'export OMP_NUM_THREADS={int(prm.get("threads") or 1)}', "export OMP_STACKSIZE=${POLYCALC_OMP_STACKSIZE:-4G}",
        STACK_UNLIMITED,
        'if [ ! -s scan.inp ]; then echo "varredura só no dímero (N = 2)" > .not_applicable; exit 0; fi',
        "cp ../00_ff/geom.xyz dimero.xyz",
        f'"$XTB" dimero.xyz {method} --input scan.inp > scan.out 2> scan.err {BUSY_OR_FAIL}',
        "test -s xtbscan.log",
    ])


# --------------------------------------------------------------------------- #
# sTDA
# --------------------------------------------------------------------------- #

# Onde ficaram os temporários da etapa (lido pelo manifesto de tempo): a variável de disco usada ou "etapa" (a pasta).
TMP_FILE = ".polycalc_tmp"   # o run_stage grava "etapa" (a própria pasta); a etapa que usa outro disco regrava
# Disco local do nó para as etapas curtas (perfil do computador de cálculo, NOME=valor; o caminho real fica só na
# configuração local). Sem ela, ou com uma pasta que não existe ou não aceita escrita, a etapa roda na própria pasta.
LOCAL_TMP_VAR = "POLYCALC_LOCAL_TMP"


def local_tmp_script(name: str, copy_in: str, body: list[str]) -> list[str]:
    """Corpo de uma etapa curta com os temporários no disco local do nó (``POLYCALC_LOCAL_TMP``), não no disco de rede
    da pasta da etapa: num cálculo de segundos, a escrita dos temporários na rede pesa no tempo medido.

    ``copy_in`` (já na pasta da etapa) vai para o disco local, ``body`` roda lá com ``set -e`` e tudo volta à pasta da
    etapa, também quando um comando da etapa falha; depois o disco local é limpo e o código é repassado."""
    var = LOCAL_TMP_VAR
    return [
        "w=",
        f'if [ -n "${{{var}:-}}" ] && [ -d "${var}" ] && [ -w "${var}" ]; then',
        f'  w="${var}/polycalc_${{PBS_JOBID:-${{SLURM_JOB_ID:-$$}}}}_$(basename "$(dirname "$PWD")")_{name}"',
        # pasta nova e só do dono (sem -p: link ou pasta já criados por outro com este nome param a etapa)
        '  rm -rf "$w"; mkdir -m 700 "$w" || exit 1',
        f'  cp {copy_in} "$w"/ || {{ rm -rf "$w"; exit 1; }}',  # não deixa cópia parcial no disco local
        f"  echo {var} > {TMP_FILE}",
        f'elif [ -n "${{{var}:-}}" ]; then',
        f'  echo "disco local: ${var} não existe ou não aceita escrita; a etapa roda na própria pasta" >&2',
        "fi",
        "set +e  # o código fica guardado: as saídas voltam à pasta da etapa e o disco local é limpo antes de sair",
        "(",
        '  if [ -n "$w" ]; then cd "$w" || exit 1; fi',
        "  set -e",
        *(f"  {line}" for line in body),
        ")",
        "rc=$?",
        "set -e",
        'if [ -n "$w" ]; then',
        # sem -p: a pasta da etapa mantém a permissão e o grupo dela, não os da pasta local
        '  if ! cp -R "$w"/. .; then echo "disco local: as saídas não voltaram inteiras à pasta da etapa" >&2; '
        '[ "$rc" != 0 ] || rc=1; fi',
        '  rm -rf "$w"',
        "fi",
        'if [ "$rc" != 0 ]; then exit "$rc"; fi',
    ]


def stda_stage_script(prm: dict, charge: int) -> str:
    geom = f"../{STAGE_DIRS[prm['geometry']]}/{GEOMETRY_OUTPUT[prm['geometry']]}"
    flags = ["-xtb", "-e", f"{prm['energy_window']:g}"]
    if prm.get("triplets"):
        flags.append("-t")
    head = [
        f'export OMP_NUM_THREADS={int(prm.get("threads") or 1)}', "export OMP_STACKSIZE=${POLYCALC_OMP_STACKSIZE:-4G}",
        STACK_UNLIMITED,
        f"cp {geom} geom.xyz",
    ]
    run = [f'"$XTB4STDA" geom.xyz -chrg {int(charge)} > xtb4stda.out 2> stda.err {BUSY_OR_FAIL}']
    if prm["method"] == "both":  # mesma função de onda (wfn.xtb): sTDA e sTD-DFT, cada um com o seu tda.dat
        run += [
            f'"$STDA" {" ".join(flags)} > stda_tda.out 2>> stda.err {BUSY_OR_FAIL}',
            "test -s tda.dat", "mv tda.dat tda_stda.dat",
            f'"$STDA" {" ".join(flags + ["-rpa"])} > stda_rpa.out 2>> stda.err {BUSY_OR_FAIL}',
            "test -s tda.dat", "mv tda.dat tda_rpa.dat",
            "cp tda_stda.dat stda_spectrum.dat", "cp stda_tda.out stda.out",
        ]
    else:
        if prm["method"] == "rpa":
            flags.append("-rpa")
        run += [
            f'"$STDA" {" ".join(flags)} > stda.out 2>> stda.err {BUSY_OR_FAIL}',
            "test -s tda.dat", "cp tda.dat stda_spectrum.dat",
        ]
    return "\n".join(head + local_tmp_script("stda", "geom.xyz", run))


# --------------------------------------------------------------------------- #
# DFTB+
# --------------------------------------------------------------------------- #

def dftb_hsd(prm: dict, elements: list[str]) -> str:
    missing = [e for e in elements if e not in MAX_ANGULAR]
    if missing:
        raise ValueError(f"DFTB+: momento angular máximo não tabelado para {missing}; ajuste o dftb_in.hsd à mão.")
    ang = "\n".join(f'    {e} = "{MAX_ANGULAR[e]}"' for e in elements)
    sk_path = (prm.get("sk_path") or "").rstrip("/") + "/"
    lines = ['Geometry = GenFormat {', '  <<< "geom.gen"', "}", ""]
    if prm["task"] == "opt":
        lines += ["Driver = GeometryOptimization {", "  Optimizer = Rational {}",
                  f"  LatticeOpt = {'Yes' if prm.get('periodic') and prm.get('lattice_opt') else 'No'}", "}", ""]
    lines += [
        "Hamiltonian = DFTB {",
        "  Scc = Yes",
        f"  SccTolerance = {prm['scc_tolerance']:g}",
        "  MaxAngularMomentum {", ang, "  }",
        "  SlaterKosterFiles = Type2FileNames {",
        f'    Prefix = "{sk_path}"', '    Separator = "-"', '    Suffix = ".skf"', "  }",
        "  Filling = Fermi {", f"    Temperature [Kelvin] = {prm['filling_temp']:g}", "  }",
    ]
    if prm["sk_set"] == "3ob-3-1":
        missing_h = [e for e in elements if e not in HUBBARD_3OB]
        if missing_h:
            raise ValueError(f"3ob-3-1: derivadas de Hubbard não tabeladas para {missing_h}.")
        lines += ["  ThirdOrderFull = Yes", "  HubbardDerivs {"]
        lines += [f"    {e} = {HUBBARD_3OB[e]}" for e in elements]
        lines += ["  }", "  HCorrection = Damping {", "    Exponent = 4.00", "  }"]
    if prm.get("periodic"):
        k = [int(x) for x in prm["kpoints"]]
        shift = ["0.5" if n % 2 == 0 else "0.0" for n in k]
        lines += ["  KPointsAndWeights = SupercellFolding {", f"    {k[0]} 0 0", f"    0 {k[1]} 0", f"    0 0 {k[2]}",
                  f"    {' '.join(shift)}", "  }"]
    disp = prm.get("dispersion")
    if disp == "lj_uff":
        lines += ["  Dispersion = LennardJones {", "    Parameters = UFFParameters {}", "  }"]
    elif disp in ("d3bj", "d4"):
        s6, s8, a1, a2 = prm["disp_params"]
        if disp == "d3bj":
            lines += ["  Dispersion = DftD3 {", "    Damping = BeckeJohnson {", f"      a1 = {a1}", f"      a2 = {a2}", "    }",
                      f"    s6 = {s6}", f"    s8 = {s8}", "  }"]
        else:
            lines += ["  Dispersion = DftD4 {", f"    s6 = {s6}", f"    s8 = {s8}", f"    a1 = {a1}", f"    a2 = {a2}", "  }"]
    lines += ["}", "", "Analysis {", "  MullikenAnalysis = Yes", "}", "", "Options {", "  WriteDetailedOut = Yes", "}", ""]
    return "\n".join(lines)


def dftb_stage_script(prm: dict) -> str:
    geom = f"../{STAGE_DIRS[prm['geometry']]}/{GEOMETRY_OUTPUT[prm['geometry']]}"
    if prm.get("periodic"):
        a, b, c = prm["lattice"]
        al, be, ga = prm.get("angles") or [90, 90, 90]
        conv = f"python3 ../../tools/xyz2gen.py {geom} --cell {a} {b} {c} {al} {be} {ga} > geom.gen"
    else:
        conv = f"python3 ../../tools/xyz2gen.py {geom} > geom.gen"
    return "\n".join([conv, f'"$DFTBPLUS" > dftb.out 2> dftb.err {BUSY_OR_FAIL}', "test -s detailed.out"])


XYZ2GEN = '''#!/usr/bin/env python3
"""XYZ -> GEN (DFTB+). Uso: xyz2gen.py geom.xyz [--cell a b c alpha beta gamma]"""
import math, sys
args = sys.argv[1:]
path = args[0]
cell = None
if "--cell" in args:
    i = args.index("--cell")
    cell = [float(x) for x in args[i + 1:i + 7]]
lines = open(path).read().splitlines()
n = int(lines[0].split()[0])
atoms = [l.split()[:4] for l in lines[2:2 + n]]
species = []
for a in atoms:
    if a[0] not in species:
        species.append(a[0])
print(n, "S" if cell else "C")
print(" ".join(species))
for i, a in enumerate(atoms, 1):
    print(i, species.index(a[0]) + 1, a[1], a[2], a[3])
if cell:
    a, b, c, al, be, ga = cell
    al, be, ga = (math.radians(x) for x in (al, be, ga))
    va = (a, 0.0, 0.0)
    vb = (b * math.cos(ga), b * math.sin(ga), 0.0)
    cx = c * math.cos(be)
    cy = c * (math.cos(al) - math.cos(be) * math.cos(ga)) / math.sin(ga)
    cz = math.sqrt(max(c * c - cx * cx - cy * cy, 0.0))
    print(0.0, 0.0, 0.0)
    for v in (va, vb, (cx, cy, cz)):
        print("%.8f %.8f %.8f" % v)
'''


# --------------------------------------------------------------------------- #
# ORCA (DFT e TD-DFT)
# --------------------------------------------------------------------------- #

def is_composite(functional: str) -> bool:
    """Métodos "3c" (B97-3c, r2SCAN-3c, HF-3c…) já trazem base e dispersão."""
    return str(functional).lower().endswith("-3c")


def _orca_keywords(prm: dict, task: str | None) -> str:
    composite = is_composite(prm["functional"])
    words = [prm["functional"]] if composite else [prm["functional"], prm["basis"]]
    if not composite and prm.get("aux_basis") and prm["aux_basis"] != "none":
        words.append(prm["aux_basis"])
    if prm.get("ri") and prm["ri"] != "none":
        words.append(prm["ri"])
    words.append(prm["scf"])
    if prm.get("grid"):
        words.append(prm["grid"])
    if not composite and prm.get("dispersion") and prm["dispersion"] != "none":
        words.append(prm["dispersion"])
    if task:
        words.append(task)
    if prm.get("solvation") in ("CPCM", "SMD"):
        words.append(f"CPCM({prm.get('solvent')})")
    if prm.get("extra_keywords"):
        words.append(prm["extra_keywords"])
    if prm.get("auto_keywords"):  # correção automática (E17): SlowConv etc.
        words.append(prm["auto_keywords"])
    return "! " + " ".join(words)


def _orca_blocks(prm: dict) -> list[str]:
    """Bloco do SMD (quando escolhido) e os blocos '%' livres do usuário, como escritos."""
    lines: list[str] = []
    if prm.get("solvation") == "SMD":
        lines += ["%cpcm", "  smd true", f'  SMDsolvent "{prm.get("solvent")}"', "end", ""]
    for extra in ((prm.get("extra_blocks") or "").strip(), (prm.get("auto_blocks") or "").strip()):
        if extra:  # blocos do usuário e, depois, os da correção automática (E17)
            lines += [extra, ""]
    return lines


def _stability_block(prm: dict) -> list[str]:
    """Análise de estabilidade do SCF (STABPerform): SCF instável ou gap nulo em camada fechada bloqueia o cálculo."""
    if not prm.get("stability"):
        return []
    return ["%scf", "  STABPerform true", "end", ""]


def _by_n(prm: dict, n_units: int | None) -> dict:
    """Valores que mudam com o tamanho da cadeia: a partir de ``large_from_n``, base e raízes da cadeia maior."""
    large = int(prm.get("large_from_n") or 0)
    if large and n_units is not None and int(n_units) >= large:
        out = dict(prm)
        if prm.get("basis_large") and not is_composite(prm["functional"]):
            out["basis"] = prm["basis_large"]
        if prm.get("nroots_large"):
            out["nroots"] = prm["nroots_large"]
        return out
    return prm


def orca_dft_input(prm: dict, n_units: int | None = None) -> str:
    task = None if prm["task"] == "SP" else prm["task"]
    freq_max = int(prm.get("freq_max_n") or 0)
    if task and "Opt" in task and "Freq" not in task and freq_max and n_units is not None and int(n_units) <= freq_max:
        task = f"{task} Freq"  # N pequeno: frequências confirmam o mínimo (zero imaginárias)
    lines = [_orca_keywords(prm, task), "", f"%pal nprocs {int(prm['nprocs'])} end", f"%maxcore {int(prm['maxcore'])}", ""]
    if prm.get("print_orbitals"):
        lines += ["%output", "  Print[P_OrbEn] 1", "end", ""]
    if task and int(prm.get("geom_maxiter") or 0) > 0:
        lines += ["%geom", f"  MaxIter {int(prm['geom_maxiter'])}", "end", ""]
    lines += _stability_block(prm)
    lines += _orca_blocks(prm)
    lines.append(f"* xyzfile {int(prm['charge'])} {int(prm['multiplicity'])} geom.xyz")
    return "\n".join(lines) + "\n"


def orca_tddft_input(prm: dict, n_units: int | None = None) -> str:
    prm = _by_n(prm, n_units)
    lines = [_orca_keywords(prm, None), "", f"%pal nprocs {int(prm['nprocs'])} end", f"%maxcore {int(prm['maxcore'])}", ""]
    lines += _stability_block(prm)
    mode = prm.get("orca_mode") or "tddft"
    lines += ["%tddft"]
    if mode in ("sTDA", "sTDDFT"):  # aproximação simplificada sobre o SCF do próprio ORCA
        lines += [f"  Mode {mode}", f"  EThresh {float(prm.get('ethresh') or 7.0):g}"]
    else:
        lines += [f"  nroots {int(prm['nroots'])}", f"  tda {'true' if prm.get('tda') else 'false'}"]
        if prm.get("triplets"):
            lines.append("  triplets true")
        if prm.get("nto"):
            states = ",".join(x.strip() for x in str(prm.get("nto_states") or "1,2,3").split(",") if x.strip().isdigit())
            lines += ["  DoNTO true", f"  NTOStates {states or '1'}", f"  NTOThresh {float(prm.get('nto_thresh') or 1e-4):g}"]
    lines += ["end", "", *_orca_blocks(prm), f"* xyzfile {int(prm['charge'])} {int(prm['multiplicity'])} geom.xyz"]
    return "\n".join(lines) + "\n"


# O que volta do disco local do nó para a pasta do pacote (o resto, como integrais e temporários, fica lá e é apagado).
ORCA_KEEP = ("*.out", "*.err", "*.xyz", "*.gbw", "*.hess", "*.property.txt", "*.json", "*.nto", "*.spectrum*", "*_trj.xyz")


def orca_stage_script(stage: str, prm: dict) -> str:
    """ORCA na pasta da etapa ou, com ``POLYCALC_SCRATCH`` definido (perfil do cluster), no disco local do nó.

    Rodar no /home em rede é lento: com 16 processos, cada iteração de SCF espera a escrita dos temporários."""
    geom = f"../{STAGE_DIRS[prm['geometry']]}/{GEOMETRY_OUTPUT[prm['geometry']]}"
    name = "dft" if stage == "dft" else "tddft"
    check = "test -s dft.xyz || test -s dft.out" if stage == "dft" else "grep -q 'ABSORPTION SPECTRUM' tddft.out"
    start = _start_geometry(prm, "dft.xyz", geom, "geom.xyz") if stage == "dft" else f"cp {geom} geom.xyz"
    keep = " ".join(f'"$w"/{pattern}' for pattern in ORCA_KEEP)
    reuse = [  # geometria liberada à mão: a otimização e as frequências já feitas valem; não refaz o DFT
        f"if [ -s .polycalc_freq_release ] && grep -q 'ORCA TERMINATED NORMALLY' {name}.out 2>/dev/null; then",
        '  echo "DFT: geometria liberada à mão; reaproveitando a saída do ORCA"; stage_reused',
        "else",
    ] if stage == "dft" else []
    return "\n".join([
        *(["rm -f .polycalc_freq_gate polycalc_freq.log"] if stage == "dft" else []),
        *reuse,
        start,
        'if [ -n "${POLYCALC_SCRATCH:-}" ] && scratch_fits "$POLYCALC_SCRATCH"; then',
        f'  w="$POLYCALC_SCRATCH/polycalc_${{PBS_JOBID:-${{SLURM_JOB_ID:-$$}}}}_$(basename "$(dirname "$PWD")")_{name}"',
        f'  rm -rf "$w"; mkdir -p "$w"; echo POLYCALC_SCRATCH > {TMP_FILE}',
        f'  cp {name}.inp geom.xyz "$w"/ || {{ rm -rf "$w"; exit 1; }}',  # não deixa cópia parcial no disco do nó
        # o código fica guardado: mesmo morto por sinal, a saída volta à pasta da etapa (o diagnóstico lê a causa) e o
        # disco do nó é limpo antes de sair; o término normal é conferido abaixo
        '  rc=0',
        f'  ( cd "$w" && "$ORCA" {name}.inp > {name}.out 2> {name}.err ) {BUSY_OR_KEEP}  # repassado abaixo',
        '  if [ "$rc" != 75 ]; then',
        f"    cp {keep} . 2>/dev/null || true  # padrão sem arquivo não é erro",
        "  fi",
        '  rm -rf "$w"',
        '  if [ "$rc" = 75 ] || { [ "$rc" -gt 128 ] && [ "$rc" -le 192 ]; }; then exit "$rc"; fi',
        "else",
        f'  "$ORCA" {name}.inp > {name}.out 2> {name}.err {BUSY_OR_FAIL}',
        "fi",
        *(["fi"] if reuse else []),
        # cada conferência sai sozinha (sem depender do set -e), e o portão só roda depois do término normal
        f"grep -q 'ORCA TERMINATED NORMALLY' {name}.out || exit 1", f"{check} || exit 1",
        *([f"if grep -qiE '^!(.*[[:space:]])?(num)?freq([[:space:]]|$)' {name}.inp; then freq_gate {name}.out orca "
           f"{_imag_limits(prm, ORCA_IMAG_TOL_CM)} || exit 1; fi"] if stage == "dft" else [])])


# --------------------------------------------------------------------------- #
# run.sh e submissão
# --------------------------------------------------------------------------- #

# Resultado que prova que a etapa rodou (nome para o aviso, conferência na pasta da etapa). O run_stage só grava
# "completed" com ele: um programa que sai com código 0 sem o arquivo não conta como concluído (fica para rodar de novo).
STAGE_RESULT = {
    "xtb": ("xtbopt.xyz", "test -s xtbopt.xyz"),
    "stda": ("stda_spectrum.dat", "test -s stda_spectrum.dat"),
    "dftb": ("detailed.out", "test -s detailed.out"),
    "dft": ("dft.out", "grep -q 'ORCA TERMINATED NORMALLY' dft.out"),
    "tddft": ("tddft.out", "grep -q 'ABSORPTION SPECTRUM' tddft.out"),
    "md": ("xtb.trj", "test -s xtb.trj"),
    "scan": ("xtbscan.log", "test -e .not_applicable || test -s xtbscan.log"),
}
NO_RESULT_LOG = "polycalc_no_result.log"
# A etapa saiu com erro (que não o 75) depois de gravar o resultado principal: um passo intermediário falhou (ex.: o
# --vipea depois da otimização do xTB, parado pelo set -e) ou o programa foi interrompido no meio de um resultado escrito
# aos poucos (md, scan). O diagnóstico tem regra própria para este aviso.
STEP_FAILED_LOG = "polycalc_step_failed.log"
# Marcador próprio de aborto: a etapa (ou o run.sh) foi encerrada por um sinal antes do fim. Ela fica "failed", nunca
# "completed": a retomada roda de novo e o PolyCalc a mostra como pendência a refazer.
ABORTED_LOG = "polycalc_aborted.log"
ABORTED_MARK = "POLYCALC_ABORTED"
PACKAGE_ABORTED = "aborted"   # .polycalc_status da raiz quando o próprio run.sh foi interrompido por um sinal

RUN_HEADER = '''#!/usr/bin/env bash
# PolyCalc {version} — pacote {uid}
# Gerado em {created}. Execute com:  bash run.sh
# Programas (sobrescreva por variável de ambiente se necessário):
XTB="${{XTB:-xtb}}"
GXTB="${{GXTB:-gxtb}}"
XTB4STDA="${{XTB4STDA:-xtb4stda}}"
STDA="${{STDA:-stda}}"
DFTBPLUS="${{DFTBPLUS:-dftb+}}"
ORCA="${{ORCA:-orca}}"   # o ORCA paralelo exige o caminho absoluto do executável
ROOT="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
echo "running" > "$ROOT/.polycalc_status"
STAGE_NOW=""   # pasta da etapa que está rodando (para o aviso de aborto)
ABORTS=0       # etapas interrompidas por sinal nesta rodada
ROUND_N=""     # rodada da etapa ainda sem "fim" em .polycalc_runs (vazio: nenhuma)
ROUND_T0=0

stage_aborted() {{   # $1 = pasta da etapa, $2 = código de saída (128 + número do sinal)
  local sig; sig="$(kill -l $(( $2 - 128 )) 2>/dev/null || echo "?")"
  echo "POLYCALC_ABORTED: a etapa foi encerrada pelo sinal $sig (código $2) antes do fim e não conta como concluída; ela fica para refazer." > "$1/polycalc_aborted.log"
  echo "failed" > "$1/.polycalc_status"
  ABORTS=$(( ABORTS + 1 ))
}}

package_aborted() {{   # $1 = sinal recebido pelo próprio run.sh (TERM, INT, HUP)
  trap - TERM INT HUP   # primeiro: um segundo sinal logo em seguida não entra de novo aqui
  local code=$(( 128 + $(kill -l "$1") ))
  if [ -n "$STAGE_NOW" ] && [ "$(cat "$STAGE_NOW/.polycalc_status" 2>/dev/null)" = "running" ]; then
    stage_aborted "$STAGE_NOW" "$code"
  fi
  echo "aborted" > "$ROOT/.polycalc_status"   # nunca "completed": a retomada e a fila não o tratam como concluído
  if [ -n "$ROUND_N" ]; then round_end "$STAGE_NOW" "$code" $(( $(date +%s) - ROUND_T0 )); fi   # depois dos status
  echo "PolyCalc: pacote INTERROMPIDO pelo sinal $1 $(date '+%F %T'); não terminou. Rode bash run.sh de novo para refazer o que ficou."
  exit "$code"
}}
trap 'package_aborted TERM' TERM
trap 'package_aborted INT' INT
trap 'package_aborted HUP' HUP

polycalc_cores() {{   # núcleos que o computador de cálculo deu ao job, com o nome da fonte (só registro)
  if [ -n "${{SLURM_CPUS_ON_NODE:-}}" ]; then echo "SLURM_CPUS_ON_NODE=$SLURM_CPUS_ON_NODE"
  elif [ -n "${{PBS_NP:-}}" ]; then echo "PBS_NP=$PBS_NP"
  elif [ -n "${{NCPUS:-}}" ]; then echo "NCPUS=$NCPUS"
  elif command -v nproc >/dev/null 2>&1; then echo "nproc=$(nproc)"
  fi
}}

# Diário da etapa (.polycalc_runs, só acrescenta), para o manifesto de tempo somar também as rodadas cujas saídas uma
# rodada seguinte sobrescreveu: "inicio", uma "saida" por arquivo .out novo (SHA-256 e a linha de tempo total que o
# programa imprimiu, com o número dela) e "fim". "inicio" sem "fim" = rodada interrompida. O g98.out do xtb fica de
# fora: é a lista de modos da hessiana, não a saída de uma execução.
round_outputs() {{   # $1 = pasta da etapa, $2 = rodada
  ( cd "$1" || exit 0
    find . -name '*.out' ! -name g98.out -type f 2>/dev/null | LC_ALL=C sort | while IFS= read -r f; do
      f="${{f#./}}"
      n="$(printf '%s' "$f" | LC_ALL=C tr -c 'A-Za-z0-9_./-' _)"   # nome numa palavra só, para a linha do diário
      h="$( {{ sha256sum < "$f" || shasum -a 256 < "$f"; }} 2>/dev/null | cut -c1-64)"
      [ "${{#h}}" = 64 ] || continue   # sem programa de SHA-256: a rodada sai sem saída registrada, e o manifesto diz
      if grep -qF " sha256=$h arquivo=$n " .polycalc_runs 2>/dev/null; then continue; fi   # já registrada
      t="$(LC_ALL=C awk '
        {{ sub(/\\r$/, "") }}
        after && NF {{ if ($0 ~ /^[ \\t]*[*][ \\t]*wall-time:/) {{ n = NR; l = $0 }} after = 0 }}
        /^[ \\t]*total:[ \\t]*$/ {{ after = 1 }}
        /^[ \\t]*TOTAL RUN TIME:/ {{ n = NR; l = $0 }}
        END {{ gsub(/[^ -~]/, " ", l); sub(/^ +/, "", l); sub(/ +$/, "", l); printf "linha=%d tempo=%s", n, substr(l, 1, 160) }}
      ' 2>/dev/null < "$f")"   # pela entrada: como argumento, um nome com "=" seria uma atribuição do awk
      echo "saida rodada=$2 sha256=$h arquivo=$n ${{t:-linha=0 tempo=}}" >> .polycalc_runs
    done )
}}

round_start() {{   # $1 = pasta da etapa
  local log="$1/.polycalc_runs" n
  if [ -s "$log" ] && [ -n "$(tail -c 1 "$log")" ]; then echo >> "$log"; fi   # linha cortada por uma queda do nó
  n="$(grep -c '^inicio ' "$log" 2>/dev/null)"; n="${{n:-0}}"
  # Rodada anterior sem fim (SIGKILL, queda do nó), ou saídas de antes deste diário (rodada 0): registra antes de a
  # rodada nova as sobrescrever.
  if ! grep -q "^fim rodada=$n " "$log" 2>/dev/null; then round_outputs "$1" "$n"; fi
  rm -f "$1/.polycalc_reused"
  ROUND_N=$(( n + 1 )); ROUND_T0=$(date +%s)
  echo "inicio rodada=$ROUND_N" >> "$log"
}}

round_end() {{   # $1 = pasta da etapa, $2 = código, $3 = segundos no relógio do run.sh
  local n="$ROUND_N" reused=0; ROUND_N=""
  round_outputs "$1" "$n"
  if [ -e "$1/.polycalc_reused" ]; then reused=1; rm -f "$1/.polycalc_reused"; fi
  echo "fim rodada=$n wall_s=$3 rc=$2 reaproveitou=$reused" >> "$1/.polycalc_runs"
  # Computador ocupado antes de qualquer execução com tempo: nada foi calculado nesta rodada
  if [ "$2" = 75 ] && ! grep -q "^saida rodada=$n .* tempo=." "$1/.polycalc_runs"; then ( cd "$1" && keep_records ); fi
}}

keep_records() {{   # na pasta da etapa: esta rodada não calculou
  # máquina, núcleos e temporários continuam os da rodada que calculou (KEPT_*: o que havia antes desta rodada)
  local f v
  for f in host os cores tmp; do
    v="KEPT_$f"; v="${{!v:-}}"
    if [ -n "$v" ]; then echo "$v" > ".polycalc_$f"; else rm -f ".polycalc_$f"; fi
  done
}}

stage_reused() {{   # na pasta da etapa: geometria liberada à mão, o cálculo não é refeito nesta rodada
  keep_records
  : > .polycalc_reused
}}

polycalc_size_mb() {{   # $1 = MB inteiros; acima de 1024 MB, em GB com uma casa
  awk -v m="$1" 'BEGIN {{ if (m >= 1024) printf "%.1f GB", m / 1024; else printf "%d MB", m }}'
}}

scratch_fits() {{   # $1 = disco do nó; compara o espaço livre com a estimativa (MB) gravada no envio ao lado do .inp
  local need="" free
  # só arquivo comum (nem link nem FIFO), lido com limite: um /dev/zero ou FIFO no lugar não trava o run.sh
  if [ -f .polycalc_scratch_mb ] && [ ! -L .polycalc_scratch_mb ]; then
    need="$( {{ head -c 32 < .polycalc_scratch_mb | tr -dc 0-9; }} 2>/dev/null | head -c 12)"
  fi
  [ -n "$need" ] || return 0   # sem estimativa (base sem tabela, pacote antigo): usa o disco do nó como antes
  need=$((10#$need))   # base 10: zero à esquerda não vira octal
  free="$(df -Pk -- "$1" 2>/dev/null | awk 'NR > 1 {{ a = $4 }} END {{ print a + 0 }}')"
  [ "${{free:-0}}" -gt 0 ] || return 0   # df ilegível: não decide pelo disco
  if [ "$free" -lt "$((need * 1024))" ]; then
    echo "scratch: $(polycalc_size_mb $((free / 1024))) livres em $1, menos que os $(polycalc_size_mb "$need")" \
      "estimados; o ORCA roda na pasta da etapa" | tee polycalc_scratch.log >&2
    return 1
  fi
  rm -f polycalc_scratch.log
}}

freq_gate() {{   # $1 = saída com as frequências, $2 = formato (g98 | orca), $3 = tolerância em cm-1, $4 = máximo aceito
  local src="$1" fmt="$2" tol="$3" maxn="$4" b=0 n=0 v=""
  # b = blocos de frequências achados (0 = saída sem frequências), n = modos além da tolerância, v = os valores;
  # no ORCA vale o último bloco (o da geometria final)
  if [ -s "$src" ]; then
    read -r b n v <<< "$(LC_ALL=C awk -v f="$fmt" -v tol="$tol" '
      f == "g98" && /Frequencies --/ {{ b++; for (i = 3; i <= NF; i++) if ($i + 0 < -tol) {{ n++; v = v " " $i }} }}
      f == "orca" && /VIBRATIONAL FREQUENCIES/ {{ b++; n = 0; v = "" }}
      f == "orca" && b && $1 ~ /^[0-9]+:$/ && $3 == "cm**-1" {{ if ($2 + 0 < -tol) {{ n++; v = v " " $2 }} }}
      END {{ printf "%d %d%s\\n", b, n, v }}' "$src")"
  fi
  if [ "${{b:-0}}" = 0 ]; then
    printf 'source=%s\\ntol_cm=%s\\nmax_count=%s\\ncount=\\nimaginary_cm=\\nverdict=missing\\n' "$src" "$tol" "$maxn" > .polycalc_freq_gate
    echo "POLYCALC_FREQ_MISSING: a análise vibracional foi pedida, mas $src não tem as frequências. A geometria não seguiu para as etapas seguintes." | tee polycalc_freq.log
    return 1
  fi
  printf 'source=%s\\ntol_cm=%s\\nmax_count=%s\\ncount=%s\\nimaginary_cm=%s\\n' "$src" "$tol" "$maxn" "$n" "$v" > .polycalc_freq_gate
  if [ "$n" -le "$maxn" ]; then echo "verdict=pass" >> .polycalc_freq_gate; return 0; fi
  if [ -s .polycalc_freq_release ]; then  # liberação à mão (PolyCalc, com motivo): vale só para os mesmos valores
    if [ "$(sed -n 's/^imaginary_cm=//p' .polycalc_freq_release)" = "$v" ]; then
      echo "verdict=released" >> .polycalc_freq_gate
      echo "POLYCALC_FREQ_RELEASED: $n modo(s) imaginário(s) além de $tol cm-1 ($v); geometria liberada à mão, motivo em .polycalc_freq_release." | tee polycalc_freq.log
      return 0
    fi
    echo "POLYCALC_FREQ_REJECT: a liberação à mão valia para outros valores; estes não foram liberados." | tee polycalc_freq.log
  fi
  echo "verdict=reject" >> .polycalc_freq_gate
  echo "POLYCALC_FREQ_REJECT: $n modo(s) imaginário(s) além de $tol cm-1 ($v); esta etapa aceita até $maxn. A geometria não seguiu para as etapas seguintes." | tee -a polycalc_freq.log
  return 1
}}

run_stage() {{   # $1 = pasta do oligômero, $2 = pasta da etapa, $3 = pré-requisitos, $4 = função,
                 # $5 = conferência do resultado (função), $6 = resultado esperado (para o aviso)
  local mol="$1" dir="$2" deps="$3" fn="$4" check="${{5:-}}" want="${{6:-}}"
  if [ "$(cat "$ROOT/$mol/$dir/.polycalc_status" 2>/dev/null)" = "completed" ]; then
    if [ -z "$check" ] || ( cd "$ROOT/$mol/$dir" && $check ); then
      echo "[$mol] $dir: já concluída (retomada)"; return
    fi
    echo "[$mol] $dir: marcada como concluída, mas sem $want; roda de novo"
  fi
  for dep in $deps; do
    if [ "$(cat "$ROOT/$mol/$dep/.polycalc_status" 2>/dev/null)" != "completed" ]; then
      echo "skipped" > "$ROOT/$mol/$dir/.polycalc_status"; echo "[$mol] $dir: pulada ($dep não concluída)"; return
    fi
  done
  STAGE_NOW="$ROOT/$mol/$dir"   # antes do "running": um sinal a partir daqui marca a etapa como interrompida
  echo "running" > "$ROOT/$mol/$dir/.polycalc_status"
  rm -f "$ROOT/$mol/$dir/polycalc_busy.log" "$ROOT/$mol/$dir/polycalc_no_result.log" \
    "$ROOT/$mol/$dir/polycalc_step_failed.log" "$ROOT/$mol/$dir/polycalc_aborted.log" \
    "$ROOT/$mol/$dir/.polycalc_exit_code"   # avisos e código da rodada anterior
  round_start "$ROOT/$mol/$dir"
  echo "[$mol] $dir: iniciando $(date '+%F %T')"
  local f wall rc=0
  for f in host os cores tmp; do   # os registros da rodada anterior, para o keep_records
    printf -v "KEPT_$f" '%s' "$(head -c 256 "$ROOT/$mol/$dir/.polycalc_$f" 2>/dev/null)"
  done
  hostname > "$ROOT/$mol/$dir/.polycalc_host" 2>/dev/null || true  # só registro: sem ele, a etapa roda igual
  uname -srm > "$ROOT/$mol/$dir/.polycalc_os" 2>/dev/null || true  # idem (sistema, nos metadados de execução)
  polycalc_cores > "$ROOT/$mol/$dir/.polycalc_cores" 2>/dev/null || true  # idem (núcleos alocados, manifesto de tempo)
  echo etapa > "$ROOT/$mol/$dir/.polycalc_tmp"   # onde ficam os temporários; a etapa que usa outro disco regrava
  # Fora de "if" e de "||": senão o bash ignora o set -e e uma falha no meio da etapa não a pararia.
  ( cd "$ROOT/$mol/$dir" || exit 1; set -e; $fn ); rc=$?
  echo "$rc" > "$ROOT/$mol/$dir/.polycalc_exit_code"   # código do programa, para o manifesto de término
  # STAGE_NOW fica até o status final: um sinal durante a conferência do resultado ainda marca a etapa (o aviso de
  # aborto só a marca enquanto ela está "running", então não desfaz um "completed" ou "failed" já gravado)
  wall=$(( $(date +%s) - ROUND_T0 ))
  echo "$wall" > "$ROOT/$mol/$dir/.polycalc_wall_s"
  round_end "$ROOT/$mol/$dir" "$rc" "$wall"
  if [ "$rc" -gt 128 ] && [ "$rc" -le 192 ]; then  # morta por sinal: marcador de aborto, nunca "completed" nem resultado
    stage_aborted "$ROOT/$mol/$dir" "$rc"; echo "[$mol] $dir: INTERROMPIDA por sinal (código $rc); fica para refazer"
    return
  fi
  # Código 0 não basta: sem o arquivo de resultado a etapa não conta como concluída e fica para rodar de novo.
  if [ "$rc" = 0 ] && [ -n "$check" ] && ! ( cd "$ROOT/$mol/$dir" && $check ); then
    echo "POLYCALC_NO_RESULT: a etapa terminou sem erro, mas sem o resultado esperado ($want)." > "$ROOT/$mol/$dir/polycalc_no_result.log"
    rc=1; echo "$rc" > "$ROOT/$mol/$dir/.polycalc_exit_code"   # o manifesto nunca vê 0 numa etapa marcada como falha
  fi
  if [ "$rc" = 0 ]; then
    echo "completed" > "$ROOT/$mol/$dir/.polycalc_status"; echo "[$mol] $dir: concluída"
  else
    if [ "$rc" = 75 ]; then  # EX_TEMPFAIL: o programa esperou a vez no computador de cálculo e saiu sem rodar
      echo "POLYCALC_BUSY: computador de cálculo ocupado (código 75); esta etapa não rodou." > "$ROOT/$mol/$dir/polycalc_busy.log"
    elif [ -n "$check" ] && ( cd "$ROOT/$mol/$dir" && $check ); then  # resultado gravado, mas a etapa saiu com erro depois
      echo "POLYCALC_STEP_FAILED: a etapa saiu com erro (código $rc) depois de gravar $want." > "$ROOT/$mol/$dir/polycalc_step_failed.log"
      # As datas dos arquivos se perdem no .zip: a ordem das saídas (da mais recente) vai no aviso, para o diagnóstico
      echo "saidas: $(cd "$ROOT/$mol/$dir" && ls -t -- *.err *.out *.log */*.err */*.out 2>/dev/null | grep -v '^polycalc_' | head -n 8 | tr '\\n' ' ')" >> "$ROOT/$mol/$dir/polycalc_step_failed.log"
    fi
    echo "failed" > "$ROOT/$mol/$dir/.polycalc_status"; echo "[$mol] $dir: FALHOU"
  fi
}}
'''


_HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?")  # não pega <<< (here-string)


def _indent_stage(body: str) -> str:
    """Indenta o corpo da etapa dentro da função, menos o conteúdo e o fim de um heredoc: o terminador tem de ficar na
    coluna 0 e o Python do centrador não aceita recuo. Antes, ``quad_centered`` ligado deixava o run.sh sem fechar."""
    lines: list[str] = []
    end: str | None = None
    strip_tabs = False
    for line in body.splitlines():
        if end is not None:
            lines.append(line)
            if (line.lstrip("\t") if strip_tabs else line) == end:
                end = None
            continue
        lines.append("  " + line)
        match = _HEREDOC.search(line)
        if match:
            strip_tabs, end = bool(match.group(1)), match.group(2)
    return "\n".join(lines)


def stage_dependencies(config: dict) -> dict[str, str]:
    """Pasta de que cada etapa depende (a da geometria de partida): o run.sh pula a etapa quando ela não terminou."""
    st = config["stages"]
    return {
        "xtb": "00_ff",
        "stda": STAGE_DIRS[st["stda"]["params"]["geometry"]],
        "dftb": STAGE_DIRS[st["dftb"]["params"]["geometry"]],
        "dft": STAGE_DIRS[st["dft"]["params"]["geometry"]],
        "tddft": STAGE_DIRS[st["tddft"]["params"]["geometry"]],
        "md": STAGE_DIRS[st["md"]["params"]["geometry"]],
        "scan": "00_ff",
    }


def run_script(uid: str, version: str, created: str, config: dict, molecule_dirs: list[str],
               charges: dict[str, int]) -> str:
    st = config["stages"]
    enabled = [s for s in RUN_ORDER if st[s]["enabled"]]
    out = [RUN_HEADER.format(uid=uid, version=version, created=created)]
    deps = stage_dependencies(config)
    for stage in enabled:
        prm = st[stage]["params"]
        if stage == "xtb":
            body = xtb_stage_script(prm)
        elif stage == "stda":
            body = stda_stage_script(prm, st["xtb"]["params"]["charge"] if st["xtb"]["enabled"] else 0)
        elif stage == "dftb":
            body = dftb_stage_script(prm)
        elif stage == "md":
            body = md_stage_script(prm)
        elif stage == "scan":
            body = scan_stage_script(prm)
        else:
            body = orca_stage_script(stage, prm)
        out.append(f"stage_{stage}() {{\n" + _indent_stage(body) + "\n}\n")
        out.append(f"result_{stage}() {{ {STAGE_RESULT[stage][1]}; }}\n")
    out.append("for MOL in " + " ".join(shlex.quote(m) for m in molecule_dirs) + "; do")
    for stage in enabled:
        out.append(f'  run_stage "$MOL" {STAGE_DIRS[stage]} "{deps[stage]}" stage_{stage} result_{stage} '
                   f'{shlex.quote(STAGE_RESULT[stage][0])}')
    out.append("done")
    out.append(RUN_FOOTER)
    return "\n".join(out) + "\n"


# Fim do run.sh. O fim nunca sai sem aviso quando uma etapa foi morta por sinal: elas não contam como concluídas.
RUN_FOOTER = f"""echo "completed" > "$ROOT/.polycalc_status"
if [ "$ABORTS" -gt 0 ]; then
  echo "PolyCalc: pacote terminou $(date '+%F %T') COM $ABORTS etapa(s) interrompida(s) por sinal; elas não contam \\
como concluídas e ficam para refazer (veja {ABORTED_LOG} em cada uma). Rode bash run.sh de novo para refazê-las."
else
  echo "PolyCalc: pacote concluído $(date '+%F %T')"
fi"""


SCHEDULER_VALUE = re.compile(r"^[A-Za-z0-9_.:@+/-]+$")


def scheduler_value(label: str, value: str | None) -> str | None:
    """Valor que vai numa diretiva ``#SBATCH``/``#PBS``: sem espaço nem quebra de linha."""
    if value in (None, ""):
        return None
    value = str(value).strip()
    if not SCHEDULER_VALUE.match(value):
        raise ValueError(f"{label}: use só letras, números e . _ : @ + / - (sem espaços nem quebras de linha).")
    return value


_MEM = re.compile(r"^([1-9][0-9]{0,6})(b|kb|mb|gb|tb)$")


def scheduler_mem(value: str | None) -> str | None:
    """Memória do nó para ``#PBS -l mem=``: inteiro e unidade (b, kb, mb, gb, tb), por exemplo ``64gb``."""
    if value in (None, ""):
        return None
    value = str(value).strip().lower()
    if not _MEM.match(value):
        raise ValueError("Memória: use um número inteiro e a unidade, por exemplo 64gb ou 32000mb.")
    return value


def _double_quoted(value: str) -> str:
    """Entre aspas duplas, com $, `, \\ e " escapados (o valor é literal)."""
    return '"' + re.sub(r'([\\"$`])', r"\\\1", value) + '"'


_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def valid_email(value: str | None) -> bool:
    return bool(value) and bool(_EMAIL.fullmatch(cast(str, value)))


_MB = {"b": 1 / 2**20, "kb": 1 / 1024, "mb": 1, "gb": 1024, "tb": 1024**2}


def omp_stacksize(mem: str | None, ntasks: int) -> str | None:
    """Pilha OpenMP por thread que cabe na memória do job: metade da memória dividida pelas threads, de 256 MB a 4 GB.

    Desde o Linux 4.7 a pilha das threads conta no limite de dados (RLIMIT_DATA) que o PBS/Torque aplica com
    ``-l mem``: 8 threads com 4 GB cada não cabem num job de 16 GB, e o xtb aborta ("OMP: Error #34")."""
    m = _MEM.match(str(mem or "").strip().lower())
    if not m:
        return None
    total_mb = int(m.group(1)) * _MB[m.group(2)]
    return f"{int(max(256, min(4096, total_mb / (2 * max(1, ntasks)))))}M"


_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ENV_VALUE = re.compile(r"^[A-Za-z0-9_./:@+=,~{}$-]+$")


def parse_env_exports(text: str | None) -> list[tuple[str, str]]:
    """Variáveis extras do perfil, uma por linha (``NOME=valor``). O valor pode citar outras variáveis ($HOME,
    ${LD_LIBRARY_PATH}), mas não aspas, espaços, crases, ponto e vírgula nem ``$(``: nada além de atribuir caminhos."""
    out = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        name, value = name.strip().removeprefix("export ").strip(), value.strip()
        if not sep or not _ENV_NAME.match(name) or not _ENV_VALUE.match(value) or "$(" in value:
            raise ValueError(f"Variável de ambiente inválida: {line[:60]!r}. Use NOME=valor, sem espaços nem aspas.")
        out.append((name, value))
    return out


def submit_script(scheduler: str, uid: str, profile: dict, *, entry: str = "run.sh", job_name: str | None = None) -> str:
    """Script de fila do pacote. ``entry``/``job_name``: o job 0 do portão de reprodutibilidade usa o mesmo cabeçalho
    (mesma fila, conta e ambiente) com outro script e outro nome."""
    module_list = [m.strip() for m in (profile.get("modules") or "").split(",") if m.strip()]
    # 'module' é uma função do shell de login: o job roda em bash simples, então carrega o /etc/profile antes.
    modules = "\n".join((["[ -r /etc/profile ] && . /etc/profile >/dev/null 2>&1"] if module_list else [])
                         + [f"module load {shlex.quote(m)}" for m in module_list])
    exports = "\n".join(f"export {k}={_double_quoted(str(v))}"
                         for k, v in (profile.get("binaries") or {}).items() if v and k.isidentifier())
    extra = "\n".join(f'export {k}="{v}"' for k, v in parse_env_exports(profile.get("env_exports")))
    exports = "\n".join(filter(None, [exports, extra]))
    ntasks = int(profile.get("ntasks") or 1)
    walltime = scheduler_value("Tempo máximo", profile.get("walltime")) or "24:00:00"
    profile = {**profile, "partition": scheduler_value("Partição/fila", profile.get("partition")),
               "account": scheduler_value("Conta", profile.get("account")), "mem": scheduler_mem(profile.get("mem"))}
    if scheduler == "slurm":
        head = ["#!/bin/bash", f"#SBATCH -J {job_name or f'polycalc-{uid}'}", "#SBATCH -N 1", f"#SBATCH --ntasks={ntasks}",
                f"#SBATCH -t {walltime}", "#SBATCH -o polycalc-%j.log"]
        if profile.get("partition"):
            head.append(f"#SBATCH -p {profile['partition']}")
        if profile.get("account"):
            head.append(f"#SBATCH -A {profile['account']}")
        if valid_email(profile.get("notify_email")):  # o aviso do Slurm também aciona o vigia (E16-S03)
            head += ["#SBATCH --mail-type=END,FAIL", f"#SBATCH --mail-user={profile['notify_email']}"]
        cd = 'cd "$SLURM_SUBMIT_DIR"'
    else:
        head = ["#!/bin/bash", f"#PBS -N {job_name or f'pc-{uid[-8:]}'}", f"#PBS -l nodes=1:ppn={ntasks}", f"#PBS -l walltime={walltime}",
                "#PBS -j oe"]
        if profile.get("mem"):  # sem isto o PBS dá a memória padrão da fila, pouca para DFT/TD-DFT
            head.append(f"#PBS -l mem={profile['mem']}")
        if profile.get("partition"):
            head.append(f"#PBS -q {profile['partition']}")
        if profile.get("account"):
            head.append(f"#PBS -A {profile['account']}")
        if valid_email(profile.get("notify_email")):  # a = abortado, e = terminou; o aviso também aciona o vigia
            head += ["#PBS -m ae", f"#PBS -M {profile['notify_email']}"]
        cd = 'cd "$PBS_O_WORKDIR"'
        # ORCA com MPI no PBS: o Open MPI recusa mais processos que os slots que ele enxerga no nó
        exports = "\n".join(filter(None, [exports, "export OMPI_MCA_rmaps_base_oversubscribe=1"]))
    stack = omp_stacksize(profile.get("mem"), ntasks)
    if stack:  # sem memória pedida, vale o padrão do run.sh (4G)
        exports = "\n".join(filter(None, [exports, f"export POLYCALC_OMP_STACKSIZE={stack}"]))
    return "\n".join(head + ["", modules, exports, cd, f"bash {entry}"]) + "\n"


# --------------------------------------------------------------------------- #
# Lumerical FDTD
# --------------------------------------------------------------------------- #

def lumerical_script(device: dict, lum: dict, uid: str) -> str:
    """Script .lsf: empilhamento plano, onda plana pelo substrato, absorção na camada ativa e Jsc máximo."""

    layers = device["layers"]
    stack = [l for l in layers if l.get("role") != "substrato"]
    active_index = next(i for i, l in enumerate(stack) if l.get("role") == "ativa")
    is3d = lum["dimension"] == "3D"
    span = 0.1  # µm; empilhamento plano com contorno periódico: a largura lateral é irrelevante
    total = sum(float(l["thickness_nm"]) for l in stack) / 1000.0
    lines = [
        f"# PolyCalc — script Lumerical FDTD ({uid})",
        "# Empilhamento plano: luz entra pelo substrato (topo) e se propaga em -y (2D) / -z (3D).",
        "# Absorção na camada ativa = fluxo no topo da camada − fluxo na base (monitores de potência).",
        "# Jsc máx = q ∫ A(λ) · S(λ) · λ/(h c) dλ, com S(λ) em W·m⁻²·nm⁻¹ lido de arquivo.",
        "# CONFIRA: nomes de materiais da base do Lumerical e arquivos n,k (colunas: λ[nm] n k).",
        "",
        "switchtolayout; deleteall; clear;",
        f'axis = "{"z" if is3d else "y"}";',
        f"wl_min = {float(lum['wl_min'])}e-9; wl_max = {float(lum['wl_max'])}e-9;",
        "",
        "function nkmaterial(name, path) {",
        "  d = readdata(path);              # colunas: lambda[nm] n k",
        "  f = c / (d(:,1) * 1e-9);",
        "  eps = (d(:,2) + 1i * d(:,3))^2;",
        "  m = addmaterial(\"Sampled 3D data\");",
        "  setmaterial(m, \"name\", name);",
        "  setmaterial(name, \"sampled 3d data\", [f, eps]);",
        "  return name;",
        "}",
        "",
    ]
    y = total
    names = []
    for i, layer in enumerate(stack):
        t = float(layer["thickness_nm"]) / 1000.0
        name = f"L{i + 1}_{re.sub(r'[^A-Za-z0-9]+', '_', layer.get('role', 'camada'))}"
        names.append(name)
        if layer.get("nk") == "file":
            mat = f'nkmaterial("{name}_nk", "{layer["nk_file"]}")'
        else:
            mat = f'"{layer["material"]}"'
        center = y - t / 2
        lines += [
            f"# {layer.get('role')}: {layer.get('material')} — {layer['thickness_nm']} nm",
            "addrect;", f'set("name", "{name}");', f"set(\"material\", {mat});",
            f'set("x", 0); set("x span", {span * 3}e-6);',
        ]
        if is3d:
            lines += [f'set("y", 0); set("y span", {span * 3}e-6);', f'set("z", {center}e-6); set("z span", {t}e-6);']
        else:
            lines += [f'set("y", {center}e-6); set("y span", {t}e-6);']
        lines.append("")
        y -= t
    substrate = next((l for l in layers if l.get("role") == "substrato"), None)
    sub_mat = f'"{substrate["material"]}"' if substrate and substrate.get("nk") != "file" else (
        f'nkmaterial("substrato_nk", "{substrate["nk_file"]}")' if substrate else '"etch"')
    lines += [
        "# substrato semi-infinito acima do empilhamento (a luz entra por aqui)",
        "addrect;", 'set("name", "substrato");', f"set(\"material\", {sub_mat});",
        f'set("x", 0); set("x span", {span * 3}e-6);',
        (f'set("y", 0); set("y span", {span * 3}e-6); set("z min", {total}e-6); set("z max", {total + 2}e-6);' if is3d
         else f'set("y min", {total}e-6); set("y max", {total + 2}e-6);'),
        "",
        f"addfdtd; set(\"dimension\", \"{'3D' if is3d else '2D'}\");",
        f'set("x", 0); set("x span", {span}e-6);',
        'set("x min bc", "Periodic");',
        (f'set("y", 0); set("y span", {span}e-6); set("y min bc", "Periodic"); '
         f'set("z min", -0.3e-6); set("z max", {total + 0.6}e-6);' if is3d
         else f'set("y min", -0.3e-6); set("y max", {total + 0.6}e-6);'),
        f'set("mesh accuracy", {int(lum["mesh_accuracy"])});',
        f'set("simulation time", {float(lum["sim_time_fs"])}e-15);',
        "",
        f"addplane; set(\"name\", \"fonte\"); set(\"injection axis\", \"{'z' if is3d else 'y'}\"); set(\"direction\", \"Backward\");",
        f'set("x", 0); set("x span", {span * 2}e-6);',
        (f'set("y", 0); set("y span", {span * 2}e-6); set("z", {total + 0.4}e-6);' if is3d
         else f'set("y", {total + 0.4}e-6);'),
        'set("wavelength start", wl_min); set("wavelength stop", wl_max);',
        "",
        f'setglobalmonitor("frequency points", {int(lum["n_freq"])});',
    ]
    # monitores no topo e na base da camada ativa
    top = total - sum(float(l["thickness_nm"]) for l in stack[:active_index]) / 1000.0
    bottom = top - float(stack[active_index]["thickness_nm"]) / 1000.0
    for mon, pos in (("T_topo_ativa", top + 0.001), ("T_base_ativa", bottom - 0.001)):
        lines += [f"addpower; set(\"name\", \"{mon}\"); set(\"monitor type\", \"{'2D Z-normal' if is3d else 'Linear Y'}\");",
                  f'set("x", 0); set("x span", {span * 2}e-6);',
                  (f'set("y", 0); set("y span", {span * 2}e-6); set("z", {pos}e-6);' if is3d else f'set("y", {pos}e-6);')]
    lines += [
        "",
        f'save("polycalc_{uid}.fsp");',
        "run;",
        "",
        "# ---------------- pós-processamento ----------------",
        "f = getdata(\"T_topo_ativa\", \"f\");",
        "lam = c / f;",
        "A = abs(transmission(\"T_topo_ativa\")) - abs(transmission(\"T_base_ativa\"));",
        f"q = {ELEMENTARY_CHARGE_C!r}; h = {PLANCK_J_S!r};",   # polycalc.constants (SI de 2019, exatos)
        f'spectra = {{{", ".join(chr(34) + s + chr(34) for s in lum["sources"])}}};',
        f'folder = "{(lum.get("spectrum_dir") or "").rstrip("/")}/";',
    ]
    pixel = device.get("pixel_area")
    lines += [
        f"pixel_area_m2 = {float(pixel) * 1e-6 if pixel else 0};",
        "for (i = 1:length(spectra)) {",
        "  s = readdata(folder + spectra{i} + \".csv\");   # λ[nm], W m^-2 nm^-1",
        "  S = interp(s(:,2), s(:,1) * 1e-9, lam);",
        "  integrando = A * S * (lam / (h * c)) * q;      # A m^-2 nm^-1",
        "  Jsc = integrate(integrando, 1, lam * 1e9);       # A m^-2",
        "  ?spectra{i} + \": Jsc_max = \" + num(Jsc * 0.1) + \" mA/cm2\";",
        "  if (pixel_area_m2 > 0) { ?\"   corrente no pixel = \" + num(Jsc * pixel_area_m2 * 1e3) + \" mA\"; }",
        "  write(\"jsc_\" + spectra{i} + \".txt\", num(Jsc * 0.1));",
        "}",
        "matlabsave(\"absorcao_ativa.mat\", lam, A);",
        "write(\"polycalc_done.txt\", \"ok\");",
    ]
    return "\n".join(lines) + "\n"
