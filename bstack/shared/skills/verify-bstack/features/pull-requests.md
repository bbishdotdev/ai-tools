# Pull requests

## Contract

The owned `to-pr` entry replaces Opening a PR in the generated package. It produces a short visual explanation from the actual diff and accepted decisions, preserves consumer template requirements, and checks open work immediately before publishing. Duplicate intent, contradictory contracts and demonstrated hard conflicts keep an authorized PR in draft with linked warnings. Shared files alone are not a conflict. Incomplete evidence stays explicit and draft.

The agent owns semantic review and chooses permitted methods for each GitHub operation. The Python helper owns collection, coverage checks, immutable prepared files, freshness, publication state and media delivery. It supports standard CLI commands, REST or GraphQL through gh, direct APIs, and supported MCP bindings for pushed same-repository branches. An explicit operation choice wins over the read or transport default. Standard CLI create or edit attachments, host upload and existing URLs can deliver required screenshots. Required media gates completed publication and readiness; a draft may exist while images are pending. Other forges and fork publishing require separate supported tools. This is independent of planning and ticket provider selection.

## Local checks

```sh
python3 -m unittest discover -s bstack/github/tests -v
python3 bstack/scripts/test_package.py
python3 bstack/package/test_runtime.py
python3 bstack/scripts/layers.py check
python3 bstack/scripts/package.py check
```

Exercise paginated open work, missing or truncated patches, missing semantic reviews, conflicting findings, changed branch heads and new open PRs. A stale pre-publication review must not create a PR. Incomplete coverage may create only a draft. Verify dry-run makes no external mutations, uncertain creation is reconciled instead of retried blindly, unrelated same-head PRs are preserved, and partial or uncertain uploads stop without another upload or fallback edit. A later read can recover an exact completed body; unresolved partial effects remain draft and are not retried blindly. New work during publication must keep the PR draft. These fake-transport checks do not establish GitHub behavior.

Run the transport fixtures with gh unavailable. Exercise MCP-only scan, create, refresh and readback, official MCP with and without locally available comparison history, and direct REST and GraphQL methods without CLI credential lookup. Separately run a mixed flow with MCP creation, CLI attachments and GraphQL readiness. Exercise gh-rest or gh-graphql while standard gh PR commands are unavailable. Verify operation precedence, conflicting aliases, explicit exclusions and no-gh behavior. Capability discovery must make no mutations or unrelated account probes, and static support must remain distinct from availability and authentication. Preserve actual exit/HTTP status and bounded redacted diagnostics.

A known failed attempt may use another permitted method. An unknown create must retain its marker, target and journal across method changes and never dispatch a duplicate. Point each selected writer at another account, host, repository or revision while a separate reader sees the right target. Verify the writer checks its own identity before dispatch. Record the actual actor for each PR mutation, including legitimate create/edit account differences. Keep exact target/body checks and required-media readiness checks across all methods.

Exercise media capability selection before creation, exact asset IDs and file hashes, HTTPS destination checks, approved external hosts, byte readback versus receipt-only reporting, deterministic resolved bodies, and later URL tampering. A CLI attachment command can return nonzero after creating a PR or uploading some images. Preserve the PR identity, completed URLs and unresolved assets; retry must reuse the same draft without duplicate creation or uncertain uploads. An interrupted host upload likewise needs reconciliation. Run the real PTY bridge tests with payloads larger than terminal line limits; verify short control frames, private files, bounded partial-frame timeouts, cleanup and restored terminal settings.

## Pinned comparisons and coverage

Use disposable Git history and the offline forge fixtures in `test_git_evidence.py`, `test_repository.py` and `test_pr.py`. Run the installed `github/pr.py scan` through the fixture with a new output path for each attempt. Include drafts, a fork head, a stacked PR and a target with more than 300 files. Leave an unrelated edit in the checkout.

