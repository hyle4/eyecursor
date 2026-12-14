# Eyecursor Sonar

Gaze proposes a nearby control. Holding a key reveals a stable target; releasing confirms one action. Reading produces no pointer movement, clicks, gaze marker, or automatic scrolling.

## Try the local playground

```sh
./scripts/run.sh --demo
```

Move the mouse near a control to simulate approximate gaze. Hold **Space**, choose neighbors with **Tab / Shift+Tab**, and release. **Escape** cancels. The playground acts only on its own buttons and needs no camera or desktop socket. Space works even when the desktop's F8 binding is installed.

A restored Python 3.12 environment is available in `.venv`. Its offline package set uses the retained `venv` directory; preserve that directory when using the offline installation.

## Camera and desktop setup

From a normal terminal in this directory:

```sh
./scripts/install.sh --offline --start
```

The installer backs up and validates the Hyprland bindings, refuses shortcut collisions, and installs an optional user service. It does not enable autostart. For a clean network installation, omit `--offline`; this uses the exact tested direct dependencies in `pyproject.toml` and generates `uv.lock` through `uv sync`.

Open **Super+Space** and search for **Eyecursor Sonar**. The launcher runs this checkout directly, including the icon and Python source, and restarts an instance previously opened through the launcher so saved changes load on the next launch. It does not copy a frozen build or download unreviewed updates. Its context menu also offers the local reading playground. Launch errors are recorded in `.cache/launcher/launch.log`.

To install just the menu entry and start the app (without changing keybindings), run `python3 scripts/install_launcher.py --install --start`. Running that script without options stages the menu entry in `reports/desktop-integration`.

Desktop setup requires access to your graphical session and user configuration directories. Restricted sessions can stage the integration files in `reports/desktop-integration` with `--workspace-only`. `requirements.offline.lock` and `reports/offline-runtime.json` record the retained package set; they do not claim clean transitive dependency resolution.

Press **Start Sonar** to check the camera, calibrate, and enable deliberate held selections after validation. **Check camera** reopens the selected camera and provides text-only health information without enabling actions. Your face is never displayed; camera images remain in the tracking process and are not recorded or uploaded. A sustained dark image with almost no detail is reported as a blank feed, separately from a missing face or low light. This observation does not identify the physical cause. **Retry camera check** reopens capture before another calibration attempt. Calibration starts only after the tracker sees usable open-eye data, so a missing face does not consume the marker timeout.

The integrated camera on this machine is enabled and accessible, but currently returns blank images even to independent capture software. Software resets did not restore its image. See [the camera audit](reports/camera-audit.md) for measured results, completed repairs, and the remaining diagnostic step.

Calibration collects five comfortable locations and validates four independent locations. Blink normally; **Space** pauses calibration. Each location collects fresh valid frames; a timeout never declares success. Calibration rejects a 95th-percentile error above 160 logical pixels. Numeric profiles are tied to camera resolution and display configuration, expire after seven days, and are revalidated before reuse.

After calibration, return to Chromium. Start Sonar enables confirmed actions only when calibration and actionable browser targets are available. For a preview-only trial, uncheck **Enable confirmed actions** in settings. Unsupported or ambiguous controls remain available to the physical mouse.

| Input | Behavior |
| --- | --- |
| Hold F8 | Preview a nearby actionable control |
| Release F8 | Activate the ready control once, when actions are enabled |
| Tab / Shift+Tab while held | Choose a neighbor without precise gaze |
| Up / Down while held | Page-scroll the focused browser, capped at one page per 350 ms |
| Escape | Cancel and exit the input scope |
| Super+Shift+F8 | Open comfort settings |
| Super+Ctrl+F8 | Pause/resume assistance |

Natural blinks suspend confirmation. Stale tracking, physical pointer movement, window changes, target changes, covered controls, and lost connections cancel pending actions. Page scrolling is suspended when an editable field has focus or focus cannot be determined. F8 release and Escape always exit the compositor's input scope, even if the application is unavailable.

A switch can send `python3 src/ctl.py begin` on press and `python3 src/ctl.py end` on release. Other commands are listed by `python3 src/ctl.py --help`. To choose another key, run `python3 scripts/integrate_desktop.py --install --key F7` and restart the app. To remove desktop integration, run that script with `--uninstall`.

The service can be started with `systemctl --user start eyecursor.service`. Enable it after desktop evaluation with `systemctl --user enable eyecursor.service`.

## Validation and evaluation

```sh
./scripts/validate.sh
python3 src/desktop_helper.py --doctor
```

The validation script runs behavioral and Qt integration tests, the real vision adapter on a blank frame, numeric calibration/profile tests, and a one-action playground check. The doctor checks system GTK4, Layer Shell, AT-SPI, Cairo, and compositor access.

For a session report:

```sh
./scripts/run.sh --benchmark-output reports/session-sonar.json
./scripts/run.sh --baseline --benchmark-output reports/session-baseline.json
```

The experimental baseline moves the pointer toward gaze while the selection key is held; it requires enabled actions and a working desktop connection. It is a comparison mode using the repaired tracker, rather than the former collection of movement heuristics.

Use matched reading tasks: open five links, change five tabs, use a form, navigate dense controls, scroll, and resume reading. Record corrective attempts, wrong selections, completion time, and discomfort before/after on a 0–10 scale. Compare task order in both directions and take breaks between sessions. Aggregated reports omit gaze coordinates and target names. Synthetic checks are not evidence of reduced eye strain.

Release gates: zero unrequested/duplicate actions; no increase in mistakes; fewer corrective attempts; lower reported discomfort; live release-to-dispatch p95 below 100 ms and acquisition below 300 ms after gaze settles. Live browser geometry, fractional scaling, screen readers, and long-session comfort still need desktop evaluation.

## Implementation

Qt owns settings and calibration. A separate managed-Python worker owns capture and estimation, retaining one fresh frame. A system-Python helper owns the Wayland overlay, AT-SPI discovery and activation. Private, bounded, versioned local IPC joins the processes. The overlay accepts neither keyboard focus nor pointer input.

The pinned EyeGestures v3 adapter extracts normalized iris movement and compact pose/scale/lid data from fresh mesh landmarks, fits once, and avoids the SDK's 20-frame cursor average. It preserves iris height, applies the color conversion once, and avoids unused audio-device initialization during vision import. One short filter and target hysteresis handle noise. Model validation determines the acquisition reach. Heart-rate modifiers, automatic blink/dwell activation, continuous pointer steering, and synthetic-click learning are absent from the sonar path.

Legacy CV modules remain for reference and are not started by the new entry point. EyeGestures' SDK layouts differ between v2 and v3; the current adapter validates the pinned version and its feature shape explicitly.

See `reports/design-pass.md` for the twelve-route audit, implementation decisions, evidence, and remaining verification gates.
