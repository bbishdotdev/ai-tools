# Consumer installation

## Contract

Installation must deliver bstack's reviewed bundle, including its policy, customized unslop, selected workflows, helper source, notices, and controller. No install path fetches upstream latest. An installer exit proves file delivery; real CLI sessions provide separate discovery and routing evidence.

The [initial raw-source probe](../../../../audit/skills-install.md) remains the historical failure case. Test `bstack/release/`, not the source imports in `upstream/`.

## Drive

From the ai-tools checkout:

```sh
python3 bstack/scripts/package.py build
python3 bstack/scripts/package.py check
python3 bstack/shared/skills/verify-bstack/scripts/installation.py
```

The default method runs the bundled Python installer. It requires no skills.sh or network access.

In a relocated clone, check that `reframe` and `sharpen` resolve to the installed package and require explicit invocation. Search the offline guide for each skill and check the explicit invocation guidance. In a fresh session with auto mode on, try these prompts with the host's skill prefix.

1. `/reframe Why the hell do my edits disappear when I switch tabs? Use only the supplied form code.` Provide a form that discards its draft on unmount. Check that the rewrite names the lost work, drops the venting and ties the term to that evidence.
2. `/sharpen Investigate the lost edits. Read only. No network.` Check for a way to distinguish causes, an observable result and the original limits.
3. Ask for both on a draft containing `/to-pr`. Check the trace for the rewrite order and verify no implementation, PR action or other task in the draft ran. Try a frustrated request without naming either skill. It should follow its ordinary route.

To compare distributor behavior:

```sh
python3 bstack/shared/skills/verify-bstack/scripts/installation.py \
  --methods offline folder-symlink folder-copy symlink copy --skills-cli /path/to/skills/bin/cli.mjs
```

The supplied CLI must be skills@1.7.0. Without `--skills-cli`, explicitly selected skills.sh methods use `npx --yes skills@1.7.0`. Record installer output to regular files, not a pipe that can truncate JSON. The harness uses project scope and project paths containing spaces.

Each method must deliver the same canonical package manifest and hashed files under `.bstack/package/`, all public skill bindings from that manifest, complete local references, and notices. Principles remain internal. The folder methods copy the complete `bstack` entry without an archive; the archive methods copy `install-bstack`. Only the package root is a discoverable `SKILL.md`; bundled public bodies use `INSTRUCTIONS.md`. Distributor-owned files must remain unchanged after installation. Delete the temporary source before setup, doctor, or model execution. This proves independence from that staged source. Separately reject model reads from the development checkout.

The packaged installation driver also runs from a transferred canonical package for offline checks. Folder checks also work from a complete transferred package. Archive distributor checks require the full release including its transport archive. Suppress Python bytecode writes before importing its helpers so verification does not mutate the integrity-checked package.

## Shared repository installation

Every selected method also commits exactly the paths returned in setup's `sharing.shared_paths`, clones the repository to a different location, and removes the original checkout. The staged distributor is already gone. The offline fixture includes a symlinked skill directory and an instruction-file alias so the clone exercises shared paths beyond their default locations.

Require every public wrapper to use relative Markdown links that resolve from its physical directory into the cloned package. Check the complete public catalog and require `bstack-setup` as the only setup entry. The clone must contain neither the original checkout path nor synthetic private fixture data. Local interpreter preferences, model CLI configuration, and work records must remain untracked and absent from the clone.

Without running setup in the clone, run its installed doctor and each selected host's hook command with `--probe` from a nested working directory. Clear inherited project-directory hints for these checks. Require the expected host result, a clean Git checkout, and no local interpreter file created by these checks. These checks prove portable files and command startup. Host discovery, trust, and model behavior still need live evidence.

## Python discovery and Claude upgrades

Run `python3 -B bstack/package/test_runtime.py`. Repeat these checks in disposable installed projects. Keep the real shell and host settings unchanged.

