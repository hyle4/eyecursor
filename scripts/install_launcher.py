#!/usr/bin/env python3
"""Stage/install a source-linked Omarchy application launcher, optionally start it."""
import argparse
import datetime
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from eyecursor import paths  # noqa: E402  (standard library only)


def exec_argument(value):
    value = str(value)
    if '\n' in value or '\r' in value:
        raise ValueError('Launcher paths cannot contain line breaks')
    value = value.replace('%', '%%')
    for character in ('\\', '"', '`', '$'):
        value = value.replace(character, '\\' + character)
    # Desktop Entry value escaping is applied after Exec argument quoting.
    return '"' + value.replace('\\', '\\\\') + '"'


def render_launcher(root=ROOT):
    return f'''[Desktop Entry]
Version=1.0
Type=Application
Name=Eyecursor Sonar
GenericName=Gaze assistance
Comment=Quiet gaze targeting with deliberate hold and release
Exec={exec_argument(root / 'scripts/launch.sh')}
Icon={root / 'src/eyecursor/assets/eyecursor.svg'}
Terminal=false
Categories=Utility;Accessibility;
Keywords=gaze;eyes;sonar;cursor;reading;
StartupNotify=false
Actions=Playground;

[Desktop Action Playground]
Name=Try the reading playground
Exec={exec_argument(root / 'scripts/run.sh')} --demo
'''


def install(destination, content):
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


def start():
    process = subprocess.Popen([str(ROOT / 'scripts/launch.sh')],
                               cwd=ROOT, start_new_session=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = process.poll()
        if result is not None:
            raise RuntimeError(f'Eyecursor exited with status {result}; see '
                               f'{ROOT / ".cache/launcher/launch.log"}')
        try:
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(.2)
                client.connect(str(paths.socket_path()))
                pid, uid, _ = struct.unpack('3i', client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if pid == process.pid and uid == os.getuid():
                    print(f'Eyecursor started and ready (PID {process.pid}).')
                    return
        except OSError:
            pass
        time.sleep(.05)
    raise RuntimeError('Eyecursor did not open its controls within ten seconds; see '
                       f'{ROOT / ".cache/launcher/launch.log"}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--start', action='store_true')
    args = parser.parse_args()
    stage = ROOT / 'reports/desktop-integration/eyecursor-sonar.desktop'
    content = render_launcher()
    install(stage, content)
    print(f'Launcher staged: {stage}')
    if args.install:
        data_home = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
        if not data_home.is_absolute():
            raise ValueError('XDG_DATA_HOME must be an absolute path')
        destination = data_home / 'applications/eyecursor-sonar.desktop'
        backup = install(destination, content)
        if shutil.which('update-desktop-database'):
            subprocess.run(['update-desktop-database', str(destination.parent)], check=True)
        print(f'Installed: {destination}')
        if backup:
            print(f'Previous launcher backed up: {backup}')
        print('Open Super+Space and search for Eyecursor Sonar.')
    if args.start:
        start()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'Launcher setup failed: {exc}')
