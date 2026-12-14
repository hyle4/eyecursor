#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""CLI and accessible-switch entry point; standard library only.

Exits 0 only when the running Eyecursor acknowledged the command.
"""

import argparse
import sys
from collections.abc import Sequence

from eyecursor import paths
from eyecursor.bridge import COMMANDS, CommandRejected, command


def main(argv: Sequence[str] | None = None) -> int:
    """Send one command to the running application; return the process exit status."""
    parser = argparse.ArgumentParser(description='Eyecursor selection controls')
    parser.add_argument('command', choices=COMMANDS)
    parser.add_argument('--socket', default=None, help='control socket path')
    args = parser.parse_args(argv)
    socket_path = args.socket or str(paths.socket_path())
    try:
        command(args.command, socket_path)
    except CommandRejected as exc:
        print(f"Eyecursor rejected '{args.command}': {exc}", file=sys.stderr)
        return 1
    except (FileNotFoundError, ConnectionRefusedError):
        print(
            f'Eyecursor unavailable: the app is not running (no control socket at {socket_path}).'
            ' Start Eyecursor Sonar from the app launcher.',
            file=sys.stderr,
        )
        return 1
    except (OSError, ValueError) as exc:
        print(f'Eyecursor unavailable: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
