---
name: bstack-setup
description: Set up BStack for a repository, update its shared configuration, or check this machine's readiness.
disable-model-invocation: true
metadata:
  package: bstack
---

# Set up bstack

If the request is only to enable, update, or check personal memory, go directly to **Optional personal memory** below. Do not reconfigure project bindings or initialize or serve the workspace for that request.

Resolve the installed package from the [controller](../../scripts/bstack.py). Target the Git repository containing the work, even if this skill was discovered from a parent workspace. A parent-only setup does not bind a child repo's Claude skills or auto hook. Choose a Python 3.11+ interpreter and run the controller with the requested project. Setup validates this interpreter and saves the choice only in ignored `.bstack/python.path`. A fresh clone discovers compatible Python on PATH without setup. Rerun setup to repair or change a local selection:

```sh
python3.12 <absolute-package-path>/scripts/bstack.py setup --project <project-root>
```

For a new installation, select the requested or detected tools, including the current host. Pass their names as separate arguments, for example `--hosts claude codex`. Supported names are `codex`, `claude`, `cursor`, `grok`, `amp`, `copilot`, `opencode`. On upgrade, omit `--hosts` to preserve the saved selection unless the user requests a change.

Setup creates portable public skill entries, project instructions, pinned package files and host configuration. Show the portable files in `sharing.shared_paths`. Point out `sharing.installer_paths` and any distributor lockfiles for separate review. Surface `claude_hook_warnings` with each checkout path. Never edit another checkout automatically. Stage or commit them only when authorized. Once committed, those files let teammates clone without repeating repository setup. Review `sharing.ignored_shared_paths` for external ignore rules and mixed host settings for unrelated private content. Claude's owned hooks live in shared `.claude/settings.json`; unrelated `.claude/settings.local.json` content stays private. New projects start with automatic engineering routing on and project verification set to `ask`. Upgrades keep both choices. Use `--auto off` for manual routing or `--verification off|ask|auto` to choose how project verifiers are maintained. Explain these choices when changing them: auto routing picks relevant engineering workflows for ordinary prompts; verification `ask` proposes a verifier change before making it, while `auto` maintains affected verifier paths during feature or bug work. Run `doctor --project <project-root>` to check package integrity, owned bindings, and harmless startup probes of the generated commands. Keep its full JSON result private so you can read `models` even if the terminal truncates the display. For client wrappers and workflow roles, check the reported configuration source. This check does not prove that a host loaded or trusted its hooks.

The `.bstack/` ignore policy allows only the package, portable installation record and instructions into Git. Local interpreter choices, model launchers and work records stay ignored. Flag `sharing.tracked_private_paths` for removal from Git's index while keeping local copies. Ignore rules cannot hide files already tracked. Setup removes its known legacy binding exclusions while preserving unrelated rules and explicit visibility exceptions. Doctor reports sharing problems without writing files. Changes to hosts, routing or verification are shared project changes; credentials and host trust remain individual.

If Codex has `[features] hooks = false`, the default auto setup stops with a clear choice: enable hooks or pass `--auto off`. Manual setup can finish with that setting, but its Codex PR creation guard cannot run until hooks are enabled. Do not silently change an explicit host setting.

When the source controller belongs to a parent BStack install, `setup` copies that exact package into the child repo. Use the child's own `.bstack/package/scripts/bstack.py` for subsequent `auto` and `doctor` commands. Start a fresh Claude Code desktop Code chat rooted in the child after changing bindings.

When project setup and `doctor` succeed, recommend `bstack-guide` as a short introduction. If the user asked for a walkthrough as part of setup, read the installed `shared/bstack-guide/INSTRUCTIONS.md` and give it. If new bindings require a fresh session, recommend invoking the guide there. Skip this recommendation for a memory-only request.

The seven-rule [baseline](../references/baseline-agents.md) is written into a managed block in `AGENTS.md`. When Claude is selected and the project has no `CLAUDE.md`, setup creates one that only imports `AGENTS.md`, so the baseline lives in one place. An existing `CLAUDE.md`, and one from an earlier BStack install, gets the managed block. Existing project text and shared symlinks are preserved. Baseline rules apply independently of auto mode. Do not run a host's `/init` automatically. Offer optional project-specific guidance outside the blocks after setup; installation does not depend on it. If the user requests that guidance or a native init, preserve the blocks and run `doctor` afterward. A changed or missing block must be restored from its exact record in `.bstack/config.json` while preserving new project text; setup refuses to overwrite that conflict.

