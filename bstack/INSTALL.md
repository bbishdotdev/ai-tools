# Install bstack

bstack installs one package and a set of directly invocable skills. Poteto Mode is an engineering entry within that collection. The package contains the exact reviewed dependencies and customizations; installation never fetches newer upstream sources.

The [security overview](SECURITY.md) covers the complete release folder, including bundled browser assets, installed hooks, and workflows that contact external services.

The controller requires Python 3.11+ on macOS or Linux. It installs the full collection per project. The installer skill alone can live at user scope. Windows and native plugin-manager installation are not supported by this package; desktop skill discovery needs a separate check after setup.

| If you have... | Use... |
| --- | --- |
| A complete release folder | [Install the folder](#distribute-the-complete-folder), with no archive required |
| Access to skills.sh | [Install the installer skill](#with-skillssh), then ask your agent to install bstack |
| A release ZIP or a clone | [Run the bundled installer](#from-a-download-or-clone) without skills.sh |
| A teammate's configured repository | [Use the committed installation](#share-an-installation-with-your-team) |
| An existing installation | [Update with a newer installer](#update-migrate-and-remove) |

## Distribute the complete folder

Copy `bstack/release/bstack/` intact into a repository or skill catalog. Its root `SKILL.md` is named `bstack`, so an importer can expose `/bstack` or `$bstack` as the setup entry. All required package files travel inside that folder. Individual bundled workflows use `INSTRUCTIONS.md`; recursive skill discovery sees only the installer until setup creates the project's public skills.

Preserve file permissions when copying the folder. Setup checks each file’s contents and permissions against `manifest.json`. If setup reports `Package file mode changed`, refresh the [complete folder](https://github.com/bbishdotdev/ai-tools/tree/v4.3.1/bstack/release/bstack) or use the [offline installer](#from-a-download-or-clone).

From a target project, a folder-aware distributor can install that one entry:

```sh
npx skills@1.7.0 add /path/to/bstack --skill bstack --agent codex claude-code
```

Open your agent in the target repository. Catalogs that display `metadata.installMessage` show a reminder after adding the folder. Adding the folder alone does not run setup.

| Goal | Slash-command hosts | Codex |
| --- | --- | --- |
| Install and choose optional workflows | `/bstack` | `$bstack` |
| Install and check the project only | `/bstack install` | `$bstack install` |

Both modes install the bundled skills and run `doctor`. Guided setup then offers PR review, PR visuals and grilling model configuration. You can skip any or all of them. It reuses saved CLI wrappers and asks for missing commands when needed. The existing `/bstack setup` and `$bstack setup` commands still start guided setup.

After installation, use `bstack-setup` to configure or check the project. Start a fresh agent session if setup asks you to reload the new skills or hooks.

A distributor must copy the whole folder, including `manifest.json`, `scripts/`, and its other resources. Copying only `SKILL.md` is insufficient. The same setup works directly with a supported interpreter:

```sh
python3.12 /path/to/bstack/scripts/bstack.py install --project /path/to/project
python3.12 /path/to/project/.bstack/package/scripts/bstack.py doctor --project /path/to/project
```

Use any available Python 3.11 or newer. Setup validates that interpreter and saves its path locally, outside the shared installation record. `doctor`, `auto`, and `verification` preserve that local selection even when invoked through another interpreter. Rerun setup with a supported interpreter if the saved one moves or is removed. Virtual environments retain their own executable path. A fresh clone without a local selection discovers a compatible Python on PATH. Run installed examples from the project root. The shell launcher uses the same selection as hooks and disables bytecode writes. For installation and repair, substitute an installed Python 3.11+ executable in the examples.

The distributor owns its folder. BStack validates and copies that package into `.bstack/package/`, which the project controller owns. These copies are intentional: removing or updating the distributor's folder cannot silently change a configured project. Setup reports both locations, the installed version and manifest hash, and whether it copied the source. Running setup from the installed package reuses that copy. BStack does not search other managers' directories or delete their installations.

## Share an installation with your team

One maintainer runs setup, reviews its `sharing` report, and commits the portable installation. Include the package, `.bstack/config.json`, `.bstack/instructions.md`, generated skill entries and host bindings, and the managed project instructions and ignore rules. Review mixed host settings before committing them. Setup does not stage files. Check `sharing.installer_paths` and distributor lockfiles separately before staging.

Teammates clone the repository and start a fresh agent session there. The public skills and their instruction files already exist; they do not need to run project setup again. Install Python 3.11 or newer before starting an agent, even when automatic routing is off. Without it the PR guard can block Bash and MCP calls. Follow the [recovery instructions](#python-and-hooks) in a separate terminal. Hooks also require the host's normal trust. Credentials, personal model launch commands, local Python selection, workspace records, and review artifacts remain private.

Existing directory and instruction-file symlinks must use relative targets inside the repository. Setup reports incompatible links before changing the installation. It preserves compatible aliases and includes the required paths in the sharing report.

The `.bstack` ignore policy exposes only the shared installation files and keeps other contents private by default. Setup removes its own obsolete generated-file exclusions while preserving unrelated ignore rules. Check the `sharing` report for required files still hidden by those rules. Ignore rules cannot hide files already tracked in Git: review `sharing.tracked_private_paths` and remove private files from the index while keeping the local copies. Doctor reports sharing problems without editing files.

Claude's portable project hooks use `.claude/settings.json`. Upgrade moves only previously owned hooks from local settings and preserves unrelated entries in both files. Start a fresh session in each checkout; changing worktrees inside an existing Claude session is not covered by the setup check.

## With skills.sh

From the project where you want to use bstack, run:

```sh
npx skills add bbishdotdev/ai-tools --skill install-bstack
```

Choose your agent and project scope if prompted. Open your agent in that project, or start a fresh session if it was already running, and ask:

> Install bstack in this project.

Or invoke `$install-bstack` in Codex, `/install-bstack` in Claude Code or Cursor. The installer supports agent selection when you ask to install or upgrade bstack; you don't need to name a script or provide its flags.

Your agent runs the bundled installer, connects the selected tools, and checks the installation with `doctor`. New installs turn automatic engineering routing on and set project verification to `ask`. Use `--auto off` for manual routing, or `--verification off|ask|auto` to choose how verifiers are maintained. Upgrades preserve both settings and selected tools.

Ask "How do I use bstack?" or invoke `$bstack-guide` in Codex or `/bstack-guide` in slash-command hosts for a short walkthrough. It is also available while automatic engineering routing is off. If setup says a fresh session is required, use the guide there.

There are two steps: skills.sh downloads `install-bstack`; asking your agent to use it installs the full bstack package. skills.sh does not run setup automatically.

`bbishdotdev/ai-tools` is the source repository, and `install-bstack` is the skill selected from it. `npx skills add install-bstack` alone does not identify this repository. Keep `--skill install-bstack` so you don't have to choose from the development repository's individual skills. A broad install from `bbishdotdev/ai-tools/bstack` can list upstream and internal skills too; don't select all of those.

### Install a published version

The short command above reads the committed installer on `main`. It can include a prepared package before that version is published. To install a specific release through skills.sh, pin its tag. For example, to install 4.3.1:

```sh
npx skills add 'bbishdotdev/ai-tools#v4.3.1' --skill install-bstack
```

Then ask your agent to install bstack as usual. Use the tag of the release you want when upgrading, and review its [release notes](CHANGELOG.md). The release ZIP below provides the same versioned package without skills.sh. Neither route updates an installed project just because `main` changes.

### Install the installer once

To reuse `install-bstack` across projects, install just that skill at user scope:

```sh
npx skills add bbishdotdev/ai-tools --skill install-bstack -g
```

Select your agent tools when prompted. Then open an agent in any target repo and invoke `install-bstack` or ask it to install bstack. Start a fresh agent session if the newly installed skill isn't visible. The full bstack package still installs per repo. Global availability of the installer does not enable routing or install the full collection in every project.

### Claude desktop discovery

After installation or an upgrade that changes skill bindings, start a **new Code chat** in Claude desktop. An existing chat can retain its earlier skill list. Then type `/` to find the installed skills.

Claude also documents [`/reload-skills`](https://code.claude.com/docs/en/skills#edit-a-skill-during-a-session) to rescan skills in a running session. Use it inside the affected chat if that command is available; availability in the desktop build must be checked there. It refreshes the skill catalog, not bstack's routing instructions or hooks. Setup still reports when a fresh session is needed and does not reset the current chat automatically. Running another `claude` process cannot refresh the desktop chat you already have open.

Claude's [Code tab supports project skills and slash invocation](https://code.claude.com/docs/en/desktop#use-skills). If skills are still missing, check that the session runs in the same checkout where bstack was installed, with `claude` included in its configured hosts. The installer creates `.claude/skills/<name>` links to the project's shared skill entries. `doctor` validates those files; it does not verify the desktop command menu.

If BStack is installed in a home folder or parent workspace, that does not configure every Git repo beneath it. Claude can read a parent `CLAUDE.md` while the child repo has no BStack skills or auto hook, which looks like partial routing. Run the installer for the **child Git repo root** and check that repo's `doctor`. A globally installed `install-bstack` skill can do this from a Code chat opened in the repo; it copies its bundled package there. From an already installed parent package, the equivalent commands are:

```sh
sh /path/to/parent/.bstack/package/runtime/launch.sh /path/to/parent scripts/bstack.py setup --project /path/to/repo --hosts claude
sh /path/to/repo/.bstack/package/runtime/launch.sh /path/to/repo scripts/bstack.py doctor --project /path/to/repo
```

Start a fresh Code chat rooted in that repo afterward. The parent can serve as a package source, but the child keeps its own copy and bindings. This is also the supported path when several repos share one parent workspace.

A separate worktree, cloud session, or SSH host receives the committed installation with its checkout. Its local runtime, credentials, and trust remain separate. Copying only `.bstack/config.json` is insufficient; its package and owned bindings must travel with it. Regular Chat and Cowork are separate environments and are not covered by this project installer.

### Check a host after installation

Run the installed `doctor` first, then start a fresh session in the project. For Amp, run `amp skills list --json` there and look for a BStack entry such as `how`; Amp's own `reload_skills` tool can rescan an existing thread. For Copilot CLI, run `copilot skill list`; in VS Code with Copilot, open the Skills customization view or type `/skills` in a Local chat. These are native discovery checks, not proof of automatic routing. Amp loads `.amp/plugins/bstack.ts`; `amp plugins list` should show it active. Copilot runs `.github/hooks/bstack.json` only after you trust the folder.

OpenCode 1.x loads `.opencode/plugins/bstack.js`; check `opencode debug config`. Its `--pure` flag skips plugins. OpenCode 2.x loads `.opencode/plugins/bstack/index.js`. The installed `doctor` checks both files. Check the [compatibility matrix](README.md#tool-compatibility) for what has been exercised.

## From a download or clone

[Download bstack](https://github.com/bbishdotdev/ai-tools/releases/latest) and choose the `bstack-<version>.zip` asset. Extract it to get one `bstack/` folder. The automatic source ZIP and tarball on that page contain the development repository; the named bstack ZIP contains the ready-to-use installer.

Ask your agent:

> Read SKILL.md in the extracted bstack folder and install bstack into my project at /path/to/my-project.

Or, from that extracted folder, run:

```sh
python3.11 install.py --project /path/to/my-project
```

The project directory must already exist. Add `--hosts codex claude cursor grok amp copilot opencode`, with only the tools you want, to choose hosts. Without this flag, a new install configures Codex, Claude Code, Cursor, and Grok; an upgrade preserves its existing selection. Select Amp, Copilot, and OpenCode explicitly. Each gets its native binding: an Amp plugin, Copilot hooks, or an OpenCode plugin. You can pass `--auto off` and `--verification off|ask|auto` at install time.

The installer checks the bundled files, copies the package into `.bstack/package/`, creates the skill bindings, and runs `doctor`. Setup needs Python 3.11+ but no npm, skills.sh, Git, or network. You can remove the downloaded folder afterward. Start a fresh agent session when the result requests it. Automatic routing is on for a new install and can be turned off; shared memory remains optional.

To check a download before extracting it, save `SHA256SUMS` beside the ZIP and run `sha256sum -c SHA256SUMS` on Linux, or `shasum -a 256 -c SHA256SUMS` on macOS. Both assets come from the same release.

### Use a clone or source archive

The repository includes the same installer. From the ai-tools folder, run:

```sh
python3.11 bstack/release/skills-sh/install-bstack/install.py --project /path/to/my-project
```

Or ask your agent to read `bstack/release/skills-sh/install-bstack/SKILL.md` and install into the target project. Despite the directory name, this is a local Python installer; it does not call skills.sh. You can also transfer just the complete `install-bstack/` folder. Keep its `assets/` and `scripts/` alongside `install.py`.

### Local skills.sh sources

The complete folder route above needs no archive. The release also includes a dedicated `install-bstack` transport skill containing an archive of the complete package. The installer unpacks that archive into the same canonical layout as the offline route.

For a local checkout, the following explicit commands use the skills.sh version tested by the verification harness. Run them from the consumer project and select the hosts you need:

```sh
npx skills@1.7.0 add /path/to/ai-tools/bstack/release/skills-sh \
  --skill install-bstack --agent codex claude-code cursor grok
python3.11 .agents/skills/install-bstack/install.py \
  --project "$PWD" --hosts codex claude cursor grok
```

skills.sh supports its default host links and `--copy`; both transport the same archive. The second command is required because skills.sh does not execute setup. Keep the installer folder intact so skills.sh can update or remove it normally. The installed package operates independently of that archive.

Check for an existing `install-bstack` skill before using a third-party installer. The bstack controller cannot protect a file that another installer overwrites first. It refuses collisions while creating its own package and bindings.

## Project instructions

Setup writes the seven-rule [bstack baseline](shared/references/baseline-agents.md) directly into a managed block in `AGENTS.md`. When Claude is selected and the project has no `CLAUDE.md`, setup creates one that only imports `AGENTS.md`, so the baseline lives in one place. An existing `CLAUDE.md`, and one from an earlier BStack install, gets the managed block. Existing project instructions stay intact. A `CLAUDE.md` link to `AGENTS.md` keeps one shared block. Baseline rules apply even when automatic routing is off.

Keep project-specific guidance outside `<!-- bstack:begin -->` and `<!-- bstack:end -->`. Updates replace only the owned block; uninstall removes it and preserves your guidance. A repository with only `CLAUDE.md` also gets `AGENTS.md` so the other tools have a shared entry. Setup does not stage or commit these project files. Review new root instruction files and commit them if they should travel with the repository; until then, Git lists them as untracked.

If an owned `AGENTS.md` or `CLAUDE.md` is missing on upgrade, the installer recreates its managed block and reports which file was rebuilt. Bstack does not keep the surrounding project text, so recover any lost guidance from Git or a backup. An existing file with a changed or removed managed block remains a conflict; setup will not overwrite it.

Setup does not run any tool's native init. The baseline is enough to finish installation. You can then ask your agent to inspect the repository and add project-specific guidance outside the block, or use your tool's init if available. Preserve the block and check afterward:

```sh
sh .bstack/package/runtime/launch.sh . scripts/bstack.py doctor --project "$PWD"
```

If another tool changes or removes a managed block, `doctor` reports it and setup refuses to overwrite the conflict. Ask your agent to preserve the new project text, restore the exact block recorded in `.bstack/config.json`, and rerun setup. This checks the file contents; it cannot prevent another tool from editing them or prove that an agent followed the instructions.

## Check optional model workflows

Normal `doctor` checks package integrity and owned bindings before starting each selected host's exact hook command in a harmless probe mode. It checks imports and local Python readiness without routing, model calls, or verification receipts. Native host loading, trust, and reminder delivery remain separate checks. It lists available CLI launchers and resolves the workflow's model settings without sending model prompts. Missing optional CLIs do not block basic BStack use.

For a full setup, your agent offers PR review, PR visuals, and grilling model configuration. Before you keep or change PR review settings, it shows the CLI, exact model, and effort for both reviewers and the final checker, including project overrides. PR visuals have their own check; their model does not determine the PR's creator attribution.

You can save and test the grilling interviewer and respondent for later while keeping work human-guided. Setup does not enable autonomous answers or start an interview. Each autonomous run still needs your explicit request or scoped delegation. Basic installation and manual work need no optional model configuration.

Live checks send small model requests and may incur usage. They do not start a review, create a PR, or run an interview. Check each workflow you plan to use:

```sh
sh .bstack/package/runtime/launch.sh . scripts/bstack.py doctor --project "$PWD" --live --workflow review-pr
sh .bstack/package/runtime/launch.sh . scripts/bstack.py doctor --project "$PWD" --live --workflow grilling
sh .bstack/package/runtime/launch.sh . scripts/bstack.py doctor --project "$PWD" --live --workflow to-pr
```

The live check sends a short prompt to the configured model for each role. A failed role blocks that workflow and reports the failed step and next check. Setup reports each selected workflow separately as passed, not checked, or blocked. The PR review runner also checks its roles before a new full review. Autonomous grilling's normal preflight checks its CLI roles before planning writes. The `to-pr` check proves Codex can answer a text prompt; its image tool and the final picture still need a real visual attempt.

### How the agent works with GitHub

Ask for a PR, review or reply as usual. `to-pr`, `review-pr` and `resolve-pr` choose a permitted method for each operation. A PR can use the CLI for reads, MCP for creation, REST for evidence and GraphQL to mark it ready. The agent checks which tools this session exposes. Setup can check capabilities without creating a test PR.

A verified method gets priority for that operation for 14 days. Local hints in `.bstack/publication/routes/` contain only the method and timestamp. They expire and never override a restriction. When a method is unavailable, the helper tries an eligible alternative. If a write might have reached GitHub, resume the same bundle or run so it can check for the effect before sending more work. See [GitHub method selection](engineering/to-pr/references/publishing.md#select-methods-for-github-operations).

A configured [local GitHub MCP server](engineering/to-pr/references/host-bridge.md#use-an-approved-local-server) can send the prepared body and read full results without a manual handoff. With no saved preference, BStack tries an available advertised MCP writer first and keeps reads independent. A host-only connector still needs the agent to call its tools.

### Restrict GitHub writes

By default BStack chooses a working method for each operation. If the repository restricts writes, check the policy **before the first publication after an upgrade**. Run the controller from the project root and commit the resulting `.bstack/config.json` with the installation. Existing restrictions survive upgrades. Put write restrictions in the shared configuration. Review and reply commands reject misplaced restrictions in private `.bstack/review.json`.

```sh
sh .bstack/package/runtime/launch.sh . scripts/bstack.py github-writes status
```

Use `github-writes off` for local preparation, reads and previews only. Use `github-writes mcp` to require MCP for every BStack GitHub write, including reviews, replies and artifacts. Reads stay independent. Neither setting permits a separate host upload. Credentials and hook trust stay local.

For a narrower policy, `github-writes auto --allow create=rest,mcp --allow body=mcp --allow attach=off` limits creation and body edits and disables attachments. Any limit on `attach` also blocks a separate host upload. Limits on unrelated operations leave uploads alone. Each change replaces the previous policy. Plain `github-writes auto` clears all restrictions. A cached method or command-line override cannot relax the project policy. These rules apply to BStack helpers only.

### PR images and supporting evidence

The agent can attach images inline, use an authorized uploader, reuse verified HTTPS links, or link to a commit-specific report in the PR’s **Artifacts** tab. The report can embed PNG, JPEG or WebP images. A Markdown report can supplement the briefing. The helper checks the author, commit and exact contents before linking an artifact. Required screenshots keep publication incomplete until delivery is verified. PR-only images stay out of Git history.

If delivery needs [GitHub’s preview](https://docs.github.com/en/pull-requests/reference/pull-request-artifacts), open your profile picture in the upper right, choose **Feature preview**, then **Pull Request Artifacts** and **Enable**. Availability depends on the host, account and organization. The MCP server also needs the right tools and schemas. A Markdown-only server cannot deliver embedded images. See [image delivery](engineering/to-pr/references/publishing.md#deliver-evidence).

In the doctor report, check each model client’s `cli`, launcher `command` and `source`. A wrapper such as `env` can launch the selected client. Its arguments stay private. Review roles come from the current checkout or defaults. Launchers and grilling roles can come from the workspace owner.

Review source acquisition is separate from GitHub method selection. MCP review can use the project's local Git objects, so the required revisions and history must already be available. An explicitly selected ordinary Git connection can fetch them in bulk. Neither source path requires gh. Private `.bstack/review.json` can retain preferences; the agent can override methods for publication without changing the saved assessment or rerunning models. See [review setup](engineering/review-pr/references/running.md#github-connection-and-source).

The headless reviewers retain each CLI's own read-only tools inside a pinned snapshot of the PR, so they can search and read every file, including unchanged callers. Reviewer sessions have no MCP connection. BStack does not sandbox the reviewer CLIs; see the security notes before reviewing PRs from people you do not trust. Run the review runner's `doctor --live` to check logins, selected models, and snapshot access. The safety preflight still runs first. Optional app or test execution needs a separately configured, credential-free runtime worker.

Before the first live check, setup reuses saved launch commands or asks how you run each required CLI headlessly. Type the command you use in your terminal for each tool. BStack supplies the prompt, model, and output flags where `{args}` appears. To save or change a command yourself:

```sh
sh .bstack/package/runtime/launch.sh . shared/model_cli.py --project "$PWD" configure \
  --cli <name> --command '<your command> {args}'
sh .bstack/package/runtime/launch.sh . scripts/bstack.py doctor --project "$PWD" --live --workflow review-pr
```

`{args}` is one argument slot. BStack passes the normal CLI flags there as separate arguments; it never evaluates this setting as shell code. The private `.bstack/model-clis.json` file stays out of Git. You can configure Codex, Claude, Cursor, and Grok separately. Only the workflows that use a CLI need its launcher. After changing a launcher, rerun the live check. BStack does not silently retry the plain binary or switch models after a failure.

### Use the same wrapper in another working directory

For a headless Arena candidate or judge, use the checkout where you configured the CLI as `--project`. Pass the candidate directory with `run --cwd`. For example, with the candidate path and model already selected, this reads a proposal request from standard input:

```sh
sh .bstack/package/runtime/launch.sh . shared/model_cli.py --project "$PWD" run \
  --cli claude --cwd "$candidate" -- --print --tools "" --model "$model"
```

Omit `--cwd` to run in the setup checkout. The directory changes where the CLI starts. The original project still supplies the wrapper. Use absolute paths for wrapper arguments that refer to files. PR review and grilling role choices stay separate. Native host subagents do not start a CLI.

Launchers must preserve arguments, stdin, output file locations, and the CLI's exit status. Reserve stdout for the CLI response; send launcher messages to stderr or disable them. Claude checks require one complete successful JSON response with the requested answer type. Extra text or a malformed response fails even when the command exits successfully.

The review live doctor uses the reviewers' command, permitted environment, restrictions, and response parser. A generic text probe does not establish review readiness. Failed calls report the step, available exit status, and a bounded, redacted cause. Use that cause to choose the next check; describe a failure as authentication-related only when the reported error supports it.

Claude headless calls load user authentication and provider settings while restricting model tools and excluding project settings. If your normal command authenticates but BStack's call does not, check the saved command and launch settings. That failure does not mean you were logged out. Live checks verify the configured combination; they do not prove every custom wrapper or CLI version works.

Keep credentials in the CLI's normal login or environment, not in the saved command template.
If the wrapper executable lives in the project, a relative executable path is resolved from the project root. Use absolute paths for any separate script files passed to that executable.

The headless model launcher covers Codex, Claude Code, Cursor, and Grok. Amp, Copilot, and OpenCode have native project bindings, but are not shared headless model-launcher or review-model adapters. Their native discovery checks are described above.

## Installed layout

```text
your-project/
  .bstack/
    package/
      engineering/
        how/INSTRUCTIONS.md
        architect/INSTRUCTIONS.md
        poteto-mode/INSTRUCTIONS.md
        principles/              # Internal, loaded on demand
        ...
      sdlc/
        wayfinder/INSTRUCTIONS.md
        to-spec/INSTRUCTIONS.md
        to-tickets/INSTRUCTIONS.md
        ...
      shared/
        router/                  # Internal bstack policy
        unslop/INSTRUCTIONS.md
        bstack-setup/INSTRUCTIONS.md
        bstack-auto/INSTRUCTIONS.md
        verify-bstack/INSTRUCTIONS.md
        handoff/INSTRUCTIONS.md
        memory/                  # Optional user-runtime payload, not a project skill
        workflow.py
        references/
      workspace/                 # CLI, Python core and compiled app
      scripts/bstack.py
      manifest.json
      ATTRIBUTION.md
    config.json
    instructions.md
    python.path                  # Optional local interpreter, ignored
    workspace/                   # Private work, separate from package
  .agents/skills/
    how/SKILL.md                  # Points to the packaged how skill
    architect/SKILL.md
    poteto-mode/SKILL.md
    ...                          # One entry per public skill in manifest.json
  .claude/skills/                 # Per-skill links to .agents/skills
  .cursor/skills/                 # Same shared entries
  .grok/skills/                   # Same shared entries
  AGENTS.md
  CLAUDE.md
```

Each public entry is a small binding to its exact packaged skill. Hosts can discover the individual names without loading all their instruction bodies. The full skills and supporting files live once in the package. Principles have no public skill entry; the active skill loads relevant principles and playbooks as needed.

The generated release groups skills into engineering, SDLC and shared buckets and includes the GitHub PR template and publishing helper. Its private memory payload installs separately when requested. Frozen `upstream/` snapshots remain development inputs and are not installed as a second collection.

## Optional shared memory

After installing bstack, ask:

> Use bstack-setup to enable shared personal memory on this machine.

The agent previews user-wide configuration, then applies the unchanged plan within your setup authorization. To inspect the plan yourself, run `sh .bstack/package/runtime/launch.sh . scripts/bstack.py memory setup`. Apply it with `memory setup --apply-plan <digest>` and check `memory status`.

The runtime is copied to `~/.local/share/bstack/memory/runtime/`. It survives removing the source, installer, or project. Codex and Claude use native files; Cursor uses a labeled file bridge. Grok has no memory adapter. Existing notes and unrelated settings are preserved, and setup adds no personal notes.

Memory setup is independent of auto routing. It can enable native memory use and select a shared Claude directory, so review those changes. Existing source-linked `~/Work` installs are detected and left unchanged; migration is not automatic. See [memory setup and limits](shared/memory.md).

## Direct skills and automatic routing

Invoke `$how` in Codex or `/how` in slash-command hosts. This selects the how workflow and bstack's policy without first entering Poteto Mode. Other public skills work the same way. Invoke `poteto-mode` when you want its router to select a full engineering workflow.

New installs enable automatic engineering routing. You can still invoke a named skill directly to load its instructions and relevant dependencies. Poteto Mode selects a full engineering workflow. Customized unslop stays active for prose. Use `bstack-auto on`, `off`, or `status` to control automatic routing. Invoking `bstack-auto` without an argument shows those choices without running a command. You can also use the controller directly:

```sh
sh .bstack/package/runtime/launch.sh . scripts/bstack.py auto on --project "$PWD"
sh .bstack/package/runtime/launch.sh . scripts/bstack.py auto status --project "$PWD"
sh .bstack/package/runtime/launch.sh . scripts/bstack.py auto off --project "$PWD"
sh .bstack/package/runtime/launch.sh . scripts/bstack.py doctor --project "$PWD"
```

Setup preserves other instructions and configuration. Auto mode, verification mode, and selected hosts are repository choices in `.bstack/config.json`; changing them changes shared project files. Auto hooks send a short router reminder; they do not add the full engineering corpus to every turn. Start a fresh session after bindings change; disabling auto cannot remove instructions already in a conversation. Checking status or repeating an unchanged mode does not require a fresh session.

When automatic routing is enabled for Codex, review its hooks by opening `codex` in a terminal in the project directory, then entering `/hooks` inside that CLI. `/hooks` is not a desktop chat command. Setup does not grant or inspect hook trust. `auto status` confirms the saved mode, not live hook execution or router delivery. With auto off, bstack keeps its PR creation guard for every selected host, so Codex hook trust may still need review. Amp and OpenCode load their native plugins; Copilot loads its hook configuration after folder trust. See [Codex hook review](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks).

Cursor and Grok's after-tool reminders do not provide first-tool or tool-free prompt injection.

## Update, migrate, and remove

### Python and hooks

On a fresh clone, BStack can use Python 3.11+ on PATH. A local `.bstack/python.path` is optional. Doctor compares the interpreter each hook actually starts with the one the launcher selected. A launcher and its executable can have different paths.

When Python 3.11+ is missing and no preference is saved, Claude Code and Codex can run common commands such as `git status`, `make`, `go test ./...` and `npm test`, plus selected MCP reads, if Python 3.8+ or Node can parse the hook input. The guard still blocks direct PR writes, shell chains and unknown commands. Run build scripts only in trusted projects. A broken saved preference or no usable parser keeps the guard closed. Install Python 3.11 or newer in a terminal outside Claude Code. From the repository root, run `python3.11 -B .bstack/package/scripts/bstack.py setup` with the installed interpreter, then restart Claude Code. After an upgrade, start a fresh session in the same checkout so the current hooks capture model attribution.

After pulling a shared installation over an older local copy, run setup in the affected checkout if a reminder or doctor reports obsolete files. Use an installed Python 3.11 or newer in place of `python3.11`:

```sh
python3.11 -B .bstack/package/scripts/bstack.py setup
sh .bstack/package/runtime/launch.sh . scripts/bstack.py doctor
```

Setup can retire exact, untracked 3.5.1 leftovers and move recognized Python caches to private backups under `.bstack/`. It leaves unrelated files alone. Review unexpected files before moving them outside the package. A regular `.DS_Store` file needs no repair. If doctor reports a binding conflict, look at `binding_issues` for the cause, file, checkout and remedy. A worktree can inherit stale local hooks from the main checkout. In the affected checkout, after upgrading the shared installation, preview cleanup and review the listed events before applying it. Cleanup can remove recognized private entries even if their original generated scripts remain. It leaves those scripts and unrelated settings in place. A blocked preview explains which files need inspection.

```sh
sh .bstack/package/runtime/launch.sh . scripts/bstack.py cleanup-claude-hooks
sh .bstack/package/runtime/launch.sh . scripts/bstack.py cleanup-claude-hooks --apply
```

Cleanup only removes recognized, inactive hooks in that checkout’s untracked local settings. It refuses ambiguous entries and active legacy installations. Restart the agent after cleanup.

Setup retires recognized legacy Claude hooks in `.claude/settings.local.json` while keeping personal settings private. Check `claude_hook_warnings` and `sharing.local_claude_hooks` for ambiguous entries and `sharing.tracked_private_paths` for files Git already tracks. Review those files before committing.

BStack 4.0 replaces `setup-bstack` with `bstack-setup`. Update saved commands and project guidance to the new name. The installer removes the old entries it owns; it preserves unrelated files in those directories. There is no compatibility alias. Start a fresh agent session after upgrading so its skill list reflects the change.

For a 2.0 upgrade, first read the [3.0.0 security change](release-notes/3.0.0.md#breaking-changes). Static review no longer requires an external model worker. Keep an explicit vetted worker if you rely on OS isolation, and retest it with `doctor --live`; the bundled tool restrictions do not provide that boundary.

Refresh the installer first, then run it again for the target project. If you used skills.sh, repeat the same `npx skills add ... --skill install-bstack` command from [above](#with-skillssh), with the new tag if you pin releases. Use `-g` again if your installer is user-scoped. Then ask your agent: "Use install-bstack to upgrade this project." If you installed from a release ZIP or clone, get the newer bundle and run its `install.py --project <project-root>`. Updating the installer skill alone does not update the project package.

The [workspace app](workspace/README.md) runs from `.bstack/package/workspace/cli.py`. Initialize it once with `--project <project-root> init`, then use `serve` for the browser or `call` for agent operations. Private work survives package updates and removal. Stop old workspace servers and writers before upgrading the runtime; the new core backs up and migrates existing stores on discovery.

Planning and tickets each default to local and have [independent provider settings](shared/references/work-adapters.md). External providers are not yet implemented. Manual work needs no role configuration; autonomous grilling follows the [decision-authority preflight](shared/references/decision-authority.md).

Project verification has its own setting. `ask` proposes the affected `verify-<app>` change during feature or bug work, `auto` maintains that path as part of authorized work, and `off` leaves the verifier alone unless requested. New installs default to `ask`; upgrades preserve the prior choice. These settings do not change normal test expectations. Use `sh .bstack/package/runtime/launch.sh . scripts/bstack.py verification status --project "$PWD"` to inspect it. The [verification policy](shared/references/verification-policy.md) describes when to create, update, or skip a verifier. The [setup map](shared/references/setup-requirements.md) explains optional tools only when a workflow needs them.

The installer checks the owned package, preserves auto preference and selected hosts, runs `doctor`, and rolls back on installation errors. Modified or unowned files stop the update. Read the result before starting a new agent session; `doctor` checks files, bindings, and command startup; fresh native sessions establish skill selection and hook delivery. The installed version is in `.bstack/package/manifest.json`.

Existing offline installs under `.agents/skills/poteto-mode/` migrate to `.bstack/package/` after their integrity and ownership checks pass. Existing third-party-distributed Poteto Mode folders are not adopted or deleted; resolve those conflicts through their distributor before installing the new package.

Run `sh .bstack/package/runtime/launch.sh . scripts/bstack.py uninstall --project "$PWD"` to remove the verified owned package and bindings. Private work and independently distributed installer skills remain. Remove `install-bstack` through its distributor if desired.

Upgrade an older local installation in its original checkout before sharing it. The installer checks its existing ownership records, replaces the owned machine-specific bindings with portable ones, and keeps the interpreter selection local. Review and commit the resulting shared files. Copying old absolute-path bindings into another checkout does not establish ownership and is not a migration path.

Uninstall removes shared project files. Commit those removals when removing BStack for the team; it is not a personal opt-out that leaves the repository installation unchanged.

Optional helper programs still require their own runtimes or authorized external services. Installation does not provision them. See [maintainer verification](shared/skills/verify-bstack/SKILL.md) and [upstream ownership](UPSTREAM.md).
