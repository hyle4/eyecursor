# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared sonar overlay drawing.

The geometry, colour and label helpers are pure and stdlib-only, so the native desktop helper
(which runs under the system Python with only cairo available) and the Qt playground draw the
same thing. Cairo is never imported here; the context is passed in by the caller.
"""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

RGB = tuple[float, float, float]
RGBA = tuple[float, float, float, float]

COLORS: dict[str, RGB] = {
    'dark': (0.055, 0.075, 0.09),
    'text': (0.96, 0.97, 0.98),
    'accent': (0.49, 0.72, 0.88),
    'muted': (0.72, 0.77, 0.8),
}
LABEL_HEIGHT = 34
LABEL_PADDING = 12
LABEL_MAX_TEXT_WIDTH = 370
LABEL_MAX_CHARS = 65
FONT_PIXELS = 14
CORNER_RADIUS = 6


@dataclass(frozen=True)
class Stroke:
    """One pass of an outline: colour and line width."""

    color: RGBA
    width: float


@dataclass(frozen=True)
class Outline:
    """A rounded rectangle in overlay coordinates drawn with layered strokes."""

    x: float
    y: float
    width: float
    height: float
    strokes: tuple[Stroke, ...]
    radius: float = CORNER_RADIUS


def rgb_hex(color: RGB) -> str:
    """Return ``#rrggbb`` for a 0..1 colour."""
    return '#{:02x}{:02x}{:02x}'.format(*(round(max(0.0, min(1.0, c)) * 255) for c in color))


def is_visible(view: Mapping[str, Any]) -> bool:
    """Whether the view needs any overlay at all."""
    return bool(view.get('active') or view.get('notice'))


def outlines(
    view: Mapping[str, Any], origin: tuple[float, float] = (0, 0), high_contrast: bool = False
) -> list[Outline]:
    """Alternatives first, then the selected target, each with a dark halo under a light line."""
    result: list[Outline] = []
    for target in view.get('alternatives', []):
        b = target['bounds']
        result.append(
            Outline(
                b['x'] - origin[0] - 3,
                b['y'] - origin[1] - 3,
                b['width'] + 6,
                b['height'] + 6,
                (Stroke((0, 0, 0, 0.95), 3), Stroke((1, 1, 1, 0.95), 1)),
            )
        )
    selected = view.get('selected')
    if selected:
        b = selected['bounds']
        line = COLORS['text'] if high_contrast else COLORS['accent']
        result.append(
            Outline(
                b['x'] - origin[0] - 4,
                b['y'] - origin[1] - 4,
                b['width'] + 8,
                b['height'] + 8,
                (
                    Stroke((0, 0, 0, 0.95), 6 if high_contrast else 5),
                    Stroke((*line, 1.0), 3 if view.get('ready') else 1.5),
                ),
            )
        )
    return result


def label_text(view: Mapping[str, Any]) -> str:
    """Selected-target caption, or the status message when nothing is selected."""
    selected = view.get('selected')
    if not selected:
        return str(view.get('message', 'Finding nearby controls'))
    if view.get('ready'):
        prefix = 'Preview only: ' if view.get('preview_only') else 'Release: '
    else:
        prefix = 'Settling: '
    return prefix + str(selected['label'])


def label_anchor(
    view: Mapping[str, Any], width: float, height: float, origin: tuple[float, float] = (0, 0)
) -> tuple[float, float]:
    """Preferred label corner: under the selected target (above if it does not fit)."""
    selected = view.get('selected')
    if not selected:
        return 20, height - 60
    b = selected['bounds']
    x, y = b['x'] - origin[0], b['y'] - origin[1]
    below = y + b['height'] + 10
    if below + 40 > height:
        below = y - 46
    return max(8, min(x, width - 390)), below


def text_limit(width: float) -> float:
    """Widest label text that is allowed on a surface of this width."""
    return min(LABEL_MAX_TEXT_WIDTH, width - 40)


def elide(
    text: str, limit: float, measure: Callable[[str], float], max_chars: int = LABEL_MAX_CHARS
) -> str:
    """Shorten ``text`` with an ellipsis so that ``measure(result) <= limit``."""
    if len(text) <= max_chars and measure(text) <= limit:
        return text
    low, high = 0, min(len(text), max_chars - 1)
    while low < high:
        middle = (low + high + 1) // 2
        if measure(text[:middle].rstrip() + '…') <= limit:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip() + '…'


def fit_label(
    x: float, y: float, text_width: float, width: float, height: float
) -> tuple[float, float, float]:
    """Clamp a label box to the surface; returns ``(x, y, box_width)``."""
    box = text_width + 2 * LABEL_PADDING
    return (
        max(8, min(x, width - box - 8)),
        max(8, min(y, height - LABEL_HEIGHT - 8)),
        box,
    )


def round_rect(cr: Any, x: float, y: float, w: float, h: float, radius: float = 6) -> None:
    radius = max(0, min(radius, w / 2, h / 2))
    cr.new_sub_path()
    for cx, cy, start in (
        (x + w - radius, y + radius, -math.pi / 2),
        (x + w - radius, y + h - radius, 0),
        (x + radius, y + h - radius, math.pi / 2),
        (x + radius, y + radius, math.pi),
    ):
        cr.arc(cx, cy, radius, start, start + math.pi / 2)
    cr.close_path()


def paint(
    cr: Any,
    width: float,
    height: float,
    view: Mapping[str, Any],
    origin: tuple[float, float] = (0, 0),
    high_contrast: bool = False,
) -> None:
    """Draw the outlines and label for ``view`` on a Cairo context."""
    if not is_visible(view):
        return
    for outline in outlines(view, origin, high_contrast):
        round_rect(cr, outline.x, outline.y, outline.width, outline.height, outline.radius)
        last = len(outline.strokes) - 1
        for index, stroke in enumerate(outline.strokes):
            cr.set_source_rgba(*stroke.color)
            cr.set_line_width(stroke.width)
            if index < last:
                cr.stroke_preserve()
            else:
                cr.stroke()
    cr.select_font_face('sans-serif')
    cr.set_font_size(FONT_PIXELS)
    x, y = label_anchor(view, width, height, origin)
    text = elide(label_text(view), text_limit(width), lambda s: cr.text_extents(s)[2])
    x, y, box = fit_label(x, y, cr.text_extents(text)[2], width, height)
    round_rect(cr, x, y, box, LABEL_HEIGHT, CORNER_RADIUS)
    cr.set_source_rgba(*COLORS['dark'], 0.98)
    cr.fill_preserve()
    cr.set_source_rgb(*COLORS['text'])
    cr.set_line_width(1)
    cr.stroke()
    cr.move_to(x + LABEL_PADDING, y + 22)
    cr.show_text(text)
