# bstack changelog

User-visible changes collect under **Unreleased** until a version is published. Each release has one notes file, also used as its GitHub Release description. See [release preparation](RELEASING.md) and the [notes template](release-notes/TEMPLATE.md).

## Unreleased

- PR review uses GPT-6.3 Astra at high effort by default for the Codex reviewer. The changed-path warning starts above 2,500. Projects can require a human for committed `.bstack/` changes.
- Projects can turn GitHub writes off or limit each operation. Publication checks incomplete readbacks, stops on unclear access denials and reports local evidence when image delivery is unavailable.
- The file bridge can collect MCP results through Claude Code and Codex hooks. Timeline replies use each connector’s own tool. Direct Python preparation with `-B` retains attribution.
- Timestamp-only updates no longer invalidate other PR scans. Preparation can allow specific issue trackers to link ticket keys.
- Basic diagnostics remain available with a fallback parser when Python 3.11+ is missing. Legacy Claude hook cleanup recognizes leftover generated scripts.

## Published releases

| Version | Date | Notes |
| --- | --- | --- |
| [4.3.0](https://github.com/bbishdotdev/ai-tools/releases/tag/v4.3.0) | 2026-12-17 | [Choose a GitHub method for each PR step and verify evidence](release-notes/4.3.0.md) |
| [4.2.4](https://github.com/bbishdotdev/ai-tools/releases/tag/v4.2.4) | 2026-12-16 | [Repair shared upgrades and respect project settings](release-notes/4.2.4.md) |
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
