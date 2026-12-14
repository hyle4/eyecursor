# Architecture

Sonar is three cooperating processes plus a pure decision engine. Each process
owns one concern, so a failure or stall in one cannot corrupt another.

```mermaid
flowchart LR
    subgraph Qt["Qt application (managed Python 3.12)"]
        UI["Settings, calibration, tray\nmain.py"]
        Link["tracker_process.py\ndesktop_link.py\ncommands.py\npresenter.py"]
        Engine["sonar.py\npure decision engine"]
        Bridge["bridge.py\nUnix socket server"]
    end
    subgraph Worker["Tracking worker (subprocess)"]
        Cam["camera.py\none-frame buffer"]
        Track["tracker.py, head_pose.py\nMediaPipe + EyeGestures\nfeatures"]
        Model["ridge model\nfilters.py"]
    end
    subgraph Helper["Desktop helper (system Python)"]
        Overlay["GTK4 Layer Shell overlay\nsonar_paint.py"]
        Atspi["AT-SPI targets\ntargets.py"]
        Act["actuator.py\nhyprland.py"]
    end
    Switch["eyecursor-ctl\nswitch or Hyprland bindings"]
    Cam --> Track --> Model
    Model -- "JSON lines (stdout)" --> Link
    Link -- "commands (stdin)" --> Worker
    Link <--> UI
    Link --> Engine
    Engine --> Bridge
    Bridge <-->|"private Unix socket, protocol v1"| Helper
    Switch -- "begin / end / ..." --> Bridge
    Atspi --> Act
```

## The three processes

| Process | Interpreter | Owns |
| --- | --- | --- |
| **Qt application** (`main.py`) | Project virtual environment | Settings window, calibration overlay, tray, the gesture engine, the control socket, and the dispatcher that consumes each gesture once. Split into `tracker_process.py` (worker lifecycle), `desktop_link.py` (helper lifecycle), `presenter.py` (UI state) and `commands.py` (command routing). |
| **Tracking worker** (`tracking_worker.py`) | Project virtual environment | The camera, a one-frame buffer, MediaPipe and EyeGestures feature extraction, a scikit-learn ridge regression model and the smoothing filter. It emits bounded JSON lines on stdout and reads commands on stdin. |
| **Desktop helper** (`desktop_helper.py`) | The *system* Python | The Wayland overlay (GTK4 Layer Shell), AT-SPI discovery (`targets.py`), the native action boundary (`actuator.py`) and the compositor client (`hyprland.py`). It needs the distribution's PyGObject, which is why it cannot live in the virtual environment. |

`sonar.py` is a pure module that never reads devices or sends desktop input: it turns gaze samples and
target snapshots into one previewed, confirmable selection, so it can be tested
exhaustively without hardware.

## Data flow for one selection

1. The camera thread keeps **one** fresh frame; the worker extracts normalised iris
   movement and compact pose, scale and eyelid features from it. The frame itself
   is never forwarded.
2. The ridge model maps features to a screen position, and a short filter smooths it.
   Only a gaze *sample* (x, y, validity, blink, uncertainty and a timestamp) leaves the
   worker.
3. The helper scans the active window's accessibility tree and sends bounded target
   snapshots (identity, window, revision, bounds, label, role, action).
4. When you press the trigger, `eyecursor-ctl begin` reaches the Qt app through the
   socket. The engine picks the nearest control within reach, applies the
   acquisition time (180 ms) and hysteresis (120 ms), and the helper paints the outline.
5. On release, the engine produces at most one *intent* for the session. The dispatcher
   forwards it only if actions are enabled, and the helper re-checks that the window
   and target are unchanged and that the intent is no more than 150 ms old before
   invoking the AT-SPI action.

## Local IPC

The Qt app serves a private Unix socket at `$XDG_RUNTIME_DIR/eyecursor/control.sock`
(a per-user fallback directory when the runtime directory is unavailable). The
protocol is documented in `bridge.py`:

- newline-delimited JSON, versioned (`PROTOCOL = 1`), with each message at most 256 KiB;
- same-user peer check (`SO_PEERCRED`), at most 8 clients, a command **allow-list**;
- every command is acknowledged, so `eyecursor-ctl` can exit non-zero on failure;
- idle and half-sent-line timeouts (2 s), bounded queues, and stale messages replaced
  by newer ones; a hostile or broken client is dropped and the server keeps serving.

See the [security model](security.md) for the threat analysis.

## Design decisions

These were ratified during the design pass and are starting parameters to evaluate
with real users.

- **Reading is sovereign.** Gaze proposes; a key release authorises. The pointer
  stays under your physical control, and the system does not infer actions from
  staring, blinking, stress estimates or generated clicks. Unknown surfaces use the
  physical pointer.
- **One selected target, up to three alternatives** are previewed, to limit attention
  and candidate count.
- **180 ms acquisition, 120 ms neighbour hysteresis, 150 ms maximum sample age.** Steadiness
  comes from target hysteresis rather than stacked long filters.
- **Measured validation error widens the reach** (minimum 48 px, up to 160 logical pixels),
  rather than any inferred physiology.
- **Page scrolling is explicit and capped** at one page per 350 ms, and a scrolling
  gesture can never also activate.
- **A native overlay that cannot take input.** It has an empty input region and requests
  no keyboard focus, so it never intercepts a click or key.
- **Accessibility uses readable text and paired outlines;** visual expression avoids recurring
  sweeps, with an optional short fade that honours reduced motion.
- **One intent per attempt.** A failed or uncertain attempt is consumed too: nothing is retried.
- **Numeric calibration profiles, never pickles.** Profiles carry numbers only and are
  validated on load, so a malformed file cannot execute code.
- **Pinned adapter.** EyeGestures' SDK layouts differ between major versions, so the
  adapter validates the pinned versions and feature shape explicitly; it also applies the
  colour conversion once and avoids the SDK's 20-frame cursor average.
- **Absent on purpose:** heart-rate modifiers, automatic blink or dwell activation, continuous
  pointer steering and synthetic-click learning.
- **Why two Pythons.** The GTK4 Layer Shell and AT-SPI bindings come from the
  distribution; the vision stack comes from the locked environment. Separating them
  avoids mixing native libraries.

## Prior art

The gaze-plus-deliberate-confirmation direction follows research on
[MAGIC pointing](https://latin.ime.usp.br/publications/manual-and-gaze-input-cascaded-magic-pointing/).
The specific comfort benefits of Sonar still require testing. Discovery uses
[AT-SPI component geometry](https://gnome.pages.gitlab.gnome.org/at-spi2-core/libatspi/iface.Component.html)
and [action invocation](https://gnome.pages.gitlab.gnome.org/at-spi2-core/libatspi/method.Action.do_action.html);
the overlay uses [GTK4 Layer Shell](https://wmww.github.io/gtk4-layer-shell/gtk4-layer-shell-GTK4-Layer-Shell.html);
motion follows [reduced-motion guidance](https://www.w3.org/WAI/WCAG22/Understanding/animation-from-interactions.html).
