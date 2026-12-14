#!/usr/bin/env bash

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

# Run the current checkout, restarting an existing launcher instance to load edits.
set -euo pipefail
EYECURSOR_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$EYECURSOR_ROOT"
# Mirror eyecursor.paths: only an absolute XDG_STATE_HOME is honoured.
STATE_HOME="${XDG_STATE_HOME:-}"
if [[ $STATE_HOME != /* ]]; then STATE_HOME="$HOME/.local/state"; fi
STATE_DIR="$STATE_HOME/eyecursor"
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"
LOG="$STATE_DIR/launch.log"
# Keep one previous log generation once the log passes 1 MiB.
if [[ -f $LOG && $(wc -c <"$LOG") -gt 1048576 ]]; then
  mv -f "$LOG" "$LOG.1"
fi
exec >>"$LOG" 2>&1
printf '\nEyecursor launch: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
exec 9>"$STATE_DIR/instance.lock"
if ! flock -n 9; then
  # The controller closes its helpers and cancels selection before releasing the lock.
  if ! .venv/bin/eyecursor-ctl quit; then
    printf '%s\n' 'Cannot reach the running instance; it was left running.'
    exit 1
  fi
  if ! flock -w 8 9; then
    printf '%s\n' 'The previous instance did not stop within eight seconds.'
    exit 1
  fi
fi
exec "$EYECURSOR_ROOT/scripts/run.sh" "$@"
