#!/usr/bin/env bash
# Install what the interface needs: the Python packages, a Bactopia conda environment and the
# QualiBact thresholds. Run once after cloning; run again to refresh the thresholds.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
PY="${BACTOPIA_UI_PYTHON:-python3}"
ENV_NAME="${BACTOPIA_UI_ENV_NAME:-bactopia}"

echo "[1/3] Python packages (flask, jinja2, pyyaml)"
"$PY" -c "import flask, jinja2, yaml" 2>/dev/null || "$PY" -m pip install --user flask jinja2 pyyaml

echo "[2/3] Bactopia conda environment"
if [ -n "${BACTOPIA_UI_ENV:-}" ] && [ -x "$BACTOPIA_UI_ENV/bin/bactopia" ]; then
  echo "  using $BACTOPIA_UI_ENV"
elif ! command -v conda >/dev/null 2>&1; then
  echo "  conda was not found. Install Miniconda or Miniforge, then run this script again." >&2
  exit 1
elif conda env list | awk '{print $1}' | grep -qx "$ENV_NAME"; then
  echo "  environment '$ENV_NAME' exists"
else
  conda create -y -n "$ENV_NAME" -c conda-forge -c bioconda bactopia
fi

echo "[3/3] QualiBact thresholds (https://www.qc.watch)"
"$PY" - <<'PYEOF'
from bui import qualibact
m = qualibact.update()
print(f"  {m['species_count']} species, generated {m['generated_at']}, sha256 {m['sha256'][:12]}")
PYEOF

echo "Done. Start the interface with ./run.sh"
