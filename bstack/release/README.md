# bstack release

Version 4.0.0. The [bstack package](bstack/README.md) contains the engineering, SDLC and shared skills, local workspace app, internal references, controller, and notices.

## Quick start from GitHub

From your project, run:

```sh
npx skills add bbishdotdev/ai-tools --skill install-bstack
```

Choose your agent and project scope if prompted. Then open your agent in that project and ask:

> Install bstack in this project.

Or invoke `$install-bstack` in Codex, `/install-bstack` in Claude Code or Cursor. If the skill does not appear, start a fresh session in the same project.

skills.sh downloads the [installer skill](skills-sh/install-bstack/SKILL.md); your agent runs it to install the full bundled package. Keep both the repository name and `--skill install-bstack` in the command. New installs enable automatic routing; upgrades keep the saved choice. After `doctor` succeeds, the agent explains how to turn routing off or back on. Python 3.11+ on POSIX is required.

For reuse across projects, add `-g` to install only the installer skill at user scope. Invoke it from each target project; the full bstack package remains project-local.

## Distribute the complete folder

Copy `bstack/` intact into a skill catalog and select its `bstack` entry, then invoke `/bstack setup` or `$bstack setup`. That invocation completes installation and the requested setup. After installation, use `bstack-setup` to configure or check the project. The root skill declares optional relative-path dependencies for importers that support them. Other importers can use the same bootstrap invocation. Keep the complete folder; dependency metadata does not execute setup or grant host trust. No archive is required.

Run `python3.12 bstack/scripts/bstack.py install --project <project-root>` directly if preferred, using any Python 3.11+ interpreter. One maintainer can commit the portable package, skill entries, project defaults, and host bindings after reviewing the installer's sharing report. Teammates receive them when cloning without repeating repository setup. Local Python selection, model launch commands, credentials, host trust, and work records remain individual.

## Install this release offline

From this release directory, run `python3 skills-sh/install-bstack/install.py --project <project-root>`. Add `--hosts` with the tools you want. The installer creates `.bstack/package/`, binds the public skills, and runs `doctor`. This route needs no npm, skills.sh, Git, or network access.

Both methods install the reviewed bundled files without fetching upstream. Native plugin managers and desktop apps are not validated by these CLI installers.
