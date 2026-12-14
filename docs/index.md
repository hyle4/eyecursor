# Eyecursor Sonar

**Gaze proposes a nearby control. Holding a key reveals a stable target. Releasing the key confirms exactly one action.**

Eyecursor Sonar is an assistive interaction layer for Linux Wayland desktops. A
webcam estimates *approximate* gaze, which is accurate enough to suggest a
nearby control but not accurate enough to steer a pointer. The deliberate
confirmation, a key or switch release, supplies the precision that gaze alone
cannot.

!!! warning "Beta software"
    Version 0.3.0 is a beta. Automated checks are extensive, but comfort,
    accuracy and long-session use still need human evaluation. See
    [Evaluation](evaluation.md) for the release gates and the protocol.

## What it is

- A quiet gaze-assisted *selection* tool: hold a trigger key (F8 by default, or
  a switch), look near a control, see an outline preview, release to activate.
- A local-first application. Camera frames stay in memory in a worker process,
  and nothing is sent over the network.
- Built for reading and browsing first: Chromium controls are discovered through
  the desktop accessibility tree (AT-SPI).

## What it is not

- **Not a gaze pointer.** Reading never moves the pointer, never clicks and never
  scrolls automatically. Your physical mouse always keeps working.
- **Not dwell clicking.** Staring, blinking and stress estimates never trigger
  an action.
- **Not a certified assistive device**, a medical device, or a replacement for a
  dedicated eye tracker where you need one.
- **Not cross-platform.** It targets Linux with Wayland and Hyprland
  ([Omarchy](https://omarchy.org/)'s Lua configuration) and Python 3.12.

## How a selection works

```mermaid
sequenceDiagram
    actor You
    participant Key as Trigger key or switch
    participant Sonar as Eyecursor Sonar
    participant App as Browser control
    You->>Key: Hold
    Sonar->>You: Outline previews the nearest control
    opt Choose differently
        You->>Key: Tab / Shift+Tab (neighbours), Up / Down (page scroll)
    end
    alt Release
        You->>Key: Release
        Sonar->>App: Exactly one action
    else Cancel
        You->>Key: Escape
        Sonar->>You: Preview dismissed, nothing happens
    end
```

## Where to go next

| I want to... | Read |
| --- | --- |
| Try it without a camera | [Playground](getting-started/playground.md) |
| Install it on my desktop | [Installation](getting-started/installation.md) |
| Learn the controls | [Using Sonar](guide/using-sonar.md) |
| Calibrate | [Calibration](guide/calibration.md) |
| Change the key, or set it up on a non-Omarchy system | [Desktop integration](guide/desktop-integration.md) |
| Fix a problem | [Troubleshooting](guide/troubleshooting.md) |
| Know what data it touches | [Privacy](privacy.md) |
| Understand how accessible it is | [Accessibility](accessibility.md) |
| Review the security design | [Security model](security.md) |
| Evaluate it with real tasks | [Evaluation](evaluation.md) |
| Understand the design | [Architecture](architecture.md) |
| Contribute | [Development](development.md) |

## Project links

- Source and issues: <https://github.com/hyle4/eyecursor>
- Report a vulnerability privately: see the [security policy](https://github.com/hyle4/eyecursor/blob/main/SECURITY.md)
- License: GPL-3.0-or-later