1. Use `--source local` and compare every result with Git at that pair's merge base and pinned head. Check the last file, rename paths, before and after blob IDs, binary and mode changes. The working copy must stay unchanged. Repeat `show --number 7 --number 8` with two fixture numbers and compare the ordered results to individual reads.
2. Remove needed history in a second clone and start without cached comparisons. Include a shallow clone with both tips. Local mode must leave gaps without fetching. Default mode may use the selected API for missing evidence. With `--source git` and a local fixture remote, check one bulk fetch of unresolved pairs. An explicit `compare` or `files` route must still control that operation in default mode.
3. Force `--source api` with a capped comparison and missing and truncated patches. Check that the summary and rendered body distinguish the cap from grouped patch counts. Read the saved scan for individual filenames. Missing evidence or a missing disposition for another PR must keep the bundle draft. For an oversized scan, move the prepared bundle away from the original scan. Check that `show` recovers its patches and changing or removing a saved part blocks publication.
4. Scan using a previous repository name on the same host and owner. Verify the canonical name in the scan, bundle and writer request. Reject an unrelated base repository, a mismatched PR URL, a changed owner and a reused name with a different repository ID. When the reader lacks an ID, verify the pinned commit and both branch tips. Supply a malformed actor value and inspect the diagnostic for the rejected field and a safe, bounded explanation. Never print tokens or entire payloads.

## PR preparation cost

Use the [benchmark checklist](../../../../engineering/benchmark-checklist/SKILL.md). Replay identical pushed commits and open PRs against the baseline and candidate, including one run with multiple pages. Read every patch and supply one evidence-backed decision per other PR. Prepare and publish a draft without media to the fake forge. Verify a single creation, exact body and final draft state. Give both versions a capable comparison route for the equal-coverage trial. Record incomplete comparisons separately.

Measure cold and warm runs separately in fresh projects with an ignored `.bstack/`. Save `timingsMs`, `gitComparisons`, transport calls by operation, completed comparisons, errors and retries. Check that both branch names share a pagination pass on official MCP, cached pairs skip repeated diff work and a changed pin invalidates its pair. Confirm every run checks fresh inventory and the selected writer. Add an upload and move the head during it. Creation must stop after the second freshness check. Report call counts separately from elapsed time and label simulated latency.

## Background host bridge

