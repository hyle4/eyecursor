# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import io
import json
import os
import stat
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import install_launcher
from integrate_desktop import (
    MARKER,
    UnsupportedLayoutError,
    install_desktop,
    is_omarchy_layout,
    main,
    manual_instructions,
    prune_backups,
    render_bindings,
    render_service,
    validate_conflicts,
)

OMARCHY_BINDINGS = '-- personal bindings\no.bind("SUPER + X", "Example", "true")\n'
FAKE_HYPRCTL = """#!/bin/sh
echo "hyprctl $*" >> "$FAKE_LOG"
case "$1" in
  -j) printf '%s\\n' "${FAKE_BINDS:-[]}" ;;
  reload) exit "${FAKE_RELOAD_RC:-0}" ;;
  configerrors) printf '%s\\n' "${FAKE_CONFIGERRORS:-ok}" ;;
esac
"""
FAKE_SYSTEMCTL = """#!/bin/sh
echo "systemctl $*" >> "$FAKE_LOG"
case "$2" in
  daemon-reload) exit "${FAKE_DAEMON_RELOAD_RC:-0}" ;;
  disable) exit "${FAKE_DISABLE_RC:-0}" ;;
esac
"""


@dataclass
class Sandbox:
    home: Path
    hypr: Path
    bindings: Path
    module: Path
    unit: Path
    settings: Path
    log: Path

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def backups(self) -> list[Path]:
        return sorted(self.hypr.glob('bindings.lua.eyecursor-backup-*'))


@contextmanager
def sandbox(*, layout: bool = True, tools: bool = True) -> Iterator[Sandbox]:
    """A temporary home with fake hyprctl/systemctl; nothing real is ever consulted."""
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        fakebin = home / 'fakebin'
        fakebin.mkdir()
        if tools:
            for name, body in (('hyprctl', FAKE_HYPRCTL), ('systemctl', FAKE_SYSTEMCTL)):
                (fakebin / name).write_text(body)
                (fakebin / name).chmod(0o755)
        environment = {
            'HOME': str(home),
            'XDG_CONFIG_HOME': str(home / 'config'),
            'XDG_STATE_HOME': str(home / 'state'),
            'XDG_CACHE_HOME': str(home / 'cache'),
            'XDG_DATA_HOME': str(home / 'data'),
            'PATH': str(fakebin),
            'FAKE_LOG': str(home / 'calls.log'),
        }
        hypr = home / 'config/hypr'
        if layout:
            hypr.mkdir(parents=True)
            (hypr / 'bindings.lua').write_text(OMARCHY_BINDINGS)
        with mock.patch.dict(os.environ, environment):
            yield Sandbox(
                home=home,
                hypr=hypr,
                bindings=hypr / 'bindings.lua',
                module=hypr / 'eyecursor.lua',
                unit=home / 'config/systemd/user/eyecursor.service',
                settings=home / 'config/eyecursor/settings.json',
                log=home / 'calls.log',
            )


