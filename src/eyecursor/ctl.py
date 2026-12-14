#!/usr/bin/env python3
"""CLI and accessible-switch entry point; standard library only."""

import argparse

from eyecursor.bridge import DEFAULT_SOCKET, command


def main():
    parser = argparse.ArgumentParser(description='Eyecursor selection controls')
    parser.add_argument(
        'command',
        choices=[
            'begin',
            'end',
            'cancel',
            'next',
            'previous',
            'up',
            'down',
            'pause',
            'settings',
            'start',
            'camera',
            'calibrate',
            'quit',
        ],
    )
    parser.add_argument('--socket', default=str(DEFAULT_SOCKET))
    args = parser.parse_args()
    try:
        command(args.command, args.socket)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Eyecursor unavailable: {exc}\n')


if __name__ == '__main__':
    main()
