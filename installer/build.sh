#!/usr/bin/env bash
# Gera o instalador stand-alone do PolyCalc para ESTE sistema (rode uma vez em cada: Linux e macOS).
#
#   conda install -n base -c conda-forge constructor   # uma vez
#   bash installer/build.sh
#
# Linux gerado num Mac (sem testar aqui): baixe o conda-standalone do Linux e passe a plataforma:
#   bash installer/build.sh --platform linux-64 --conda-exe /caminho/linux/standalone_conda/conda.exe
#
# Resultado em installer/dist/: PolyCalc-<versão>-<sistema>.sh (Linux e macOS; sem .pkg, que instala fora de ~/PolyCalc).
#
# o instalador é só a camada RUNTIME (Python e dependências) + supervisor/lançador/lab_git. O código do
# PolyCalc NÃO vai no instalador: chega pelo repositório (tags assinadas), com `polycalc setup` (ver
# docs/ATUALIZACAO-LAB.md). Nada é empacotado para publicação.
# O instalador funciona sem internet e traz Python, RDKit, Mordred, pandas, Open Babel e o xTB 6.7.1. O ORCA não pode ir junto (licença acadêmica, com cadastro): veja docs/INSTALACAO.md.
#
# sTDA no Linux: os executáveis oficiais (grimme-lab/stda, LGPL) não estão no conda-forge. Para incluí-los,
# antes do build copie xtb4stda, stda e os dois .param_stda*.xtb para installer/stda-bin/.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(dirname "$here")"
work="$here/build"
rm -rf "$work"
mkdir -p "$work" "$here/dist"

cp "$here/construct.yaml" "$here/post_install.sh" "$here/supervisor.py" "$here/lab_git.py" "$here/polycalc-launcher.sh" "$here/runtime.json" "$work/"
if [ -d "$here/stda-bin" ]; then
  cp -R "$here/stda-bin" "$work/stda-bin"
  printf '  - stda-bin: stda-bin  # [linux]\n' >> "$work/construct.yaml"
fi
version="$(python -c 'import tomllib,sys; print(tomllib.load(open(sys.argv[1],"rb"))["project"]["version"])' "$root/pyproject.toml")"
sed -i.bak -e "s/@VERSION@/$version/" "$work/construct.yaml" && rm "$work/construct.yaml.bak"
constructor "$work" --output-dir "$here/dist" "$@"   # argumentos extras vão para o constructor
ls -lh "$here/dist"
