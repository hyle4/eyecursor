#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

# Install Eyecursor Sonar from this checkout: uv environment, then desktop integration.
set -euo pipefail
EYECURSOR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$EYECURSOR_ROOT"
BOOTSTRAP_ARGS=()
DESKTOP_INSTALL=true
START_APP=false
UNINSTALL=false
for argument in "$@"; do
  case "$argument" in
    --offline) BOOTSTRAP_ARGS+=(--offline) ;;
    --workspace-only) DESKTOP_INSTALL=false ;;
    --start) START_APP=true ;;
    --uninstall) UNINSTALL=true ;;
    *) printf 'Unknown option: %s\n' "$argument" >&2; exit 2 ;;
  esac
done
if [[ $START_APP == true && $DESKTOP_INSTALL == false ]]; then
  printf '%s\n' '--start requires desktop installation; remove --workspace-only.' >&2
  exit 2
fi
if [[ $UNINSTALL == true && ( $START_APP == true || ${#BOOTSTRAP_ARGS[@]} -gt 0 ) ]]; then
  printf '%s\n' '--uninstall cannot be combined with --start or --offline.' >&2
  exit 2
fi
if [[ $UNINSTALL == true ]]; then
  PYTHON=python3
  if [[ -x .venv/bin/python ]]; then PYTHON=.venv/bin/python; fi
  "$PYTHON" scripts/integrate_desktop.py --uninstall
  exit 0
fi
python3 scripts/bootstrap.py "${BOOTSTRAP_ARGS[@]}"
PYTHON=.venv/bin/python
"$PYTHON" scripts/integrate_desktop.py
"$PYTHON" scripts/install_launcher.py
if [[ $DESKTOP_INSTALL == true ]]; then
  "$PYTHON" scripts/integrate_desktop.py --install
  LAUNCHER_ARGS=(--install)
  if [[ $START_APP == true ]]; then LAUNCHER_ARGS+=(--start); fi
  "$PYTHON" scripts/install_launcher.py "${LAUNCHER_ARGS[@]}"
fi
printf '%s\n' 'Run scripts/run.sh --demo for the local playground.'
printf '%s\n' 'Run scripts/run.sh for camera calibration and the live preview.'
printf '%s\n' 'Remove the desktop integration with scripts/install.sh --uninstall.'
