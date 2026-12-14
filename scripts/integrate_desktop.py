#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stage Hyprland bindings and a user service; install or remove them with backup and rollback."""

import argparse
import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import install_launcher  # noqa: E402
from eyecursor import paths  # noqa: E402  (standard library only)
from eyecursor.config import ConfigManager  # noqa: E402  (standard library only)

MARKER = 'require("hypr.eyecursor") -- Eyecursor managed controls'
MODULE_REQUIRE = 'require("hypr.eyecursor")'
# systemd refuses to start an executable whose path contains these, however it is quoted.
UNIT_UNSAFE = re.compile(r'["\'\\$\x00-\x1f\x7f]')
KEEP_BACKUPS = 3
COMMANDS = ('begin', 'end', 'cancel', 'next', 'previous', 'up', 'down', 'settings', 'pause')


class UnsupportedLayoutError(RuntimeError):
    """The Hyprland configuration is not the Omarchy Lua layout."""


def render_bindings(root: Path = ROOT, key: str = 'F8') -> str:
    if not re.fullmatch(r'[A-Za-z0-9_]+', key):
        raise ValueError('Trigger must be a single keysym, for example F8')
    if re.search(r'[\x00-\x1f\x7f]', str(root)):
        raise ValueError('The checkout path cannot contain control characters')
    ctl = shlex.quote(str(root / '.venv/bin/eyecursor-ctl'))
    # Lua strings use JSON escaping (raw UTF-8, since Lua has no \\uXXXX escapes);
    # shell commands use shlex quoting separately.
    commands = {name: json.dumps(ctl + ' ' + name, ensure_ascii=False) for name in COMMANDS}
    return f'''-- Eyecursor: held preview, explicit release, guaranteed Escape/release exits.
local function finish(command)
  hl.exec_cmd(command)
  if hl.get_current_submap() == "eyecursor-preview" then
    hl.dispatch(hl.dsp.submap("reset"))
  end
end
o.bind("{key}", "Sonar: hold to preview", function()
  hl.exec_cmd({commands['begin']})
  hl.dispatch(hl.dsp.submap("eyecursor-preview"))
end)
o.bind("{key}", "Sonar: release to confirm", function() finish({commands['end']}) end,
       {{ release = true, ignore_mods = true }})
o.bind("SUPER + SHIFT + {key}", "Sonar: settings", {commands['settings']})
o.bind("SUPER + CTRL + {key}", "Sonar: pause or resume", {commands['pause']})
hl.define_submap("eyecursor-preview", function()
  o.bind("{key}", "Sonar: release to confirm", function() finish({commands['end']}) end,
         {{ release = true, ignore_mods = true }})
  o.bind("Escape", "Sonar: cancel", function() finish({commands['cancel']}) end)
  o.bind("Tab", "Sonar: next target", {commands['next']})
  o.bind("SHIFT + Tab", "Sonar: previous target", {commands['previous']})
  o.bind("Up", "Sonar: scroll up", {commands['up']}, {{ repeating = true }})
  o.bind("Down", "Sonar: scroll down", {commands['down']}, {{ repeating = true }})
end)
'''


def unit_escape(value: str | os.PathLike[str]) -> str:
    """Escape a path for a systemd unit: specifiers (``%``) and, in commands, ``$``."""
    text = str(value)
    if '\n' in text or '\r' in text:
        raise ValueError('Paths in the service cannot contain line breaks')
    return text.replace('%', '%%')


def exec_quote(value: str | os.PathLike[str]) -> str:
    """Quote one ``ExecStart`` word: C-style escapes, ``$`` for variables, ``%`` for specifiers."""
    text = unit_escape(value)
    for raw, escaped in (('\\', '\\\\'), ('"', '\\"'), ('$', '$$')):
        text = text.replace(raw, escaped)
    return f'"{text}"'


