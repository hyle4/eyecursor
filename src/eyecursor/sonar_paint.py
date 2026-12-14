"""Shared native sonar drawing in logical coordinates; usable on a Cairo image surface."""

import math

COLORS = {
    'dark': (0.055, 0.075, 0.09),
    'text': (0.96, 0.97, 0.98),
    'accent': (0.49, 0.72, 0.88),
    'muted': (0.72, 0.77, 0.8),
}


def round_rect(cr, x, y, w, h, radius=6):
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


def paint(cr, width, height, view, origin=(0, 0), high_contrast=False):
    if not view.get('active') and not view.get('notice'):
        return
    selected = view.get('selected')
    for target in view.get('alternatives', []):
        b = target['bounds']
        round_rect(
            cr, b['x'] - origin[0] - 3, b['y'] - origin[1] - 3, b['width'] + 6, b['height'] + 6
        )
        cr.set_source_rgba(0, 0, 0, 0.95)
        cr.set_line_width(3)
        cr.stroke_preserve()
        cr.set_source_rgba(1, 1, 1, 0.95)
        cr.set_line_width(1)
        cr.stroke()
    if not selected:
        text, x, y = view.get('message', 'Finding nearby controls'), 20, height - 60
    else:
        b = selected['bounds']
        x, y = b['x'] - origin[0], b['y'] - origin[1]
        round_rect(cr, x - 4, y - 4, b['width'] + 8, b['height'] + 8)
        cr.set_source_rgba(0, 0, 0, 0.95)
        cr.set_line_width(6 if high_contrast else 5)
        cr.stroke_preserve()
        cr.set_source_rgb(*(COLORS['text'] if high_contrast else COLORS['accent']))
        cr.set_line_width(3 if view.get('ready') else 1.5)
        cr.stroke()
        prefix = (
            ('Preview only: ' if view.get('preview_only') else 'Release: ')
            if view.get('ready')
            else 'Settling: '
        )
        text = prefix + selected['label']
        x = max(8, min(x, width - 390))
        y = y + b['height'] + 10
        if y + 40 > height:
            y = b['y'] - origin[1] - 46
    cr.select_font_face('sans-serif')
    cr.set_font_size(14)
    text = text[:65]
    while len(text) > 1 and cr.text_extents(text)[2] > min(370, width - 40):
        text = text[:-2] + '…'
    label_width = cr.text_extents(text)[2] + 24
    x, y = max(8, min(x, width - label_width - 8)), max(8, min(y, height - 42))
    round_rect(cr, x, y, label_width, 34, 6)
    cr.set_source_rgba(*COLORS['dark'], 0.98)
    cr.fill_preserve()
    cr.set_source_rgb(*COLORS['text'])
    cr.set_line_width(1)
    cr.stroke()
    cr.move_to(x + 12, y + 22)
    cr.show_text(text)