class DeploymentTests(unittest.TestCase):
    def test_installer_never_overwrites_a_conflicting_binding(self) -> None:
        for mask in (0, 65, 68):
            with self.assertRaises(ValueError):
                validate_conflicts(
                    [
                        {
                            'key': 'F8',
                            'modmask': mask,
                            'submap': '',
                            'description': 'Existing action',
                        }
                    ],
                    'F8',
                )

    def test_existing_own_bindings_are_idempotent(self) -> None:
        validate_conflicts(
            [{'key': 'F8', 'modmask': 0, 'submap': '', 'description': 'Sonar: preview'}], 'F8'
        )

    def test_conflicts_tolerate_null_fields_from_hyprctl(self) -> None:
        bind = {'key': 'F7', 'modmask': 0, 'submap': None, 'description': None}
        with self.assertRaises(ValueError):
            validate_conflicts([bind], 'F7')

    def test_invalid_trigger_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            render_bindings(key='F8"; injected()')

    def test_shell_and_lua_quotes_are_separate(self) -> None:
        text = render_bindings(Path('/tmp/Project with spaces'), 'F7')
        self.assertIn("'/tmp/Project with spaces/.venv/bin/eyecursor-ctl'", text)
        self.assertIn('release = true, ignore_mods = true', text)
        self.assertIn('hl.get_current_submap() == "eyecursor-preview"', text)

    def test_service_escapes_specifiers(self) -> None:
        text = render_service(Path('/tmp/a b/50% é'))
        self.assertIn('WorkingDirectory=/tmp/a b/50%% é\n', text)
        self.assertIn('ExecStart="/tmp/a b/50%% é/scripts/run.sh"\n', text)

    def test_service_refuses_paths_systemd_cannot_execute(self) -> None:
        for root in ('/tmp/line\nbreak', '/tmp/$x', '/tmp/a"b', "/tmp/a'b", '/tmp/a\\b'):
            with self.subTest(root=root), self.assertRaises(ValueError):
                render_service(Path(root))

    def test_non_ascii_checkout_paths_stay_valid_lua(self) -> None:
        text = render_bindings(Path('/home/josé/eyecursor'), 'F8')
        self.assertIn('/home/josé/eyecursor/.venv/bin/eyecursor-ctl', text)
        self.assertNotIn('\\u00e9', text)
        with self.assertRaises(ValueError):
            render_bindings(Path('/tmp/bell\x07'), 'F8')

    def test_manual_instructions_list_every_command(self) -> None:
        text = manual_instructions(Path('/opt/my eyes'), 'F7')
        for command in ('begin', 'end', 'cancel', 'next', 'previous', 'up', 'down', 'pause'):
            self.assertIn(command, text)
        self.assertIn("'/opt/my eyes/.venv/bin/eyecursor-ctl'", text)


class LayoutDetectionTests(unittest.TestCase):
    def check(self, files: dict[str, str]) -> bool:
        with tempfile.TemporaryDirectory() as directory:
            for name, text in files.items():
                (Path(directory) / name).write_text(text)
            return is_omarchy_layout(Path(directory))

    def test_layouts(self) -> None:
        self.assertTrue(self.check({'bindings.lua': OMARCHY_BINDINGS}))
        self.assertTrue(self.check({'bindings.lua': 'o.bind_hold("F9", "x", "y", "z", "w")\n'}))
        self.assertFalse(self.check({}))
        self.assertFalse(self.check({'bindings.lua': '-- o.bind("A", "B", "c")\n'}))
        self.assertFalse(self.check({'hyprland.conf': 'bind = SUPER, Q, killactive\n'}))
        self.assertTrue(
            self.check(
                {
                    'bindings.lua': '-- only comments\n',
                    'hyprland.lua': 'require("default.hypr.omarchy")\n',
                }
            )
        )


