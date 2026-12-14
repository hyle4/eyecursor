# Support

Eyecursor Sonar is maintained by one person on a best-effort basis. There is no
service-level agreement, but accessibility problems are prioritised.

## Supported platforms

- Omarchy (Arch Linux) with Hyprland on **Wayland**
- Python **3.12** (managed with [uv](https://docs.astral.sh/uv/))
- A webcam that works with Video4Linux2

Other Wayland compositors, X11, other distributions and other Python versions
may work in part but are not tested and are not supported.

## Where to ask

| I want to...                               | Go to                                                                    |
| ------------------------------------------ | ------------------------------------------------------------------------ |
| Ask a question or share a setup            | [GitHub Discussions](https://github.com/hyle4/eyecursor/discussions)     |
| Report a bug                               | [Bug report form](https://github.com/hyle4/eyecursor/issues/new/choose)  |
| Report an accessibility barrier            | [Accessibility form](https://github.com/hyle4/eyecursor/issues/new/choose) |
| Suggest a feature                          | [Feature request form](https://github.com/hyle4/eyecursor/issues/new/choose) |
| Report a security or privacy vulnerability | [Private advisory](https://github.com/hyle4/eyecursor/security/advisories/new), never a public issue |
| Contribute code or docs                    | [CONTRIBUTING.md](CONTRIBUTING.md)                                       |

## Before you ask

1. Check the [README](README.md) and the [CHANGELOG](CHANGELOG.md) for your version.
2. Search existing issues and discussions.
3. Include your distro, Hyprland version, Python version, and Eyecursor Sonar
   version (`uv run python -c "import eyecursor; print(eyecursor.__version__)"`).

## Privacy when asking for help

**Never attach camera images, screenshots of your face, video, or calibration
profiles** (the files under `$XDG_STATE_HOME/eyecursor`). They are
semi-biometric. Describe what you see in words, or use the built-in text-only
camera check (**Check camera**) and the `--demo` playground, which needs no
camera.
