---
name: bstack
description: Install or upgrade the bundled bstack collection when the user asks to set up or update bstack in a project.
metadata:
  package: bstack
  installMessage: "From your project, run /bstack in your agent or $bstack in Codex to install and set up BStack."
---

# Install bstack

This folder is the complete bstack @VERSION@ release. Keep its scripts, workflows, references, manifest, and license notices together. Bundled workflow bodies use `INSTRUCTIONS.md`, so only this installer appears before setup creates the project skills. Use Python 3.11 or newer. Everything is bundled. Do not fetch or install workflows separately.

| Request | What to do |
| --- | --- |
| `/bstack`, `$bstack`, `/bstack setup`, `$bstack setup` or an explicit full setup | Run guided setup. Install, check the project, then offer optional workflows here. |
| `/bstack install`, `$bstack install` or a basic install or upgrade request | Stop after reporting installation and the project check. Skip the model picker. |
| Help or explanation only | Answer without running setup or changing files. |

For either installation path, run each command below once. Retain the complete JSON from each command privately. Read the needed fields from those results, including `models` near the end of the doctor report, even if the terminal truncates the display. If either fails, stop and report the failed step, exit status and redacted cause.

Target the Git repository containing the work. Resolve it with `git rev-parse --show-toplevel`, even if this installer lives elsewhere. Resolve [scripts/bstack.py](scripts/bstack.py) relative to this skill folder, choose an available Python 3.11+ interpreter, then run:

```sh
<python3.11-or-newer> <installed-bstack>/scripts/bstack.py install --project <project-root>
```

For a new installation, select the requested or detected tools, including the current host. Pass their names as separate arguments, for example `--hosts claude codex`. Supported names are `codex`, `claude`, `cursor`, `grok`, `amp`, `copilot`, `opencode`. The default selects the first four. On upgrade, omit the flag to preserve the existing selection. New projects default to `--auto on` and `--verification ask`; upgrades preserve those settings unless explicitly changed.

Setup validates the complete manifest and selected interpreter before installing a project-owned copy at `.bstack/package/`. It saves that interpreter only in ignored `.bstack/python.path`. Clones without that preference discover compatible Python on PATH. Keep the interpreter available; rerun setup with another supported interpreter to repair or change it. Respect ownership conflicts. Do not move or delete another installer's skills to force setup through. The installed package works after this distributor-owned folder is removed.

After installation succeeds, run the installed controller's normal `doctor` with the same interpreter.

```sh
<python3.11-or-newer> <project-root>/.bstack/package/scripts/bstack.py doctor --project <project-root>
```

Doctor checks package integrity, owned bindings, and actual hook command startup. Native host loading, Codex trust, and delivery still need a fresh session in the target checkout. Follow the setup result's `fresh_session_required` and `notice`; a later status check does not clear that requirement. In Claude desktop, open a new Code chat rooted in the project. Installing in a parent repository does not configure a child repository.

Surface `claude_hook_warnings`. Review `sharing.installer_paths` and distributor lockfiles separately. Show what the repository can share from `sharing.shared_paths`, including the pinned package, public skill entries, project defaults, instructions and portable host configuration. Once the project commits those files, teammates receive a complete installation on clone. Their credentials, interpreter selection, model launchers and work records remain local. Check `sharing.ignored_shared_paths` and preserve unrelated configuration in mixed settings. Flag `sharing.tracked_private_paths` for removal from Git's index while preserving local copies. Do not change the index or commit without authorization. Native trust and a fresh host session can still be required for each developer.

Report `auto`, `verification`, `pr_template`, and any `recovery_warning` from setup. Existing PR templates stay unchanged; only replace a chosen template when requested. Codex's explicit hooks-off setting blocks automatic setup; the user can enable hooks or choose `--auto off`, which leaves its native guard unavailable.

Missing optional model CLIs do not block basic installation.

For guided setup, go straight to **Optional workflows** in the project's `.bstack/package/shared/bstack-setup/INSTRUCTIONS.md` in this invocation. Use the installed copy and the normal `doctor` result above. Do not repeat setup or normal `doctor`. No second skill command is needed. Leave workspace services and user-wide memory alone unless separately requested.

Finish with a short summary of the installation, any selected workflows and any reload or trust steps. Suggest `bstack-guide` for the fresh session.
