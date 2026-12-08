#!/usr/bin/env bash
# One-time setup: Python packages, conda (if the machine has none), the Bactopia conda environment
# and the QualiBact thresholds. Safe to run again; it installs only what is missing.
# The last three can also be installed from the interface (start page, "Install").
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
PY="${BACTOPIA_UI_PYTHON:-python3}"

echo "Python packages (flask, jinja2, pyyaml)"
"$PY" -c "import flask, jinja2, yaml" 2>/dev/null || "$PY" -m pip install --user flask jinja2 pyyaml \
  || "$PY" -m pip install --user --break-system-packages flask jinja2 pyyaml

"$PY" -m bui.setup
echo "Done. Start the interface with ./run.sh"
