#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

set -euo pipefail
EYECURSOR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$EYECURSOR_ROOT"
export MPLCONFIGDIR="${XDG_CACHE_HOME:-$HOME/.cache}/eyecursor/matplotlib"
export MPLBACKEND=Agg
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1
if [[ ! -x .venv/bin/eyecursor ]]; then
  printf '%s\n' 'Run scripts/install.sh (or scripts/install.sh --offline) first.' >&2
  exit 1
fi
exec .venv/bin/eyecursor "$@"
