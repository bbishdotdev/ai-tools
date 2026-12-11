---
name: verify-bstack
description: Maintainer verification for bstack changes. Discover installed Codex, Claude Code, Cursor, and Grok CLIs, then test router loading, routing, reminders, and continuity with saved evidence. Use when asked to validate bstack or after changing its router adapters.
metadata:
  author: Brenden Bishop
  attribution: ../../../ATTRIBUTION.md
---

# Verify bstack

This skill is for bstack maintainers and contributors validating changes. Ordinary consumers do not need to run it. The first verification feature is the layered router reminder. Read [the feature map](features/README.md), then test the installed CLIs. Desktop apps run through [computer-use verification](features/computer-use.md).

## Launch

From the ai-tools repository root, run `python3 bstack/shared/router/install.py` to check the adapters. `--apply` installs the repository-local configuration and links; it preserves other hooks and refuses conflicting links. Codex requires project and hook trust. Open `codex` in a terminal in the project directory and enter `/hooks` inside that CLI to review the commands. This is not a desktop chat command.

## Doctor

Run `python3 bstack/shared/skills/verify-bstack/scripts/verify.py doctor`. This discovers Codex, Claude Code, Cursor, and Grok on PATH and checks executable versions and configuration without starting a model. Authentication is checked by live probes. Missing tools are skipped by automatic discovery; an explicitly requested missing tool is blocked. Cursor can be supplied with `--cursor-bin /path/to/cursor-agent`.

This doctor and the `live` probes cover the original four hosts. [Behavior scenarios](features/behavior.md) cover all seven CLIs, including Amp, Copilot, and OpenCode. Package `doctor` checks BStack files and exact hook command startup after ownership checks; it does not prove a host loaded the skill or ran a hook.

## Drive

Run `python3 bstack/shared/skills/verify-bstack/scripts/verify.py live`. It selects every installed supported CLI and starts independent read-only sessions, resuming each session for two follow-up prompts. This sends test prompts and the instruction files the agent reads to each signed-in provider and spends model usage. The caller must have authorized live verification. Use `--tools claude` or another subset for focused retesting. Codex honors native hook trust; review the three hooks through `/hooks` inside the Codex terminal CLI before testing. Keep normal Codex config discovery. Grok uses its read-only sandbox and only read/search tools, with subagents and web search disabled. Cursor and Grok receive their documented project-trust option for this repository.

For compatibility claims, follow [behavior scenarios](features/behavior.md). `behavior/run.py` drives real work in disposable installed projects and `behavior/matrix.py` renders the README matrix from recorded results.

For desktop apps and interactive terminal UIs, follow [computer-use verification](features/computer-use.md). Hand a computer-use agent [the runbook](computer-use/RUNBOOK.md); `behavior/interactive.py` prepares and grades the cases.

For changes to the Cursor/Grok after-tool fallback, run `python3 bstack/shared/skills/verify-bstack/scripts/fallback.py`. It discovers those two clients and tests dependent reads, once-per-turn emission, resumed turns, and a tool-free response. Use `--tools cursor` or `--tools grok` for a focused retest. Read [the after-tool feature contract](features/after-tool-reminder.md) before interpreting its results.

For bstack policy changes, run `python3 bstack/shared/skills/verify-bstack/scripts/policy.py`. It tests routing, design thresholds, scoped execution, local delivery, authorization reuse, and evidence claims in fresh read-only sessions. Use `--cases` for affected cases and `--tools` for focused retesting. Read [the policy feature contract](features/router-policy.md). These are classification probes, not proof that full workflows or external adapters executed correctly.

For imported source or layer changes, run `python3 bstack/scripts/layers.py check` and `python3 bstack/scripts/audit_pstack.py`. Review a candidate upstream checkout according to [the update procedure](../../../UPSTREAM.md) before changing a pin. Preserve bstack-owned skill replacements and review changed policy dependencies; passing hash checks alone cannot establish semantic compatibility.

For packaging changes, build with `python3 bstack/scripts/package.py build`, check with `python3 bstack/scripts/package.py check`, and run `python3 bstack/shared/skills/verify-bstack/scripts/installation.py`. The installation verifier defaults to the bundled Python installer and requires no skills.sh download. It commits the reported shared paths, clones them to a new location, removes the original checkout, and checks public links and hook startup without running setup in the clone. Add `--methods offline symlink copy` to compare all three paths; `--skills-cli /path/to/skills/bin/cli.mjs` uses an already available skills@1.7.0 CLI. Otherwise the explicitly selected skills.sh methods invoke pinned `npx skills@1.7.0`.

