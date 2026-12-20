---
name: dockmoid
description: >-
  Use when editing, testing, diagnosing, installing, or packaging Dockmoid,
  the KDE Plasma 6 widget for Docker and Podman. Applies to the tray popup,
  inspector, settings, Compose discovery and deployment, Doctor, engine
  commands, Python helpers, and plasmoid releases.
---

# Dockmoid

Start from the repository root. Read `CONTRIBUTING.md` for development
requirements, `docs/USER_GUIDE.md` for user-visible behavior, and `SECURITY.md`
before working on engine commands, diagnostics, or registry features.

## Find the owner of a change

| Area | Source |
| --- | --- |
| Widget entry and tray presentation | `contents/ui/main.qml` and `contents/ui/Compact.qml` |
| Pages, reusable controls, settings | `contents/ui/views/`, `contents/ui/components/`, and `contents/ui/config/` |
| Settings keys and page registration | `contents/config/main.xml` and `contents/config/config.qml` |
| Engine reads and command execution | `contents/ui/backend/DockerBackend.qml` and `contents/ui/backend/CommandRunner.qml` |
| Updates, deployment, Doctor, multi-select | The corresponding controllers in `contents/ui/backend/` |
| Action rules, status wording, inspector placement, navigation | `contents/lib/actions.js`, `status.js`, `inspectorLayout.js`, and `pages.js` |
| Engine command templates and capability gates | `contents/lib/engines.js` |
| Compose discovery, Docker Hub search, event waiting | `contents/scripts/discover_compose.py`, `search_images.py`, and `wait_events.py` |

Put shared rules in the owning library or controller and use the matching
fixtures in `tests/`. Keep the package ID `com.github.deathrashed.dockmoid`
stable so existing Plasma settings carry forward. For translation updates, use
`translate/extract.sh` and `translate/build.sh` with gettext. Update applicable
notices when changing bundled artwork, dependencies, or licensing.

## Verify changes

- Run `tests/run.sh` for Node and Python fixtures, XML and shell checks,
  AppStream validation, and QML lint. The documented tools include Node.js 22+,
  Python 3, AppStream CLI, and Qt 6 qmllint with Plasma, Kirigami, and KCM imports.
- If native QML tools or imports are unavailable, run
  `DOCKMOID_SKIP_QML_LINT=1 tests/run.sh` and report the skipped check. Run full
  lint before a release.
- For UI changes, run `python3 tests/ui_runtime.py` with PySide6 and Plasma QML
  imports. Set `DOCKMOID_UI_PAGES=1` and `DOCKMOID_UI_CAPTURE_DIR=/tmp/shots` for
  all-page captures. Check narrow and wide layouts, logs, inspect, settings,
  and all four detail levels when touching shared controls. Verify native tray
  activation in a running Plasma session when the change affects it.
- For large inspect or log output, run `python3 tests/ui_heavy_output.py` using
  synthetic data. Keep command and installer tests on fixtures or stubs.

## Work with engines and installed widgets

- Use the selected engine's capability gates. Docker supports local Compose
  discovery and guided deployment. Podman supports direct container controls
  and image pulls, with read-only image, volume, and network inventories.
  Consult the README compatibility table for feature-specific limits.
- Remote SSH or TCP Compose paths refer to the remote host. Keep local file
  discovery and editing confined to local Compose workflows. Represent
  unavailable resource metrics as unavailable.
- Commands run with the logged-in user's permissions. Review configured command
  presets and Compose files before executing them. Read-only mode gates widget
  controls. Registry searches, pulls, and optional update checks contact
  external registries.
- Use Doctor's **Plan only** when the engine lacks a dry run. Exercise cleanup,
  repair, or deployment against disposable services and data. Redact secrets,
  inspect output, and environment values from shared diagnostics.
- Develop in an isolated checkout and preserve the installed widget and artwork.
  For an authorized live install, use `./install.sh` in an isolated Plasma 6
  account or with an isolated `XDG_DATA_HOME`. It updates the current user's
  package and restores the previous package on installation failure. Then add
  Dockmoid via the widget browser or System Tray settings and use **Test
  connection** for the selected engine.

## Build release candidates

Run `./package-release.sh /tmp/dockmoid-release` and follow
`RELEASE_CHECKLIST.md` for checksum and archive tests, native Plasma smoke
testing, and publication steps. The release script builds the runtime
`.plasmoid` and source ZIP. Keep scratch files, private diagnostics, host
configuration, and credentials out of release artifacts.
