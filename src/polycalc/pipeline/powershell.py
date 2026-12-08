"""Escritor PowerShell do plano de etapas (``run.ps1``; ADR-005, D17).

Faz o mesmo que ``inputs.run_script`` (``run.sh``): mesmas etapas, mesma ordem, mesmos ``.inp`` (gerados em
``inputs``), mesmos ``.polycalc_status``. Só muda o shell. Valores que vêm do usuário entram sempre entre aspas
simples (``platform.ps_quote``), então nada é expandido pelo PowerShell.

Verificação: estrutura e paridade com o ``run.sh`` nos testes (``tests/test_script_platform.py``); o parse real
do PowerShell não é testado nesta versão (Windows fora do suporte).
"""

from __future__ import annotations

from ..platform import ps_quote
from .inputs import GEOMETRY_OUTPUT, NO_VIPEA_METHODS, RUN_ORDER, STAGE_DIRS, xtb_args, xtb_cycles, xtb_md_args, xtb_vipea_args


def _arr(tokens: list[str]) -> str:
    return "@(" + ", ".join(ps_quote(t) for t in tokens) + ")"


def _geom(prm: dict) -> str:
    return f"../{STAGE_DIRS[prm['geometry']]}/{GEOMETRY_OUTPUT[prm['geometry']]}"


RUN_HEADER = """# PolyCalc {version} — pacote {uid}
# Gerado em {created}. Execute com:  powershell -NoProfile -ExecutionPolicy Bypass -File run.ps1
# Programas (sobrescreva por variável de ambiente se necessário):
$ErrorActionPreference = 'Stop'
function Get-Tool([string]$Name, [string]$Default) {{ $v = [Environment]::GetEnvironmentVariable($Name); if ($v) {{ $v }} else {{ $Default }} }}
$XTB = Get-Tool 'XTB' 'xtb'
$GXTB = Get-Tool 'GXTB' 'gxtb'
$XTB4STDA = Get-Tool 'XTB4STDA' 'xtb4stda'
$STDA = Get-Tool 'STDA' 'stda'
$DFTBPLUS = Get-Tool 'DFTBPLUS' 'dftb+'
$ORCA = Get-Tool 'ORCA' 'orca'   # o ORCA paralelo exige o caminho completo do executável
$PYTHON = Get-Tool 'PYTHON' 'python'
$ROOT = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Content -Path (Join-Path $ROOT '.polycalc_status') -Value 'running' -Encoding ascii

function Invoke-Tool {{   # executa um programa gravando stdout/stderr em arquivos; erro se o código de saída != 0
  param([string]$Exe, [string[]]$ArgList = @(), [string]$Out, [string]$Err, [switch]$AllowFail)
  $cmd = Get-Command $Exe -ErrorAction SilentlyContinue
  if (-not $cmd) {{ throw "Programa não encontrado: $Exe" }}
  $joined = ($ArgList | ForEach-Object {{ '"' + ($_ -replace '"', '\\"') + '"' }}) -join ' '
  $p = Start-Process -FilePath $cmd.Source -ArgumentList $joined -NoNewWindow -Wait -PassThru `
       -RedirectStandardOutput $Out -RedirectStandardError $Err
  if ($p.ExitCode -ne 0 -and -not $AllowFail) {{ throw "$Exe terminou com código $($p.ExitCode)" }}
}}
function Test-NonEmpty([string]$Path) {{ (Test-Path $Path) -and ((Get-Item $Path).Length -gt 0) }}
function Assert-NonEmpty([string]$Path) {{ if (-not (Test-NonEmpty $Path)) {{ throw "Arquivo ausente ou vazio: $Path" }} }}
function Assert-Contains([string]$Path, [string]$Text) {{
  if (-not ((Test-Path $Path) -and (Select-String -Path $Path -Pattern $Text -SimpleMatch -Quiet))) {{ throw "Texto não encontrado em ${{Path}}: $Text" }}
}}

function Run-Stage {{   # $mol = pasta do oligômero, $dir = pasta da etapa, $deps = pré-requisitos, $fn = função
  param([string]$mol, [string]$dir, [string[]]$deps, [string]$fn)
  $stageDir = Join-Path (Join-Path $ROOT $mol) $dir
  $own = Join-Path $stageDir '.polycalc_status'
  if ((Test-Path $own) -and ((Get-Content $own -Raw).Trim() -eq 'completed')) {{
    Write-Host "[$mol] ${{dir}}: já concluída (retomada)"; return
  }}
  foreach ($dep in $deps) {{
    $depStatus = Join-Path (Join-Path (Join-Path $ROOT $mol) $dep) '.polycalc_status'
    if (-not (Test-Path $depStatus) -or ((Get-Content $depStatus -Raw).Trim() -ne 'completed')) {{
      Set-Content -Path (Join-Path $stageDir '.polycalc_status') -Value 'skipped' -Encoding ascii
      Write-Host "[$mol] ${{dir}}: pulada ($dep não concluída)"; return
    }}
  }}
  Set-Content -Path (Join-Path $stageDir '.polycalc_status') -Value 'running' -Encoding ascii
  Write-Host "[$mol] ${{dir}}: iniciando $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
  Push-Location $stageDir
  try {{
    & $fn
    Set-Content -Path (Join-Path $stageDir '.polycalc_status') -Value 'completed' -Encoding ascii
    Write-Host "[$mol] ${{dir}}: concluída"
  }} catch {{
    Set-Content -Path (Join-Path $stageDir '.polycalc_status') -Value 'failed' -Encoding ascii
    Write-Host "[$mol] ${{dir}}: FALHOU — $($_.Exception.Message)"
  }} finally {{ Pop-Location }}
}}
"""