def render_service(root: Path = ROOT) -> str:
    if UNIT_UNSAFE.search(str(root)):
        raise ValueError(
            'systemd cannot start a program whose path contains quotes, backslashes, $ or '
            f'control characters; move the checkout out of {str(root)!r} and install again'
        )
    return f"""[Unit]
Description=Eyecursor Sonar gaze assistance
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=simple
WorkingDirectory={unit_escape(root)}
ExecStart={exec_quote(root / 'scripts/run.sh')}
Restart=on-failure
RestartSec=3
TimeoutStopSec=5

[Install]
WantedBy=graphical-session.target
"""


def manual_instructions(root: Path = ROOT, key: str = 'F8') -> str:
    ctl = shlex.quote(str(root / '.venv/bin/eyecursor-ctl'))
    return '\n'.join(
        [
            'Bind these commands in your own compositor or shortcut tool:',
            f'  {key} pressed                  {ctl} begin   (start the held preview)',
            f'  {key} released                 {ctl} end     (confirm one action)',
            f'  Escape during preview          {ctl} cancel',
            f'  Tab / Shift+Tab during preview {ctl} next / previous',
            f'  Up / Down during preview       {ctl} up / down',
            f'  Super+Shift+{key}              {ctl} settings',
            f'  Super+Ctrl+{key}               {ctl} pause',
        ]
    )


def validate_conflicts(binds: list[dict[str, Any]], key: str) -> None:
    masks = {0, 65, 68}  # none, SUPER+SHIFT, SUPER+CTRL
    conflicts = [
        b
        for b in binds
        if b.get('key') == key
        and b.get('modmask') in masks
        and (b.get('submap') or '') in ('', 'reset')
        and 'Sonar:' not in str(b.get('description') or '')
    ]
    if conflicts:
        raise ValueError(
            f'{key} conflicts with existing shortcuts; choose another --key. '
            'No bindings were replaced.'
        )


def hypr_dir() -> Path:
    return paths.config_dir().parent / 'hypr'


def unit_path() -> Path:
    return paths.config_dir().parent / 'systemd/user/eyecursor.service'


def stage_dir() -> Path:
    return paths.cache_dir() / 'desktop-integration'


def _code_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if not line.lstrip().startswith('--')]


def is_omarchy_layout(directory: Path) -> bool:
    """True when ``directory`` holds Omarchy's Lua layout, where ``o.bind`` is available."""
    bindings = directory / 'bindings.lua'
    try:
        if not bindings.is_file():
            return False
        if any(re.search(r'\bo\.bind\w*\(', line) for line in _code_lines(bindings.read_text())):
            return True
        entry = directory / 'hyprland.lua'
        return entry.is_file() and any(
            re.search(r'require\(\s*["\']default\.hypr\.omarchy["\']', line)
            for line in _code_lines(entry.read_text())
        )
    except (OSError, UnicodeDecodeError):
        return False


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def _detail(result: subprocess.CompletedProcess[str]) -> str:
    return (result.stderr or result.stdout or f'exit status {result.returncode}').strip()


def warn(message: str) -> None:
    print(f'Warning: {message}', file=sys.stderr)


def write_target(path: Path) -> Path:
    """The file that writing ``path`` changes: the end of its symlink chain (dotfile managers)."""
    if not path.is_symlink():
        return path
    try:
        target = path.resolve()
    except (OSError, RuntimeError):  # Python 3.12 raises RuntimeError on a loop
        target = path
    if target.is_symlink():
        raise ValueError(f'{path} is a symlink loop; fix it and install again')
    return target


def write_atomic(path: Path, data: str | bytes) -> None:
    """Replace ``path``'s content atomically, writing through symlinks."""
    target = write_target(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        dir=target.parent, prefix=f'.{target.name}.', suffix='.eyecursor-tmp'
    )
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data.encode() if isinstance(data, str) else data)
        if target.exists():
            shutil.copymode(target, temporary)
        else:
            temporary.chmod(0o644)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def snapshot(*files: Path) -> dict[Path, bytes | None]:
    """Exact bytes of each file that a write would change (``None`` when absent).

    Keys are the real write targets, so rolling back never removes a user's symlink and never
    leaves a generated file behind a dangling one.
    """
    targets = [write_target(path) for path in files]
    return {target: target.read_bytes() if target.exists() else None for target in targets}


