# bstack changelog

User-visible changes collect under **Unreleased** until a version is published. Each release has one notes file, also used as its GitHub Release description. See [release preparation](RELEASING.md) and the [notes template](release-notes/TEMPLATE.md).

## Unreleased

- Setup repairs verified leftovers after a shared upgrade and reports installer folders separately. Doctor identifies legacy Claude hooks across worktrees and shows where model settings came from.
- Installed helpers reuse the hooks’ Python selection. The file bridge leaves the package clean, and recovery guidance works when the default Python is too old.
- Projects can require MCP for GitHub writes while keeping their chosen read methods. The PR helper can change an owned PR’s draft status after publication. Overlap warnings no longer repeat its draft state.
- Writing guidance follows the author and audience. Comment cleanup preserves project documentation and tool directives. Managed Markdown blocks include a blank line after existing text.

## Published releases

| Version | Date | Notes |
| --- | --- | --- |
| [4.2.3](https://github.com/bbishdotdev/ai-tools/releases/tag/v4.2.3) | 2026-12-16 | [Preserve script permissions during folder installs](release-notes/4.2.3.md) |
| [4.2.2](https://github.com/bbishdotdev/ai-tools/releases/tag/v4.2.2) | 2026-12-15 | [Start guided setup from the BStack folder skill](release-notes/4.2.2.md) |
| [4.2.1](https://github.com/bbishdotdev/ai-tools/releases/tag/v4.2.1) | 2026-12-15 | [Install BStack as one catalog entry](release-notes/4.2.1.md) |
| [4.2.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v4.2.0) | 2026-12-15 | [Repository audits, shared CLI wrappers and safer draft recovery](release-notes/4.2.0.md) |
| [4.1.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v4.1.0) | 2026-12-14 | [Faster PR scans, clearer prompts and paired evaluations](release-notes/4.1.0.md) |
| [4.0.1](https://github.com/bbishdotdev/ai-tools/releases/tag/v4.0.1) | 2026-12-12 | [Keep reviews running when discussion or CI changes](release-notes/4.0.1.md) |
| [4.0.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v4.0.0) | 2026-12-11 | [Shared repository setup and publication routes](release-notes/4.0.0.md) |
| [3.5.1](https://github.com/bbishdotdev/ai-tools/releases/tag/v3.5.1) | 2026-11-23 | [Codex reviewer restrictions restored](release-notes/3.5.1.md) |
| [3.5.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v3.5.0) | 2026-11-20 | [PR review without an MCP server](release-notes/3.5.0.md) |
| [3.4.1](https://github.com/bbishdotdev/ai-tools/releases/tag/v3.4.1) | 2026-11-17 | [Clearer setup and corrected PR workflow checks](release-notes/3.4.1.md) |
| [3.4.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v3.4.0) | 2026-11-10 | [Complete-folder installs and reliable local hooks](release-notes/3.4.0.md) |
| [3.3.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v3.3.0) | 2026-11-06 | [Automatic model attribution for pull requests](release-notes/3.3.0.md) |
| [3.2.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v3.2.0) | 2026-11-02 | [Measured desktop support and a computer-use verification kit](release-notes/3.2.0.md) |
| [3.1.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v3.1.0) | 2026-10-29 | [Measured CLI compatibility and native workflow guards](release-notes/3.1.0.md) |
| [3.0.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v3.0.0) | 2026-10-26 | [Portable review tools and clearer feedback](release-notes/3.0.0.md) |
| [2.0.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v2.0.0) | 2026-10-23 | [Safer PR reviews and portable setup](release-notes/2.0.0.md) |
| [1.0.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v1.0.0) | 2026-10-19 | [Browsable guide, project PR policy, and clearer setup](release-notes/1.0.0.md) |
| [0.8.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v0.8.0) | 2026-10-10 | [Scoped PR feedback and safer upgrades](release-notes/0.8.0.md) |
| [0.7.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v0.7.0) | 2026-10-10 | [Independent PR review and clearer PR visuals](release-notes/0.7.0.md) |
| [0.6.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v0.6.0) | 2026-10-07 | [Seven-rule baseline for project agents](release-notes/0.6.0.md) |
| [0.5.1](https://github.com/bbishdotdev/ai-tools/releases/tag/v0.5.1) | 2026-09-29 | [Module documentation and source credits](release-notes/0.5.1.md) |
| [0.5.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v0.5.0) | 2026-09-29 | [Shared architecture decisions and ADR discovery](release-notes/0.5.0.md) |
| [0.4.2](https://github.com/bbishdotdev/ai-tools/releases/tag/v0.4.2) | 2026-09-29 | [Downloadable installers, setup guidance, and Atlas improvements](release-notes/0.4.2.md) |

0.4.2 is the first formal GitHub Release. Earlier development is recorded in Git history.
