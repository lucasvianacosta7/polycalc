#!/bin/sh
# Depois de copiar os pacotes do conda: prepara a camada runtime do PolyCalc, sem internet e sem root.
#
#   ~/PolyCalc/runtime/              este PREFIX: Python, dependências, git e ssh (só o instalador completo troca)
#   ~/PolyCalc/bin/polycalc          lançador (setup, supervisor e comandos do terminal)
#   ~/PolyCalc/bin/lab_git.py        busca e confere as tags assinadas (fora das atualizações)
#   ~/PolyCalc/trust/                chave PÚBLICA de assinatura do mantenedor (allowed_signers, 600)
#   ~/polycalc_data/                 dados do pesquisador (700), separados do programa
#
# O CÓDIGO do PolyCalc não vem aqui: depois de gravar a chave pública em trust/allowed_signers, rode uma vez
#   ~/PolyCalc/bin/polycalc setup https://github.com/<dono>/polycalc.git
# (passo a passo em docs/ATUALIZACAO-LAB.md). Nada é apagado.
set -eu
umask 077

ROOT="$(dirname "$PREFIX")"
mkdir -p "$ROOT/bin" "$ROOT/state" "$ROOT/versions" "$ROOT/trust"
chmod 700 "$ROOT/bin" "$ROOT/state" "$ROOT/versions" "$ROOT/trust"

cp "$PREFIX/runtime.json" "$PREFIX/polycalc-runtime.json"
cp "$PREFIX/supervisor.py" "$ROOT/bin/polycalc-supervisor.py"
cp "$PREFIX/lab_git.py" "$ROOT/bin/lab_git.py"
cp "$PREFIX/polycalc-launcher.sh" "$ROOT/bin/polycalc"
chmod 700 "$ROOT/bin/polycalc"

DATA="${POLYCALC_HOME:-$HOME/polycalc_data}"
mkdir -p "$DATA" && chmod 700 "$DATA"

# sTDA (Linux): os executáveis oficiais não estão no conda-forge; quando o build os inclui, ficam em bin/.
if [ -d "$PREFIX/stda-bin" ]; then
  cp "$PREFIX"/stda-bin/xtb4stda "$PREFIX"/stda-bin/stda "$PREFIX/bin/" 2>/dev/null || true
  chmod +x "$PREFIX/bin/xtb4stda" "$PREFIX/bin/stda" 2>/dev/null || true
  mkdir -p "$PREFIX/share/stda" && cp "$PREFIX"/stda-bin/.param_stda*.xtb "$PREFIX/share/stda/" 2>/dev/null || true
fi

# Atalho no menu do Linux (abre o PolyCalc e o navegador em http://127.0.0.1:8765).
APPS="${POLYCALC_DESKTOP_DIR:-}"
if [ -z "$APPS" ] && [ "$(uname -s)" = "Linux" ]; then
  APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
fi
if [ -n "$APPS" ]; then
  mkdir -p "$APPS"
  cat > "$APPS/polycalc.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=PolyCalc
Comment=Modelagem computacional de polímeros (abre no navegador)
Exec="$ROOT/bin/polycalc" --open
Terminal=false
Categories=Science;Chemistry;Education;
EOF
  chmod 600 "$APPS/polycalc.desktop"
fi

echo "Runtime do PolyCalc instalado em $ROOT."
echo "Próximo passo (uma vez): gravar a chave pública de assinatura em $ROOT/trust/allowed_signers e rodar"
echo "  $ROOT/bin/polycalc setup https://github.com/<dono>/polycalc.git"
echo "Passo a passo: docs/ATUALIZACAO-LAB.md"