class InstallTests(unittest.TestCase):
    def test_foreign_layout_is_refused_with_manual_instructions(self) -> None:
        with sandbox(layout=False) as box:
            box.hypr.mkdir(parents=True)
            (box.hypr / 'hyprland.conf').write_text('bind = SUPER, Q, killactive\n')
            with self.assertRaises(UnsupportedLayoutError):
                install_desktop('F8')
            err = io.StringIO()
            with redirect_stderr(err), redirect_stdout(io.StringIO()):
                self.assertEqual(main(['--install']), 1)
            self.assertIn('did not edit your Hyprland configuration', err.getvalue())
            self.assertIn('eyecursor-ctl', err.getvalue())
            self.assertEqual(sorted(p.name for p in box.hypr.iterdir()), ['hyprland.conf'])
            self.assertFalse(box.unit.exists())
            self.assertFalse(box.settings.exists())

    def test_install_writes_everything_then_is_idempotent(self) -> None:
        with sandbox() as box:
            backup = install_desktop('F7')
            self.assertEqual(backup.read_text() if backup else None, OMARCHY_BINDINGS)
            self.assertIn('o.bind("F7"', box.module.read_text())
            self.assertEqual(box.bindings.read_text(), OMARCHY_BINDINGS + MARKER + '\n')
            self.assertTrue(box.bindings.read_text().startswith(OMARCHY_BINDINGS.rstrip()))
            self.assertIn('ExecStart=', box.unit.read_text())
            self.assertEqual(json.loads(box.settings.read_text())['trigger_key'], 'F7')
            self.assertEqual(stat.S_IMODE(box.settings.stat().st_mode), 0o600)
            self.assertIn('hyprctl reload', box.calls())
            self.assertIn('systemctl --user daemon-reload', box.calls())
            self.assertIsNone(install_desktop('F7'))
            self.assertEqual(len(box.backups()), 1)
            self.assertEqual(box.bindings.read_text().count(MARKER), 1)

    def test_conflict_changes_nothing(self) -> None:
        binds = json.dumps([{'key': 'F7', 'modmask': 0, 'submap': '', 'description': 'Mine'}])
        with sandbox() as box, mock.patch.dict(os.environ, {'FAKE_BINDS': binds}):
            with self.assertRaises(ValueError):
                install_desktop('F7')
            self.assertEqual(box.bindings.read_text(), OMARCHY_BINDINGS)
            self.assertFalse(box.module.exists())
            self.assertEqual(box.backups(), [])

    def test_failed_daemon_reload_rolls_bindings_back(self) -> None:
        with sandbox() as box, mock.patch.dict(os.environ, {'FAKE_DAEMON_RELOAD_RC': '1'}):
            with self.assertRaisesRegex(RuntimeError, 'daemon-reload'):
                install_desktop('F7')
            self.assertEqual(box.bindings.read_text(), OMARCHY_BINDINGS)
            self.assertFalse(box.module.exists())
            self.assertFalse(box.unit.exists())
            self.assertFalse(box.settings.exists())
            self.assertGreaterEqual(box.calls().count('hyprctl reload'), 2)

    def test_hyprland_config_errors_roll_back(self) -> None:
        with sandbox() as box, mock.patch.dict(os.environ, {'FAKE_CONFIGERRORS': 'bad lua'}):
            with self.assertRaisesRegex(RuntimeError, 'bad lua'):
                install_desktop('F7')
            self.assertEqual(box.bindings.read_text(), OMARCHY_BINDINGS)
            self.assertFalse(box.module.exists())

    def test_stage_only_writes_under_the_cache_directory(self) -> None:
        with sandbox() as box, redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--key', 'F6']), 0)
            staged = box.home / 'cache/eyecursor/desktop-integration'
            self.assertIn('o.bind("F6"', (staged / 'eyecursor.lua').read_text())
            self.assertTrue((staged / 'eyecursor.service').exists())
            self.assertEqual(box.calls(), [])


