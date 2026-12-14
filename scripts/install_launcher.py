#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stage, install or remove a source-linked application launcher, optionally start it."""

import argparse
import datetime
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from eyecursor import paths  # noqa: E402  (standard library only)

LAUNCHER_NAME = 'eyecursor-sonar.desktop'


def stage_path() -> Path:
    return paths.cache_dir() / 'desktop-integration' / LAUNCHER_NAME


def launcher_destination() -> Path:
    """Where the launcher is installed: ``$XDG_DATA_HOME/applications``."""
    data_home = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
    if not data_home.is_absolute():
        raise ValueError('XDG_DATA_HOME must be an absolute path')
    return data_home / 'applications' / LAUNCHER_NAME


def entry_escape(value: str | os.PathLike[str]) -> str:
    """Escape a Desktop Entry string value (backslash and control characters)."""
    text = str(value).replace('\\', '\\\\')
    for raw, escaped in (('\n', '\\n'), ('\r', '\\r'), ('\t', '\\t')):
        text = text.replace(raw, escaped)
    return text


def exec_argument(value: str | os.PathLike[str]) -> str:
    value = str(value)
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):
        raise ValueError('Launcher paths cannot contain line breaks or control characters')
    value = value.replace('%', '%%')
    for character in ('\\', '"', '`', '$'):
        value = value.replace(character, '\\' + character)
    # Desktop Entry value escaping is applied after Exec argument quoting.
    return '"' + value.replace('\\', '\\\\') + '"'


def render_launcher(root: Path = ROOT, icon: Path | None = None) -> str:
    return f"""[Desktop Entry]
Version=1.0
Type=Application
Name=Eyecursor Sonar
GenericName=Gaze assistance
Comment=Quiet gaze targeting with deliberate hold and release
Exec={exec_argument(root / 'scripts/launch.sh')}
Icon={entry_escape(paths.icon_path() if icon is None else icon)}
Terminal=false
Categories=Utility;Accessibility;
Keywords=gaze;eyes;sonar;cursor;reading;
StartupNotify=false
Actions=Playground;

[Desktop Action Playground]
Name=Try the reading playground
Exec={exec_argument(root / 'scripts/run.sh')} --demo
"""


def install(destination: Path, content: str) -> Path | None:
    if destination.is_symlink() and destination.resolve().exists():
        destination = destination.resolve()  # write through a dotfile-managed link
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and destination.read_text() == content:
        return None
    backup = None
    if destination.exists():
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        backup = destination.with_name(destination.name + '.backup-' + stamp)
        shutil.copy2(destination, backup)
    with tempfile.NamedTemporaryFile(mode='w', dir=destination.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.chmod(0o644)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return backup


def start() -> None:
    process = subprocess.Popen(
        [str(ROOT / 'scripts/launch.sh')],
        cwd=ROOT,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = process.poll()
        if result is not None:
            raise RuntimeError(f'Eyecursor exited with status {result}; see {paths.log_path()}')
        try:
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(0.2)
                client.connect(str(paths.socket_path()))
                pid, uid, _ = struct.unpack(
                    '3i', client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                )
                if pid == process.pid and uid == os.getuid():
                    print(f'Eyecursor started and ready (PID {process.pid}).')
                    return
        except OSError:
            pass
        time.sleep(0.05)
    raise RuntimeError(
        f'Eyecursor did not open its controls within ten seconds; see {paths.log_path()}'
    )


def refresh_desktop_database(directory: Path, *, check: bool) -> None:
    if shutil.which('update-desktop-database') and directory.is_dir():
        subprocess.run(['update-desktop-database', str(directory)], check=check)


KEEP_BACKUPS = 3


def prune_launcher_backups(destination: Path, keep: int = KEEP_BACKUPS) -> list[Path]:
    """Keep only the newest ``keep`` launcher backups; returns what was removed."""
    backups = sorted(destination.parent.glob(destination.name + '.backup-*'), key=lambda p: p.name)
    stale = backups[:-keep] if keep else backups
    for path in stale:
        path.unlink(missing_ok=True)
    return stale


def uninstall_launcher() -> list[Path]:
    """Remove the installed and staged launcher; absent files are fine. Returns what was removed.

    A launcher the user edited (its content differs from what this checkout installs) is backed
    up next to it first, so local changes are never lost.
    """
    removed = []
    destination = launcher_destination()
    if destination.is_file() and not destination.is_symlink():
        try:
            edited = destination.read_text() != render_launcher()
        except (OSError, UnicodeDecodeError):
            edited = True
        if edited:
            stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            shutil.copy2(destination, destination.with_name(destination.name + '.backup-' + stamp))
    for path in (destination, stage_path()):
        if path.is_file() or path.is_symlink():
            path.unlink()
            removed.append(path)
    prune_launcher_backups(destination)
    if removed:
        refresh_desktop_database(destination.parent, check=False)
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--uninstall', action='store_true')
    parser.add_argument('--start', action='store_true')
    args = parser.parse_args(argv)
    if args.uninstall and (args.install or args.start):
        parser.error('--uninstall cannot be combined with --install or --start')
    if args.uninstall:
        removed = uninstall_launcher()
        print('Launcher removed.' if removed else 'No launcher was installed.')
        return 0
    stage = stage_path()
    content = render_launcher()
    install(stage, content)
    print(f'Launcher staged: {stage}')
    if args.install:
        destination = launcher_destination()
        backup = install(destination, content)
        refresh_desktop_database(destination.parent, check=True)
        print(f'Installed: {destination}')
        if backup:
            print(f'Previous launcher backed up: {backup}')
        print('Open your application launcher and search for Eyecursor Sonar.')
    if args.start:
        start()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'Launcher setup failed: {exc}') from exc
