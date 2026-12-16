#!/bin/sh
# iliaser - launcher script. Keeps everything inside the project directory.
#   ./run.sh setup              install uv, Python, dependencies and Chromium
#   ./run.sh login <ilias-url>  log in through a browser window (no desktop: --terminal)
#   ./run.sh check              check whether the session is still valid
#   ./run.sh courses            list the dashboard entries
#   ./run.sh sync               download new and changed files (preview: --dry-run)
#   ./run.sh test               run the test suite
set -eu

P="$(cd "$(dirname "$0")" && pwd)"
cd "$P"

# --- Alles in den Projektordner umleiten -------------------------------------
export UV_UNMANAGED_INSTALL="$P/.tools/bin"   # nur für den uv-Installer
export UV_NO_MODIFY_PATH=1
export UV_CACHE_DIR="$P/.cache/uv"
export UV_PYTHON_INSTALL_DIR="$P/.tools/python"
export UV_PYTHON_PREFERENCE=only-managed
export UV_PYTHON_INSTALL_BIN=0
export UV_TOOL_DIR="$P/.tools/uv-tools"
export UV_TOOL_BIN_DIR="$P/.tools/uv-tools/bin"
export UV_PROJECT_ENVIRONMENT="$P/.venv"
export UV_NO_CONFIG=1                         # keine globale uv-Konfiguration lesen
export PLAYWRIGHT_BROWSERS_PATH="$P/.tools/ms-playwright"
export PLAYWRIGHT_SKIP_BROWSER_GC=1
export TMPDIR="$P/.cache/tmp"
export XDG_CACHE_HOME="$P/.cache/xdg-cache"   # wirkt v. a. unter Linux
export XDG_CONFIG_HOME="$P/.cache/xdg-config"
export XDG_DATA_HOME="$P/.cache/xdg-data"
export PYTHONPYCACHEPREFIX="$P/.cache/pycache"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$P"

mkdir -p "$TMPDIR" "$UV_CACHE_DIR" "$P/.tools/bin"

UV="$P/.tools/bin/uv"

install_uv() {
  if [ ! -x "$UV" ]; then
    echo ">> Installing uv to .tools/bin"
    installer="$TMPDIR/uv-install.sh"
    curl -LsSf https://astral.sh/uv/install.sh -o "$installer"
    sh "$installer"
    rm -f "$installer"
  fi
}

cmd="${1:-help}"
case "$cmd" in
  setup)
    install_uv
    "$UV" python install
    "$UV" sync
    "$UV" run playwright install chromium
    echo ">> Setup complete."
    ;;
  test)
    shift
    exec "$UV" run python -m unittest discover -s tests -v "$@"
    ;;
  py)  # interner Helfer: Python im Projektumfeld
    shift
    exec "$UV" run python "$@"
    ;;
  help|-h|--help)
    sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
    ;;
  *)
    if [ ! -x "$UV" ]; then
      echo "uv is missing. Please run ./run.sh setup first." >&2
      exit 1
    fi
    exec "$UV" run python -m iliaser "$@"
    ;;
esac