def xtb_stage(prm: dict) -> list[str]:
    lines = [f"$env:OMP_NUM_THREADS = '{int(prm.get('threads') or 1)}'", "$env:OMP_STACKSIZE = '4G'",
             "Copy-Item '../00_ff/geom.xyz' 'input.xyz' -Force"]
    if prm["method"] == "gxtb":
        lines += [
            f"Set-Content -Path '.CHRG' -Value '{int(prm['charge'])}' -Encoding ascii",
            f"Set-Content -Path '.UHF' -Value '{int(prm['uhf'])}' -Encoding ascii",
            "Invoke-Tool $XTB @('input.xyz', '--driver', \"$GXTB -grad -c xtbdriver.xyz\", '--opt', "
            f"{', '.join([ps_quote(prm['opt_level'])] + [ps_quote(c) for c in xtb_cycles(prm)])}) 'xtb.out' 'xtb.err'",
            "Invoke-Tool $GXTB @('-c', 'xtbopt.xyz') 'gxtb_final.out' 'gxtb_final.err' -AllowFail",
        ]
    else:
        lines.append(f"Invoke-Tool $XTB {_arr(['input.xyz'] + xtb_args(prm, opt=True))} 'xtb.out' 'xtb.err'")
        if prm.get("vipea") and prm["method"] not in NO_VIPEA_METHODS:
            lines.append(f"Invoke-Tool $XTB {_arr(['xtbopt.xyz'] + xtb_vipea_args(prm))} 'props.out' 'props.err'")
    lines.append("Assert-NonEmpty 'xtbopt.xyz'")
    return lines


def stda_stage(prm: dict, charge: int) -> list[str]:
    flags = ["-xtb", "-e", f"{prm['energy_window']:g}"]
    if prm["method"] == "rpa":
        flags.append("-rpa")
    if prm.get("triplets"):
        flags.append("-t")
    return [
        f"$env:OMP_NUM_THREADS = '{int(prm.get('threads') or 1)}'", "$env:OMP_STACKSIZE = '1G'",
        f"Copy-Item {ps_quote(_geom(prm))} 'geom.xyz' -Force",
        f"Invoke-Tool $XTB4STDA {_arr(['geom.xyz', '-chrg', str(int(charge))])} 'xtb4stda.out' 'xtb4stda.err'",
        f"Invoke-Tool $STDA {_arr(flags)} 'stda.out' 'stda.err'",
        "Assert-NonEmpty 'tda.dat'",
        "Copy-Item 'tda.dat' 'stda_spectrum.dat' -Force",
    ]


