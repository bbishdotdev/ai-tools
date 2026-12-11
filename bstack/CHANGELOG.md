# bstack changelog

User-visible changes collect under **Unreleased** until a version is published. Each release has one notes file, also used as its GitHub Release description. See [release preparation](RELEASING.md) and the [notes template](release-notes/TEMPLATE.md).

## Unreleased

- Repository installations can be committed for teammates. Portable skills, package files, and project defaults survive cloning; interpreter choices and private work stay local. Existing installations migrate through the newer installer.
- `bstack-setup` replaces `setup-bstack`. Upgrades remove the old owned skill entry. The complete-folder bootstrap handles `/bstack setup` in one invocation and declares optional relative-path skill dependencies for supporting importers.
- Bundled helper startup preserves package integrity. Setup collision errors include resolved paths and leave existing project files untouched.
- Model checks validate complete CLI responses before accepting an answer. Review launches preserve user identity and report bounded, redacted failure details.
- Setup asks you to type the command you use for each model CLI and no longer shows sample commands.
- Codex reviewers again start with connected apps, plugins, browser and computer use, subagents, hooks, memories, goals, image tools, and skill discovery turned off. 3.5.0 dropped that list along with the MCP browser. The shell stays on because Codex has no other way to read files.
- Commands a Codex reviewer runs no longer see provider credentials from the environment, and each reviewer CLI starts without the other provider's variables.
- The security overview says a passing live doctor does not prove reads are contained.
## Published releases

| Version | Date | Notes |
| --- | --- | --- |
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
