# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bounded aggregate measurements; gaze coordinates and target names are not recorded."""

import json
import math
import os
import tempfile
import time
from collections import Counter, deque
from collections.abc import Iterable
from pathlib import Path
from typing import Any


class Metrics:
    """Counters and bounded timing windows for one session."""

    def __init__(self, mode: str = 'sonar') -> None:
        self.mode = mode
        self.started = time.monotonic()
        self.counts: Counter[str] = Counter()
        self.frame_ages: deque[float] = deque(maxlen=512)
        self.dispatch_latencies: deque[float] = deque(maxlen=512)
        self.acquisition_latencies: deque[float] = deque(maxlen=512)

    @staticmethod
    def percentile(values: Iterable[float], proportion: float = 0.95) -> float | None:
        """Nearest-rank percentile (index ceil(p * n) - 1); None when there are no values."""
        ordered = sorted(values)
        if not ordered:
            return None
        rank = math.ceil(proportion * len(ordered))
        return round(ordered[min(len(ordered) - 1, max(0, rank - 1))], 2)

    def report(self) -> dict[str, Any]:
        """The aggregate report, ready for JSON."""
        return {
            'version': 1,
            'mode': self.mode,
            'duration_seconds': round(time.monotonic() - self.started, 2),
            'timing_window': 'latest 512 observations per metric',
            'counts': dict(self.counts),
            'frame_age_p95_ms': self.percentile(self.frame_ages),
            'release_dispatch_p95_ms': self.percentile(self.dispatch_latencies),
            'acquisition_p95_ms': self.percentile(self.acquisition_latencies),
            'human_evaluation': {
                'discomfort_before_0_to_10': None,
                'discomfort_after_0_to_10': None,
                'wrong_selections': None,
                'corrective_attempts': None,
            },
            'measured_comfort_improvement': False,
        }

    def save(self, path: str | os.PathLike[str]) -> None:
        """Write the report atomically (temporary file, fsync, rename); raises OSError."""
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(dir=destination.parent, prefix='.metrics-')
        try:
            with os.fdopen(descriptor, 'w') as stream:
                stream.write(json.dumps(self.report(), indent=2) + '\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, destination)
        finally:
            if os.path.exists(name):
                os.unlink(name)
