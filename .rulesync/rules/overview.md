---
root: true
targets: ["*"]
description: "SSD Monitor GNOME extension overview"
globs: ["**/*"]
---

# SsdMonitor

GNOME top-bar SSD free-space monitor for Ubuntu 24.04 / GNOME 46. It uses only packages that ship with the desktop.

`AGENTS.md` and the tool-specific rules are generated from `.rulesync/` by `npx --yes rulesync@55.0.0 generate`. `CLAUDE.md` is not generated; Claude Code and Grok both read `AGENTS.md`. Edit `.rulesync/` and regenerate; do not edit the generated files.

See [README.md](README.md) for behavior, install, and checks. Do not add `sudo` or extra package installs unless the README already requires them.
