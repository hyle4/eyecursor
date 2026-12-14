#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

# Full local gate: tests, lint, format, types, bytecode, headless smoke, shell syntax.
set -euo pipefail
EYECURSOR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$EYECURSOR_ROOT"
export MPLCONFIGDIR="${XDG_CACHE_HOME:-$HOME/.cache}/eyecursor/matplotlib"
export MPLBACKEND=Agg OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
SMOKE_OUTPUT="$(mktemp --suffix=.json)"
trap 'rm -f "$SMOKE_OUTPUT"' EXIT
uv run --frozen pytest -q
uv run --frozen ruff check
uv run --frozen ruff format --check
uv run --frozen mypy
uv run --frozen python -m compileall -q src scripts tests
QT_QPA_PLATFORM=offscreen QT_QPA_PLATFORMTHEME='' QT_STYLE_OVERRIDE=Fusion \
  uv run --frozen eyecursor --demo --headless --smoke --benchmark-output "$SMOKE_OUTPUT"
bash -n scripts/run.sh scripts/launch.sh scripts/install.sh scripts/validate.sh
if command -v shellcheck >/dev/null 2>&1; then
  shellcheck scripts/*.sh
elif command -v uvx >/dev/null 2>&1; then
  uvx --from shellcheck-py shellcheck scripts/*.sh
else
  printf '%s\n' 'shellcheck not available; skipped.' >&2
fi
