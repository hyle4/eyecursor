# Evaluation

Sonar is designed for quiet reading, fewer corrective attempts, one action per
confirmation, responsive feedback and lower reported discomfort. **Those are
hypotheses, not results.** Automated tests and synthetic soaks show that the
logic is correct; they are not evidence of reduced eye strain. Comfort and
accuracy are release gates that need human evaluation on a real desktop.

## Session reports

```sh
./scripts/run.sh --benchmark-output reports/session-sonar.json
./scripts/run.sh --baseline --benchmark-output reports/session-baseline.json
```

The report is written atomically when the app exits. It contains only aggregates:

| Field | Meaning |
| --- | --- |
| `mode` | `sonar` or `baseline` |
| `duration_seconds` | Session length |
| `counts` | Attempts, confirmed intentions, preview-only releases, successful and failed actions, target switches, candidate cycles |
| `frame_age_p95_ms` | 95th percentile age of camera frames |
| `release_dispatch_p95_ms` | 95th percentile time from release to dispatch |
| `acquisition_p95_ms` | 95th percentile time from press to a ready target |
| `human_evaluation` | Empty fields for you to fill in: discomfort before and after (0-10), wrong selections, corrective attempts |
| `measured_comfort_improvement` | Always `false` until a human study supports it |

Timing windows keep the latest 512 observations and percentiles use the nearest-rank
method. **Reports omit gaze coordinates and target names.**

## Matched-task protocol

Compare Sonar with your normal pointer (and, optionally, the baseline mode) on the
same tasks:

1. Open five links.
2. Change five tabs.
3. Fill in a form.
4. Navigate a page of dense controls.
5. Scroll a long page.
6. Resume reading.

For each condition record:

- **Corrective attempts**: the number of times you had to retry or cancel.
- **Wrong selections**: actions on a control you did not intend.
- **Completion time** per task.
- **Discomfort** before and after, on a scale of 0-10.

Counterbalance: run both task orders, with breaks between sessions, so fatigue and
learning do not favour one condition. Include a long session (about 30 minutes) to
assess comfort over time. Report who took part, their setup and lighting, and
whether they were already using eye-tracking.

## Baseline comparison

`--baseline` is an **experimental comparison mode**. While the selection key is held it
moves the pointer toward your gaze, using the same tracker, so you can compare the
interaction rather than two different trackers. It requires enabled actions and a
working desktop connection. It is not a recommended way to use Sonar and is not
part of the reading path.

## Release gates

A pilot must meet every gate before comfort and responsiveness are claimed:

| Gate | Target |
| --- | --- |
| Unrequested or duplicate actions | **Zero** |
| Mistakes | No increase compared with the pointer |
| Corrective attempts | Fewer |
| Reported discomfort | Lower |
| Release-to-dispatch latency | p95 below **100 ms** |
| Acquisition after gaze settles | Below **300 ms** |

Still open as of v0.3.0, and requiring desktop evaluation: live browser geometry,
fractional scaling, screen readers, actual gaze accuracy and latency, and long-session comfort.

## Automated checks

`bash scripts/validate.sh` runs the behavioural, Qt integration, vision-adapter,
calibration and playground tests plus lint, formatting, strict type checking and a
headless smoke run. See [Development](development.md). A virtual soak exercises
many deliberate selections on synthetic samples; it is neither a hardware nor a human session.
