# Accessibility

Eyecursor Sonar is itself an accessibility tool, so its own interface has to meet a
high bar. This page states what it aims for, what it does today and what is known to
be missing. It is a statement of intent and current status, not a certification.

## Conformance intent

The settings, calibration and playground windows aim to follow
[WCAG 2.2](https://www.w3.org/TR/WCAG22/) level AA wherever it applies to a desktop
application, using standard Qt controls so the toolkit's accessibility support
(AT-SPI on Linux) comes with them. No formal audit has been done, and the project
makes no claim of conformance. Accessibility problems are treated as bugs; see
[reporting](#reporting-accessibility-problems).

## No precise gaze or fine motor control needed

- **Gaze is approximate by design.** The target is chosen from a *neighbourhood*, and
  ++tab++ / ++shift+tab++ move between neighbours without any more precise looking.
- **One key.** The whole gesture is hold, optionally Tab or arrow keys, and release.
  There are no timed double actions, and nothing happens from staring or blinking.
- **Switch access.** Anything that can run `eyecursor-ctl begin` on press and
  `eyecursor-ctl end` on release can operate it; see [switch input](guide/using-sonar.md#switch-input).
  Every other gesture command (`next`, `previous`, `up`, `down`, `cancel`, `pause`)
  is also available as a command.
- **Fixed, forgiving timing.** Settling time, switching stability and sample age are
  adjustable in the settings, and a missed gesture is cancelled safely rather than
  producing an unintended action.
- **The physical pointer is never disabled** and is never moved by reading.

## Keyboard operation of the application

- The settings, calibration and playground windows use standard Qt controls and standard
  Tab-key navigation, and calibration can be paused and exited from the keyboard. A complete
  keyboard-only audit of every window is still pending.
- Controls have accessible names (for example *Selection status*, *Selection settling
  time*, *Appearance*, *Camera device index*) and the status text updates only when its
  content changes, to avoid noisy announcements.
- Keyboard focus is shown with a visible 2 px outline on buttons, sliders, check boxes
  and spin boxes.
- The overlay is click-through and takes no keyboard focus, so it never traps or steals input.

## Visual design

- **Reduced motion** (*Reduce visual transitions*) is **on by default**. There are no
  recurring sweeps or flashing.
- **High contrast** (*Stronger target outlines*) uses a high-contrast text colour with a
  paired dark outline; outlines are paired in all modes so they remain visible on
  light and dark pages.
- Target state is also conveyed in text (the caption says "Release to activate",
  "Settling on target", "Use mouse here"), not by colour alone.
- Light, dark and system themes for the settings window, with readable text sizes
  and a resizable window.

## Screen readers

The settings window is built from standard Qt widgets with accessible names and
descriptions, and the preview overlay exposes its text label to the accessibility tree.
This has been checked structurally; **it has not yet been evaluated with a screen reader on a live desktop.**
Sonar works with sighted gaze interaction; it is not a screen-reader replacement, and its
preview is a visual overlay.

## Known gaps

- No formal WCAG audit or assistive-technology user testing yet, including screen readers.
- Live behaviour with fractional scaling and high-DPI displays needs evaluation.
- Chromium is the supported target for activation; other applications and unsupported or
  ambiguous controls fall back to the physical pointer.
- Calibration requires looking at on-screen markers and is not suitable for every user.
  Anyone who cannot calibrate may use the keyboard-only parts of the app but not gaze selection.
- Webcam-based gaze is approximate and sensitive to lighting, glasses and head position.
- Long-session comfort is untested with real users; see [Evaluation](evaluation.md).

## Reporting accessibility problems

Open an [issue](https://github.com/hyle4/eyecursor/issues) or start a
[discussion](https://github.com/hyle4/eyecursor/discussions) and describe the assistive
technology you use and what failed. Please do not attach camera images or calibration
profiles. Accessibility regressions are reviewed as part of every pull request that
changes the UI; see [Development](development.md).
