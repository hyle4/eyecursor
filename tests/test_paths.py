# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from eyecursor import paths


class XdgLocationTests(unittest.TestCase):
    def test_absolute_xdg_variables_are_used(self):
        env = {
            'XDG_CONFIG_HOME': '/x/config',
            'XDG_STATE_HOME': '/x/state',
            'XDG_CACHE_HOME': '/x/cache',
            'XDG_RUNTIME_DIR': '/x/run',
        }
        with mock.patch.dict(os.environ, env):
            self.assertEqual(paths.settings_path(), Path('/x/config/eyecursor/settings.json'))
            self.assertEqual(paths.profiles_dir(), Path('/x/state/eyecursor/profiles'))
            self.assertEqual(paths.log_path(), Path('/x/state/eyecursor/launch.log'))
            self.assertEqual(paths.cache_dir(), Path('/x/cache/eyecursor'))
            self.assertEqual(paths.socket_path(), Path('/x/run/eyecursor/control.sock'))

    def test_relative_or_missing_xdg_variables_fall_back_to_home(self):
        env = {'XDG_CONFIG_HOME': 'relative', 'XDG_STATE_HOME': ''}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(paths.config_dir(), Path.home() / '.config/eyecursor')
            self.assertEqual(paths.state_dir(), Path.home() / '.local/state/eyecursor')

    def test_runtime_fallback_is_per_user(self):
        with mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': ''}):
            self.assertTrue(paths.runtime_dir().name.endswith(f'-{os.getuid()}'))

    def test_functions_do_not_create_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict.fromkeys(
                ('XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR'),
                directory,
            )
            with mock.patch.dict(os.environ, env):
                paths.settings_path(), paths.profiles_dir(), paths.socket_path(), paths.cache_dir()
            self.assertEqual(os.listdir(directory), [])


class PackageLocationTests(unittest.TestCase):
    def test_package_assets_and_source_checkout(self):
        self.assertTrue(paths.icon_path().is_file())
        self.assertTrue((paths.package_parent() / 'eyecursor' / '__init__.py').is_file())
        root = paths.source_root()
        if root is not None:
            self.assertEqual(paths.legacy_settings_path(), root / 'config/settings.json')


class SystemPythonTests(unittest.TestCase):
    def test_override_wins(self):
        with mock.patch.dict(os.environ, {'EYECURSOR_SYSTEM_PYTHON': '/opt/python3'}):
            self.assertEqual(paths.system_python(), '/opt/python3')

    def test_virtual_environment_interpreter_is_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            venv_bin = Path(directory) / 'venv/bin'
            other_bin = Path(directory) / 'other/bin'
            for folder in (venv_bin, other_bin):
                folder.mkdir(parents=True)
                (folder / 'python3').write_text('#!/bin/sh\n')
                (folder / 'python3').chmod(0o755)
            env = {'EYECURSOR_SYSTEM_PYTHON': '', 'PATH': f'{venv_bin}{os.pathsep}{other_bin}'}
            with (
                mock.patch.dict(os.environ, env),
                mock.patch.object(paths, 'SYSTEM_PYTHON', str(Path(directory) / 'missing')),
                mock.patch.object(sys, 'prefix', str(venv_bin.parent)),
            ):
                self.assertEqual(paths.system_python(), str(other_bin / 'python3'))


class PrivateDirectoryTests(unittest.TestCase):
    def test_creates_private_directory_and_rejects_shared_one(self):
        with tempfile.TemporaryDirectory() as directory:
            private = paths.ensure_private_dir(Path(directory) / 'run/eyecursor')
            self.assertEqual(private.stat().st_mode & 0o777, 0o700)
            shared = Path(directory) / 'shared'
            shared.mkdir(mode=0o755)
            shared.chmod(0o755)
            with self.assertRaises(PermissionError):
                paths.ensure_private_dir(shared)


if __name__ == '__main__':
    unittest.main()
