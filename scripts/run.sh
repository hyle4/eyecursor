#!/usr/bin/env bash
set -euo pipefail
EYECURSOR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$EYECURSOR_ROOT"
export MPLCONFIGDIR="$EYECURSOR_ROOT/.cache/matplotlib"
export MPLBACKEND=Agg
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1
if [[ ! -x .venv/bin/python ]]; then
  printf '%s\n' 'Run scripts/install.sh (or scripts/install.sh --offline) first.' >&2
  exit 1
fi
exec .venv/bin/python src/main.py "$@"
