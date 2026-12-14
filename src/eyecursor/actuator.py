# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native action boundary, independently testable without GTK or desktop input."""

import time
from collections.abc import Callable
from typing import Any

from eyecursor.sonar import TargetCandidate


class NativeActuator:
    """Performs at most one validated action per gesture."""

    def __init__(
        self, provider: Any, compositor: Any, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.provider, self.compositor, self.clock = provider, compositor, clock
        self.last_session = 0

    def execute(
        self,
        message: dict[str, Any],
        enabled: Callable[[], bool],
        cancelled_after: Callable[[], float],
        expected_cursor: Any = None,
    ) -> bool:
        """Activate the message's target if every guard still holds; the attempt is consumed."""
        number = int(message['session'])
        if number <= self.last_session:
            return False
        self.last_session = number  # A failed/uncertain action is consumed too.
        stamp = float(message['timestamp'])

        def permitted() -> bool:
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
        return bool(self.provider.activate(target, window, permitted))
