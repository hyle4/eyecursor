import unittest
from pathlib import Path

from integrate_desktop import render_bindings, validate_conflicts


class DeploymentTests(unittest.TestCase):
    def test_installer_never_overwrites_a_conflicting_binding(self):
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

    def test_existing_own_bindings_are_idempotent(self):
        validate_conflicts(
            [{'key': 'F8', 'modmask': 0, 'submap': '', 'description': 'Sonar: preview'}], 'F8'
        )

    def test_invalid_trigger_is_rejected(self):
        with self.assertRaises(ValueError):
            render_bindings(key='F8"; injected()')

    def test_shell_and_lua_quotes_are_separate(self):
        text = render_bindings(Path('/tmp/Project with spaces'), 'F7')
        self.assertIn("'/tmp/Project with spaces/.venv/bin/eyecursor-ctl'", text)
        self.assertIn('release = true, ignore_mods = true', text)
        self.assertIn('hl.get_current_submap() == "eyecursor-preview"', text)


if __name__ == '__main__':
    unittest.main()