def restore(saved: dict[Path, bytes | None]) -> None:
    for target, data in saved.items():
        if data is None:
            target.unlink(missing_ok=True)
        else:
            write_atomic(target, data)


def prune_backups(directory: Path, keep: int = KEEP_BACKUPS) -> list[Path]:
    backups = sorted(directory.glob('bindings.lua.eyecursor-backup-*'), key=lambda p: p.name)
    stale = backups[:-keep] if keep else backups
    for path in stale:
        path.unlink(missing_ok=True)
    return stale


def _managed(line: bytes) -> bool:
    """The line that loads the Eyecursor module (which uninstall deletes)."""
    return line.strip() == MARKER.encode() or line.strip().startswith(MODULE_REQUIRE.encode())


def _without_line_ending(line: bytes) -> bytes:
    for ending in (b'\r\n', b'\n', b'\r'):
        if line.endswith(ending):
            return line[: -len(ending)]
    return line


def strip_managed_line(data: bytes) -> bytes:
    """Remove only the managed line, keeping every other byte (line endings included).

    A managed last line without a line ending was added to a file that did not end with one,
    so the line break placed before it is taken back as well.
    """
    lines = data.splitlines(keepends=True)
    kept = [line for line in lines if not _managed(line)]
    if kept and lines and _managed(lines[-1]) and lines[-1] == _without_line_ending(lines[-1]):
        kept[-1] = _without_line_ending(kept[-1])
    return b''.join(kept)


def add_managed_line(data: bytes) -> bytes:
    """Add the managed line once.

    An existing managed line stays where it is (normalised, duplicates removed); otherwise the
    line is appended, keeping whether the file ends with a line break.
    """
    lines = data.splitlines(keepends=True)
    managed = [index for index, line in enumerate(lines) if _managed(line)]
    if managed:
        first = lines[managed[0]]
        lines[managed[0]] = MARKER.encode() + first[len(_without_line_ending(first)) :]
        duplicates = set(managed[1:])
        return b''.join(line for index, line in enumerate(lines) if index not in duplicates)
    kept = data
    if kept and kept == _without_line_ending(kept):
        return kept + b'\n' + MARKER.encode()
    return kept + MARKER.encode() + b'\n'


def _backup(bindings: Path, data: bytes) -> Path:
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = bindings.with_name('bindings.lua.eyecursor-backup-' + stamp)
    backup.write_bytes(data)
    return backup


def stage(key: str, root: Path = ROOT) -> Path:
    directory = stage_dir()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'eyecursor.lua').write_text(render_bindings(root, key))
    (directory / 'eyecursor.service').write_text(render_service(root))
    return directory


def reload_hyprland(*, strict: bool) -> None:
    """Reload Hyprland and check for config errors. Non-strict: warn instead of raising."""
    try:
        reloaded = _run(['hyprctl', 'reload'])
        problem = '' if reloaded.returncode == 0 else f'hyprctl reload failed: {_detail(reloaded)}'
        if not problem:
            errors = _run(['hyprctl', 'configerrors'])
            text = errors.stdout.strip()
            if errors.returncode != 0:
                problem = f'hyprctl configerrors failed: {_detail(errors)}'
            elif text and text != 'ok':
                problem = text
    except OSError as exc:
        problem = f'hyprctl is unavailable: {exc}'
    if problem:
        if strict:
            raise RuntimeError(problem)
        warn(f'{problem}. Hyprland was not reloaded; the change applies at its next reload.')


