# PR creation guard

The installed host hook should redirect a direct shell `gh pr create` or body-replacing `gh pr edit` to `to-pr`, even when automatic routing is off. Codex and Claude Code also deliver MCP calls to the guard. It recognizes these publication operations:

- `mcp__github__create_pull_request` and `mcp__codex_apps__github_create_pull_request`: creation, including draft PRs.
- `mcp__github__update_pull_request` and `mcp__codex_apps__github_update_pull_request`: arguments containing `body` or `draft`, including an empty body.
- `mcp__codex_apps__github_mark_pull_request_ready_for_review` and `mcp__codex_apps__github_convert_pull_request_to_draft`: draft-state changes.

The first profile uses the [GitHub MCP server's tools](https://github.com/github/github-mcp-server), configured as `github`; the second uses the Codex GitHub connector. [Codex](https://learn.chatgpt.com/docs/hooks#pretooluse) and [Claude Code](https://code.claude.com/docs/en/hooks#match-mcp-tools) expose MCP tool names to `PreToolUse`. The guard also recognizes an exact tool identity registered by a waiting publication helper, including a configured GitHub server alias. An alias without a pending request remains outside that recognition. Other hosts retain their shell bindings.

Recognized calls require an exact pending helper request. Check the tool identity, all arguments, target, prepared bundle and body, request expiry, helper process, and native tool-call ID. A matching call reserves the request once. Extra fields, changed arguments, a second call, expired requests, a stopped helper, or changed preparation must be denied. The guard uses the bridge's dispatch lock while the helper retains its publication locks. Successful validation leaves the host's normal permission checks in place.

Without a match, the message must direct the agent to `to-pr` and its helper. Metadata-only edits, reads, comments, reviews, and unrelated tools should pass unless their exact identity has a pending write request. The native payload must identify the same project as the waiting helper. Do not invent a native tool-call ID. A package doctor result proves only that the hook binding exists.

Run `bstack/scripts/test_pr_guard.py` for shell and MCP payload behavior, then the router installer tests for generated bindings. In disposable installed projects, inspect the generated host configuration with automatic routing both on and off. The MCP tests use offline hook payloads; they do not establish native host delivery or hook trust.

For a native MCP check, connect an inert fixture server named `github` that exposes the publication tools and records each execution locally. Attempt creation and body replacement without a pending helper request, including an empty body. Observe the native denial and verify that the fixture recorded no execution. Prepare a request through the helper, dispatch its exact tool and arguments, and verify one execution with the reserved native ID. Repeat with changed arguments and a second call ID; neither should execute. Also check a configured alias while its request is pending and a title-only update without a pending request. Use no real GitHub mutation for this check. Record the host version and canonical tool names delivered to the hook. Shell checks likewise need an actual native denial before any publication can run.

This is a workflow guard for supported calls. It does not cover arbitrary GitHub APIs, wrappers, unregistered aliases, or hosted connector paths that do not invoke the local hook. Explicit bridge validation checks the prepared request but does not prove native hook delivery. A passing fixture test does not establish those paths, and a guard denial does not authorize another transport.
