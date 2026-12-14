# Installation

Eyecursor Sonar runs from a source checkout. The installer creates a locked
[uv](https://docs.astral.sh/uv/) environment and, optionally, integrates with
your desktop. Installation and autostart are separate steps: nothing starts
automatically unless you enable it.

## Requirements

| Requirement | Notes |
| --- | --- |
| Linux with Wayland | Hyprland is the supported compositor. |
| Omarchy's Hyprland Lua configuration | The desktop installer edits bindings only in this layout. Other layouts get [manual instructions](../guide/desktop-integration.md#other-setups-manual-binding). |
| Python 3.12 | uv installs it for you. MediaPipe 0.10.21 and EyeGestures 3.2.4 are pinned; Python 3.13 and later are blocked upstream. |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | Used for the locked environment. |
| A webcam | Not needed for the [playground](playground.md). |
| System GTK4 Layer Shell, GTK4, PyGObject, Cairo and AT-SPI | Used by the desktop helper, which runs with the *system* Python. Package names vary by distribution. |
| Chromium | The supported target for live actions. |

!!! note "System packages"
    The desktop helper needs the distribution's own `python3` with GTK 4,
    `gtk4-layer-shell`, PyGObject, pycairo and AT-SPI. On Arch-based systems
    these are typically `gtk4`, `gtk4-layer-shell`, `python-gobject`,
    `python-cairo` and `at-spi2-core`. Check the setup after installing with the
    [doctor](#check-the-system-libraries). To use a different interpreter, set
    `EYECURSOR_SYSTEM_PYTHON` to its path.

## Install

```sh
git clone https://github.com/hyle4/eyecursor.git
cd eyecursor
./scripts/install.sh --start
```

`install.sh` does the following, in order:

1. `uv sync --frozen` creates `.venv` from the committed `uv.lock`. With
   `--offline` it uses only uv's local cache and never touches the network.
2. Stages the desktop integration files in `$XDG_CACHE_HOME/eyecursor/desktop-integration`.
3. Installs the Hyprland bindings and an optional systemd user unit, with a
   backup, conflict check and rollback. See
   [Desktop integration](../guide/desktop-integration.md) for exactly what changes.
4. Installs the **Eyecursor Sonar** launcher entry. With `--start` it also starts the app.

| Option | Effect |
| --- | --- |
| `--offline` | Use only uv's local cache; fail instead of using the network. |
| `--start` | Start the app after installing. Requires desktop installation. |
| `--workspace-only` | Stage the files but change nothing in your home directory (no bindings, unit or launcher). |
| `--uninstall` | Remove bindings, user unit, launcher entry and old backups. Cannot be combined with `--start` or `--offline`. |

If you only want the environment and the playground, you can run
`uv sync` and skip the installer entirely.

## Start the app

Open the launcher with ++super+space++ and search for **Eyecursor Sonar**. The
launcher entry runs this checkout directly, and restarts an instance that was
previously opened through the launcher, so edits to the source load the next time
you launch it. Its context menu also offers the reading playground.

You can also start it from a terminal:

```sh
./scripts/run.sh
```

Then press **Start Sonar** in the settings window to check the camera and
[calibrate](../guide/calibration.md). Confirmed actions stay disabled until
calibration succeeds and browser targets are verified, so a first trial is
preview-only.

## Check the system libraries

```sh
PYTHONPATH=src /usr/bin/python3 -m eyecursor.desktop_helper --doctor
```

The report lists the Python version and whether Atspi, Gtk, Gtk4LayerShell and
Cairo are available, and whether the compositor answers. It exits with status
0 only when the compositor answers.

## Upgrade

```sh
git pull
./scripts/install.sh
```

Settings are kept. If you used a v0.2 checkout, your `config/settings.json` is
read until you save a setting for the first time; after that the settings live in
`$XDG_CONFIG_HOME/eyecursor/settings.json`.

## Uninstall

```sh
./scripts/install.sh --uninstall
```

This works without a running compositor. It restores your `bindings.lua`
(keeping a backup), removes the managed bindings module, disables and removes the
user unit and the launcher entry. It does not delete your settings or your
calibration profiles; see [Privacy](../privacy.md#deleting-your-data) to remove those.