class UninstallTests(unittest.TestCase):
    def installed(self, box: Sandbox) -> None:
        install_desktop('F7')
        destination = install_launcher.launcher_destination()
        install_launcher.install(destination, 'entry')
        install_launcher.install(install_launcher.stage_path(), 'entry')
        box.log.unlink()

    def test_uninstall_removes_every_piece(self) -> None:
        with sandbox() as box:
            self.installed(box)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(['--uninstall']), 0)
            self.assertNotIn(MARKER, box.bindings.read_text())
            self.assertNotIn('require("hypr.eyecursor")', box.bindings.read_text())
            self.assertEqual(box.bindings.read_text(), OMARCHY_BINDINGS)
            self.assertFalse(box.module.exists())
            self.assertFalse(box.unit.exists())
            self.assertFalse(install_launcher.launcher_destination().exists())
            self.assertFalse(install_launcher.stage_path().exists())
            self.assertIn('systemctl --user disable --now eyecursor.service', box.calls())
            self.assertIn('systemctl --user daemon-reload', box.calls())
            self.assertIn('hyprctl reload', box.calls())

    def test_uninstall_without_hyprland_or_systemd_or_valid_settings(self) -> None:
        with sandbox(tools=False) as other:
            other.hypr.mkdir(parents=True, exist_ok=True)
            other.bindings.write_text(OMARCHY_BINDINGS + MARKER + '\n')
            other.module.write_text('-- module')
            other.settings.parent.mkdir(parents=True)
            other.settings.write_text('{"trigger_key": "not a key!"}')
            err = io.StringIO()
            with redirect_stderr(err), redirect_stdout(io.StringIO()):
                self.assertEqual(main(['--uninstall']), 0)
            self.assertEqual(other.bindings.read_text(), OMARCHY_BINDINGS)
            self.assertFalse(other.module.exists())
            self.assertIn('Warning', err.getvalue())

    def test_uninstall_tolerates_failing_reload_and_absent_service(self) -> None:
        env = {'FAKE_RELOAD_RC': '1', 'FAKE_DISABLE_RC': '1', 'FAKE_DAEMON_RELOAD_RC': '1'}
        with sandbox() as box, mock.patch.dict(os.environ, env):
            self.installed_without_checks(box)
            err = io.StringIO()
            with redirect_stderr(err), redirect_stdout(io.StringIO()):
                self.assertEqual(main(['--uninstall']), 0)
            self.assertFalse(box.module.exists())
            self.assertIn('hyprctl reload failed', err.getvalue())

    def installed_without_checks(self, box: Sandbox) -> None:
        box.bindings.write_text(OMARCHY_BINDINGS + '\n' + MARKER + '\n')
        box.module.write_text('-- module')

    def test_uninstall_with_nothing_installed_is_a_no_op(self) -> None:
        with sandbox(layout=False) as box, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(['--uninstall']), 0)
            self.assertIn('removed', out.getvalue())
            self.assertFalse(box.hypr.exists())

    def test_old_backups_are_pruned_to_the_newest_three(self) -> None:
        with sandbox() as box:
            for index in range(5):
                (box.hypr / f'bindings.lua.eyecursor-backup-2026010{index}-000000').write_text('x')
            install_desktop('F7')
            names = [p.name for p in box.backups()]
            self.assertEqual(len(names), 3)
            self.assertEqual(
                names[:2], [f'bindings.lua.eyecursor-backup-2026010{i}-000000' for i in (3, 4)]
            )
            self.assertEqual(prune_backups(box.hypr, keep=1)[0].name, names[0])
            self.assertEqual(len(box.backups()), 1)


