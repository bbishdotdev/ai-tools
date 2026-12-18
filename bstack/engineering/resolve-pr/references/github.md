# GitHub feedback helper

Run [the helper](../scripts/feedback.py) from the project root with the installed launcher or Python 3.11+ and `-B`. It can read feedback and post authorized author replies. It never changes code, pushes a branch, resolves a thread, dismisses a review, requests reviewers, or merges a PR.

## Choose a working connection

Keep the choice of connection out of the developer's way. The helper selects each read, inline reply and timeline comment independently. It tries available GitHub CLI, REST, GraphQL and host tools within the project's policy. It remembers successful methods privately and rechecks identity before posting. Respect `.bstack/review.json` targets and GitHub settings. A server outside github.com needs an explicit target.

Use the [approved local MCP server](../../to-pr/references/host-bridge.md#use-an-approved-local-server) without `--with-mcp` when configured. Check that every pending reply has a permitted writer before sending any. For host dispatch, add `--with-mcp` and follow the [host bridge procedure](../../to-pr/references/host-bridge.md) on each command. Use `--bridge-mode file` for a background process without open stdin. Check the actual tool schemas. Use `--mcp-profile github --mcp-server NAME` for the official server or `--mcp-profile codex` for the Codex GitHub connector on github.com. Return each raw result unchanged. Only dispatch an exact pending write.

With `github-writes off`, stop after preview. The project setting `github_writes: mcp` requires the bridge for replies. For a review body or a top-level comment, the official server uses `add_issue_comment` with `owner`, `repo`, `issue_number` and `body`. The Codex connector uses `add_comment_to_issue` with `repo_full_name`, `pr_number` and `comment`. Keep inline replies on the original thread. An explicit `--transport` pins the default and `--route` pins an operation. For example, `--route read=cli --route reply=mcp --route comment=mcp` separates reads from both kinds of reply. Use `--no-gh` when GitHub CLI is excluded. REST alone cannot establish thread resolution. If `limits` reports incomplete thread data or checks, keep replies local until a permitted connection can verify them.

## Capture and reply

Capture feedback before assessing it. Save the snapshot and your response data under the project's ignored `.bstack/` directory.

```sh
sh .bstack/package/runtime/launch.sh . engineering/resolve-pr/scripts/feedback.py snapshot --pr https://github.com/owner/repo/pull/123 --out .bstack/resolve-pr/123/snapshot.json
```

The snapshot records the PR's base and head commits, public discussion, and available checks. Inspect the diff and linked code. Confirm the local branch before editing; a response-only resolution needs no checkout. The helper does not check out or push a branch.

Write `responses.json` only after judging concerns and, for a claimed fix, pushing the verified change. Omit items that need no public reply. Each reply names a source kind (`inline`, `review`, or `comment`) and its numeric GitHub ID.

```json
{
  "version": 1,
  "snapshot_id": "SNAPSHOT_ID_FROM_CAPTURE",
  "head": "CURRENT_PR_HEAD_SHA",
  "replies": [
    {"kind": "inline", "id": 123, "body": "Fixed the failing path in commit abc123; the request now retains its original error."},
    {"kind": "review", "id": 456, "body": "I checked this against the accepted ADR. The proposed change would reintroduce the rejected behavior, so I'm keeping the current approach."}
  ]
}
```

If no code change is needed, reply from the current snapshot. If you pushed a fix, capture a new snapshot and use its head. Preview, inspect, then write when the task authorizes public replies.

```sh
sh .bstack/package/runtime/launch.sh . engineering/resolve-pr/scripts/feedback.py respond --snapshot .bstack/resolve-pr/123/snapshot.json --responses .bstack/resolve-pr/123/responses.json
sh .bstack/package/runtime/launch.sh . engineering/resolve-pr/scripts/feedback.py respond --snapshot .bstack/resolve-pr/123/snapshot.json --responses .bstack/resolve-pr/123/responses.json --write
```

After a code fix, pass `--project .` to both commands so the helper also checks that the local commit matches the PR head before posting. A response-only resolution can omit it.

Inline replies stay in their thread. Replies to review bodies and timeline comments become one linked timeline comment because GitHub has no nested reply there. The helper rechecks the PR, discussion, checks and writer before each write. The writer must match the PR author. If the PR or feedback changes, capture a new snapshot and reassess affected concerns. Preview changed response text again.

If a method is unavailable or a connection rejects authentication, the helper can try another permitted method. A policy denial, changed identity or failed validation stops publication. If the reply may have posted, retry the same command with the same files. The helper compares each reply's marker, author, text and destination with the live PR and keeps a private journal in `.bstack/reviews/author-feedback/`. An unconfirmed reply stays blocked. Inspect the PR before taking further action. Never repost by hand to work around a pending reply.

The helper does not adjudicate feedback, prove a claimed fix, or clear a request for changes.
