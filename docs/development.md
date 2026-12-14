# Development

Eyecursor Sonar is a one-maintainer project that welcomes contributions. The
authoritative contributor guide is
[CONTRIBUTING.md](https://github.com/hyle4/eyecursor/blob/main/CONTRIBUTING.md); this page
is a summary.

## Set up

```sh
git clone https://github.com/hyle4/eyecursor.git
cd eyecursor
uv sync                      # .venv with Python 3.12 and the dev group
uv run pre-commit install    # git hooks
uv run eyecursor --demo      # playground: no camera, no desktop changes
```

## Quality gates

```sh
QT_QPA_PLATFORM=offscreen uv run pytest   # tests
uv run ruff check                         # lint
uv run ruff format --check                # formatting
uv run mypy                               # strict type check of src/eyecursor
bash scripts/validate.sh                  # the full gate, same as CI
```

`scripts/validate.sh` runs tests, lint, the format check, strict types, a byte-compile,
a headless playground smoke run and shellcheck.

| Test marker | Meaning |
| --- | --- |
| `gui` | Needs a Qt platform plugin (offscreen is enough). |
| `vision` | Loads the real MediaPipe and EyeGestures models. |
| `hardware` | Needs a camera or live desktop; **never run in CI**. |

Tests never use a real camera or a real desktop session.

## Building these docs

```sh
uv sync --group docs
uv run --no-sync --group docs mkdocs serve          # live preview at http://127.0.0.1:8000
uv run --no-sync --group docs mkdocs build --strict # what CI runs
```

The build is strict: broken links or configuration warnings fail it. Link to files
outside `docs/` (such as `CONTRIBUTING.md`) with their GitHub URLs.

## Guarantees every change must keep

- Reading never moves the pointer or clicks, and never scrolls automatically.
- A deliberate key or switch release confirms **exactly one** action.
- Camera frames never leave memory in the tracking process.

Changes to the UI, overlay, calibration, camera path, IPC, settings or installers also need
an accessibility, privacy and safety statement in the pull request.

## Conventions

- Commits are signed off under the Developer Certificate of Origin.
- Releases follow [Semantic Versioning](https://semver.org/); see the
  [versioning rules](https://github.com/hyle4/eyecursor/blob/main/CONTRIBUTING.md#versioning-and-deprecation)
  for the public interfaces (IPC protocol, settings, calibration profiles, command line).
- Source files carry SPDX headers and the repository follows the [REUSE](https://reuse.software/) specification.
- The project is licensed GPL-3.0-or-later.

## Project policies

[Code of Conduct](https://github.com/hyle4/eyecursor/blob/main/CODE_OF_CONDUCT.md) ·
[Governance](https://github.com/hyle4/eyecursor/blob/main/GOVERNANCE.md) ·
[Support](https://github.com/hyle4/eyecursor/blob/main/SUPPORT.md) ·
[Security policy](https://github.com/hyle4/eyecursor/blob/main/SECURITY.md) ·
[Third-party notices](https://github.com/hyle4/eyecursor/blob/main/THIRD_PARTY_NOTICES.md)

## Calibration diagnostics

To investigate calibration accuracy, start Sonar with
`EYECURSOR_CALIBRATION_REPORT=/path/to/report.jsonl`. After each calibration the tracking
worker appends one JSON line with aggregate numbers: frame rate, lost frames, head movement,
per-marker feature averages and spreads, the fitted coefficients, and for each validation
marker the error statistics and its short error trace (seconds and pixel offsets from the
marker). It never contains images. The report is written only when the variable is set;
delete it when you are done, because it describes your eyes much like a calibration profile.

