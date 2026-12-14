#!/usr/bin/env python3
"""Stage Hyprland bindings and a user service; install with backup and validation."""

import argparse
import datetime
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARKER = 'require("hypr.eyecursor") -- Eyecursor managed controls'


def render_bindings(root=ROOT, key='F8'):
    if not re.fullmatch(r'[A-Za-z0-9_]+', key):
        raise ValueError('Trigger must be a single keysym, for example F8')
    ctl = shlex.quote(str(root / '.venv/bin/eyecursor-ctl'))
    # Lua strings use JSON escaping; shell commands use shlex quoting separately.
    commands = {
        name: json.dumps(ctl + ' ' + name)
        for name in (
            'begin',
            'end',
            'cancel',
            'next',
            'previous',
            'up',
            'down',
            'settings',
            'pause',
        )
    }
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


def render_service(root=ROOT):
    quoted = str(root).replace('\\', '\\\\').replace('"', '\\"')
    return f'''[Unit]
Description=Eyecursor Sonar gaze assistance
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=simple
WorkingDirectory="{quoted}"
ExecStart="{quoted}/scripts/run.sh"
Restart=on-failure
RestartSec=3
TimeoutStopSec=5

[Install]
WantedBy=graphical-session.target
'''


def validate_conflicts(binds, key):
    masks = {0, 65, 68}  # none, SUPER+SHIFT, SUPER+CTRL
    conflicts = [
        b
        for b in binds
        if b.get('key') == key
        and b.get('modmask') in masks
        and b.get('submap', '') in ('', 'reset')
        and 'Sonar:' not in b.get('description', '')
    ]
    if conflicts:
        raise ValueError(
            f'{key} conflicts with existing shortcuts; choose another --key. No bindings were replaced.'
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key')
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--uninstall', action='store_true')
    args = parser.parse_args()
    if args.key is None:
        sys.path.insert(0, str(ROOT / 'src'))
        from eyecursor.config import ConfigManager

        args.key = ConfigManager().get('trigger_key', 'F8')
    if args.install and args.uninstall:
        parser.error('Choose install or uninstall')
    stage = ROOT / 'reports/desktop-integration'
    stage.mkdir(parents=True, exist_ok=True)
    (stage / 'eyecursor.lua').write_text(render_bindings(key=args.key))
    (stage / 'eyecursor.service').write_text(render_service())
    if not args.install and not args.uninstall:
        print(f'Bindings and service staged in {stage}')
        return 0
    directory = Path.home() / '.config/hypr'
    bindings, module = directory / 'bindings.lua', directory / 'eyecursor.lua'
    before = bindings.read_text()
    old_module = module.read_text() if module.exists() else None
    binds = json.loads(subprocess.check_output(['hyprctl', '-j', 'binds']))
    if args.install:
        validate_conflicts(binds, args.key)
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    backup = bindings.with_name('bindings.lua.eyecursor-backup-' + stamp)
    backup.write_text(before)
    stripped = '\n'.join(line for line in before.splitlines() if line.strip() != MARKER)
    try:
        if args.install:
            module.write_text(render_bindings(key=args.key))
            bindings.write_text(stripped.rstrip() + '\n\n' + MARKER + '\n')
        else:
            bindings.write_text(stripped.rstrip() + '\n')
            module.unlink(missing_ok=True)
        subprocess.run(['hyprctl', 'reload'], check=True, capture_output=True)
        errors = subprocess.check_output(['hyprctl', 'configerrors']).decode().strip()
        if errors and errors != 'ok':
            raise RuntimeError(errors)
    except Exception:
        bindings.write_text(before)
        if old_module is not None:
            module.write_text(old_module)
        else:
            module.unlink(missing_ok=True)
        subprocess.run(['hyprctl', 'reload'], check=False, capture_output=True)
        raise
    service = Path.home() / '.config/systemd/user/eyecursor.service'
    if args.install:
        service.parent.mkdir(parents=True, exist_ok=True)
        service.write_text(render_service())
        sys.path.insert(0, str(ROOT / 'src'))
        from eyecursor.config import ConfigManager

        config = ConfigManager()
        config.set('trigger_key', args.key)
        config.save()
    else:
        subprocess.run(
            ['systemctl', '--user', 'disable', '--now', 'eyecursor.service'], check=False
        )
        service.unlink(missing_ok=True)
    subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True)
    print(f'Desktop integration {"installed" if args.install else "removed"}. Backup: {backup}')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'Desktop integration failed: {exc}')
