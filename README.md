# Eyecursor Sonar

**Quiet gaze targeting for Linux Wayland desktops: gaze proposes a nearby control, holding a key shows a stable preview, and releasing the key confirms exactly one action.**

[![CI](https://github.com/hyle4/eyecursor/actions/workflows/ci.yml/badge.svg)](https://github.com/hyle4/eyecursor/actions/workflows/ci.yml)
[![CodeQL](https://github.com/hyle4/eyecursor/actions/workflows/codeql.yml/badge.svg)](https://github.com/hyle4/eyecursor/actions/workflows/codeql.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/hyle4/eyecursor/badge)](https://scorecard.dev/viewer/?uri=github.com/hyle4/eyecursor)
<!-- OpenSSF Best Practices badge: add it here once the project has a bestpractices.dev entry. -->
[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)
[![REUSE compliant](https://img.shields.io/badge/REUSE-compliant-green.svg)](https://reuse.software/)
[![Docs](https://img.shields.io/badge/docs-hyle4.github.io%2Feyecursor-informational.svg)](https://hyle4.github.io/eyecursor/)

Reading produces no pointer movement, no clicks, no gaze marker and no automatic scrolling.
A webcam estimates *approximate* gaze, which is enough to suggest a nearby control. Your
deliberate key or switch release supplies the precision.

## What it is, and what it is not

**It is** a selection layer for reading and browsing: hold a trigger (F8 by default, or a
switch), look near a control, see an outline preview, optionally pick a neighbour with
Tab, and release to activate exactly one control. Everything runs locally; camera frames
stay in memory.

**It is not** a gaze-steered pointer, a dwell or blink clicker, a medical or certified
assistive device, or a replacement for a dedicated eye tracker. Staring, blinking and
stress estimates never trigger an action, and your physical mouse always keeps working.

## Status

**Beta (v0.3.0).** The behaviour is covered by automated tests, but **comfort and accuracy still
need human evaluation.** The release gates for any comfort claim are:

- zero unrequested or duplicate actions;
- no increase in mistakes, fewer corrective attempts and lower reported discomfort;
- live release-to-dispatch p95 below 100 ms and acquisition below 300 ms after gaze settles.

Live browser geometry, fractional scaling, screen readers and long-session comfort remain to be
evaluated on a real desktop. Synthetic checks are not evidence of reduced eye strain. See the
[evaluation protocol](https://hyle4.github.io/eyecursor/evaluation/).

## Requirements

- Linux with **Wayland** and **Hyprland**, using **Omarchy's Lua configuration**. The installer
  refuses other layouts and prints manual binding instructions instead of editing anything.
- **Python 3.12** (managed by uv). MediaPipe 0.10.21 and EyeGestures 3.2.4 are pinned; Python 3.13
  and later are blocked upstream.
- [uv](https://docs.astral.sh/uv/) for the locked environment.
- System GTK 4, GTK4 Layer Shell, PyGObject, Cairo and AT-SPI for the desktop helper.
- A webcam (not needed for the playground) and **Chromium** as the target for live actions.

## Quick start

### Try the playground (no camera, no desktop changes)

```sh
git clone https://github.com/hyle4/eyecursor.git
cd eyecursor
uv sync
./scripts/run.sh --demo
```

Move the mouse near a button to simulate approximate gaze. Hold **Space**, optionally choose a
neighbour with **Tab / Shift+Tab**, and release to activate. **Escape** cancels. The playground
acts only on its own buttons.

### Install on your desktop

```sh
./scripts/install.sh --start        # add --offline to use only uv's local cache
```

The installer creates the locked environment, installs the Hyprland bindings (with a backup,
conflict check and rollback), writes an optional systemd user unit (not enabled), and adds the
launcher entry. Remove everything with `./scripts/install.sh --uninstall`.

### Launch and calibrate

Open **Super+Space** and search for **Eyecursor Sonar**. Press **Start Sonar** to check the camera,
calibrate (nine training markers, a short head-turn step, four independent validation
markers) and then enable
confirmed actions. For a preview-only trial, leave **Enable confirmed actions** off.

## Controls

| Input | Behaviour |
| --- | --- |
| Hold F8 | Preview a nearby actionable control |
| Release F8 | Activate the ready control once, when actions are enabled |
| Tab / Shift+Tab while held | Choose a neighbour without precise gaze |
| Up / Down while held | Page-scroll the focused browser, capped at one page per 350 ms |
| Escape | Cancel and leave the input scope |
| Super+Shift+F8 | Open comfort settings |
| Super+Ctrl+F8 | Pause or resume assistance |

The trigger is configurable (`python scripts/integrate_desktop.py --install --key F7`). A switch can
run `eyecursor-ctl begin` on press and `eyecursor-ctl end` on release; see `eyecursor-ctl --help`
for the other commands. Stale tracking, physical pointer movement, window or target changes,
covered controls, lost connections and natural blinks cancel or suspend a pending action.

## Privacy in short

- Camera frames stay **in memory** in the tracking process. They are never displayed, saved, logged
  or uploaded, and Sonar makes no network connections.
- Gaze coordinates and target names are never written to disk, logs or session reports.
- The only stored biometric-adjacent data is a **numbers-only calibration profile**, in a private
  directory (mode 0700, files 0600), valid for 7 days and tied to your camera device and display.
  Treat it as personal data.

Details: [privacy](https://hyle4.github.io/eyecursor/privacy/),
[accessibility](https://hyle4.github.io/eyecursor/accessibility/) and the
[security model](https://hyle4.github.io/eyecursor/security/).

## Documentation

Full documentation lives at **<https://hyle4.github.io/eyecursor/>**: installation, the playground,
using Sonar, calibration, desktop integration, troubleshooting, evaluation, architecture,
privacy, accessibility and security. Build it locally with
`uv run --no-sync --group docs mkdocs build --strict` (after `uv sync --group docs`).

## Validation

```sh
bash scripts/validate.sh
PYTHONPATH=src /usr/bin/python3 -m eyecursor.desktop_helper --doctor
```

The first command runs the tests, lint, formatting, strict type check, a headless smoke run and
shellcheck. The second checks the system GTK4, Layer Shell, AT-SPI and Cairo libraries and
compositor access. For session reports see the evaluation page.

## Contributing, security and license

- Contributions are welcome: [CONTRIBUTING.md](CONTRIBUTING.md) (DCO sign-off, quality gates),
  [Code of Conduct](CODE_OF_CONDUCT.md), [Support](SUPPORT.md) and [Governance](GOVERNANCE.md).
- Report vulnerabilities **privately** as described in [SECURITY.md](SECURITY.md).
- See the [changelog](CHANGELOG.md) for release notes, and [CITATION.cff](CITATION.cff) to cite the software.
- Licensed under **GPL-3.0-or-later**; see [LICENSE](LICENSE) and
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Acknowledgements

Eyecursor Sonar builds on the work of others:

- [EyeGestures](https://github.com/NativeSensors/EyeGestures) for gaze feature extraction.
- [MediaPipe](https://github.com/google-ai-edge/mediapipe) Face Mesh for facial landmarks.
- [GTK4 Layer Shell](https://github.com/wmww/gtk4-layer-shell) for the Wayland overlay.
- [AT-SPI](https://gitlab.gnome.org/GNOME/at-spi2-core) for discovering and activating controls.
- Research on [MAGIC pointing](https://latin.ime.usp.br/publications/manual-and-gaze-input-cascaded-magic-pointing/),
  which motivates combining approximate gaze with deliberate manual confirmation.
- [Omarchy](https://omarchy.org/), [Hyprland](https://hyprland.org/), [Qt for Python](https://doc.qt.io/qtforpython-6/)
  and [scikit-learn](https://scikit-learn.org/).