For the new project-verifier setting, follow [project verifier lifecycle](features/project-verification.md). For shell PR interception, follow [PR creation guard](features/pr-guard.md). Binding tests are necessary but do not establish that a live host invoked the hook or that an agent maintained the right feature path.

For optional user-memory packaging, follow [portable memory](features/portable-memory.md). Exercise setup and the note lifecycle in disposable homes, then remove the project and distribution to prove runtime independence. Preserve the separate claims for installation, physical readback, and live recall.

Add `--live` for authorized provider-backed checks. After comparing exact manifests and removing the staged source and original checkout, the verifier drives the relocated clone through direct skills, manual Poteto Mode, explicit auto-off, automatic routing across resumed turns, and fresh opt-out. `--phases` limits a retest; `--live-method` selects which installed project to drive. Native discovery metadata is reported when a CLI emits it. Native plugin registration, desktop behavior, and native compaction of this installed bundle are not covered by this test. Read [the consumer installation contract](features/installation.md).

For PR workflow changes, follow [pull requests](features/pull-requests.md). Run the helper fault tests and package checks. Use a fresh agent for semantic overlap cases. A fake forge proves state handling, not a real GitHub upload or publication; live checks need existing publication authorization.

For `review-pr` changes, follow [PR reviews](features/pr-reviews.md). Check the incremental lifecycle and publication mechanics locally, then calibrate actual model judgments only within an authorized live test. Missing reviewers or material coverage gaps cannot produce approval.

## Evidence

For workspace or SDLC changes, follow [local workspace and SDLC](features/workspace-sdlc.md). Run the core, browser-recovery and preflight suites, then drive the affected UI in a disposable workspace and forward-test the installed skills with fresh agents. Check actual saved planning, spec and ticket records. Preserve source review, claims, authority and independent provider selection. A successful configuration check does not prove cross-model execution or native session launch.

Each run writes `.bstack/verification/<run-id>/`: prompts, command arguments, stdout/stderr, exit status, hook receipts, final responses, and `report.json`. A hook execution is not delivery. A fresh receipt echoed by the model establishes delivery; the response's routing choices and actual file reads establish separate behavioral evidence. A retained earlier receipt is not proof of the current prompt hook. An answer asserting that it read a file is not a read trace.

Cursor's native prompt hook is observational in this POC. Its session hook, always-applied rule, and after-tool fallback are separate paths; do not claim a native per-prompt injection pass for Cursor. Compaction requires a real host compaction event and subsequent evidence, not a prompt telling the model to pretend it compacted.

Grok reads `AGENTS.md`; its current `UserPromptSubmit` implementation discards added context. Test its routing and resume behavior, and mark per-prompt hook injection unsupported. `pass_with_limits` means supported routing checks passed while this hook guarantee remains unavailable. It is not full hook parity. Discovery itself does not prove authentication or behavior.

Native after-tool delivery is a narrower claim. Require a fresh echoed **after-tool** receipt on each tool turn and explicit duplicate suppression after subsequent reads. The no-tool turn must contain zero tool calls of any type and zero after-tool emissions; retaining an older receipt does not prove new delivery. Standing instructions cover that turn and the first tool call. The hook uses temporary SQLite state; verification receipts are also collected in a temporary directory, then retained in the report, so Grok's read-only sandbox can run the hook.

## Cleanup

Each CLI invocation is bounded by a timeout. The harness terminates only its own process group on timeout. Completed sessions and evidence remain available for inspection. Do not delete evidence or other users' sessions. Downloaded CLI binaries are disposable; credentials are never copied into evidence.

## Helpers

- `python3 bstack/shared/skills/verify-bstack/scripts/verify.py doctor`
- `python3 bstack/shared/skills/verify-bstack/scripts/verify.py live`
- `python3 bstack/shared/skills/verify-bstack/scripts/fallback.py`
- `python3 bstack/shared/skills/verify-bstack/scripts/policy.py`
- `python3 bstack/shared/router/test_hook.py`
- `python3 bstack/shared/router/test_install.py`
- `python3 bstack/scripts/audit_pstack.py`
- `python3 bstack/scripts/layers.py check`
- `python3 bstack/shared/skills/verify-bstack/scripts/compact.py --tool claude --report .bstack/verification/<run>/claude/report.json` exercises native compaction on an existing test session. Substitute `codex` in both positions for the Codex app-server compaction path. Use a report produced by the live command, not an unrelated user session.

Use the owned `maintain-verification-skill` workflow when expanding the feature map. Preserve explicit unverified results for desktop surfaces and compaction until those exact paths have run.
