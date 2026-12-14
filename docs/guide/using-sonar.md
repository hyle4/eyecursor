# Using Sonar

## The gesture

| Input | Behaviour |
| --- | --- |
| Hold ++f8++ (or your configured trigger) | Preview the nearest actionable control with an outline. |
| Release the trigger | Activate the ready control **once**, when confirmed actions are enabled. |
| ++tab++ / ++shift+tab++ while held | Choose a neighbouring control without precise gaze. |
| ++up++ / ++down++ while held | Page-scroll the focused browser, capped at one page per 350 ms. |
| ++escape++ | Cancel and leave the input scope. |
| ++super+shift+f8++ | Open the comfort settings. |
| ++super+ctrl+f8++ | Pause or resume assistance. |

Tab, arrow keys and Escape are bound **only while the trigger is held**, so
they behave normally in every other situation. Release and Escape always leave
the compositor's input scope, even if the application is not running.

The state machine is:

```mermaid
stateDiagram-v2
    [*] --> Ready
    Ready --> Selecting: hold trigger
    Selecting --> Ready_to_confirm: target stable (acquisition time)
    Ready_to_confirm --> Selecting: gaze moves to another target (neighbour hysteresis)
    Ready_to_confirm --> Ready: release, one action
    Selecting --> Ready: release, nothing to confirm
    Selecting --> Scrolling: Up / Down
    Scrolling --> Ready: release, no action
    Selecting --> Ready: Escape or cancel
    Ready_to_confirm --> Ready: Escape or cancel
```

## What cancels a pending action

A pending selection is cancelled, and cannot be revived by key repeat, when:

- gaze samples are stale or tracking is lost;
- a natural blink lasts longer than the grace period (shorter blinks only
  suspend confirmation until your eyes reopen);
- you move the physical pointer;
- the active window changes, or the target changes, disappears or is covered;
- the connection to the desktop helper is lost;
- assistance is paused, or comfort settings change.

Before an action is invoked, the desktop helper checks the active window and the
age of the confirmation (at most 150 ms) again.

If no actionable control is within reach, the caption says **Use mouse here**.
Unsupported or ambiguous controls always remain available to the physical mouse.

## Preview-only mode

**Enable confirmed actions** in the settings window is off by default and
becomes available only after calibration and browser targeting are verified in
the current session. While it is off, the gesture still previews targets, but a
release acts on nothing. This is the recommended way to try Sonar for the first time.

## Scrolling

Hold the trigger and press ++up++ or ++down++. Sonar sends Page Up or Page Down
to the focused Chromium or Firefox window, at most once per 350 ms
(configurable between 200 and 1000 ms in `scroll_interval_ms`). Scrolling is
always explicit: it never happens automatically, and a gesture that scrolled
cannot also activate a control on release.

Page scrolling is suspended when an editable field has focus, or when focus
cannot be determined, so it can never type into a field.

## Switch input

Any switch, button or voice-command tool that can run a command can drive Sonar
with `eyecursor-ctl`:

```sh
.venv/bin/eyecursor-ctl begin   # on switch press: start the held preview
.venv/bin/eyecursor-ctl end     # on switch release: confirm one action
```

The full command list (`eyecursor-ctl --help`):

| Command | Effect |
| --- | --- |
| `begin`, `end` | Start the held preview; release and confirm. |
| `cancel` | Cancel the gesture. |
| `next`, `previous` | Choose the next or previous neighbour. |
| `up`, `down` | Page-scroll while held. |
| `pause` | Pause or resume assistance. |
| `settings` | Open the settings window. |
| `start` | Run Start Sonar (camera check, then calibration). |
| `camera` | Run the camera check. |
| `calibrate` | Recalibrate. |
| `quit` | Close the app. |

`eyecursor-ctl` exits with a non-zero status when the running app did not act on a
command (for example, because it is not running or rejected the command), so
scripts can detect failure. Use `--socket PATH` to talk to a non-default instance.

## Settings

Open them from the tray icon, from ++super+shift+f8++, or with
`eyecursor-ctl settings`. The window is resizable, uses standard Qt controls and
follows the system, light or dark theme.

| Setting | Default | Range | Meaning |
| --- | --- | --- | --- |
| `trigger_key` | `F8` | one keysym | The key the compositor binding uses. See [Desktop integration](desktop-integration.md#use-another-trigger-key). |
| `acquisition_ms` | 180 | 80-600 | Selection settling time before a target is ready. |
| `hysteresis_ms` | 120 | 60-400 | Stability before the preview switches to a neighbour. |
| `sample_age_ms` | 150 | 50-200 | Maximum age of a gaze sample. |
| `acquisition_radius` | 80 | 48-160 | Minimum reach in logical pixels. Measured calibration error can widen it, up to 160. |
| `smoothing_min_cutoff` | 4.0 | 0.01-12 | Gaze response (lower is steadier, higher is quicker). |
| `smoothing_beta` | 0.5 | 0-5 | Speed coefficient of the smoothing filter. |
| `scroll_interval_ms` | 350 | 200-1000 | Minimum time between page scrolls. |
| `camera_index` | 0 | 0-16 | Which camera to open. |
| `reduced_motion` | on | on/off | Reduce visual transitions. |
| `high_contrast` | off | on/off | Stronger target outlines. |
| `theme` | `system` | system, light, dark | Settings window appearance. |
| `actuation_enabled` | off | on/off | Enable confirmed actions. |
| `show_diagnostics` | off | on/off | Show diagnostic text in the settings window. |

The values are starting points to evaluate with real users, not research
conclusions. Settings are stored in `$XDG_CONFIG_HOME/eyecursor/settings.json`
(mode 0600, written atomically) and validated on load: an invalid value falls back
to its default, and the app shows a warning.
