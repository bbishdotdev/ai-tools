# PR creation guard

The installed host hook should redirect a direct shell `gh pr create` or body-replacing `gh pr edit` to `to-pr`, even when automatic routing is off. Codex and Claude Code also register their `PreToolUse` guard for these exact MCP tool names:

- `mcp__github__create_pull_request`: deny creation, including draft PRs.
- `mcp__github__update_pull_request`: deny when the arguments contain `body`, including an empty string.

These names use the [GitHub MCP server's tools](https://github.com/github/github-mcp-server) with the server configured as `github`. They follow the documented [Codex](https://learn.chatgpt.com/docs/hooks#pretooluse) and [Claude Code](https://code.claude.com/docs/en/hooks#match-mcp-tools) hook naming. Other server names and connector-specific tool names are outside this binding. Other hosts retain their shell guard.

The message must direct the agent to `to-pr` and its helper. Metadata-only edits, reads, comments, reviews, and unrelated tool names should pass. A package doctor result proves only that the hook binding exists.

Run `bstack/scripts/test_pr_guard.py` for shell and MCP payload behavior, then the router installer tests for generated bindings. In disposable installed projects, inspect the generated host configuration with automatic routing both on and off. The MCP tests use offline hook payloads; they do not establish native host delivery or hook trust.

For a native MCP check, connect an inert fixture server named `github` that exposes `create_pull_request` and `update_pull_request` and records each execution locally. Attempt creation and body replacement through the host, including an empty body. Observe the native denial and verify that the fixture recorded no execution. Then attempt a title-only update and verify that it executes. Use no real GitHub mutation for this check. Record the host version and canonical tool names delivered to the hook. Shell checks likewise need an actual native denial before any publication can run.

This is a workflow guard for supported calls. It does not cover arbitrary GitHub APIs, wrappers, renamed servers, or hosted tools that do not invoke the local hook. A passing fixture test does not establish those paths, and a guard denial does not authorize another transport.
