# Security model

This page explains what Sonar protects, from whom, and how. To **report** a
vulnerability, use GitHub private vulnerability reporting as described in the
[security policy](https://github.com/hyle4/eyecursor/blob/main/SECURITY.md); do not
open a public issue.

## Assets and goals

1. **No unintended actions.** Gaze alone, or reading, must never move the pointer or
   activate a control. Only a deliberate key or switch release confirms, and then at most once.
2. **Camera and gaze privacy.** Frames stay in memory in the tracking worker; nothing
   is sent over the network. See [Privacy](privacy.md).
3. **Availability of control.** A misbehaving local client must not permanently disable
   control or hang the app.
4. **Integrity of your desktop configuration.** The installer must not corrupt your
   Hyprland or systemd setup.

## Trust boundary

The boundary is **your user account on your machine**. Sonar assumes the operating system,
the compositor, the kernel and your account are not compromised. It deliberately
**does not** try to defend against an attacker who already runs arbitrary code as your
user with full desktop access: such an attacker could already read your camera, press
keys and read your files. Inside that boundary, Sonar hardens what it exposes.

| Out of scope | Reason |
| --- | --- |
| Code running as your user with full desktop access | It already controls your session. |
| Vulnerabilities in dependencies not exploitable through Sonar | Report them upstream. |
| Poor gaze accuracy or missed targets | A bug, not a vulnerability. |
| Covering the camera | A physical denial of service. |

## Control socket hardening

The control socket (`$XDG_RUNTIME_DIR/eyecursor/control.sock`) is the only way to drive Sonar
besides its own windows.

- **Private location.** Created in a directory that must be owned by you with mode 0700, and
  the socket itself is mode 0600. A stale socket is removed only if nothing answers on it;
  an existing path that is not a socket is refused.
- **Same-user peer check.** Each connection's credentials (`SO_PEERCRED`) must match your
  user id; others are closed immediately. At most 8 clients connect at once.
- **Versioned and bounded.** Messages are single JSON lines, each at most 256 KiB and carrying
  a protocol version; other versions are rejected. Deeply nested or malformed input cannot
  crash the server.
- **Command allow-list.** Only the commands shown by `eyecursor-ctl --help` are accepted.
- **Acknowledgements.** Each command is acknowledged or rejected with a reason, so a failed
  command is visible to the caller.
- **Isolated failures.** A hostile, idle (2 s) or half-sent connection loses only itself.
  Queue overflow drops messages instead of stopping the server.
- **Fair sharing.** A command client gets one command per connection, which is acknowledged and
  closed. When every client slot is taken the oldest command connection is evicted, and queued
  switch commands hold only a bounded share of the incoming queue (with a per-command quota), so
  they cannot starve the desktop helper's messages.
- **Short socket paths** are enforced so the address cannot be truncated or confused.

**Residual risk.** A process running as your user can always interfere with your own
session, so the socket guarantees that such a process cannot *crash* Sonar or make it act
without your release. It does not guarantee availability against one: a tight loop of
connections, a client that keeps every command name busy, or one that claims the helper
role first can make switch commands fail with a "Busy" or "unavailable" error until it
stops. Sonar recovers as soon as it does.

The desktop helper and the tracking worker also validate the shape of every message they
receive and drop malformed ones without losing the rest of the stream.

## Action boundary

Before invoking an AT-SPI action the helper checks that actions are enabled, that the
confirmation is fresh (at most 150 ms old), that the gesture was not cancelled, that the active
window is still the one that was previewed and, when known, that the physical pointer has not moved.
A session can attempt an action only once; a failed attempt is consumed. These checks
make a stale or replayed confirmation harmless.

## Calibration and settings files

Profiles are numbers-only JSON in a private directory, written atomically, size-limited on
load and fully validated; Sonar does not load pickled models. Settings are validated against
ranges and types and written atomically with mode 0600; a settings directory that Sonar
creates is private (0700).

## Installers and changes to your configuration

`scripts/install.sh` and `scripts/integrate_desktop.py` change files in your home directory,
so they are conservative and reversible:

- They edit **only** Omarchy's Lua layout; otherwise they change nothing and print manual instructions.
- They refuse shortcut collisions rather than replacing a binding.
- They back up `bindings.lua` before editing it, validate the result with Hyprland, and
  roll back on failure.
- Values written into the Lua file and into the systemd unit are escaped (shell quoting,
  JSON string escaping, systemd specifier and `$` escaping) and the trigger key must be a
  plain keysym.
- The bindings and unit call the checkout's own `eyecursor-ctl` and `scripts/run.sh`.
- The uninstaller removes exactly what the installer added and works without a live compositor.
- The systemd unit is not enabled automatically.

Files touched (under your XDG directories): `hypr/bindings.lua` and `hypr/eyecursor.lua`,
`systemd/user/eyecursor.service`, `applications/eyecursor-sonar.desktop` (in the data directory),
and Sonar's own config, state and cache directories.

## Supply chain

Dependencies are pinned in a committed `uv.lock`, and the tracker adapter pins MediaPipe and
EyeGestures to exactly tested versions. The repository runs code scanning (CodeQL), dependency
review and OpenSSF Scorecard; see [Development](development.md). Third-party licenses are listed in
[THIRD_PARTY_NOTICES](https://github.com/hyle4/eyecursor/blob/main/THIRD_PARTY_NOTICES.md).

## Known limitations

- Any process running as your user can still connect to the socket and send valid commands (such
  as `quit` or `pause`), fill the command share by flooding every command name, or occupy the
  helper slot by connecting first. Unix permissions cannot separate processes of one user; the
  bridge guarantees that it keeps serving and that the helper is never starved of queue space.
  A gesture still needs fresh tracking and a ready target before anything is activated.
- Any program you run can read the files you can read, including your calibration profile.
- Sonar has not had an independent security audit.
