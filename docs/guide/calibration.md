# Calibration

Calibration teaches Sonar how your eyes map to your screen. It is brief, uses
only comfortable locations, and is validated against independent points before it
is trusted.

## Run it

Press **Start Sonar** in the settings window (or `eyecursor-ctl start`). Sonar
first checks the camera, then starts calibration. To redo it later, press
**Calibrate** or run `eyecursor-ctl calibrate`.

!!! tip "Setting up"
    Sit at your normal working distance with your face evenly lit and the camera
    unobstructed. Avoid a bright window behind you. Calibrate in the posture you
    will actually use.

## What happens

1. **Camera check.** Sonar reads text-only camera health: whether an image
   arrives, how dark it is, and whether a face is visible. **Your face is never
   displayed.** Calibration starts only after the tracker sees usable open-eye
   data, so a missing face never consumes a marker's time.
2. **Nine training markers.** Look comfortably at each marker: the centre, then a
   3 x 3 grid around the edge of the screen. Sonar waits 0.6 seconds after each
   marker appears, so your eyes and the camera have settled, then collects 20 valid
   frames. Frames that disagree with the rest are discarded and the remainder are
   averaged in groups of five, so webcam jitter does not pull the result toward the
   centre of the screen. The model uses only iris and eyelid measurements.

   It maps where your eyes point *within your head* to the screen, so your head
   must stay where it was when calibration began. The first frames set that
   position; if your head later moves more than about 2% of the camera image (or
   5% nearer or farther), frames are not used and the overlay says which way to
   move back, for example "Move your head a little up". Resting your chin or
   elbows makes this easy.
3. **Four validation markers.** Four *independent* locations between the grid
   markers, one near each edge, measure how well the fitted model predicts where
   you look, through the same smoothing that Sonar applies during use.
4. **Verdict.** Sonar looks for controls at most **160 logical pixels** from your
   gaze. If the 95th-percentile validation error is within that, calibration is
   accurate. Up to **240 px** it is accepted with *reduced accuracy*: a desktop
   notification says so, previews sometimes land on a neighbouring control, and
   Tab moves to the right one (nothing is activated until you release the key).
   Above 240 px, or with too few valid samples, calibration is rejected and the
   model is discarded. The measured error is kept as the tracking *uncertainty*,
   which widens the minimum target reach (never below 48 px).

Blink normally. Press **Space** to pause calibration and Space again to resume;
**Escape** exits. Calibration takes about 20 seconds at 30 fps and about 35
seconds on a camera that runs at 10 fps. While tracking, Sonar asks the camera to
keep a constant frame rate instead of slowing down to brighten a dim room (V4L2
"exposure, dynamic framerate"), and restores the camera's own setting afterwards.
A marker that collects nothing for 15 seconds times out and
reports an error; a timeout never declares success. **Retry camera check** (the Start Sonar button label after a camera problem)
reopens capture before another attempt.

## Saved profiles

A successful calibration is saved so you do not repeat it every launch:

| Property | Value |
| --- | --- |
| Location | `$XDG_STATE_HOME/eyecursor/profiles` (default `~/.local/state/eyecursor/profiles`) |
| Permissions | Directory mode 0700, files mode 0600; an older, more open directory is tightened |
| Contents | Numbers only: model coefficients, normalisation values, head reference values, quality figures and the identity below. No images. |
| Identity | Stable `/dev/v4l` camera device, camera index, capture resolution, display geometry and scale, and the tracker and MediaPipe version |
| Lifetime | 7 days; expired profiles are never loaded and are deleted when tracking next starts |
| Invalid profiles | Corrupt, future-dated, mismatched or wrongly-versioned profiles are set aside as `.invalid` files instead of being retried on every start |

A reused profile is revalidated: the sequence resumes at the four validation
markers, and a profile that no longer fits you or your setup is quarantined and
you are asked to calibrate again. If a profile cannot be saved, calibration still
works for the session and the app tells you to expect to calibrate again next time.

Profiles are [semi-biometric data](../privacy.md#calibration-profiles-are-semi-biometric).
Delete them when you stop using Sonar or move to another person's account.

## Tips for better accuracy

- Raise the monitor or camera so the camera sees both eyes without glasses glare.
- Add front light on your face rather than behind you.
- Recalibrate after moving the monitor, changing resolution or scale, or
  switching cameras. A changed display or camera produces a new identity, so
  the old profile is simply not used.
- If accuracy is marginal, widen **Minimum target reach** in the settings and
  rely on ++tab++ to choose neighbours; Sonar is designed to work with
  approximate gaze.
