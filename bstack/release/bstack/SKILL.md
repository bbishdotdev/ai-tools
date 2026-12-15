---
name: bstack
description: Install or upgrade the bundled bstack collection when the user asks to set up or update bstack in a project.
metadata:
  package: bstack
  dependencies:
    - "./engineering/architect/INSTRUCTIONS.md"
    - "./engineering/arena/INSTRUCTIONS.md"
    - "./engineering/blast-radius/INSTRUCTIONS.md"
    - "./engineering/bro/INSTRUCTIONS.md"
    - "./engineering/control-cli/INSTRUCTIONS.md"
    - "./engineering/control-ui/INSTRUCTIONS.md"
    - "./engineering/deslop/INSTRUCTIONS.md"
    - "./engineering/figure-it-out/INSTRUCTIONS.md"
    - "./engineering/how/INSTRUCTIONS.md"
    - "./engineering/interrogate/INSTRUCTIONS.md"
    - "./engineering/poteto-mode/INSTRUCTIONS.md"
    - "./engineering/show-me-your-work/INSTRUCTIONS.md"
    - "./engineering/swarm/INSTRUCTIONS.md"
    - "./engineering/tdd/INSTRUCTIONS.md"
    - "./engineering/teach/INSTRUCTIONS.md"
    - "./engineering/technical-writing/INSTRUCTIONS.md"
    - "./engineering/typescript-best-practices/INSTRUCTIONS.md"
    - "./engineering/why/INSTRUCTIONS.md"
    - "./engineering/benchmark-checklist/INSTRUCTIONS.md"
    - "./engineering/no-comments/INSTRUCTIONS.md"
    - "./engineering/automate-me/INSTRUCTIONS.md"
    - "./engineering/recall/INSTRUCTIONS.md"
    - "./engineering/reflect/INSTRUCTIONS.md"
    - "./engineering/worktree-cleanup/INSTRUCTIONS.md"
    - "./shared/bstack-guide/INSTRUCTIONS.md"
    - "./shared/configure-pr/INSTRUCTIONS.md"
    - "./shared/reframe/INSTRUCTIONS.md"
    - "./shared/sharpen/INSTRUCTIONS.md"
    - "./engineering/create-verification-skill/INSTRUCTIONS.md"
    - "./engineering/maintain-verification-skill/INSTRUCTIONS.md"
    - "./sdlc/grilling/INSTRUCTIONS.md"
    - "./sdlc/grill-me/INSTRUCTIONS.md"
    - "./sdlc/grill-with-docs/INSTRUCTIONS.md"
    - "./sdlc/domain-modeling/INSTRUCTIONS.md"
    - "./sdlc/wayfinder/INSTRUCTIONS.md"
    - "./sdlc/to-spec/INSTRUCTIONS.md"
    - "./sdlc/to-tickets/INSTRUCTIONS.md"
    - "./sdlc/triage/INSTRUCTIONS.md"
    - "./sdlc/to-questionnaire/INSTRUCTIONS.md"
    - "./shared/handoff/INSTRUCTIONS.md"
    - "./engineering/research/INSTRUCTIONS.md"
    - "./engineering/prototype/INSTRUCTIONS.md"
    - "./engineering/implement/INSTRUCTIONS.md"
    - "./engineering/to-pr/INSTRUCTIONS.md"
    - "./engineering/review-pr/INSTRUCTIONS.md"
    - "./engineering/resolve-pr/INSTRUCTIONS.md"
    - "./shared/unslop/INSTRUCTIONS.md"
    - "./shared/bstack-setup/INSTRUCTIONS.md"
    - "./shared/bstack-auto/INSTRUCTIONS.md"
    - "./shared/verify-bstack/INSTRUCTIONS.md"
---

# Install bstack

This folder is the complete bstack 4.2.0 release. Keep its scripts, workflows, references, manifest, and license notices together. Bundled workflow bodies use `INSTRUCTIONS.md`, so only this installer appears before setup creates the project skills. It needs Python 3.11 or newer; no archive extraction or upstream download is required.

