#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Thirty minutes of virtual gaze input, including 360 deliberate selections."""

import argparse
import json
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from eyecursor import paths  # noqa: E402  (standard library only)
from eyecursor.sonar import (  # noqa: E402
    ActionDispatcher,
    GazeSample,
    Rect,
    SonarEngine,
    TargetCandidate,
)

FRAMES = 54000
EXPECTED_ACTIONS = 360
PEAK_BYTES_LIMIT = 2_000_000


def run() -> dict[str, object]:
    """Drive the engine through the whole virtual session and return the measurements."""
    engine = SonarEngine()
    target = TargetCandidate('link', 'browser', '1', Rect(100, 100, 80, 40), 'Link')
    actions = [0]

    def execute(_: object) -> None:
        actions[0] += 1

    dispatcher = ActionDispatcher(execute, True)
    unexpected = 0
    started = time.perf_counter()
    tracemalloc.start()
    for frame in range(FRAMES):
        now = 10 + frame / 30
        engine.context('browser', [target], now)
        engine.observe(GazeSample(now, 130 + (frame % 3 - 1) * 2, 120, True), now)
        if frame % 150 == 0:
            engine.press(now)
        if frame % 150 == 12:
            dispatcher.dispatch(engine.release(now))
        if frame % 150 > 12 and (engine.view()['active'] or engine.release(now) is not None):
            unexpected += 1
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        'virtual_seconds': FRAMES // 30,
        'frames': FRAMES,
        'deliberate_actions': actions[0],
        'unexpected_actions': unexpected,
        'peak_traced_bytes': peak,
        'wall_seconds': round(time.perf_counter() - started, 3),
        'real_hardware_session': False,
        'measured_comfort_improvement': False,
    }


def check(result: dict[str, object]) -> list[str]:
    problems = []
    if result['deliberate_actions'] != EXPECTED_ACTIONS:
        problems.append(f'expected {EXPECTED_ACTIONS} actions, got {result["deliberate_actions"]}')
    if result['unexpected_actions'] != 0:
        problems.append(f'{result["unexpected_actions"]} unexpected actions')
    peak = result['peak_traced_bytes']
    if not isinstance(peak, int) or peak >= PEAK_BYTES_LIMIT:
        problems.append(f'peak traced memory {peak} reached the {PEAK_BYTES_LIMIT} byte limit')
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--output',
        type=Path,
        default=paths.cache_dir() / 'virtual-soak.json',
        help='where to write the JSON result (default: %(default)s)',
    )
    args = parser.parse_args(argv)
    result = run()
    text = json.dumps(result, indent=2)
    print(text)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text + '\n')
    problems = check(result)
    for problem in problems:
        print(f'FAIL: {problem}', file=sys.stderr)
    return 1 if problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
