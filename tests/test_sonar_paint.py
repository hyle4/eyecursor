# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import subprocess
import sys
import unittest
from pathlib import Path

from eyecursor import sonar_paint

SRC = Path(__file__).resolve().parents[1] / 'src'


def selected_view(label='Open', ready=True, **extra):
    target = {'bounds': {'x': 100, 'y': 100, 'width': 80, 'height': 30}, 'label': label}
    return {'active': True, 'selected': target, 'alternatives': [], 'ready': ready, **extra}


class Recorder:
    """Cairo stand-in that records calls and measures text as 8 units per character."""

    def __init__(self):
        self.calls = []

    def text_extents(self, text):
        return (0, 0, 8 * len(text), 14, 8 * len(text), 0)

    def __getattr__(self, name):
        return lambda *args: self.calls.append((name, args))


class PureHelperTests(unittest.TestCase):
    def test_module_imports_with_the_standard_library_only(self):
        code = (
            "import sys; sys.modules['PySide6'] = None; sys.modules['cairo'] = None;"
            f'sys.path.insert(0, {str(SRC)!r}); import eyecursor.sonar_paint as m;'
            'assert callable(m.paint)'
        )
        result = subprocess.run([sys.executable, '-I', '-c', code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_label_text_prefixes_follow_readiness_and_mode(self):
        self.assertEqual(sonar_paint.label_text(selected_view(ready=False)), 'Settling: Open')
        self.assertEqual(sonar_paint.label_text(selected_view()), 'Release: Open')
        preview = selected_view(preview_only=True)
        self.assertEqual(sonar_paint.label_text(preview), 'Preview only: Open')
        self.assertEqual(sonar_paint.label_text({'message': 'Hi'}), 'Hi')

    def test_high_contrast_changes_the_selected_outline(self):
        normal = sonar_paint.outlines(selected_view())[-1]
        strong = sonar_paint.outlines(selected_view(), high_contrast=True)[-1]
        self.assertEqual(normal.strokes[1].color[:3], sonar_paint.COLORS['accent'])
        self.assertEqual(strong.strokes[1].color[:3], sonar_paint.COLORS['text'])
        self.assertGreater(strong.strokes[0].width, normal.strokes[0].width)

    def test_elide_fits_the_limit_and_keeps_short_text(self):
        measure = len
        self.assertEqual(sonar_paint.elide('short', 20, measure), 'short')
        text = sonar_paint.elide('x' * 60, 10, measure)
        self.assertLessEqual(len(text), 10)
        self.assertTrue(text.endswith('…'))
        self.assertEqual(sonar_paint.elide('abc', 0, measure), '…')
        self.assertLessEqual(len(sonar_paint.elide('y' * 200, 500, measure)), 65)

    def test_fit_label_stays_inside_the_surface(self):
        x, y, box = sonar_paint.fit_label(900, 990, 200, 1000, 1000)
        self.assertEqual(box, 224)
        self.assertLessEqual(x + box, 992)
        self.assertLessEqual(y + sonar_paint.LABEL_HEIGHT, 992)

    def test_paint_elides_long_labels_and_skips_hidden_views(self):
        cr = Recorder()
        sonar_paint.paint(cr, 1000, 800, {'active': False})
        self.assertEqual(cr.calls, [])
        sonar_paint.paint(cr, 300, 800, selected_view('L' * 100), high_contrast=True)
        shown = next(args[0] for name, args in cr.calls if name == 'show_text')
        self.assertTrue(shown.endswith('…'))
        self.assertLessEqual(8 * len(shown), sonar_paint.text_limit(300))


if __name__ == '__main__':
    unittest.main()