Follow the [Claude Code recipe](../../../../engineering/to-pr/references/host-bridge.md#use-claude-code-in-the-background) with an inert MCP fixture. Start `scan --bridge-mode file` with stdin closed. First check automatic receipt through the native hooks. Repeat without a post-call hook. For each pending request, send the raw JSON result through `bridge.py respond` using the exact project and ID. Exercise both `--result` and piped JSON, including a tool error. Check private response files, single consumption, cleanup and the final result. A delivery receipt alone cannot confirm a remote write. Reject symlink inputs, expired or replayed IDs and a call ID that disagrees with the native reservation. Keep the PTY checks for default mode.

Run the installed responder through `sh .bstack/package/runtime/launch.sh . shared/github/bridge.py respond` and directly with a supported Python without `-B`. Require an actual response to reach the waiting helper, no package bytecode and a passing installed doctor.

## Project write methods and draft changes

In a disposable installation run `sh .bstack/package/runtime/launch.sh . scripts/bstack.py github-writes mcp`. Inspect capabilities with CLI reads. Exercise creation, body replacement and both readiness changes against host fixtures. Verify no CLI writes, including attachments. Reject a conflicting route and an excluded MCP method before any mutation. Reset with `github-writes auto` and verify the original method selection.

Repeat with `github-writes off` and with `github-writes auto --allow create=mcp --allow attach=off`. Verify that a saved method, explicit route and host uploader cannot override restrictions. Restrict only reactions and verify a permitted host upload still works. Interrupt a CLI upload, disable attachments and retry. Verify that a partial body stays in draft and that verified URLs recover only the recorded body. Exercise an opaque 403 and a policy denial inside HTML or JSON. Count attempted writes and require zero alternate mutations. A missing PR body needs another permitted read or a stop, even after creation.

Change only an unrelated timestamp and retry. A changed head, title or substantive body must still invalidate the scan. Prepare a plain ticket key with an approved `--ticket-host` and simulate the matching HTTPS link on readback. Check recovery, promotion and retry against the observed bytes. Reject another host, different key, missing approval and subsequent human edits.

Publish a deliberate draft with a complete, clear scan. Preview `github/pr.py readiness ready --bundle DIR` through the launcher and require no write. Repeat with `--write`, then return it to draft. Compare body bytes and inspect the journal. Try an incomplete scan, changed head, edited body and superseded bundle. Block unsafe promotion and test stale rollback and interrupted retries. Coverage warnings should describe missing evidence without a sentence claiming the PR is still a draft.

## Model attribution

Run `sh .bstack/package/runtime/launch.sh . github/pr.py prepare ...` from the installed project root through the native shell hook. Compare with direct invocations using Python 3.11 or newer with and without `-B`. Repeat with a single literal relative command from the helper's checkout. Require the same evidence when the reported working directory resolves that path to the installed helper. Try a different checkout, a directory change before the relative invocation and a shell expansion. Check that none receives another checkout's model. For `no_host_context`, check the notice names the helper path and hook trust and recommends a fresh session after an upgrade.

The helper's returned `attribution` must identify the exact preparing call, distinguish response from host-selected identity, and give a reason when unavailable. Check switched models, concurrent calls, Claude child agents, Copilot Auto routing and duplicate pending commands, missing metadata, long resumed sessions, and unchanged prepared signatures on publication retries. No test may substitute a configured model or latest unrelated response for current evidence. The attribution tests exercise every Python adapter through actual bundle preparation and the Amp/OpenCode plugin callbacks through Bun when available.

Check the saved attribution and unchanged argument values for quoted literal dollar signs and backticks, line continuations, redirections, and unrelated variables in another command. A created bundle alone does not prove attribution. With Codex approvals enabled, confirm an attributed compound command still requests approval and does not execute when declined; full-access runs cannot establish that behavior.

For live checks, install into a disposable project and ask each signed-in host to run a prewritten canonical prepare command without `--author-model`. Compare the resulting model and evidence with native metadata from that call. Keep provider-backed results separate from synthetic payload tests. OpenCode 1.x uses `.opencode/plugins/bstack.js`; 2.x uses `.opencode/plugins/bstack/index.js`. Amp needs a valid existing login. VS Code Copilot versions that expose neither model fields in the hook nor model metadata during tool execution must report `vscode_model_not_exposed_during_tool_call`; a completed conversation's model cannot stand in for the current call. Do not sign in, change settings, or shut down user apps just to remove a verification limitation.

Package checks must resolve public `to-pr` and internal `opening-a-pr` to the same owned entry, include its template and helper, preserve explicit invocation, and run the helper after removing the installer source. Keep upstream snapshots unchanged.

## Required image upload path

Prepare a screenshot without a diagram fallback. With only MCP writes and no artifact tool, require private `localEvidence` paths, no upload through another channel and no ready promotion. Repeat from a saved attempt after tightening policy. Exercise successful CLI create-with-attachment and MCP create followed by CLI edit-with-attachment. Verify the prepared file hash, observed upload receipt, returned attachment URL, exact final body and unchanged tracked-file inventory. A partial create or upload must preserve one owned draft, remain incomplete, and never mark ready. Reconcile observed URLs or confirmed failures before another upload. A method change must not erase partial state. Do not classify an attachment-bearing nonzero exit as no effect from the error text alone.

Also drive an approved host uploader and MCP body publication with gh unavailable. Download the resulting URL through an approved tool to compare image bytes when supported; otherwise report receipt-only verification. Reject invalid destinations and identity mismatches before the affected mutation. `fallback` must reject a required screenshot. When no permitted uploader is available, report the limit and verify existing-URL delivery separately. REST, GraphQL and bundled MCP body operations must not pretend to accept image bytes, and BStack must not provide its own attachment HTTP client.

## Agent review

Give a fresh agent the installed skill and a bounded fixture with open PR bodies/diffs: compatible shared paths, duplicate intent across different files, opposite contract changes, an actual integration conflict, and an unrelated PR. Ask for the review record and prepared briefing without giving expected labels. Inspect supporting evidence and the resulting draft/ready plan separately. A filled JSON record is not proof of a sound review.

## Authorized live publication

Only use an already authorized repository and branch. Scan the final pushed revision, inspect all open work, prepare the body and media, and inspect the read-only plan. Supply a diagram fallback only when it can satisfy the intended visual. Publish with `--write`. Read the resulting PR through GitHub and verify its base, head, status, notices, body and visual URLs. Retry the same bundle to check it resolves the same PR without duplicates. Attach the PR to the current task.

Record the selected read/write routes, MCP profile and actual tool schemas. Distinguish fixture coverage, live connection reads, native hook delivery and an actual authorized write. When the host exposes native call IDs, verify exact prepared arguments reserve one pending call and reject replay; hosted validation must report its narrower workflow-only scope. For images, record the actual upload method and whether bytes were read back from the published URL. Record actual upload support and failures. Do not call an illustration a screenshot or a passed test. Do not create a competing PR, request reviewers, comment on another author's work, or merge just to test overlap. Use local fixtures for unsafe or disruptive cases. Keep evidence under gitignored `.bstack/verification/`; report unexercised providers, versions and failure paths.
