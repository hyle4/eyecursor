#!/usr/bin/env python3
"""Thirty minutes of virtual gaze input, including 360 deliberate selections."""
import json
from pathlib import Path
import sys
import time
import tracemalloc
sys.path.insert(0, str(Path(__file__).resolve().parent.parent/'src'))
from sonar import SonarEngine, GazeSample, Rect, TargetCandidate, ActionDispatcher


def main():
    engine = SonarEngine()
    target = TargetCandidate('link', 'browser', '1', Rect(100,100,80,40), 'Link')
    actions = [0]
    def execute(_):
        actions[0] += 1
    dispatcher = ActionDispatcher(execute, True)
    started = time.perf_counter()
    tracemalloc.start()
    for frame in range(54000):
        now = 10 + frame/30
        engine.context('browser', [target], now)
        engine.observe(GazeSample(now, 130+(frame%3-1)*2, 120, True), now)
        if frame%150 == 0:
            engine.press(now)
        if frame%150 == 12:
            dispatcher.dispatch(engine.release(now))
        if frame%150 > 12:
            assert not engine.view()['active']
            assert engine.release(now) is None
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert actions[0] == 360, actions
    assert peak < 2_000_000, peak
    result = {'virtual_seconds':1800, 'frames':54000, 'deliberate_actions':actions[0],
              'unexpected_actions':0, 'peak_traced_bytes':peak,
              'wall_seconds':round(time.perf_counter()-started,3), 'real_hardware_session':False,
              'measured_comfort_improvement':False}
    print(json.dumps(result,indent=2))
    path=Path(__file__).resolve().parent.parent/'reports/virtual-soak.json'
    path.write_text(json.dumps(result,indent=2)+'\n')


if __name__ == '__main__':
    main()
