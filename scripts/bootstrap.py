#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Create or refresh the project environment with uv from the committed lock file."""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UV_HINT = (
    'uv is required but was not found on PATH.\n'
    'Install it from https://docs.astral.sh/uv/getting-started/installation/ '
    '(for example: curl -LsSf https://astral.sh/uv/install.sh | sh), then run this again.\n'
)


def sync_command(*, offline: bool) -> list[str]:
    """The exact uv invocation: locked, and without network access when offline."""
    command = ['uv', 'sync', '--frozen']
    if offline:
        command.append('--offline')
    return command


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--offline', action='store_true', help="use only uv's local cache; never touch the network"
    )
    args = parser.parse_args(argv)
    if shutil.which('uv') is None:
        sys.stderr.write(UV_HINT)
        return 1
    result = subprocess.run(sync_command(offline=args.offline), cwd=ROOT, check=False)
    if result.returncode != 0:
        hint = ' Populate the uv cache with network access first.' if args.offline else ''
        sys.stderr.write(f'uv sync failed with status {result.returncode}.{hint}\n')
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