def dftb_stage(prm: dict) -> list[str]:
    geom = _geom(prm)
    args = ["../../tools/xyz2gen.py", geom]
    if prm.get("periodic"):
        a, b, c = prm["lattice"]
        al, be, ga = prm.get("angles") or [90, 90, 90]
        args += ["--cell", str(a), str(b), str(c), str(al), str(be), str(ga)]
    return [f"Invoke-Tool $PYTHON {_arr(args)} 'geom.gen' 'xyz2gen.err'",
            "Invoke-Tool $DFTBPLUS @() 'dftb.out' 'dftb.err'",
            "Assert-NonEmpty 'detailed.out'"]


def orca_stage(stage: str, prm: dict) -> list[str]:
    name = "dft" if stage == "dft" else "tddft"
    lines = [f"Copy-Item {ps_quote(_geom(prm))} 'geom.xyz' -Force",
             f"Invoke-Tool $ORCA @('{name}.inp') '{name}.out' '{name}.err'",
             f"Assert-Contains '{name}.out' 'ORCA TERMINATED NORMALLY'"]
    if stage == "dft":
        lines.append("if (-not ((Test-NonEmpty 'dft.xyz') -or (Test-NonEmpty 'dft.out'))) { throw 'dft.xyz e dft.out ausentes' }")
    else:
        lines.append("Assert-Contains 'tddft.out' 'ABSORPTION SPECTRUM'")
    return lines


def md_stage(prm: dict) -> list[str]:
    return [f"$env:OMP_NUM_THREADS = '{int(prm.get('threads') or 1)}'", "$env:OMP_STACKSIZE = '4G'",
            f"Copy-Item {ps_quote(_geom(prm))} 'geom.xyz' -Force",
            f"Invoke-Tool $XTB {_arr(xtb_md_args(prm))} 'md.out' 'md.err'",
            "Assert-NonEmpty 'xtb.trj'"]


def run_script_ps1(uid: str, version: str, created: str, config: dict, molecule_dirs: list[str],
                   charges: dict[str, int]) -> str:
    st = config["stages"]
    enabled = [s for s in RUN_ORDER if st[s]["enabled"] and s != "scan"]  # varredura torsional: só no run.sh (bash)
    deps = {s: STAGE_DIRS[st[s]["params"]["geometry"]] for s in ("stda", "dftb", "dft", "tddft", "md")}
    deps["xtb"] = "00_ff"
    out = [RUN_HEADER.format(uid=uid, version=version, created=created)]
    for stage in enabled:
        prm = st[stage]["params"]
        if stage == "xtb":
            body = xtb_stage(prm)
        elif stage == "stda":
            body = stda_stage(prm, st["xtb"]["params"]["charge"] if st["xtb"]["enabled"] else 0)
        elif stage == "dftb":
            body = dftb_stage(prm)
        elif stage == "md":
            body = md_stage(prm)
        else:
            body = orca_stage(stage, prm)
        out.append(f"function Stage-{stage} {{\n" + "\n".join("  " + line for line in body) + "\n}\n")
    out.append("foreach ($MOL in @(" + ", ".join(ps_quote(m) for m in molecule_dirs) + ")) {")
    for stage in enabled:
        out.append(f"  Run-Stage $MOL {ps_quote(STAGE_DIRS[stage])} @({ps_quote(deps[stage])}) 'Stage-{stage}'")
    if st["scan"]["enabled"]:  # a pasta existe para toda etapa ligada: sem a marca, a importação a contaria "sem resultado"
        out.append(f"  $scan = Join-Path (Join-Path $ROOT $MOL) {ps_quote(STAGE_DIRS['scan'])}")
        out.append("  if (Test-Path $scan) { Set-Content -Path (Join-Path $scan '.not_applicable') "
                   "-Value 'run.ps1: a varredura torsional roda só no run.sh (bash)' -Encoding utf8 }")
    out.append("}")
    out.append("Set-Content -Path (Join-Path $ROOT '.polycalc_status') -Value 'completed' -Encoding ascii")
    out.append("Write-Host \"PolyCalc: pacote concluído $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')\"")
    return "\n".join(out) + "\n"