If the user wants project-specific PR priorities or human-review paths, offer [configure-pr](../configure-pr/INSTRUCTIONS.md). Its committed policy is optional. For an explicit request to require GitHub writes through MCP, run `sh .bstack/package/runtime/launch.sh . scripts/bstack.py github-writes mcp` from the project root. This shared setting keeps reads independent and applies to PR artifact writes too. Inspect `github-writes status` before the first publication after an upgrade. Preserve shared restrictions. For read-only projects use `github-writes off`. For explicit per-operation limits use [the project policy](../../README.md#restrict-github-writes). Plain `github-writes auto` clears all limits. Let the helper choose among permitted methods without asking the developer to select one. Setup does not create an empty policy file or copy one from the package without a request.

Initialize the workspace only when requested for local planning and tickets. Start the service only if the user wants it running.

```sh
sh .bstack/package/runtime/launch.sh . workspace/cli.py --project <project-root> init
sh .bstack/package/runtime/launch.sh . workspace/cli.py --project <project-root> serve
```

The workspace stores maps, specs and Kanban tickets privately under its owning project's `.bstack/workspace/`. Git worktrees share that owner's store. Read [workspace access](../references/workspace.md) before writing artifacts. Read existing domain documents and ADR conventions when work needs them; setup does not create a second documentation system.

## Optional workflows

If an installer sent you here, skip the setup steps above. Resolve `<absolute-package-path>` to the project's `.bstack/package` and reuse the successful normal `doctor` result. Stop on installation or doctor failure. For basic installation, stop before the model picker. Ordinary manual work needs no model configuration and delegation defaults to `inherit-parent`.

Run the installed examples from the project root with the launcher shown below. It reuses the Python selected during setup. During setup, use those references for configuration only. Defer all model prompts and live checks to the authorized check below. Saving settings alone never authorizes model usage.

Offer PR review, PR visuals and grilling models for later, with an option to skip all three. Honor choices already made. Skipping leaves saved settings intact and sends no model prompts. Setup never starts a review, creates a PR or runs an interview.

Before asking for choices, show the effective review roles from `models.workflows.review-pr.roles` in that doctor result. Include the CLI, exact model ID and effort for reviewer A, reviewer B and the fresh final checker. Put those values in the keep-defaults or keep-current-settings option, or immediately beside it, before offering customization. Do not ask the user to accept unnamed defaults. Do not use a hardcoded model list in place of the resolved settings. Preserve saved choices unless the user changes them.

For a selected GitHub workflow, identify the host and repository from the intended remote. Discover this session's tools and follow [GitHub method selection](../../engineering/to-pr/references/publishing.md#select-methods-for-github-operations). Do not ask developers to choose a transport or enable a preview. Preserve existing restrictions and private `.bstack/review.json` preferences. When the project uses GitHub and access is permitted, run a read-only capability check from its root. Replace both placeholders with the verified target.

```sh
sh .bstack/package/runtime/launch.sh . github/pr.py capabilities --project "$PWD" --repo owner/repo --host github.com --probe
```

Add `--with-mcp` and the discovered profile and server if the host can relay exact requests through the [bridge](../../engineering/to-pr/references/host-bridge.md). Only add `--mcp-artifacts publish` or `--mcp-artifacts upsert` when the official connection advertises the corresponding schema. The probe checks identity for selected methods. It cannot verify write permission or preview access. Never create a test PR. The helper learns which method works for each operation from verified use and keeps those hints private. Missing GitHub access does not block local setup.

For PR review, use [review connection setup](../../engineering/review-pr/references/running.md#github-connection-and-source) for overrides and dependency checks. The controller handles MCP calls. Reviewer sessions stay isolated. Local Git objects or ordinary Git access can supply the source without gh.

`to-pr` visuals are a separate choice from creating or reviewing a PR. Explain that visuals prefer Codex for an explanatory image when the project permits Codex to see its code. The current host's image tool or a useful diagram can be used when Codex image generation is unavailable. The `to-pr` text probe uses the CLI's configured model; it does not select a PR author model.

Check image delivery separately. `to-pr` can attach images inline or use a verified commit-bound HTML artifact when an inline attachment cannot be made. A permitted host upload or a verified existing URL may also work. Keep a PR draft while required evidence is pending. A diagram cannot replace a required screenshot. See [media delivery](../../engineering/to-pr/references/publishing.md#deliver-evidence).

If the user selects grilling, configure the interviewer and respondent for later use, independently of whether the user wants an autonomous interview. Show any saved choices; otherwise explain that one model challenges the plan and a different model answers, then obtain their model choices without inventing defaults. Follow [decision authority](../references/decision-authority.md) to save the roles and check the supported participants. Human-guided mode remains the default. Keeping it manual must not skip requested model configuration or erase saved choices. An autonomous interview still needs an explicit request or scoped delegation for that run; setup creates no persistent autonomy toggle.

For selected workflows, check `models.configured_commands` in the doctor result. Reuse each CLI's saved launcher, including wrapper arguments, across all selected workflows. Reuse working commands already established in this session. Before a permitted live check, ask only for missing commands, once per required CLI. Ask how the developer runs it headlessly in their terminal. Do not suggest or prefill a command. Ask for the command only, never credentials or a complete settings file. Explain that BStack supplies the prompt, model and output flags. Save the executable and any wrapper arguments around `{args}`:

```sh
sh .bstack/package/runtime/launch.sh . shared/model_cli.py --project <project-root> configure --cli <name> --command '<their command> {args}'
```

Reuse each saved launcher across skills, including Arena and Interrogate CLI participants. Keep the setup checkout as `--project` even when `run --cwd` points to a separate candidate directory. Use absolute paths for file arguments to wrappers, including scripts passed to interpreters. Native host delegates use their own API.

The helper saves the command privately in `.bstack/model-clis.json` and inserts native arguments at `{args}` without a shell. Do not infer the launch command from the CLI being present on `PATH`. Launchers must preserve arguments, stdin, output file locations, and exit status. Reserve stdout for the CLI response; send launcher messages to stderr or disable them. See the [review launch contract](../../engineering/review-pr/references/running.md) for response requirements.

Explain that live checks send small model requests and may incur usage. Ask before sending prompts unless already authorized. Run `sh .bstack/package/runtime/launch.sh . scripts/bstack.py doctor --project <project-root> --live --workflow <workflow>` once per chosen and permitted workflow: `review-pr`, `grilling`, or `to-pr`. Grilling checks can run while human-guided mode remains selected. Recheck after changing a launch command within the authorized scope. A failed optional workflow does not block basic installation, but that workflow remains blocked until its check passes. Never silently retry the plain binary or replace a chosen model after a launcher or authentication failure.

The review live doctor uses the reviewers' command, permitted environment, restrictions, and response parser. A generic text probe does not establish review readiness. Report the failed step, available exit status, and bounded, redacted cause from doctor. Describe a failure as authentication-related only when the reported error supports it. If authentication works in the terminal but fails in BStack, check the saved command and launch settings. Do not infer logout or recommend changing certificates, shell files or login settings based on an incidental warning. Give the next check in plain language. Keep basic installation and each selected workflow separate in the result: passed, not checked, or blocked. The `to-pr` live check proves text access only; image generation still needs a real visual attempt.

For grilling, report the saved models, whether their checks passed or remain unchecked/blocked, and that human-guided mode remains the default. A passed check means the models are ready for a later requested interview, not that autonomous answers have been enabled.

Auto routing does not grant product or ADR decision authority. Wayfinder and tickets have [independent adapter choices](../references/work-adapters.md), each defaulting to the implemented local adapter. External adapters remain unsupported until implemented and verified; a Git remote is not a provider selection.

## Optional personal memory

Only when the user requests shared memory, run `sh .bstack/package/runtime/launch.sh . scripts/bstack.py memory setup` to preview user-wide configuration. Read [portable memory setup](../memory/references/installation.md), review the changes, then apply the unchanged plan with `memory setup --apply-plan <digest>` within that authorization. Check `memory status` afterward. Engineering auto mode and ordinary project setup do not enable memory.

The bundle copies the memory runtime to a stable user directory. Existing legacy installations are reported and preserved. Notes still require approval of their exact content. Configuration checks do not prove recall in a fresh agent session.

This replaces the upstream setup dependencies. Do not write global model rules or select external planning or ticket services as part of setup. Project-local model CLI choices above are separate. See [the package guide](../../README.md) for updates and removal.
