# bstack changelog

User-visible changes collect under **Unreleased** until a version is published. Each release has one notes file, also used as its GitHub Release description. See [release preparation](RELEASING.md) and the [notes template](release-notes/TEMPLATE.md).

## Unreleased

- Ask `reframe` to put a rough idea into the language of the problem. Ask `sharpen` to turn it into a prompt with a method and a checkable outcome. You can use them separately or together. Neither runs the task.
- `review-pr` checks the change against closing issues such as `Fixes #42` and relevant committed specs. A follow-up rechecks the full diff if linked requirements change.
- BStack preserves the login GitHub returns when publishing PRs and reviews. It still checks the account and target before writing.
- Eval pairs the same tasks and models against an unchanged baseline. It checks unrelated requests, looks for leaked answers or instructions and grades observable outcomes before asking a judge.
- Use `benchmark-checklist` to catch fast failures and skipped work. Perf issue and Hillclimb now check completed work, errors, bottlenecks and the spread across runs.
- Local review separates committed changes from staged, unstaged and relevant new files. It checks requirements and engineering standards separately before PR preparation.
- `reflect` checks whether existing automation ran and asks for a replay of a real mistake. `recall` highlights decisions that still need you.
- Verifier creation checks migrations, seed data and readiness from empty disposable storage. It records which setup steps a substitute environment skipped.
- Domain modeling recognizes both `GLOSSARY.md` and `CONTEXT.md` with their maps. Handoffs include a timestamp and ask the next session to refresh mutable state.

## Published releases

| Version | Date | Notes |
| --- | --- | --- |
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
