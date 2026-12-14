"""Native action boundary, independently testable without GTK or desktop input."""

import time

from eyecursor.sonar import TargetCandidate


class NativeActuator:
    def __init__(self, provider, compositor, clock=time.monotonic):
        self.provider, self.compositor, self.clock = provider, compositor, clock
        self.last_session = 0

    def execute(self, message, enabled, cancelled_after, expected_cursor=None):
        number = int(message['session'])
        if number <= self.last_session:
            return False
        self.last_session = number  # A failed/uncertain action is consumed too.
        stamp = float(message['timestamp'])

        def permitted():
            if not enabled() or not 0 <= self.clock() - stamp <= 0.15 or cancelled_after() >= stamp:
                return False
            window = self.compositor.query('activewindow')
            if window.get('address') != message['target']['window']:
                return False
            return expected_cursor is None or self.compositor.query('cursorpos') == expected_cursor

        if not permitted():
            return False
        target = TargetCandidate.from_dict(message['target'])
        window = self.compositor.query('activewindow')
        return self.provider.activate(target, window, permitted)
