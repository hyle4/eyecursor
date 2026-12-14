# Changelog

All notable changes to Eyecursor Sonar are documented in this file.

The format is based on [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0] - 2026-12-14

### Added

- Install as a proper Python package (`eyecursor-sonar`) with `eyecursor` and
  `eyecursor-ctl` commands, a committed `uv.lock` for reproducible installs,
  and a docs dependency group.
- Settings now live in `$XDG_CONFIG_HOME/eyecursor`, calibration profiles and
  launch logs under `$XDG_STATE_HOME/eyecursor`, and the control socket under
  `$XDG_RUNTIME_DIR/eyecursor`. Settings are still read from a v0.2 checkout's
  `config/settings.json` until the first save.
- `eyecursor-ctl` exits non-zero when the app did not act on a command, because
  the app now acknowledges every command it receives.
- Calibration profiles are tied to the stable `/dev/v4l` camera device and the
  MediaPipe version, and are stored in a private directory.
- Configurable camera start and stop timeouts.
- Open-source project files: Code of Conduct (Contributor Covenant 3.0),
  contributing guide with DCO sign-off, security policy, support and
  governance notes, issue and pull request templates, citation metadata, third
  party notices and REUSE-compliant licensing.
- A documentation site (MkDocs Material) covering installation, daily use,
  calibration, desktop integration, troubleshooting, the evaluation protocol,
  architecture, privacy, accessibility and the security model.
- GitHub Actions CI (lint, strict typing, tests with an 85% coverage gate,
  standard-library helper tests on Python 3.12-3.14, build checks and a
  dependency audit), CodeQL, OpenSSF Scorecard, dependency review, zizmor,
  Dependabot, pre-commit hooks, and a release workflow that publishes an SBOM
  and build-provenance attestations.
- Property-based tests for the sonar engine, the control socket and the gaze
  filters.

### Changed

- Desktop integration refuses non-Omarchy Hyprland layouts and prints manual
  binding instructions instead of guessing. Key bindings call the virtual
  environment's `eyecursor-ctl`, and the helper's Python interpreter is
  discovered rather than hard-coded.
- The installers are complete and reversible: they escape systemd specifiers,
  roll back if `daemon-reload` fails, and the uninstaller removes bindings, the
  user unit, the launcher entry and old backups without needing a live
  compositor. Setup is uv-first and launch logs rotate. Installing and
  uninstalling keeps symlinked (dotfile-managed) bindings and restores them
  byte for byte, supports non-ASCII checkout paths, and refuses checkout paths
  that systemd cannot start before changing anything.
- Each control-socket connection carries exactly one command; at the client
  cap the oldest command connection is evicted, and switch commands get a
  bounded share of the queue so they cannot starve the desktop helper.
- Pinned MediaPipe to 0.10.21 (the last release that provides the legacy Face
  Mesh solution that EyeGestures 3.2.4 needs) together with NumPy 1.x, because
  MediaPipe 0.10.14 is no longer available on PyPI and clean installs failed to
  resolve.
- The Qt controller is split into tracker process, desktop link, presenter and
  command router components.
- Settings warnings are shown in the app, labels and key handling follow the
  configured trigger key, and widgets and accessible descriptions update only
  when their content changes.
- The test suite is organised by module, and the code base is formatted with
  ruff, linted, and type-checked with `mypy --strict`. `scripts/validate.sh`
  runs the full local gate.

### Fixed

- Calibration no longer fails on ordinary webcams with "adjust camera or
  lighting" when lighting is fine. The gaze model fitted head-pose terms that five
  markers cannot determine and was strongly regularised, which pulled every
  prediction toward the screen centre (about 120 px of bias even with perfect
  data). It now uses only iris and eyelid measurements. Training frames are taken
  0.6 s after a marker moves (previously 0.18 s, which captured eye movements),
  outliers are removed and frames are averaged in groups of five, and validation
  measures gaze through the same smoothing Sonar uses. Earlier calibration
  profiles are replaced by a new calibration.
- Calibration uses a nine-point grid instead of five markers. Five
  markers could not determine the gaze model, because real iris features couple
  the axes, so points between markers were off by 80-140 px. Validation markers
  now sit between grid markers near each edge, and each marker takes 20 frames,
  which keeps calibration short and limits head drift.
