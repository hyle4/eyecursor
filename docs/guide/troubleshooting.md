# Troubleshooting

Start with the status line in the settings window; it reports the first thing
that is wrong. Launch errors are written to
`$XDG_STATE_HOME/eyecursor/launch.log` (normally `~/.local/state/eyecursor/launch.log`).

## Check the setup

```sh
PYTHONPATH=src /usr/bin/python3 -m eyecursor.desktop_helper --doctor   # system libraries and compositor
.venv/bin/eyecursor-ctl --help                                         # control commands
bash scripts/validate.sh                                               # the full local test gate
```

## The key does nothing

- `eyecursor-ctl begin` prints **"Eyecursor unavailable"** and exits non-zero:
  the app is not running. Start it from the launcher or with `./scripts/run.sh`.
- It prints **"Eyecursor rejected 'begin'"** with a reason: the app received the
  command and refused it. Typical reasons are listed below.
- The caption says **"Calibrate before selecting"** or **"Paused"**: calibrate, or
  resume with ++super+ctrl+f8++.
- Nothing happens at all: check that Hyprland has the bindings
  (`hyprctl binds | grep Sonar`) and that `hyprctl configerrors` is clean. If the
  installer refused your layout, bind the commands yourself; see
  [manual binding](desktop-integration.md#other-setups-manual-binding).
- The installer reported a **shortcut collision**: another binding already uses
  the key. Pick another with `--key`, as described in
  [Use another trigger key](desktop-integration.md#use-another-trigger-key).

## The preview appears but a release does nothing

- **Preview-only.** *Enable confirmed actions* is off, or not yet available.
  Confirmed actions need a successful calibration, verified browser targets and a
  working desktop helper connection.
- **"Use mouse here".** No actionable control is within reach, the target list is
  stale, or the application does not expose controls. Chromium exposes controls
  through AT-SPI; if it exposes none, enabling the browser's accessibility support
  (for example the `--force-renderer-accessibility` switch) may help. Unsupported
  and ambiguous controls always stay with the physical mouse.
- **A cancel reason flashes.** "Target changed", "Window changed", "Physical pointer
  moved" and "Tracking unavailable" all mean a safety check cancelled the gesture
  by design. Hold the key again once things are steady.
- **Scrolling does nothing.** Page scrolling is suspended when an editable field has
  focus or focus cannot be determined, and applies to Chromium and Firefox windows.

## The camera

| Message | Meaning and remedy |
| --- | --- |
| `Camera N unavailable` | The device could not be opened. Check another application is not using it and that `camera_index` is right (0-16). |
| `Camera did not respond` | No first frame within the start timeout. Close other camera users and retry. |
| `Camera opened but stopped delivering frames` | Capture started and then failed. Use the camera check to reopen it. |
| `Camera connected · image too dark for tracking` | Add front light on your face. |
| `Image received · face not detected yet` | Face the camera, centre yourself and check the lens is clear. |
| `Camera connected, but the image stays blank` | See below. |
| `Camera resolution changed; restart calibration` | The camera changed its capture mode while running. Recalibrate. |

### Blank-camera detection

If the picture stays nearly uniformly dark with almost no detail for about two
seconds *and* no face is found, Sonar reports a **blank feed** separately from
low light or a missing face. This is only an observation about the pixels. It does
not identify the cause, which can be a closed privacy shutter or a hardware
camera-off switch, a disabled camera in firmware, a driver or permissions problem,
or a faulty device. Things to try:

1. Check the physical shutter and any camera-off key or switch on your hardware.
2. Check that an unrelated camera application can show an image from the same
   device. If it also shows a black picture, the problem is below Sonar.
3. Confirm no other program holds the device exclusively.
4. Press **Check camera** and then **Retry camera check** to reopen the capture.
5. Unplug and reconnect an external camera, or select it with `camera_index`.

Sonar shows text-only health information and never displays or stores the image.

## Calibration problems

- **"Calibrated with reduced accuracy (N px)"**: the validation error was between
  160 and 240 px. Sonar works, but previews sometimes land on a neighbouring
  control; use Tab. Calibrate again, keeping your head still, for better accuracy.
- **"Calibration was not accurate enough: gaze was off by up to N px"**: the
  validation error exceeded 240 px.
  The message continues with advice based on what was measured during
  calibration: head movement, how often your eyes were lost, image brightness and
  the camera's frame rate. Follow it and calibrate again. Sitting 50 to 70 cm from
  the screen with even light on your face helps most webcams; a camera running at
  15 fps or less usually needs more light to speed up.
- **"Not enough valid validation samples"**: too many frames were rejected
  (blinks, face lost). Retry and keep your face in view.
- **"Calibration paused: marker timed out because your head stayed away from
  where calibration started"**: the overlay asked you to move your head back and
  15 seconds passed. Settle into a position you can hold, then retry.
- **"Calibration paused: marker timed out because no usable frames arrived"**:
  your face or eyes were not found for 15 seconds. Retry when comfortable.
- **"Saved calibration expired / belongs to a different camera or display"**:
  expected after seven days or after a monitor or camera change. Calibrate again.
- **"Saved calibration ... was set aside"**: the profile was invalid and was
  renamed `.invalid`. It is not retried; calibrate again.

## Installation problems

- **uv not found.** Install uv from its [documentation](https://docs.astral.sh/uv/getting-started/installation/).
- **`uv sync --frozen` fails offline.** `--offline` only uses uv's local cache;
  populate it once with network access.
- **Python 3.13 or later.** Not supported: EyeGestures 3.2.4 needs MediaPipe's legacy
  Face Mesh solution, which MediaPipe removed in 0.10.30. Use Python 3.12, which uv
  manages.
- **`--doctor` shows a missing library.** Install the GTK 4, gtk4-layer-shell,
  PyGObject, pycairo and AT-SPI packages for your distribution's system Python,
  or point `EYECURSOR_SYSTEM_PYTHON` at an interpreter that has them.
- **"Eyecursor is already running".** A control socket from a live instance exists.
  Use the launcher to restart it, or `eyecursor-ctl quit`.
- **"Socket path is N bytes; Unix sockets allow 107".** `XDG_RUNTIME_DIR` is too long; use
  a shorter path or `--socket`.
- **Installer says the layout is not Omarchy's.** It printed manual instructions and
  changed nothing. See [Desktop integration](desktop-integration.md).

## Still stuck

Search the [existing issues](https://github.com/hyle4/eyecursor/issues) and ask in
[Discussions](https://github.com/hyle4/eyecursor/discussions); see
[SUPPORT.md](https://github.com/hyle4/eyecursor/blob/main/SUPPORT.md). **Never
attach camera images, video or calibration profiles** to a public issue.
For a security problem use the [private reporting
channel](https://github.com/hyle4/eyecursor/security/advisories/new).