class FidelityTests(unittest.TestCase):
    """Install then uninstall must give back the user's bindings byte for byte."""

    def test_round_trip_is_byte_identical(self) -> None:
        cases = {
            'crlf': b'-- mine\r\no.bind("SUPER + X", "Example", "true")\r\n',
            'trailing blank lines': OMARCHY_BINDINGS.encode() + b'\n\n\n',
            'form feed': b'o.bind("SUPER + X", "Example", "true")\n\x0c\n',
            'unicode': 'o.bind("SUPER + X", "Café", "true")\n'.encode(),
            'no final newline': b'-- mine\no.bind("SUPER + X", "Example", "true")',
            'crlf without final newline': b'-- mine\r\no.bind("SUPER + X", "Example", "true")',
        }
        for name, original in cases.items():
            with self.subTest(name), sandbox() as box, redirect_stdout(io.StringIO()):
                box.bindings.write_bytes(original)
                install_desktop('F7')
                self.assertIn(MARKER.encode(), box.bindings.read_bytes())
                self.assertEqual(main(['--uninstall']), 0)
                self.assertEqual(box.bindings.read_bytes(), original)

    def test_symlinked_bindings_are_edited_through_the_link(self) -> None:
        with sandbox() as box, redirect_stdout(io.StringIO()):
            dotfiles = box.home / 'dotfiles/bindings.lua'
            dotfiles.parent.mkdir()
            dotfiles.write_text(OMARCHY_BINDINGS)
            box.bindings.unlink()
            box.bindings.symlink_to(dotfiles)
            install_desktop('F7')
            self.assertTrue(box.bindings.is_symlink())
            self.assertIn(MARKER, dotfiles.read_text())
            self.assertEqual(main(['--uninstall']), 0)
            self.assertTrue(box.bindings.is_symlink())
            self.assertEqual(dotfiles.read_text(), OMARCHY_BINDINGS)

    def test_an_existing_managed_line_keeps_its_place(self) -> None:
        with sandbox() as box, redirect_stdout(io.StringIO()):
            original = (OMARCHY_BINDINGS + MARKER + '\n-- later user lines\nlocal x = 1\n').encode()
            box.bindings.write_bytes(original)
            self.assertIsNone(install_desktop('F7'))
            self.assertEqual(box.bindings.read_bytes(), original)
            self.assertEqual(box.backups(), [])
            variant = original.replace(MARKER.encode(), b'require("hypr.eyecursor")')
            box.bindings.write_bytes(variant + MARKER.encode() + b'\n')
            install_desktop('F7')
            self.assertEqual(box.bindings.read_bytes(), original)
            self.assertEqual(main(['--uninstall']), 0)
            remaining = OMARCHY_BINDINGS + '-- later user lines\nlocal x = 1\n'
            self.assertEqual(box.bindings.read_text(), remaining)

    def test_reinstall_without_a_final_newline_is_idempotent(self) -> None:
        with sandbox() as box:
            original = b'o.bind("SUPER + X", "Example", "true")'
            box.bindings.write_bytes(original)
            install_desktop('F7')
            self.assertEqual(box.bindings.read_bytes(), original + b'\n' + MARKER.encode())
            self.assertIsNone(install_desktop('F7'))

    def test_rollback_keeps_dangling_symlinks_and_removes_what_it_wrote(self) -> None:
        with sandbox() as box, mock.patch.dict(os.environ, {'FAKE_CONFIGERRORS': 'bad lua'}):
            elsewhere = box.home / 'dotfiles/hypr/eyecursor.lua'
            box.module.symlink_to(elsewhere)
            with self.assertRaises(RuntimeError):
                install_desktop('F7')
            self.assertTrue(box.module.is_symlink())
            self.assertFalse(elsewhere.exists())
            self.assertEqual(box.bindings.read_text(), OMARCHY_BINDINGS)

    def test_symlink_loops_are_refused_before_any_change(self) -> None:
        with sandbox() as box:
            box.module.symlink_to(box.module)
            with self.assertRaisesRegex(ValueError, 'symlink loop'):
                install_desktop('F7')
            self.assertTrue(box.module.is_symlink())
            self.assertEqual(box.bindings.read_text(), OMARCHY_BINDINGS)
            self.assertEqual(box.backups(), [])
            self.assertNotIn('hyprctl reload', box.calls())

    def test_launcher_writes_through_a_symlink(self) -> None:
        with sandbox() as box:
            destination = install_launcher.launcher_destination()
            dotfile = box.home / 'dotfiles/eyecursor-sonar.desktop'
            dotfile.parent.mkdir(parents=True, exist_ok=True)
            dotfile.write_text('old\n')
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.symlink_to(dotfile)
            install_launcher.install(destination, 'new\n')
            self.assertTrue(destination.is_symlink())
            self.assertEqual(dotfile.read_text(), 'new\n')

    def test_launcher_paths_refuse_control_characters(self) -> None:
        for value in ('/tmp/a\tb', '/tmp/a\nb', '/tmp/a\x7fb'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                install_launcher.exec_argument(value)

    def test_failed_installs_do_not_accumulate_backups(self) -> None:
        with sandbox() as box, mock.patch.dict(os.environ, {'FAKE_DAEMON_RELOAD_RC': '1'}):
            for _ in range(5):
                with self.assertRaises(RuntimeError):
                    install_desktop('F7')
            self.assertLessEqual(len(box.backups()), 3)
            self.assertEqual(box.bindings.read_text(), OMARCHY_BINDINGS)

    def test_edited_launcher_is_backed_up_before_uninstall(self) -> None:
        with sandbox(), redirect_stdout(io.StringIO()):
            destination = install_launcher.launcher_destination()
            install_launcher.install(destination, 'user edited entry\n')
            install_launcher.uninstall_launcher()
            self.assertFalse(destination.exists())
            backups = list(destination.parent.glob(destination.name + '.backup-*'))
            self.assertEqual([path.read_text() for path in backups], ['user edited entry\n'])


if __name__ == '__main__':
    unittest.main()
