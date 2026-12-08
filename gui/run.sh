#!/usr/bin/env bash
# Start the Bactopia UI and open it in the browser.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
PORT="${1:-8765}"
PY="${BACTOPIA_UI_PYTHON:-python3}"
if ! "$PY" -c "import flask" 2>/dev/null; then
  echo "Flask not found. Install it with: $PY -m pip install flask" >&2
  exit 1
fi
if [ ! -f reference/qualibact_thresholds.csv ]; then
  echo "QualiBact thresholds are missing. Run ./install.sh first." >&2
  exit 1
fi
( sleep 1.5; xdg-open "http://127.0.0.1:${PORT}" >/dev/null 2>&1 ) &
exec "$PY" app.py --port "$PORT"
