#!/usr/bin/env bash
set -euo pipefail
EYECURSOR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$EYECURSOR_ROOT"
BOOTSTRAP_ARGS=()
DESKTOP_INSTALL=true
START_APP=false
for argument in "$@"; do
  case "$argument" in
    --offline) BOOTSTRAP_ARGS+=(--offline) ;;
    --workspace-only) DESKTOP_INSTALL=false ;;
    --start) START_APP=true ;;
    *) printf 'Unknown option: %s\n' "$argument" >&2; exit 2 ;;
  esac
done
if "$START_APP" && ! "$DESKTOP_INSTALL"; then
  printf '%s\n' '--start requires desktop installation; remove --workspace-only.' >&2
  exit 2
fi
export UV_CACHE_DIR="$EYECURSOR_ROOT/.cache/uv"
python3 scripts/bootstrap.py "${BOOTSTRAP_ARGS[@]}"
python3 scripts/integrate_desktop.py
python3 scripts/install_launcher.py
if "$DESKTOP_INSTALL"; then
  python3 scripts/integrate_desktop.py --install
  LAUNCHER_ARGS=(--install)
  if "$START_APP"; then LAUNCHER_ARGS+=(--start); fi
  python3 scripts/install_launcher.py "${LAUNCHER_ARGS[@]}"
fi
printf '%s\n' 'Run scripts/run.sh --demo for the local playground.'
printf '%s\n' 'Run scripts/run.sh for camera calibration and browser preview.'