The optional `metadata.dependencies` list declares relative paths to bundled public skill instructions for importers that support this extension. An importer may ignore it; it does not execute setup or grant host trust.

Target the Git repository containing the work. Resolve it with `git rev-parse --show-toplevel`, even if this installer lives elsewhere. Resolve [scripts/bstack.py](scripts/bstack.py) relative to this skill folder, choose an available Python 3.11+ interpreter, then run:

```sh
<python3.11-or-newer> <installed-bstack>/scripts/bstack.py install --project <project-root>
```

For a new installation, pass `--hosts` with the requested or available tools, including the current host: `codex`, `claude`, `cursor`, `grok`, `amp`, `copilot`, `opencode`. The default selects the first four. On upgrade, omit the flag to preserve the existing selection. New projects default to `--auto on` and `--verification ask`; upgrades preserve those settings unless explicitly changed.

Setup validates the complete manifest and selected interpreter before installing a project-owned copy at `.bstack/package/`. It saves that interpreter only in ignored `.bstack/python.path`. Clones without that preference discover compatible Python on PATH. Keep the interpreter available; rerun setup with another supported interpreter to repair or change it. Respect ownership conflicts. Do not move or delete another installer's skills to force setup through. The installed package works after this distributor-owned folder is removed.

Run the installed controller's doctor with the same supported interpreter:

```sh
<python3.11-or-newer> <project-root>/.bstack/package/scripts/bstack.py doctor --project <project-root>
```

Doctor checks package integrity, owned bindings, and actual hook command startup. Native host loading, Codex trust, and delivery still need a fresh session in the target checkout. Follow the setup result's `fresh_session_required` and `notice`; a later status check does not clear that requirement. In Claude desktop, open a new Code chat rooted in the project. Installing in a parent repository does not configure a child repository.

Review and commit `sharing.shared_paths` once for this repository, including the pinned package, public skill entries, project defaults, instructions and portable host configuration. Teammates receive a complete installation on clone. Their credentials, interpreter selection, model launchers and work records remain local. Check `sharing.ignored_shared_paths` and preserve unrelated configuration in mixed settings. Review `sharing.tracked_private_paths` and remove those files from Git's index while preserving local copies. Setup does not stage or commit files. Native trust and a fresh host session can still be required for each developer.

Report `auto`, `verification`, `pr_template`, and any `recovery_warning` from setup. Existing PR templates stay unchanged; only replace a chosen template when requested. Codex's explicit hooks-off setting blocks automatic setup; the user can enable hooks or choose `--auto off`, which leaves its native guard unavailable.

For `/bstack setup`, `$bstack setup`, or another explicit full-setup request, continue directly with the installed [bstack-setup instructions](shared/bstack-setup/INSTRUCTIONS.md) in this invocation. Do not ask for a second slash command. Follow those instructions for PR review, PR visuals, and preparing grilling models for later. Show the effective review models and efforts from normal doctor before asking to keep or customize them. Saving and testing grilling models is independent of interview mode; human-guided mode remains the default until an autonomous run is explicitly requested. Report the saved choices and check results separately. A basic installation needs no model picker. Before a selected workflow's first live check, reuse saved launch commands or commands already established in this session; otherwise ask for the actual working headless terminal commands, including any wrappers. Ask for command syntax only, never credentials or complete settings files.

Launchers must preserve arguments, stdin, output file locations, and exit status. Reserve stdout for the CLI response; send launcher messages to stderr or disable them. Follow the [review launch contract](engineering/review-pr/references/running.md) for response requirements. The review live doctor uses the reviewers' command, permitted environment, restrictions, and response parser; a generic text probe does not establish review readiness.

Report basic installation and each selected workflow separately as passed, not checked, or blocked. A failed optional workflow does not undo a successful installation. The `to-pr` text probe does not verify image generation. Report the failed step, available exit status, and bounded, redacted cause. Describe a failure as authentication-related only when the reported error supports it. If authentication works in the terminal but fails in BStack, check the saved command and launch settings. Do not infer logout or prescribe certificate changes from a warning. After successful doctor, suggest `bstack-guide` in the fresh session. Optional user-wide memory setup remains separate and requires its own request.
