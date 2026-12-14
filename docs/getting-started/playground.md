# Playground

The playground is a local reading room that lets you learn the interaction with
no camera and no desktop changes. It acts only on its own buttons and cannot
affect any other application.

```sh
uv sync                    # once: create the environment
./scripts/run.sh --demo    # or: uv run eyecursor --demo
```

(`scripts/run.sh` expects the environment created by `uv sync` or by
`scripts/install.sh`.)

## How to use it

The playground simulates gaze with your **mouse position**, and the trigger with
the **Space** bar.

1. Move the mouse *near* one of the buttons. It does not need to be on top of it:
   the point of the exercise is that gaze is approximate.
2. **Hold Space.** After a short settling time the nearest button gets an outline
   and the caption says it is ready.
3. Optionally press **Tab** or **Shift+Tab** (still holding Space) to choose a
   neighbouring button.
4. **Release Space** to activate the outlined button once. Press **Escape** instead
   to cancel without activating anything.

Space works even if the desktop's F8 binding is installed, because the
playground handles keys locally.

## What to notice

- Moving the mouse near buttons *without* holding Space changes nothing. Reading
  is quiet.
- The preview only appears while the key is held.
- A release activates at most one button. Holding Space with the mouse far from
  every button shows "Use mouse here" and does nothing on release.

## Other command-line modes

| Command | Purpose |
| --- | --- |
| `eyecursor --demo` | The playground. |
| `eyecursor --demo --headless --smoke` | A one-action integration check used by `scripts/validate.sh`. Needs a Qt platform plugin; CI uses the offscreen one. |
| `eyecursor --benchmark-output FILE` | Write an aggregate session report on exit. See [Evaluation](../evaluation.md). |
| `eyecursor --baseline` | Experimental pointer-steering comparison mode. See [Evaluation](../evaluation.md#baseline-comparison). |
| `eyecursor --enable-actions` | Enable confirmed actions for this run once the runtime readiness gates pass. The saved preference is not changed. |
| `eyecursor --config FILE` / `--socket PATH` | Use another settings file or control socket. |
