#!/usr/bin/env bash
set -euo pipefail
EYECURSOR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$EYECURSOR_ROOT"
export PYTHONPATH="$EYECURSOR_ROOT/src"
export MPLCONFIGDIR="$EYECURSOR_ROOT/.cache/matplotlib"
export MPLBACKEND=Agg OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m compileall -q src scripts
QT_QPA_PLATFORM=offscreen QT_QPA_PLATFORMTHEME= QT_STYLE_OVERRIDE=Fusion \
  .venv/bin/python src/main.py --demo --headless --smoke \
  --benchmark-output reports/session-smoke.json
bash -n scripts/run.sh scripts/launch.sh scripts/install.sh scripts/validate.sh
