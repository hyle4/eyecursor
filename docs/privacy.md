# Privacy

Eyecursor Sonar uses your camera, so this page says exactly what data exists, where
it lives and how long it stays. The short version: **camera frames stay in memory in
the tracking process, and no data is sent over the network.**

## Summary

- Camera frames are never saved, logged, displayed or uploaded.
- Gaze coordinates and the names of controls are never written to disk or logs, and
  are not in session reports.
- The only biometric-adjacent data stored is a numbers-only calibration profile, kept
  in a private directory. It is valid for seven days; an expired profile is never loaded
  and is deleted the next time tracking starts.
- Sonar makes no network connections, has no telemetry and no account.

## What data exists

| Data | Where it lives | Retention |
| --- | --- | --- |
| **Camera frames** | Memory of the tracking worker. A single latest frame is retained and replaced by the next. | Milliseconds; discarded as soon as features are extracted. Never leaves that process. |
| **Face landmarks and eye features** | Memory of the tracking worker (MediaPipe Face Mesh output reduced to a short feature vector). | A frame. |
| **Gaze samples** (position, blink flag, uncertainty, timestamp) | Memory; sent over local pipes and a private socket to the Qt app and the gesture engine. | A fraction of a second; never stored. |
| **Target names and bounds** (labels of nearby controls from the accessibility tree) | Memory of the desktop helper, sent over the private socket to the engine for the preview. Labels are truncated to 100 characters. | While the target snapshot is current; never stored. |
| **Camera health** | Aggregate numbers (brightness, contrast, face found) and a text message. | Current state only. |
| **Settings** | `$XDG_CONFIG_HOME/eyecursor/settings.json`, mode 0600. | Until you delete it. Contains comfort values and the trigger key, no personal data. |
| **Calibration profile** | `$XDG_STATE_HOME/eyecursor/profiles`, mode 0600 in a 0700 directory. | Valid for 7 days. Expired profiles are never loaded and are deleted the next time tracking starts. |
| **Launch log** | `$XDG_STATE_HOME/eyecursor/launch.log`, rotated at 1 MiB. | Until you delete it. Holds start-up and error text; by design it never receives frames, gaze coordinates or target names. |
| **Session report** (optional) | Only where you point `--benchmark-output`. | Until you delete it. Aggregate counts and timing percentiles only. |
| **Desktop integration backups** | `bindings.lua.eyecursor-backup-*` next to your Hyprland configuration (newest three kept). | Until the next install or uninstall prunes them. |

!!! info "No self-view"
    Because camera checks use text only, your face is never displayed in the app, not
    even for framing. If you need to frame your face, use another camera application
    first.

## Calibration profiles are semi-biometric

A calibration profile does not contain images or landmarks, but it encodes **how your
eyes map to your screen**: the coefficients of a regression model fitted to your
eye and head-pose features, plus reference head position and size values. It also records identifiers
of the camera device and display it was made for. That is personal, semi-biometric
information, so Sonar:

- stores it only in a private directory (0700) with owner-only files (0600), and
  tightens a more open directory left by an older version;
- writes it atomically, as numbers only (never as a pickle), and validates every
  field on load;
- ties it to one camera device, capture resolution, display geometry and tracker/MediaPipe
  version, so it is not applied elsewhere;
- expires it after seven days and quarantines invalid or mismatched files.

Treat these files like other personal data. Do not share them or attach them to bug
reports; describe the problem instead.

## What never leaves memory

- Camera frames and anything derived from them pixel-wise.
- The shape of your face that Sonar averages from the first second of tracking to
  measure head pose.
- Gaze coordinates.
- The labels of the controls you looked at.

They are processed in RAM and passed between Sonar's own processes. They are not
written to the log, the settings, the profile or the session report.

## Network

Sonar does not open network connections. The Unix control socket is local, in your
runtime directory. `uv` contacts package indexes only when *you* install or upgrade
dependencies, and `--offline` prevents even that.

## Deleting your data

```sh
rm -rf "${XDG_STATE_HOME:-$HOME/.local/state}/eyecursor"     # profiles, launch log
rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/eyecursor"         # settings
rm -rf "${XDG_CACHE_HOME:-$HOME/.cache}/eyecursor"           # cache and staged files
```

To remove the desktop integration, run `./scripts/install.sh --uninstall` first. You can
also delete only the calibration profiles (`.../eyecursor/profiles`) to force a fresh calibration.

## Your responsibilities

If you use Sonar on a shared computer, calibrate and use it only from your own account.
Be aware that anything that can read your user's files can read your profile, and
anything that runs as your user can already use your camera.

## Questions and reports

Report privacy problems, such as any path that persists frames, gaze coordinates or
target names, as a security report: see the
[security policy](https://github.com/hyle4/eyecursor/blob/main/SECURITY.md).
