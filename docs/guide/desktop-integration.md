# Desktop integration

Global keys cannot be read from a Wayland application without special privilege.
Sonar therefore never grabs your keyboard: your compositor runs
`eyecursor-ctl` commands when the trigger is pressed and released.

## Omarchy and Hyprland

The installer supports Omarchy's Lua layout (a `bindings.lua` that uses `o.bind`).
`scripts/install.sh` (or `scripts/integrate_desktop.py --install`) then:

1. Checks `hyprctl -j binds` for conflicts with the trigger key (plain,
   Super+Shift and Super+Ctrl variants). If one exists it **refuses** and changes
   nothing: choose another key.
2. Writes `hypr/eyecursor.lua` next to your Hyprland configuration.
3. Backs up `hypr/bindings.lua` (`bindings.lua.eyecursor-backup-<timestamp>`, the
   newest three are kept) and appends one managed line, `require("hypr.eyecursor") -- Eyecursor managed controls`.
4. Reloads Hyprland and checks `hyprctl configerrors`. On any failure it restores
   the previous files and reloads again.
5. Writes the user unit `systemd/user/eyecursor.service` and runs
   `systemctl --user daemon-reload` (also rolled back on failure).
6. Records the trigger key in the settings file.

All of these paths are under your XDG configuration directory (normally `~/.config`).

### The bindings

| Binding | Command |
| --- | --- |
| Trigger pressed (default ++f8++) | `eyecursor-ctl begin`, then enters the `eyecursor-preview` submap |
| Trigger released | `eyecursor-ctl end`, then leaves the submap |
| ++escape++ (in the submap) | `eyecursor-ctl cancel`, leaves the submap |
| ++tab++ / ++shift+tab++ (in the submap) | `next` / `previous` |
| ++up++ / ++down++ (in the submap, repeating) | `up` / `down` |
| ++super+shift+f8++ | `settings` |
| ++super+ctrl+f8++ | `pause` |

Because the extra keys exist only inside the `eyecursor-preview` submap, they are
not captured at other times. Leaving the submap only resets *our* submap, so
unrelated user submaps are preserved. The bindings call the virtual
environment's own `eyecursor-ctl`, so no `PATH` setup is needed.

## Use another trigger key

```sh
.venv/bin/python scripts/integrate_desktop.py --install --key F7
```

Then restart the app. The key must be a single keysym (letters, digits and
underscore). Without `--key` the key from your settings is used. The same script
can write the files without installing them: run it without `--install` to stage
them in `$XDG_CACHE_HOME/eyecursor/desktop-integration` for review.

## Systemd user service

The installer writes an `eyecursor.service` user unit but does **not** enable
it. Start it for one session:

```sh
systemctl --user start eyecursor.service
```

Enable autostart only after you have evaluated Sonar on your desktop:

```sh
systemctl --user enable eyecursor.service
```

The unit runs `scripts/run.sh` from your checkout, restarts on failure, and is
tied to the graphical session.

## Launcher entry

`scripts/install_launcher.py` installs `eyecursor-sonar.desktop` in
`$XDG_DATA_HOME/applications`, so **Eyecursor Sonar** appears in the Super+Space
launcher, with a **Playground** action. To install only the launcher and start
the app, without touching key bindings:

```sh
.venv/bin/python scripts/install_launcher.py --install --start
```

Without options the script stages the entry under the cache directory.
Launch errors are recorded in `$XDG_STATE_HOME/eyecursor/launch.log`, which
rotates once past 1 MiB (one previous generation is kept).

## Other setups: manual binding

If the installer cannot find Omarchy's Lua layout it prints these instructions
and exits with status 1 without editing anything. You can bind the same
commands in any compositor or shortcut tool that supports key *release* events
and temporary key modes:

| Event | Command |
| --- | --- |
| Trigger pressed | `eyecursor-ctl begin` |
| Trigger released | `eyecursor-ctl end` |
| Escape during preview | `eyecursor-ctl cancel` |
| Tab / Shift+Tab during preview | `eyecursor-ctl next` / `previous` |
| Up / Down during preview | `eyecursor-ctl up` / `down` |
| Settings, pause | `eyecursor-ctl settings` / `pause` |

Use the full path `<checkout>/.venv/bin/eyecursor-ctl`. The staged
`eyecursor.lua` shows how the preview-only keys are scoped to a submap in Hyprland.

!!! warning "Always bind release and Escape"
    Without a release binding the preview never confirms, and without scoped
    Escape and release handling the compositor could stay in a key mode. The
    application also cancels a gesture after losing tracking or its connection,
    but your bindings are the guarantee that input scope is left.

The overlay and target discovery also need Hyprland (its request socket is used to
learn the active window and to dispatch Page Up and Page Down). Other compositors
are not supported by the helper.

## Uninstall

```sh
./scripts/install.sh --uninstall
```

or `.venv/bin/python scripts/integrate_desktop.py --uninstall`. This removes the
managed binding line and module (keeping a backup of `bindings.lua`), disables and
removes the user unit, removes the launcher entry and prunes old backups. Each
step tolerates parts that are already absent, and none needs a live compositor.
Settings, calibration profiles and logs are left in place; see
[Deleting your data](../privacy.md#deleting-your-data).