def install_desktop(key: str, root: Path = ROOT) -> Path | None:
    """Install bindings and the user unit. Returns the bindings backup, if one was made."""
    directory = hypr_dir()
    if not is_omarchy_layout(directory):
        raise UnsupportedLayoutError(
            f'{directory} is not the Omarchy Lua layout (no bindings.lua that uses o.bind), '
            'so Eyecursor did not edit your Hyprland configuration.'
        )
    bindings, module, unit = directory / 'bindings.lua', directory / 'eyecursor.lua', unit_path()
    try:
        listing = _run(['hyprctl', '-j', 'binds'])
    except OSError as exc:
        raise RuntimeError(f'hyprctl is unavailable (is Hyprland running?): {exc}') from exc
    if listing.returncode != 0:
        raise RuntimeError(f'hyprctl -j binds failed: {_detail(listing)}')
    validate_conflicts(json.loads(listing.stdout), key)
    saved = snapshot(bindings, module, unit)
    before = saved[write_target(bindings)] or b''
    updated = add_managed_line(before)
    lua = render_bindings(root, key)
    service = render_service(root)
    backup = _backup(bindings, before) if updated != before else None
    try:
        write_atomic(module, lua)
        write_atomic(bindings, updated)
        reload_hyprland(strict=True)
        write_atomic(unit, service)
        reloaded = _run(['systemctl', '--user', 'daemon-reload'])
        if reloaded.returncode != 0:
            raise RuntimeError(f'systemctl --user daemon-reload failed: {_detail(reloaded)}')
    except Exception:
        restore(saved)
        reload_hyprland(strict=False)
        raise
    finally:
        prune_backups(directory)
    config = ConfigManager()
    config.set('trigger_key', key)
    config.save()
    return backup


def uninstall_desktop() -> Path | None:
    """Remove bindings, unit and launcher. Every step tolerates an absent piece."""
    directory = hypr_dir()
    bindings, module = directory / 'bindings.lua', directory / 'eyecursor.lua'
    backup = None
    changed = module.exists()
    if bindings.is_file():
        before = bindings.read_bytes()
        updated = strip_managed_line(before)
        if updated != before:
            backup = _backup(bindings, before)
            write_atomic(bindings, updated)
            changed = True
    module.unlink(missing_ok=True)
    if changed:
        reload_hyprland(strict=False)
    try:
        result = _run(['systemctl', '--user', 'disable', '--now', 'eyecursor.service'])
        if result.returncode != 0:
            print(f'Service was not enabled ({_detail(result)}).')
    except OSError as exc:
        warn(f'systemctl is unavailable ({exc}); stop eyecursor.service manually if it runs.')
    unit_path().unlink(missing_ok=True)
    try:
        result = _run(['systemctl', '--user', 'daemon-reload'])
        if result.returncode != 0:
            warn(f'systemctl --user daemon-reload failed: {_detail(result)}')
    except OSError:
        pass
    install_launcher.uninstall_launcher()
    for name in ('eyecursor.lua', 'eyecursor.service'):
        (stage_dir() / name).unlink(missing_ok=True)
    if directory.is_dir():
        prune_backups(directory)
    return backup


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key')
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--uninstall', action='store_true')
    args = parser.parse_args(argv)
    if args.install and args.uninstall:
        parser.error('Choose install or uninstall')
    if args.uninstall:
        backup = uninstall_desktop()
        print('Desktop integration removed.' + (f' Backup: {backup}' if backup else ''))
        return 0
    key = args.key
    if key is None:
        key = ConfigManager().get('trigger_key', 'F8')
    directory = stage(key)
    if not args.install:
        print(f'Bindings and service staged in {directory}')
        return 0
    try:
        backup = install_desktop(key)
    except UnsupportedLayoutError as exc:
        print(f'{exc}\nStaged bindings for reference: {directory}/eyecursor.lua', file=sys.stderr)
        print(manual_instructions(ROOT, key), file=sys.stderr)
        return 1
    print('Desktop integration installed.' + (f' Backup: {backup}' if backup else ''))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'Desktop integration failed: {exc}') from exc
