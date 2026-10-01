#!/usr/bin/env bash
# Start GESLA Explorer locally with the development server.
#
# Usage: scripts/run_local.sh [--setup] [--no-browser] [port]
#
# Finds a Python (3.10 or newer) that has the required packages. Tried in order:
# $PYTHON (only this one when it is set), .venv in the repository, the active
# conda environment, python3 / python on PATH, and common Anaconda / Miniconda
# folders. --setup creates .venv and installs requirements.txt into it first.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_PY="$REPO/.venv/bin/python"
REQUIRED=(flask numpy pandas pyarrow scipy)
# Prints the missing packages; exit code 0 = usable, 2 = Python too old, 3 = packages missing.
PROBE='import sys, importlib.util as u; m = [n for n in sys.argv[1:] if u.find_spec(n) is None]; print(",".join(m)); sys.exit(2 if sys.version_info < (3, 10) else (3 if m else 0))'

SETUP=0
BROWSER=1
PORT="${GESLA_PORT:-5000}"
for arg in "$@"; do
  case "$arg" in
    --setup) SETUP=1 ;;
    --no-browser) BROWSER=0 ;;
    -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *[!0-9]*|'') echo "Unknown option: $arg (see --help)" >&2; exit 2 ;;
    *) PORT="$arg" ;;
  esac
done

candidates() {
  if [ -n "${PYTHON:-}" ]; then
    command -v "$PYTHON" 2>/dev/null || echo "$PYTHON"
    return
  fi
  echo "$VENV_PY"
  [ -n "${CONDA_PREFIX:-}" ] && echo "$CONDA_PREFIX/bin/python"
  command -v python3 2>/dev/null || true
  command -v python 2>/dev/null || true
  for base in "$HOME/anaconda3" "$HOME/miniconda3" "$HOME/miniforge3" "$HOME/mambaforge" \
              /opt/anaconda3 /opt/miniconda3 /opt/homebrew/anaconda3 /opt/homebrew/miniconda3 \
              /usr/local/anaconda3 /usr/local/miniconda3; do
    echo "$base/bin/python"
  done
}

probe() {  # probe EXE -> sets PROBE_CODE and PROBE_OUT
  PROBE_OUT=""
  PROBE_CODE=0
  PROBE_OUT="$("$1" -c "$PROBE" "${REQUIRED[@]}" 2>/dev/null)" || PROBE_CODE=$?
  case "$PROBE_CODE" in 0|2|3) ;; *) PROBE_CODE=-1 ;; esac
}

if [ "$SETUP" = 1 ]; then
  # Reuse .venv only when pip works in it (a failed earlier setup can leave it without pip).
  if ! { [ -x "$VENV_PY" ] && "$VENV_PY" -m pip --version >/dev/null 2>&1; }; then
    base=""
    while IFS= read -r exe; do
      [ "$exe" = "$VENV_PY" ] && continue
      [ -x "$exe" ] || continue
      probe "$exe"
      if [ "$PROBE_CODE" = 0 ] || [ "$PROBE_CODE" = 3 ]; then base="$exe"; break; fi
    done < <(candidates)
    if [ -z "$base" ]; then
      echo "No Python 3.10 or newer was found. Install it (https://www.python.org/downloads/" >&2
      echo "or Homebrew: brew install python), or set PYTHON=/path/to/python, then run --setup again." >&2
      exit 1
    fi
    echo "Creating .venv with $base ..."
    # --clear rebuilds a broken .venv left by an interrupted setup.
    if ! "$base" -m venv --clear "$REPO/.venv"; then
      echo "Could not create .venv (see the messages above). On Debian/Ubuntu, install the" >&2
      echo "venv package first: sudo apt install python3-venv" >&2
      exit 1
    fi
  else
    echo "Using the existing virtual environment: $VENV_PY"
  fi
  echo "Installing the requirements (this can take a few minutes the first time) ..."
  "$VENV_PY" -m pip install --disable-pip-version-check -r "$REPO/requirements.txt"
  PYTHON="$VENV_PY"
fi

chosen=""
report=""
while IFS= read -r exe; do
  [ -x "$exe" ] || { [ -n "${PYTHON:-}" ] && report+="  $exe"$'\n'"      not found"$'\n'; continue; }
  probe "$exe"
  case "$PROBE_CODE" in
    0) chosen="$exe"; break ;;
    2) report+="  $exe"$'\n'"      Python is older than 3.10"$'\n' ;;
    3) report+="  $exe"$'\n'"      missing packages: $PROBE_OUT"$'\n' ;;
    *) report+="  $exe"$'\n'"      not a working Python"$'\n' ;;
  esac
done < <(candidates)

if [ -z "$chosen" ]; then
  {
    echo
    echo "No Python with the packages GESLA Explorer needs (${REQUIRED[*]}) was found."
    [ -n "$report" ] && { echo "Interpreters checked:"; printf '%s' "$report"; }
    echo
    echo "Fix it in one of these ways:"
    echo "  - Run once with --setup to create .venv and install the requirements:"
    echo "        scripts/run_local.sh --setup"
    echo "  - Point to an interpreter that already has the packages:"
    echo "        PYTHON=/path/to/python scripts/run_local.sh"
    echo "  - Install the packages into your own Python:"
    echo "        <python> -m pip install -r requirements.txt"
  } >&2
  exit 1
fi

echo "Using Python: $chosen"
export PYTHONPATH="$REPO/src${PYTHONPATH:+:$PYTHONPATH}"
export GESLA_PORT="$PORT"
cd "$REPO"
if [ "$BROWSER" = 1 ]; then
  exec "$chosen" -m gesla_explorer serve --open-browser
else
  exec "$chosen" -m gesla_explorer serve
fi
