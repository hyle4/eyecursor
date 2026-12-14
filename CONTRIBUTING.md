# Contributing to Eyecursor Sonar

Thank you for helping. Eyecursor Sonar is an accessibility tool: a webcam
estimates approximate gaze, holding a key previews the nearest control, and
releasing the key confirms one action. Reading never moves the pointer, and
camera frames never leave memory. Every contribution must preserve those
guarantees.

By participating you agree to the [Code of Conduct](CODE_OF_CONDUCT.md). Ask
questions in [Discussions](https://github.com/hyle4/eyecursor/discussions); see
[SUPPORT.md](SUPPORT.md). Report vulnerabilities privately as described in
[SECURITY.md](SECURITY.md).

## Development setup

Requirements: Linux (Omarchy/Hyprland on Wayland is the supported target),
[uv](https://docs.astral.sh/uv/) and git. uv installs Python 3.12 for you.

```sh
git clone https://github.com/hyle4/eyecursor.git
cd eyecursor
uv sync                      # creates .venv with Python 3.12 and the dev group
uv run pre-commit install    # install the git hooks
uv run eyecursor --demo      # local playground: no camera, no desktop changes
```

## Quality gates

Run these before opening a pull request:

```sh
QT_QPA_PLATFORM=offscreen uv run pytest   # tests
uv run ruff check                         # lint
uv run ruff format                        # format (use --check to only verify)
uv run mypy                               # strict type check of src/eyecursor
bash scripts/validate.sh                  # the full gate, same as CI
```

`scripts/validate.sh` runs the tests, lint, format check, type check, a
byte-compile, a headless smoke run of the playground and shellcheck. A pull
request is ready when it passes.

Style is enforced by ruff (single quotes kept) and mypy `--strict`. Keep
changes small and focused, add type annotations, and avoid drive-by refactors.

Each source file carries an SPDX copyright and license header (GPL-3.0-or-later)
and the repository follows the [REUSE](https://reuse.software/) specification.
Check with `uvx reuse lint`; new files without a header must be covered by `REUSE.toml`.

## Test policy

- Tests **never** use the real camera or a real desktop session, and CI has no
  camera. Use fakes and the offscreen Qt platform.
- Behaviour changes need a test. Bug fixes need a regression test that fails
  without the fix.
- Markers (declared in `pyproject.toml`, `--strict-markers` is on):
  - `gui`: needs a Qt platform plugin (offscreen is enough);
  - `vision`: loads the real MediaPipe / EyeGestures models;
  - `hardware`: needs a camera or a live desktop session; never run in CI.
- Deselect slow groups locally with e.g. `uv run pytest -m "not vision"`.
- Never commit camera images, recordings or calibration profiles, not even as
  fixtures. Generate synthetic frames instead.

## Commits and sign-off

Commits follow [Conventional Commits](https://www.conventionalcommits.org/):
`type(scope): summary`, for example `fix(ipc): drop clients that send oversized
lines`. Common types are `feat`, `fix`, `refactor`, `perf`, `test`, `docs`,
`build`, `ci`, `chore`. Mark breaking changes with `!` and a `BREAKING CHANGE:`
footer. Explain *why* in the body.

### Developer Certificate of Origin (DCO)

Every commit must carry a `Signed-off-by` line certifying the
[Developer Certificate of Origin](https://developercertificate.org/): you wrote
the change or have the right to submit it under the project's license
(GPL-3.0-or-later). Sign off with `-s`:

```sh
git commit -s -m "fix(ipc): drop clients that send oversized lines"
```

This appends `Signed-off-by: Your Name <your-email>` using your git
`user.name` and `user.email`. To fix a commit you already made, use
`git commit --amend -s --no-edit`, or for several commits
`git rebase --signoff main`, and force-push your branch. Use an address that
you are comfortable having in the public history, such as the GitHub
`users.noreply.github.com` address.

## Pull requests

1. Open an issue or discussion first for anything larger than a small fix, so
   the approach can be agreed.
2. Branch from `main`; keep one logical change per pull request.
3. Fill in the pull request template: tests, `scripts/validate.sh`,
   [CHANGELOG](CHANGELOG.md) entry under **Unreleased**, docs, DCO sign-off and
   the accessibility and privacy impact.
4. CI must pass. The maintainer reviews, may ask for changes, and merges. Reviews aim to be timely, but this is a one-person project;
   please be patient.

### Accessibility and privacy review

Changes to the UI, overlay, calibration, the camera path, IPC, settings, or the
installers get extra scrutiny. State in the pull request:

- **Accessibility**: keyboard-only operation and switch use, visible focus,
  accessible names and descriptions, high-contrast and reduced-motion
  behaviour, no flashing, no information conveyed by colour alone, and no new
  need for fine motor control or precise gaze.
- **Privacy**: what data is read, kept in memory, written to disk, or sent
  anywhere. Camera frames stay in memory in the tracking process, are never
  logged, saved or uploaded, and no data is sent over the network. Gaze
  coordinates and target names are not stored in reports. Calibration profiles
  are semi-biometric: keep them in the private state directory with
  restrictive permissions.
- **Safety**: reading must not move the pointer or click. Confirmation stays a
  deliberate key or switch release, and stale tracking, pointer movement,
  window changes or lost connections must cancel pending actions.

## Versioning and deprecation

Releases use [Semantic Versioning](https://semver.org/). While the major
version is 0, a minor release (0.x.0) may contain breaking changes, which are
always listed in the changelog; patch releases (0.x.y) only fix bugs.

Public interfaces and their compatibility rules:

- **IPC protocol**: `PROTOCOL` in `src/eyecursor/bridge.py` is the wire
  version, carried in every message. Messages with another version are
  rejected. Increase it for any incompatible change to message shapes or
  semantics, document the change under **Changed** in the changelog, and keep
  `eyecursor-ctl`, the app and the desktop helper in step. Compatible,
  additive changes do not bump it.
- **Settings**: settings are validated on load and written atomically.
  Never change the meaning of an existing key silently. Add a migration that
  reads the old form, drops retired keys with a visible warning, and keep
  loading older files. Add a test with the old file.
- **Calibration profiles**: profiles are keyed to camera device, resolution,
  display and MediaPipe version; mismatched or corrupt profiles are
  quarantined rather than reused.
- **Command line**: `eyecursor` and `eyecursor-ctl` options and exit codes are
  public. Deprecate an option for at least one minor release, with a warning
  and a changelog note, before removing it.
- Everything not listed here (internal modules, import paths) is private and
  may change in any release.

## Release process

Releases are made by the maintainer.

1. Make sure `main` is green and `bash scripts/validate.sh` passes.
2. Move the **Unreleased** changelog entries under a new `## [X.Y.Z] - date`
   heading, update the compare links at the bottom, bump `version` in
   `pyproject.toml` (and `CITATION.cff`: `version` and `date-released`), run
   `uv lock`, and commit with `chore(release): X.Y.Z`.
3. Create a signed, annotated tag and push it:
   `git tag -s vX.Y.Z -m "Eyecursor Sonar X.Y.Z" && git push origin vX.Y.Z`.
4. The tag triggers the release workflow, which builds the sdist and wheel from
   the tag, attests their build provenance, and publishes a GitHub Release with
   the artifacts and the changelog section.
5. Verify the release assets and attestations, then announce it in Discussions.

## Licensing

Eyecursor Sonar is licensed under **GPL-3.0-or-later**, which is required by
its GPLv3 dependency EyeGestures. Contributions are licensed the same way. Do
not add code or dependencies whose license is incompatible with the GPLv3, and
update [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) when runtime
dependencies change.