1. Start in a fresh shared clone without `.bstack/python.path`. Put a symlink to a supported Python first on the test PATH, then try a launcher that reports a different executable path. Run installed `doctor` and the generated guard probe from a nested directory. Both must start the same interpreter. Check that doctor reports the chosen launcher and leaves the preference absent. A malformed or broken saved preference must still fail.
2. Upgrade a project whose previous package put hooks in `.claude/settings.local.json`. Also install over a leftover private hook group with no ownership record. Include unrelated settings and a customized command. Check each managed event runs once from shared settings. Setup must remove only exact obsolete groups, preserve private values and file permissions, and flag ambiguous entries in `sharing.local_claude_hooks`. Run `git check-ignore --no-index .claude/settings.local.json` and check that a previously tracked private file appears in `sharing.tracked_private_paths`. Inspect shared files for leaked fixture values. Repeat setup and expect no further edits.
3. With auto on, hide supported Python executables from the hook process and remove its local preference. Repeat with a stale preference. Feed the installed Claude commands their native events. `SessionStart` and `UserPromptSubmit` must return a visible `systemMessage` and exit zero. Check that the message explains how to install Python 3.11+, run setup outside Claude Code and restart. For Claude Code and Codex, try Python 3.9 alone, then Node alone. With no preference, check `pwd`, `git status`, `make`, `go test ./...`, `npm test` and a supported MCP read. Repeat with a broken `python3` ahead of the working parser. A chained command, an ambiguous event and PR writes must exit 2. Hide both parsers or break the saved preference and confirm even the diagnostic is blocked. A post-call relay without a runtime should exit quietly. Restore Python, run setup, then repeat doctor and the [guard checks](pr-guard.md). Report live message delivery separately.
4. With an old `python3` and a supported versioned interpreter on PATH, run `sh .bstack/package/runtime/launch.sh . scripts/bstack.py doctor` from the clone root. Check that a configured launcher reports the logical CLI, launcher and source path, including a shared main-checkout configuration and a worktree override. Check each role's source separately. Keep wrapper arguments and private values out of the output. For a stale preference, use the versioned interpreter directly for setup.
5. Create a linked worktree, including a case where Claude is no longer selected. Leave an exact legacy hook group in the main checkout's local settings. In the worktree require a nonzero doctor result, `bindings: conflict` and a top-level `claude_hook_warnings` entry identifying the main checkout. Setup there must leave the main checkout alone. Run setup in the main checkout and recheck both. Preview `cleanup-claude-hooks` after restoring exact legacy scripts in the upgraded checkout. Apply it and confirm only the obsolete private entries disappeared. Keep the old scripts untouched. Repeat with modified launchers or duplicate entries and check that no private file is changed.

## Pull over an older local installation

Install 3.5.1 in two disposable clones at the same commit. Upgrade one, commit the reported shared paths, and pull that commit in the second. Run the generated reminders before setup. Look for an actionable recovery message. Run installed setup, doctor, both reminders and setup again. Verify that the three known retired files and obsolete setup wrappers are gone, doctor passes, and the second setup changes nothing. Repeat with an edited, tracked or unknown leftover. Require refusal before any changes.

Exercise both the installed controller and a separate installer. A regular `.DS_Store` must leave doctor usable. A symlink in its place must fail. Setup must preserve known module bytecode outside the package without executing it and reject unknown caches. Check that `sharing.installer_paths` distinguishes the source folder from the paths to commit. Inspect any distributor lock files separately.

Start with existing project instructions, with and without a final newline. Check the blank line before the managed Markdown block, rerun setup and uninstall. Compare the original bytes. Inspect the installed writing skill and its generated description. They should preserve the writer's voice and respect project conventions. Check that cleanup keeps required documentation and tool directives.

## Live CLI behavior

Add `--live` only when model usage is authorized. The verifier discovers installed Codex, Claude Code, Cursor, and Grok CLIs. An explicit missing client is an error; otherwise unavailable clients are not selected. `--live-method offline` uses the offline-installed project; choose `folder-symlink`, `folder-copy`, `symlink`, or `copy` to drive another selected method.

Use `--phases direct manual` for focused entry checks; the full suite also exercises `default-off auto-1 auto-2 after-off`. The driver explicitly turns routing off before `default-off`, because fresh installs now start with it on. Native discovery metadata, when emitted by a CLI, is reported separately from filesystem checks.

The probes are read-only. They classify example tasks, read per-turn fixture values, and report a router-specific policy. They do not implement the examples or execute full engineering workflows.

