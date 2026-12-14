# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The system-Python contract: these modules import with the standard library alone.

Standard library only itself, because it also runs under ``python -m unittest`` on 3.13 and 3.14.
"""

import ast
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src'
STDLIB_ONLY_MODULES = (
    '__init__',
    'paths',
    'bridge',
    'ctl',
    'sonar',
    'targets',
    'hyprland',
    'actuator',
    'desktop_helper',
    'config',
    'sonar_paint',
)
STDLIB_ONLY_TESTS = (
    'test_paths.py',
    'test_bridge.py',
    'test_ctl.py',
    'test_sonar.py',
    'test_stdlib_only.py',
)

# Runs in the child. The baseline is taken before the import, so interpreter and site noise
# (for example _distutils_hack) is not attributed to the module under test.
PROBE = """
import importlib, json, sys
before = set(sys.modules)
sys.path.insert(0, {src!r})
module = importlib.import_module({name!r})
allowed = set(sys.stdlib_module_names) | set(sys.builtin_module_names) | {{'eyecursor'}}
extra = sorted(
    {{n.partition('.')[0] for n in set(sys.modules) - before if sys.modules[n] is not None}}
    - allowed
)
print(json.dumps({{'extra': extra, 'file': getattr(module, '__file__', '')}}))
"""


def probe(name: str, isolated_site: bool) -> subprocess.CompletedProcess[str]:
    """Import ``name`` in a clean interpreter: ``-I`` ignores PYTHONPATH and the user site."""
    flags = ['-I'] if not isolated_site else ['-I', '-S']
    return subprocess.run(
        [sys.executable, *flags, '-c', PROBE.format(src=str(SRC), name=name)],
        env={'PATH': os.environ.get('PATH', ''), 'PYTHONPATH': ''},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def top_level_imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.Import):
            names.update(alias.name.partition('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.partition('.')[0])
    return names


class StdlibOnlyTests(unittest.TestCase):
    def modules(self) -> list[str]:
        return [
            'eyecursor' if name == '__init__' else f'eyecursor.{name}'
            for name in STDLIB_ONLY_MODULES
        ]

    def test_modules_import_with_nothing_installed(self) -> None:
        """``-I -S``: no site-packages at all, as under a bare system Python."""
        for name in self.modules():
            with self.subTest(module=name):
                result = probe(name, isolated_site=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.count('"extra": []'), 1, result.stdout)

    def test_modules_import_no_third_party_package_when_one_is_available(self) -> None:
        """Without ``-S`` a guarded ``try: import numpy`` would show up in ``sys.modules``."""
        for name in self.modules():
            with self.subTest(module=name):
                result = probe(name, isolated_site=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.count('"extra": []'), 1, result.stdout)

    def test_modules_come_from_the_source_tree(self) -> None:
        result = probe('eyecursor.paths', isolated_site=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(SRC), result.stdout)

    def test_probe_detects_a_third_party_import(self) -> None:
        """Self-check: the probe reports a non-stdlib module that appears during the import."""
        code = PROBE.format(src=str(SRC), name='eyecursor.paths').replace(
            'module = importlib', 'sys.modules["notstdlib"] = type(sys)("x"); module = importlib'
        )
        self.assertIn('"extra": ["notstdlib"]', self.run_code(code))

    def run_code(self, code: str) -> str:
        result = subprocess.run(
            [sys.executable, '-I', '-S', '-c', code],
            env={'PATH': os.environ.get('PATH', '')},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_stdlib_only_test_files_import_only_stdlib_and_eyecursor(self) -> None:
        allowed = set(sys.stdlib_module_names) | {'eyecursor'}
        for name in STDLIB_ONLY_TESTS:
            with self.subTest(file=name):
                offenders = top_level_imports(ROOT / 'tests' / name) - allowed
                self.assertEqual(offenders, set())


if __name__ == '__main__':
    unittest.main()