- A calibration whose 95th-percentile error is between 160 and 240 px is
  accepted with reduced accuracy and a desktop notification, instead of being
  rejected; previews may land on a neighbour, which Tab corrects. Calibration
  advice now also detects slow head drift.
- Gaze follows head turns. Sonar measures where the head points and where it
  is from rigid face-mesh points fitted to the user's own face shape, and a
  guided calibration step, in which the head turns left, right, up and down
  while the eyes stay on the centre marker, teaches the model how much they
  move the gaze. Head terms are per axis and used only when the head moved
  independently of the gaze and the fitted effect is physically plausible. Before,
  natural head turns during calibration and use were mistaken for eye
  movements, which put validation markers 130-280 px off. Earlier calibration
  profiles no longer apply.
- Calibration keeps every sample from one head pose. Real calibrations showed
  that a head shift of 1% of the camera image moved gaze by about 20 px, so
  frames taken after the head leaves a small box around its starting position
  are not used, and the overlay says which way to move back.
- While tracking, the camera keeps a constant frame rate instead of dropping to
  10 fps indoors (V4L2 "exposure, dynamic framerate" is turned off and restored
  afterwards).
- A failed calibration explains what was measured (head movement, eyes not
  found, a dark image, a low camera frame rate) instead of always blaming
  lighting.
- A same-user process could permanently disable control with deeply nested
  JSON or by filling the queue. Each client failure now drops only that client,
  overflow drops messages instead of stopping the server, idle and
  partial-line connections time out, and commands are allow-listed.
- The desktop helper validates message shapes instead of losing its reader
  thread or GLib tick on malformed input.
- Releasing the key during the 120 ms neighbour hysteresis could activate a
  target the gaze had already left.
- Tracking stays alive under bursts of configure commands (such as slider
  drags), non-object command lines and non-positive filter cutoffs, which
  previously crashed the filter.
- A failed calibration save keeps the session's calibration. Invalid, corrupt,
  future-dated or mismatched profiles are quarantined instead of being
  reloaded for seven days.
- Camera release happens exactly once, and resetting the tracker builds the
  new graph before closing the old one.
- Shutdown always completes, even when saving metrics fails, and metrics are
  saved atomically. Percentiles use the nearest-rank method.
- Start Sonar no longer silently persists the opt-in to confirmed actions.
- Malformed helper or worker messages are dropped without losing the rest of
  the queue, and worker output is split into lines before size limits apply.
- `eyecursor-ctl` starts faster because the package version is resolved lazily.
- Malformed numbers (integers too large for a float, a NaN first sample, jumps
  too large for floating point, boolean target bounds) no longer crash or
  poison the gaze filter, the worker reader or the desktop helper.

### Removed

- Unused legacy computer-vision engines (including heart-rate estimation,
  screen capture and `uinput` pointer injection), the unused dwell clicker,
  mapper, sensor and mouse modules, the stale systemd unit, the `uinput` udev
  rule and a machine-specific offline lock file.
- Retired dwell settings are dropped when settings are loaded.
- The direct `matplotlib` pin (MediaPipe still requires it indirectly).

### Security

- Hardened the local control socket against same-user clients that could
  disable control (see **Fixed**).
- Calibration profiles are written to a private directory.
- `eyecursor-ctl` verifies that the control socket belongs to the current user.
- Known advisory PYSEC-2026-1805 (protobuf) cannot be fixed while MediaPipe
  0.10.21 requires protobuf below 5; Eyecursor does not use the affected API.
  See [SECURITY.md](https://github.com/hyle4/eyecursor/blob/main/SECURITY.md).

## [0.2.0]

Baseline release imported into this repository without a published tag or
date. It introduced the sonar interaction: hold a key to preview the nearest
control, release to confirm one action, with calibration, a Qt settings window,
a Wayland overlay and a local IPC socket.

[Unreleased]: https://github.com/hyle4/eyecursor/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/hyle4/eyecursor/releases/tag/v0.3.0
[0.2.0]: https://github.com/hyle4/eyecursor/commit/2fda8e5