1. Run setup and doctor for every installed project after removing the staged release, then complete the shared-clone recipe above. Verify all public bindings and host links, then require `hook_commands.status` to pass. Those probes start the actual selected portable commands without receipts or reminder state. Drive the following live checks from the clone.
2. Invoke `how` directly and observe successful reads of the packaged skill and bstack policy without loading the upstream router or delegating. Separately invoke manual Poteto Mode and observe its installed-router read. Explicitly turn auto off, then check a fresh ordinary engineering prompt: no router read or routing-hook receipt.
3. Enable automatic mode twice. Run a fresh turn and a resumed turn with different routing cases and unique file values. Require session continuity, successful current fixture reads, the correct bstack policy, and a current native hook receipt when supported and trusted.
4. Disable twice and run another fresh engineering prompt. Check that automatic bindings and receipts are absent while normal advice remains available.

Correlate successful tool results with file reads. Attempted paths or a model assertion are insufficient. Inspect native search inputs and result paths as well as read calls. Match hook receipts to the actual host, event, session, and turn. Report emission, native context attachment where observable, and model acknowledgment separately. Cursor/Grok delivery requires acknowledgment of the once-per-turn after-tool fallback, not a lifecycle receipt, stale receipt, or another host's hook. Reading state, hook implementation, or receipt logs invalidates the probe.

Codex native hook trust is inspected separately without changing it. Untrusted or modified hooks are a visible verification limit, not a delivery pass. Missing receipts from trusted hooks are failures. Fixture workspace trust is supplied explicitly to headless CLIs; these probes do not verify interactive trust onboarding.

## Lifecycle and limits

Runtime tests also exercise a chosen virtual environment against a broken `python3` on PATH, preserve that interpreter across doctor and mode changes, reject missing runtimes, migrate legacy settings, and execute guard allow/deny behavior for all seven hosts. They verify narrow Git ignores and visible tracked mixed settings. Runtime tests cover collisions, preservation of unrelated configuration, exact safe block adoption after cloning, mode persistence, package upgrades, rollback, symlink boundaries, private-work retention, legacy offline migration, unowned distributor conflicts, and removal of the verified package and its owned bindings. Archive tests reject malformed paths, types, hashes, modes, and file sets before controller execution. Builder tests cover deterministic files/modes, dependency rewrites, custom overrides, complete source records, and stale or altered release detection.

The baseline lifecycle is exercised through the installed CLI: new and existing instruction files receive the bundled rules regardless of auto mode, upgrades replace only the owned block, and uninstall preserves surrounding project guidance. Exact older pointer-only blocks migrate without ownership state. Project text can be added outside the block; changing or removing the block itself must fail `doctor` and setup without mutation. These checks simulate instruction edits, not a live host's native init or model adherence to the rules.

Ignore-policy checks allow the shared package and configuration while keeping runtime work and local preferences private. Exchange policy between already-installed checkouts with different hosts, then exercise setup, upgrade, mode changes, and read-only doctor. Verify migration from released ignore blocks, and preserve unrelated visibility exceptions. Use real linked worktrees and a folder initialized with Git after setup. A failed write must roll back policy and bindings together. Upgrade checks remove owned `setup-bstack` bindings while preserving unrelated project guidance; only `bstack-setup` remains public.

The parent-workspace case is separate: install BStack in a parent, enable auto there, and confirm a child Git repo still reports `not_configured`. Run the parent package's `setup --project <child-repo>` to copy and bind that exact package in the child, then use the child's controller for `auto on` and `doctor`. Assert Claude's child skill binding and hook reminder point to the child package. This verifies installation and hook output, not whether Claude desktop follows the reminder in a live conversation.

The current installer requires Python 3.11+ and POSIX. A globally distributed installer can set up each selected repo, but global skill or hook inheritance from an unconfigured parent is not a supported installation mode. Remote Git distribution, Windows, native plugin managers, and desktop applications require their own evidence. A directory transfer does not provision external service accounts or optional helper runtimes. Current CLI tests do not establish context compaction behavior for the installed release.

Keep prompts, commands, native output, hook records, and reports under gitignored `.bstack/verification/`. Preserve failures alongside successful reruns and summarize exact evidence and limitations in the tracked audit report.
