#!/bin/sh
# Lançador do PolyCalc instalado (Linux e macOS). Copiado para ~/PolyCalc/bin/polycalc pelo instalador.
#
#   polycalc setup <url-do-repositorio>                        1ª instalação do código (tag assinada mais nova)
#   polycalc [--open] [--port 8765] [--home ~/polycalc_data]   abre o PolyCalc (supervisor: atualiza e reverte)
#   polycalc check | user ... | presets ... | db upgrade        comandos do terminal, na versão ativa
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/runtime/bin/python"
PORT="${POLYCALC_PORT:-8765}"
export POLYCALC_HOME="${POLYCALC_HOME:-$HOME/polycalc_data}"

case "${1:-}" in
  setup)
    [ $# -eq 2 ] || { echo "uso: polycalc setup https://github.com/<dono>/polycalc.git" >&2; exit 2; }
    exec "$PY" -I "$ROOT/bin/lab_git.py" --root "$ROOT" bootstrap --url "$2"
    ;;
  ""|--open|--port|--home|--health-timeout)
    OPEN=""
    if [ "$(uname -s)" = "Darwin" ]; then OPENER=open; else OPENER=xdg-open; fi
    if [ "${1:-}" = "--open" ]; then OPEN=1; shift; fi
    if [ -n "$OPEN" ]; then
      URL="http://127.0.0.1:$PORT"
      # Já aberto? Só mostra no navegador.
      if "$PY" -c "import urllib.request,sys; urllib.request.urlopen(sys.argv[1] + '/api/health', timeout=2)" "$URL" 2>/dev/null; then
        exec "$OPENER" "$URL"
      fi
      (sleep 4; "$OPENER" "$URL" >/dev/null 2>&1 || true) &
    fi
    exec "$PY" "$ROOT/bin/polycalc-supervisor.py" --home "$POLYCALC_HOME" --port "$PORT" "$@"
    ;;
  *)
    [ -e "$ROOT/current" ] || { echo "PolyCalc ainda sem versão: rode 'polycalc setup <url>' (docs/ATUALIZACAO-LAB.md)." >&2; exit 2; }
    PYTHONPATH="$(cd "$ROOT/current" && pwd -P)/src" POLYCALC_APP_ROOT="$ROOT" exec "$PY" -m polycalc.cli "$@"
    ;;
esac
