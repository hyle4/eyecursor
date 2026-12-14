#!/usr/bin/env bash
# Run the current checkout, restarting an existing launcher instance to load edits.
set -euo pipefail
EYECURSOR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$EYECURSOR_ROOT"
mkdir -p .cache/launcher
chmod 700 .cache/launcher
exec >>.cache/launcher/launch.log 2>&1
printf '\nEyecursor launch: %s\n' "$(date --iso-8601=seconds)"
exec 9>.cache/launcher/instance.lock
if ! flock -n 9; then
  # The controller closes its helpers and cancels selection before releasing the lock.
  if ! /usr/bin/python3 src/ctl.py quit; then
    printf '%s\n' 'Cannot reach the running instance; it was left running.'
    exit 1
  fi
  if ! flock -w 8 9; then
    printf '%s\n' 'The previous instance did not stop within eight seconds.'
    exit 1
  fi
fi
exec "$EYECURSOR_ROOT/scripts/run.sh" "$@"
