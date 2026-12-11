# Pull requests

## Contract

The owned `to-pr` entry replaces Opening a PR in the generated package. It produces a short visual explanation from the actual diff and accepted decisions, preserves consumer template requirements, and checks open work immediately before publishing. Duplicate intent, contradictory contracts and demonstrated hard conflicts keep an authorized PR in draft with linked warnings. Shared files alone are not a conflict. Incomplete evidence stays explicit and draft.

The agent owns semantic review. The Python helper owns collection, coverage checks, immutable prepared files, freshness, publication state and media delivery. It uses an explicit CLI, direct REST, or supported MCP route for pushed same-repository branches. Reads follow that route unless a separate route was selected explicitly. Host upload and approved existing URLs are independent of CLI attachments. Media without a declared fallback requires successful upload or a verified existing URL before PR writes. Other forges and fork publishing require separate supported tools. This is independent of planning and ticket provider selection.

## Local checks

```sh
python3 -m unittest discover -s bstack/github/tests -v
python3 bstack/scripts/test_package.py
python3 bstack/package/test_runtime.py
python3 bstack/scripts/layers.py check
python3 bstack/scripts/package.py check
```

Exercise paginated open work, missing or truncated patches, missing semantic reviews, conflicting findings, changed branch heads and new open PRs. A stale pre-publication review must not create a PR. Incomplete coverage may create only a draft. Verify dry-run makes no external mutations, uncertain creation is reconciled instead of retried blindly, unrelated same-head PRs are preserved, and partial or uncertain uploads stop without another upload or fallback edit. A later read can recover an exact completed body; unresolved partial effects remain draft and are not retried blindly. New work during publication must keep the PR draft. These fake-transport checks do not establish GitHub behavior.

Run the transport fixtures with gh unavailable. Exercise MCP-only scan, create, refresh and readback, official MCP's explicit missing-compare coverage, direct REST creation/body updates without CLI credential lookup, and unsupported readiness leaving draft. Verify a rejected write stops the invocation and an unknown create cannot be repeated after changing transports. Preserve actual exit/HTTP status and bounded redacted diagnostics. With an empty PR inventory and with CLI/REST readers, point the MCP writer at another host, repository or revision. Verify its pinned-commit identity check fails before upload or mutation, leaves creation unattempted, and permits one create after correcting the connection. Repeat with a connection change during upload to check the pre-dispatch validation.

Exercise explicit media selection before PR writes, exact asset IDs and file hashes, HTTPS destination checks, approved external hosts, byte readback versus receipt-only reporting, deterministic resolved bodies, and later URL tampering. An interrupted host upload must require reconciliation rather than a second upload. Run the real PTY bridge tests with payloads larger than terminal line limits; verify short control frames, private files, bounded partial-frame timeouts, cleanup and restored terminal settings.

Automatic attribution uses the native shell hook and a literal absolute helper path in `python3 /path/to/github/pr.py prepare ...`. The helper's returned `attribution` must identify the exact preparing call, distinguish response from host-selected identity, and give a reason when unavailable. Check switched models, concurrent calls, Claude child agents, Copilot Auto routing and duplicate pending commands, missing metadata, long resumed sessions, and unchanged prepared signatures on publication retries. No test may substitute a configured model or latest unrelated response for current evidence. The attribution tests exercise every Python adapter through actual bundle preparation and the Amp/OpenCode plugin callbacks through Bun when available.

Check the saved attribution and unchanged argument values for quoted literal dollar signs and backticks, line continuations, redirections, and unrelated variables in another command. A created bundle alone does not prove attribution. With Codex approvals enabled, confirm an attributed compound command still requests approval and does not execute when declined; full-access runs cannot establish that behavior.

For live checks, install into a disposable project and ask each signed-in host to run a prewritten canonical prepare command without `--author-model`. Compare the resulting model and evidence with native metadata from that call. Keep provider-backed results separate from synthetic payload tests. OpenCode 1.x uses `.opencode/plugins/bstack.js`; 2.x uses `.opencode/plugins/bstack/index.js`. Amp needs a valid existing login. VS Code Copilot versions that expose neither model fields in the hook nor model metadata during tool execution must report `vscode_model_not_exposed_during_tool_call`; a completed conversation's model cannot stand in for the current call. Do not sign in, change settings, or shut down user apps just to remove a verification limitation.

Package checks must resolve public `to-pr` and internal `opening-a-pr` to the same owned entry, include its template and helper, preserve explicit invocation, and run the helper after removing the installer source. Keep upstream snapshots unchanged.

## Required image upload path

Prepare a screenshot without a diagram fallback. Discover an approved host upload capability, then drive it and MCP body publication with gh unavailable. Verify the prepared file hash, observed upload receipt, returned attachment URL, final body and unchanged tracked-file inventory. Download the URL through an approved tool to compare image bytes when supported; otherwise report receipt-only verification. Check every prepared file before the first upload. Reject invalid destinations and identity mismatches before PR writes. A denied upload must stop without another route or PR write. An uncertain upload must preserve pending state and completed receipts for reconciliation. Selecting `auto`, `cli` or `fallback` must not silently replace a required screenshot with a diagram. When no approved upload capability is available, record that limitation and verify the existing-URL path separately. BStack must not supply its own attachment HTTP client.

## Agent review

Give a fresh agent the installed skill and a bounded fixture with open PR bodies/diffs: compatible shared paths, duplicate intent across different files, opposite contract changes, an actual integration conflict, and an unrelated PR. Ask for the review record and prepared briefing without giving expected labels. Inspect supporting evidence and the resulting draft/ready plan separately. A filled JSON record is not proof of a sound review.

## Authorized live publication

Only use an already authorized repository and branch. Scan the final pushed revision, inspect all open work, prepare the body and media, and inspect the read-only plan. Supply a diagram fallback only when it can satisfy the intended visual. Publish with `--write`. Read the resulting PR through GitHub and verify its base, head, status, notices, body and visual URLs. Retry the same bundle to check it resolves the same PR without duplicates. Attach the PR to the current task.

Record the selected read/write routes, MCP profile and actual tool schemas. Distinguish fixture coverage, live connection reads, native hook delivery and an actual authorized write. When the host exposes native call IDs, verify exact prepared arguments reserve one pending call and reject replay; hosted validation must report its narrower workflow-only scope. For images, record the actual upload method and whether bytes were read back from the published URL. Record actual upload support and failures. Do not call an illustration a screenshot or a passed test. Do not create a competing PR, request reviewers, comment on another author's work, or merge just to test overlap. Use local fixtures for unsafe or disruptive cases. Keep evidence under gitignored `.bstack/verification/`; report unexercised providers, versions and failure paths.
