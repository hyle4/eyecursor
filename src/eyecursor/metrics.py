"""Bounded aggregate measurements; gaze coordinates and target names are not recorded."""

import json
import time
from collections import Counter, deque
from pathlib import Path


class Metrics:
    def __init__(self, mode='sonar'):
        self.mode = mode
        self.started = time.monotonic()
        self.counts = Counter()
        self.frame_ages = deque(maxlen=512)
        self.dispatch_latencies = deque(maxlen=512)
        self.acquisition_latencies = deque(maxlen=512)

    @staticmethod
    def percentile(values, proportion=0.95):
        ordered = sorted(values)
        return (
            round(ordered[min(len(ordered) - 1, int((len(ordered) - 1) * proportion))], 2)
            if ordered
            else None
        )

    def report(self):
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

    def save(self, path):
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(self.report(), indent=2) + '\n')
