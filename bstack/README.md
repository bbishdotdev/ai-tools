# bstack

![bstack works with Claude Code, Codex, Cursor, OpenCode, and GitHub Copilot in their CLIs and desktop apps, and with Grok and Amp in their CLIs](assets/supported-tools.svg)

bstack is my opinionated suite of skills, agents, and tools for planning, building, and reviewing software. It's part of the [ai-tools collection](../README.md).

It builds on [Lauren "poteto" Tan's PStack](https://github.com/cursor/plugins/tree/main/pstack) and [Matt Pocock's skills](https://github.com/mattpocock/skills). Some workflows reuse their work directly, others adapt it, and others draw inspiration from it. Their work is a huge part of the foundation. bstack adds my own skills, preferences, and integrations to connect it all into one stack. [Attribution](ATTRIBUTION.md) records what comes from where.

## Tool compatibility

![bstack compatibility across skills, auto mode, PR workflows, and hooks for CLI and desktop tools](assets/compatibility.svg)

Each cell comes from [behavior scenarios](shared/skills/verify-bstack/features/behavior.md): a real CLI does ordinary work in a disposable project, and code checks whether bstack's skills, routing, PR workflow, and hooks actually reached the model and got used. **Supported** means each mapped scenario passed its integration checks in every recorded attempt. Ungraded errors keep the affected cell Partial. **Partial** means a binding exists but a scenario failed or hasn't run. Desktop apps run the same scenarios through a [computer-use agent](shared/skills/verify-bstack/features/computer-use.md); VS Code with Copilot, Claude Code desktop, and Cursor desktop are Supported in all four columns. The rest of the desktop group is still being exercised. In the tool strip above, **CLI + Desktop** means bstack has bindings for that tool's desktop app or editor (VS Code for Copilot); the matrix shows how much of that is proven. **Not supported** means bstack has no binding. How well each host's model did the work once bstack reached it is a separate question, tracked in [model results](audit/model-results.md). The [installation guide](INSTALL.md) covers host selection and checks.

## What bstack adds

![bstack planning, building, and PR review connected by handoffs, architecture decisions, shared memory, and a local workspace](assets/workflow.svg)

The [planning skills](sdlc/README.md), [engineering workflows](engineering/README.md), and [PR tools](engineering/to-pr/SKILL.md) work on their own or together. [Handoffs](shared/skills/handoff/SKILL.md) carry work between sessions; the [ADR process](shared/references/architecture-decisions.md) preserves the few decisions worth keeping. The [local workspace](workspace/README.md) holds Wayfinder maps and Kanban tickets without an external tracker.

[Project direction](shared/references/project-direction.md) lets agents reuse approved trade-offs and measurable goals across planning, design, implementation and review. Use existing project docs or start with `docs/design-principles.md` and `docs/project-goals.md`. Both are optional.

The package is pinned and installs offline. It also includes [shared memory](shared/memory.md), the `recall` / `reflect` / `automate-me` session tools, and a [project PR policy](shared/references/pr-policy-template.md) that teams can customize. Project verifiers can also drive desktop apps and interactive terminals through the [computer-use kit](engineering/create-verification-skill/computer-use/README.md), graded by code. Planning and tickets are local today; GitHub, Jira, and Linear tracker adapters remain future work. GitHub PR publishing already works.

Full docs and overview: [bstack guide](https://www.bbish.dev/bstack).

## Install

Use the repository installation below when Skills CLI is available. For catalogs that import only release assets, the complete `release/bstack/` folder also works as a `/bstack` installer skill. Keep the folder intact. Run `/bstack` (`$bstack` in Codex) for guided setup or `/bstack install` (`$bstack install`) for installation and checks only. All routes install the same bundled skills, dependencies, and customizations. Python 3.11+ on macOS or Linux is required. The full [installation guide](INSTALL.md) covers host selection, upgrades, and removal.

The [security overview](SECURITY.md) explains package contents, installation effects, and network behavior.

Installation includes a concise [seven-rule baseline](shared/references/baseline-agents.md) in your project instructions, even with automatic routing off. Existing guidance is preserved; project-specific initialization is optional. See [project instructions](INSTALL.md#project-instructions).

One maintainer can [commit the portable installation](INSTALL.md#share-an-installation-with-your-team) for the team. Teammates get its skills, package, and project defaults when they clone. Local Python selection, credentials, host trust, and private work remain individual. Use `bstack-setup` to change or check the installed configuration.

### With skills.sh

From the project where you want to use bstack, run:

```sh
npx skills add bbishdotdev/ai-tools --skill install-bstack
```

Choose your agent and project scope if prompted. Then open your agent in that project and ask:

> Install bstack in this project.

Or invoke `$install-bstack` in Codex, `/install-bstack` in Claude Code or Cursor. If the skill does not appear, start a fresh session in the same project.

The command downloads the installer skill from `main`. Your agent then runs it to install the full bstack package and checks it with `doctor`. To stay on a published version, use a [tagged skills.sh source](INSTALL.md#install-a-published-version) or the release download below.

To make the installer available across projects, add `-g` to the command above. Then invoke it from any target repo. Only the installer is global; each repo gets its own bstack package.

`bbishdotdev/ai-tools` identifies this repository; `--skill install-bstack` selects its installer. Keep both parts. You don't need to select all the skills in the development repository.

### From a download or clone

[Download bstack](https://github.com/bbishdotdev/ai-tools/releases/latest). Choose the `bstack-<version>.zip` asset and extract it. It contains one `bstack/` folder with the installer and the full package. GitHub's automatic source archives contain the development repository instead.

Ask your agent:

> Read SKILL.md in the extracted bstack folder and install bstack into my project at /path/to/my-project.

Or run this from the extracted folder:

```sh
python3 install.py --project /path/to/my-project
```

No Git, npm, skills.sh, or network access is needed during installation. A clone works too; use its bundled installer as described in [installation](INSTALL.md#from-a-download-or-clone).

After setup, start a fresh agent session to discover the skills. Ask "How do I use bstack?" or invoke `bstack-guide` for a short walkthrough. Its [offline reference guide](shared/skills/bstack-guide/assets/overview.html) has common use cases, routing and setup examples, workspace commands, and the full searchable catalog. Cmd/Ctrl+K searches the guide and its skill entries. New installs enable automatic routing and set project verification to `ask`; upgrades preserve both settings and selected tools. You can turn routing off or set verification to `off` or `auto`. Neither route fetches upstream latest.

See [installation and updates](INSTALL.md). The supported installation path is the project-local CLI bundle. Desktop discovery has [separate checks](INSTALL.md#claude-desktop-discovery); native plugin-manager installation is not part of this package.

## Pick a workflow

You can enter at any point. A bug fix does not need a Wayfinder map, and a planning session does not commit you to implementation.

| When you want to... | Start with... |
| --- | --- |
| Learn how the pieces fit or choose a starting point | `bstack-guide` |
| Turn a rough description into a prompt | `reframe` names the problem. `sharpen` adds a method and a way to check the result. |
| Understand existing code or why it works that way | `how` or `why` |
| Restate an answer plainly or select an engineering workflow | `bro` for a plain-language restatement; `poteto-mode` for workflow selection |
| Explain which trade-offs matter | [design-principles](sdlc/skills/design-principles/SKILL.md) |
| Define success for the project and its parts | [project-goals](sdlc/skills/project-goals/SKILL.md) |
| Test an idea against current behavior and agreed goals | [empirical-research](engineering/empirical-research/SKILL.md) |
| Work through an idea with questions | `grill-me`, or `wayfinder` when decisions need to survive across sessions |
| Compare a design before building it | `prototype` |
| Turn accepted decisions into work | `to-spec`, then `to-tickets` if tickets help |
| Build from an approved plan or a clear request | `implement`; automatic routing can also select the engineering workflow for an ordinary prompt |
| Prepare, review, or respond to a PR | `to-pr`, `review-pr`, or `resolve-pr` |
| Check a claimed speedup | `benchmark-checklist` checks that both versions completed the same work and reports errors and variation. |
| Check whether a rule still helps | Ask for an [Eval](shared/skills/bstack-router/playbooks/eval.md) with and without one instruction. Compare correctness and unnecessary work on the same tasks. |
| Find recurring mistakes across commits | Run `/reflect repo` on a directory or revision range. It reads Git history, traces examples that predate each failure and proposes a replay without editing the project. |
| Find user paths the verifier misses | Request a full `maintain-verification-skill` audit. It ranks gaps by risk and checks every mapped path. |
| Catch up on prior work or improve a repeated agent workflow | `recall` highlights decisions waiting on you. `reflect` investigates repeat mistakes. `automate-me` finds routines worth automating. |
| Audit stale Git worktrees before reclaiming disk | `worktree-cleanup` |
| Set this repo's PR review priorities | `configure-pr` |

Invoke a skill with your tool's native prefix, such as `$how` in Codex or `/how` in Claude Code and Cursor. [SDLC entries](sdlc/README.md) and [engineering entries](engineering/README.md) describe the individual workflows. The local [workspace app](workspace/README.md) and agent CLI share planning and ticket records.

For a meaningful change, the agent identifies the user action, expected result and evidence before editing. Existing acceptance criteria or a verification recipe can cover this.

Try `/reframe I lose my edits when I switch tabs` to get the words for the behavior. Then use `/sharpen` on the rewrite to specify how to reproduce the problem and verify a fix. You can request both in one message. Even with auto mode on, the agent waits for an explicit request to use these skills and stops at the rewritten prompt.

Ask for a [local review](engineering/to-pr/references/local-review.md) before opening a PR. It checks the committed change and calls out work that exists only in your checkout. Put `Fixes #42` in the PR description to have `review-pr` check the change against that issue in the same repository. You can also name a committed spec. See [how the review collects requirements](engineering/review-pr/references/running.md#link-the-requirements).

Some workflows need more than the host running your chat. For example, [review-pr](engineering/review-pr/SKILL.md) needs an authenticated GitHub connection and the configured model CLIs. Installing bstack does not sign in to those services. The [model doctor](INSTALL.md#check-optional-model-workflows) tests the selected models and supports local wrapper commands. Reviewers search and read the entire pinned repository with each CLI's own read-only tools. No MCP server, extra system packages, or file-read approvals are needed, and BStack does not sandbox the reviewer CLIs. Running the app or tests during review is optional and needs a separate credential-free worker.

`to-pr` reads pinned Git diffs locally when available, including for drafts. It can fetch missing commits in one batch with `scan --source git`. Use `--bridge-mode file` for MCP calls when a background tool closes stdin.

`to-pr` supports selected CLI, direct REST, and MCP publication connections. Image delivery is chosen separately. See the [publication guide](engineering/to-pr/references/publishing.md) for supported operations and recovery.

Full setup shows the current PR review models and effort before asking you to keep or change them. It also offers PR visuals and lets you save grilling models for later while keeping work human-guided. These checks send small model requests; they do not start the workflows. Before Arena or Interrogate starts, your agent explains what it will produce, who will participate, and the extra model usage.

### What loads into context

Setup writes the seven-rule baseline and a short package pointer into the project's `AGENTS.md`. For Claude, a new `CLAUDE.md` imports that file; an existing one gets the same block. Each public skill has a small discovery entry that points the agent to its bundled instructions. Those instructions call for only the dependencies the task needs; the whole collection is not inserted into every prompt. Customized `unslop` applies to prose.

Automatic engineering routing is on for a new install; upgrades keep the project's existing choice. Use `bstack-auto off` for manual routing. Its hooks carry a short reminder to load the router when needed; they do not inject the full skill corpus. The [installation guide](INSTALL.md#direct-skills-and-automatic-routing) covers the mode, session refresh, and host-specific limits.

Optional [shared memory setup](shared/memory.md) copies a user-wide runtime from the bundle for Codex, Claude, and Cursor's file bridge. Project installation leaves it inactive. It preserves existing notes and leaves legacy source-linked installations unchanged.

Review PR has a built-in Codex/Claude runner. Autonomous grilling still needs its calling host to coordinate the two participants; the live doctor checks CLI access before that exchange. Configuring an external tracker does not implement its operations or provision its services.

## Updates

When upgrading from 2.0, read the [3.0.0 security change](release-notes/3.0.0.md#breaking-changes) before unattended PR review. An external model isolation worker is now optional; restricted review tools are not an OS sandbox.

[Changelog](CHANGELOG.md) collects unreleased changes and links to published release notes. Normal commits and pushes to `main` do not publish a release. A version tag starts the tested release workflow; [release preparation](RELEASING.md) covers when and how to do that.

## Work in the source tree

Paths below are relative to this `bstack/` folder:

- [Engineering](engineering/README.md) holds bstack-owned research, prototype, implementation and PR entries.
- `github/` holds the PR template and executable publishing helper, including the final overlap check and visual fallback. Setup copies the template into projects without one; the project owns its copy.
- [SDLC](sdlc/README.md) holds owned planning skills and integration decisions.
- [Workspace](workspace/README.md) provides Wayfinder, specs and Kanban, with shared SQLite operations for its browser UI and JSON CLI.
- `shared/` holds the router, adapters, maintainer verification, and [memory implementation](shared/memory.md).
- [Upstream](upstream/README.md) holds unchanged, pinned source inputs. Use the [catalog](audit/catalog.md) and [architectural audit](audit/pstack.md) when reviewing those inputs.
- `package/` and `scripts/` assemble and check `release/`, the complete consumer installation artifact.
- `audit/` records source reviews and verification results.

The repository's root `AGENTS.md`, `CLAUDE.md`, and hidden host configuration support development of bstack. Private work and runtime evidence stay in the repository's gitignored `.bstack/` folder.

Check the tracked host configuration with `python3 -B bstack/shared/router/install.py --configs-only`. Add `--apply` to repair missing BStack hooks while preserving other hooks. This mode leaves skill links, plugins, and rules alone; run the installer without `--configs-only` for complete development setup. CI checks these portable configurations against the same hook definitions used by consumer setup. Configuration does not grant Codex hook trust or prove live delivery; verify a real PR preparation call in the host after setup.

## Maintain and verify

Keep customizations separate from the frozen sources. Follow [upstream updates](UPSTREAM.md) to compare a new snapshot or adopt a selected improvement. [layers.json](layers.json) records the sources and active adaptations.

Run these commands from the **ai-tools repository root**:

```sh
python3 bstack/scripts/layers.py check
python3 bstack/scripts/audit_pstack.py
python3 bstack/scripts/package.py build
python3 bstack/scripts/package.py check
```

The [verification skill](shared/skills/verify-bstack/SKILL.md) describes targeted source, package, installation, and live CLI checks. The [release manifest](release/bstack/manifest.json) is the current package inventory. Dated [package installation](audit/package-layout.md), [packaging](audit/packaging.md), [router](audit/router-poc.md), [fallback](audit/router-fallback.md), and [policy-layer](audit/bstack-layers.md) reports record what passed at those points in time, with their limits. New evidence goes in gitignored `.bstack/verification/`.

[Kanban and SDLC verification](audit/kanban-sdlc.md) records the 0.3.0 local app and planning-to-tickets checks. It is historical evidence, not a test of every skill in the current release.

[Portable memory verification](audit/portable-memory.md) records optional user installation, offline runtime independence, preservation and recovery tests, and the remaining live-recall and review limits.

Original bstack contributions use the shared [MIT license](../LICENSE). [bstack attribution](ATTRIBUTION.md) is the single maintained source for acknowledgments, ownership distinctions, and required notices. Generated releases carry that information with the installed bundle.
