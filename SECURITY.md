# Security Policy

Eyecursor Sonar reads a webcam and can activate controls on your desktop, so
security and privacy reports are taken seriously.

## Supported versions

Only the latest minor release line receives security fixes.

| Version | Supported |
| ------- | --------- |
| 0.3.x   | Yes       |
| < 0.3   | No        |

Please reproduce the problem on the latest 0.3.x release (or `main`) before
reporting it.

## Reporting a vulnerability

**Do not open a public issue, discussion or pull request for a vulnerability.**

Use GitHub private vulnerability reporting:
<https://github.com/hyle4/eyecursor/security/advisories/new>

Please include:

- the affected version (`uv run python -c "import eyecursor; print(eyecursor.__version__)"`) and how you installed it;
- your distribution, Hyprland version and Python version;
- steps or a proof of concept that reproduces the problem;
- the impact as you understand it.

Never attach camera images, video, or calibration profiles. Describe the data
instead; a synthetic reproduction is always preferred.

### What to expect

| Step                        | Target                       |
| --------------------------- | ---------------------------- |
| Acknowledgement of report   | within 7 days                |
| Triage and severity verdict | within 14 days               |
| Fix or mitigation plan      | shared during triage         |

Eyecursor Sonar is maintained by one person on a best-effort basis; these are
targets, not guarantees. If you hear nothing after 7 days, please add a comment
to your advisory.

### Coordinated disclosure

We follow coordinated disclosure. We ask that you keep the report private until
a fixed release is available, or 90 days after the report, whichever comes
first; we will agree an earlier or later date with you if circumstances require
it. Fixes are published as a GitHub Security Advisory, with a CVE requested for
confirmed vulnerabilities, a CHANGELOG entry under **Security**, and credit to
the reporter unless you prefer to stay anonymous.

### No bug bounty

There is no bug bounty programme. Reports are appreciated and credited, but not
paid.

## Scope

In scope:

- **Local IPC socket** (`$XDG_RUNTIME_DIR/eyecursor/control.sock`): a
  same-user process being able to crash, hang, impersonate or take over the
  control channel, permission or path-handling mistakes, unbounded input,
  protocol version confusion.
- **Installers and desktop integration** (`scripts/install.sh`,
  `scripts/integrate_desktop.py`, `scripts/install_launcher.py`): unsafe edits
  to `~/.config/hypr`, systemd user units, launcher entries and backups;
  injection through unescaped values; partial or irreversible changes.
- **Camera and privacy guarantees**: any path by which camera frames, gaze
  coordinates, face data or target names are written to disk, logged, sent over
  the network, or shown on screen, contrary to the documented behaviour that
  frames stay in memory in the tracking process.
- **Calibration profiles and settings**: profiles are semi-biometric data
  (they encode how your eyes map to your screen). Issues that expose them
  through weak file permissions, predictable paths, or unintended retention are
  in scope.
- **Unintended actions**: any way for gaze alone, or reading, to move the
  pointer or activate a control without a deliberate key or switch release.
- Supply-chain issues in this repository's build and release process.

Out of scope:

- Vulnerabilities in third-party dependencies that are not exploitable through
  Eyecursor Sonar (report those upstream; see
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
- Attacks that require an attacker who already runs arbitrary code as your user
  with full desktop access, beyond what the items above describe.
- Inaccurate gaze estimation or missed targets (use the bug tracker).
- Denial of service by physically covering the camera.

## Known dependency advisories

- **PYSEC-2026-1805 / CVE-2026-0994 (protobuf `ParseDict` recursion).** The fix
  is in protobuf 5.29.6 and later, but MediaPipe 0.10.21 requires protobuf
  below 5. Eyecursor Sonar never passes untrusted JSON to protobuf; MediaPipe
  only loads the model files bundled in its own wheel. The CI dependency audit
  ignores this one advisory and nothing else. The ignore will be removed when
  the MediaPipe pin can move, which is tracked with the move away from
  EyeGestures' legacy Face Mesh dependency.
