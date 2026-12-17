# Publish a reviewed briefing

Use the [GitHub helper](../../../github/pr.py) from the installed project root. Its launcher selects Python 3.11 or newer. Check `github-writes status` and [discover available methods](#select-methods-for-github-operations) in this session. Let the helper choose per operation. Ask the developer only about an unresolved permission or a real blocker. Other forges follow the same review policy through supported tools. If those tools are unavailable, keep a local draft and name the missing delivery step.

Resolve paths from this skill's real installed location, including symlinks. `../../github/pr.py` and `../../github/pull_request_template.md` are relative to the directory containing `SKILL.md`. Do not assume the consumer has a maintainer checkout or a particular working directory. Keep private scans, notes, bodies, and prepared bundles in the consumer's gitignored `.bstack/` directory. These records can contain other PRs' source code.

## Prepare the branch and evidence

Confirm the selected remote, host, base, and head. The helper handles a pushed head branch in the same repository. Publishing a fork PR or an unpushed branch needs a supported alternative or a clear limitation. Commit and push only within the user's authorized scope. A dry-run publication does not authorize a push.

Use the final diff against the intended base, including the parent branch for a stacked PR. Check local and required CI results relevant to this revision. Resolve required review findings or keep the PR draft with the remaining work visible. Preserve the consumer's required template fields.

Create `body.md` using the [template](../../../github/pull_request_template.md). Put before/after screenshots beside the state comparison and implementation visuals beside the explanation they support. Use a body file so shell substitutions cannot alter prose or expose data. For an image managed by the helper, put `<!-- bstack-visual:flow -->` at its intended position and add a media manifest:

```json
[
  {
    "id": "flow",
    "file": "flow.svg",
    "alt": "Illustration of a ticket update passing through an ownership check",
    "fallback": "```mermaid\nflowchart LR\n  A[Update request] --> B{Active claim matches?}\n  B -- Yes --> C[Save update]\n  B -- No --> D[Reject update]\n```"
  }
]
```

Media paths resolve relative to the media manifest. Use a different ID and marker for each image. Follow [the visual procedure](visuals.md) for generated explanations. Include a Mermaid fallback only when it can satisfy the intended visual. Omit `fallback` for a required screenshot:

```json
[
  {"id": "screen", "file": "screen.png", "alt": "The completed settings form"}
]
```

Put `<!-- bstack-visual:screen -->` in the body for this example. Inspect each image and verify screenshot provenance before publication. Keep these files in ignored local storage. A draft may exist while evidence is pending. A missing required screenshot blocks completed publication and readiness.

### Deliver evidence

Leave `--media-method auto` in place for ordinary PRs. The helper can attach images during CLI creation or edit the owned draft after another method creates it. If inline attachments are unavailable or a failed attempt is known to have had no effect, it can publish the original PNG, JPEG or WebP bytes in a self-contained HTML report on the PR's **Artifacts** tab. An uncertain or partial upload needs reconciliation first. The agent can select `--media-method artifact` directly when an inline method is known to be unavailable.

For detailed verification steps or analysis worth keeping outside the briefing, pass `--artifact .bstack/pr/evidence.md` to `prepare`. Review the Markdown for sensitive data and broken local links. A Markdown report cannot replace a required screenshot. An artifact needs a PR number, so publication starts with an owned draft. Check that the helper reads back the exact artifact name, writer, head commit, type and content and that its link appears in the final body. Never claim an upload from a write receipt alone.

[GitHub PR artifacts](https://docs.github.com/en/pull-requests/how-tos/review-pull-requests/adding-artifacts-to-a-pull-request) are a per-account preview on GitHub.com. Only surface the following step if delivery is blocked and the preview could help. Click your profile picture in the upper-right corner, choose **Feature preview**, open **Pull Request Artifacts**, then click **Enable**. Recheck support and resume with the same bundle. If the option is missing, check the host and organization policy. Enabling the preview does not supply missing permissions or MCP tools.

Use `--media-method fallback` only when every asset has an adequate explicit diagram fallback. With `--media-method host`, the current host supplies a permitted browser or discovered upload tool. Confirm its schema, authentication, destination and limits. BStack has no attachment HTTP client. Neither bundled MCP profile binds a file uploader. An MCP writer can still place verified URLs in the PR. Do not create a hosting service or commit PR-only images without authorization.

To reuse approved URLs, use `--media-method existing --media-bindings .bstack/pr/asset-bindings.json`. The array must cover every prepared asset exactly once.

```json
[
  {
    "id": "flow",
    "sha256": "HASH_FROM_BUNDLE_FILES",
    "url": "https://github.com/user-attachments/assets/UPLOADED_ASSET",
    "verification": "host-receipt",
    "receipt": "Observed host upload; image bytes were not retrieved"
  }
]
```

Prefer `verification: "readback"` with a `readback_file` containing bytes downloaded from that exact URL through an approved tool. The helper compares those bytes with the prepared file hash. A host receipt verifies the reported mapping only; report that the uploaded bytes were not independently read back. URLs must use HTTPS without credentials on the selected GitHub host. A separate approved destination needs `--media-host assets.example`. Do not substitute a local source file for a URL download and call it readback evidence. The selected CLI verifies its exact prepared upload inputs and final body placement. Its first returned URL mapping is uploader evidence; it does not independently read back image bytes. The result reports that limit. The helper saves the exact resolved body; later URL substitutions fail the body check.

## Select methods for GitHub operations

Omit `--transport` and `--route` for normal use. The helper chooses independently for each operation. A working method for creation need not handle an edit, readiness, or artifact delivery. It stores a verified method and timestamp per operation under the project's private `.bstack/publication/routes/`, scoped by host, repository and MCP binding. A recent success gets priority while still permitted and available. Without a saved preference, a configured local server or an explicitly offered host MCP connection gets first choice for supported writes. Reads can still use the CLI. The hint expires after 14 days and never grants authority. Recheck actual capabilities each session.

1. Check for an [approved local MCP server](host-bridge.md#use-an-approved-local-server). For that binding, leave off `--with-mcp`. The helper sends exact prepared arguments and receives results directly. Otherwise discover the host's enabled GitHub tools and schemas. When the host can relay exact requests and results, add `--with-mcp`, the actual `--mcp-profile` and server, and `--project "$PWD"` to active commands. Use the [host bridge](host-bridge.md) for any such call. Without a live connection omit these flags and let the helper use other permitted methods. Preserve any policy requiring MCP.
2. Check `pull_request_artifact_read` for `list` and `pull_request_artifact_write` for the supported method. For the official GitHub profile, pass `--mcp-artifacts publish` when the write schema accepts `publish` with a `type` of `generic` or `embedded_html`. For the older Markdown-only schema use `--mcp-artifacts upsert`. Omit the flag if neither binding is available. A generic PR editor does not establish support for artifacts.
3. Use the read-only report below when capability is unclear. Add `--probe` to check identity through selected methods. This does not prove write access or that a preview is enabled. Do not create a test PR or try writes to discover permissions.

```sh
sh .bstack/package/runtime/launch.sh . github/pr.py capabilities --project "$PWD" --repo owner/repo --host github.com
```

Check the shared write policy first. With `github-writes off`, finish at preview. With per-operation limits, use only the allowed methods. Separate host uploads require automatic writes with no restriction on `attach`. A restriction on another operation, such as `reaction`, leaves host uploads available. If delivery is unavailable, retain the bundle and show the local evidence paths from `localEvidence` privately. An enabled preview alone cannot supply a missing upload tool. Resume with approved verified links or an available permitted method.

Use explicit overrides only for a real constraint. `--route OP=METHOD` pins a single operation. `--route read=METHOD` or `--read-transport METHOD` pins reads unless a more specific route applies. An explicit `--transport METHOD` disables automatic alternatives and sets the default for operations without overrides. CLI attachments use their own `attach` route. A project requiring MCP writes also restricts artifact writes. Keep reads independent where allowed.

Use `--no-gh` to exclude `cli`, `gh-rest` and `gh-graphql`, or repeat `--exclude-method METHOD` for individual exclusions. For MCP-only access explicitly exclude every other method, including CLI attachments. Use `--allow-method METHOD` to remove an inherited exclusion only when current instructions permit it. Current exclusions win. Never switch methods to evade a policy denial.

| Method | Requirements and limits |
| --- | --- |
| `cli` | Standard `gh pr` commands and `gh api` reads. Inline images need the selected command's `--attach` support. PR artifacts need the installed [gh pr-artifact extension](https://github.com/github/gh-pr-artifact). |
| `gh-rest` | REST through `gh api`, including [PR artifacts](https://docs.github.com/en/rest/pulls/artifacts), with existing host authentication. |
| `gh-graphql` | GraphQL operations through `gh api graphql` with existing host authentication. |
| `rest` | Direct REST with an environment token, including PR artifacts. REST lacks a PR readiness transition and a general image uploader. |
| `graphql` | Direct GraphQL with an environment token. Both GraphQL methods support readiness. Neither supplies complete comparison patches, image uploads or a PR artifact binding. |
| `mcp` | A live host bridge. `--mcp-profile github --mcp-server NAME` binds the official GitHub tools on the configured host. `--mcp-profile codex` binds the Codex connector on github.com. Only the official profile has a PR artifact binding. |

Direct API methods use an existing `GH_TOKEN` or `GITHUB_TOKEN` on GitHub.com. For automatic direct access to other hosts use `GH_ENTERPRISE_TOKEN` or `GITHUB_ENTERPRISE_TOKEN`. Never ask for token values. Check only the accounts and tools needed for the current operation.

PR read operations include `refs`, `inventory`, `metadata`, `compare`, `files` and `artifact_read`. Writes include `create`, `body`, `attach`, `artifact`, `ready` and `draft`. For example, an agent might read inventory through REST, create through MCP, post evidence through the CLI extension, edit through MCP and use GraphQL for readiness. The official MCP profile lacks a complete API compare operation. Pinned Git comparisons can supply that evidence. Missing required comparison coverage keeps the PR draft. Missing branch identity or inventory blocks publication.

Each writer verifies its own actor and canonical target before dispatch. Returned PR URLs must match the selected host. MCP's official profile needs `get_commit` with `detail: "none"` for the pinned commit check. The Codex profile uses its API fetch operation. Stop if a writer changes identity or target. Keep the same helper process running through all bridge requests. If the host closes stdin, use [file mode in Claude Code](host-bridge.md#use-claude-code-in-the-background).

For example, when the official connection supports typed artifact publication, make those capabilities available alongside the other permitted methods. Substitute the actual server name. Use the same discovery flags on `scan`, `publish`, `refresh` and `readiness` as applicable.

```sh
sh .bstack/package/runtime/launch.sh . github/pr.py publish --bundle .bstack/pr/bundle --write --project "$PWD" --with-mcp --mcp-profile github --mcp-server github --mcp-artifacts publish
```

Check package integrity with normal doctor, then inspect the selected connection's tools and run the read-only scan through that route. The `to-pr` live doctor checks the model used for visuals; it does not certify GitHub writes, MCP hook delivery, or attachment upload. Report those checks separately.

## Read all open work

Use the current repository name when you know it. The selected metadata reader can resolve a former name under the same owner on the same host. Confirm the returned `repo` before proceeding. A transfer requires an explicit new target. Where the reader supplies a repository ID, use a metadata route that can verify it again on publication. The official MCP binding checks the pinned commit URL and both branches instead.

The repository and branch names below are illustrative; replace them with the verified values.

```bash
sh .bstack/package/runtime/launch.sh . github/pr.py scan --repo owner/repo --host github.com --base main --head codex/change --out .bstack/pr/scan.json
sh .bstack/package/runtime/launch.sh . github/pr.py show --scan .bstack/pr/scan.json
sh .bstack/package/runtime/launch.sh . github/pr.py show --scan .bstack/pr/scan.json --target
```

The default `scan --source auto` reads pushed branch tips and all open PRs, including drafts. It compares each head to its own merge base using locally available Git objects, then uses the selected API for missing comparisons. It never checks out PRs or changes the working tree. Keep a separate worktree for tests that need one.

- Use `--source git` when authorized to fetch missing histories through Git over HTTPS in one batch. Prefer this when other PR branches are missing locally. Git uses its own credentials. An MCP login does not grant Git access.
- Use `--source local` to require local comparisons. Pass `--source-repo PATH` for another local object store. Both Git-only modes record unavailable comparisons as gaps. GitHub still supplies current branch and PR metadata.
- Use `--source api` when restricted to the chosen API binding. Explicit `--route compare=...` or `--route files=...` keeps that operation on its configured API in auto mode. A capped comparison or omitted patch remains a gap. Review the grouped counts and inspect the saved paths before retrying with another permitted source.

Git comparisons can reuse a private cache under `.bstack/pr-diffs/` when ignored by Git. Cache keys include the host, repository, base and head commit IDs and format version. The helper always checks current refs and inventory again. `gitComparisons` counts comparisons served by Git, including cache hits. `timingsMs` includes time spent waiting for the host.

Default `show` returns inventory and grouped coverage. Use `--target` for the proposed diff, `--number 12 --number 17` for a batch of complete PR records in request order, or a single `--number N` for one record. Use `--full` for the entire scan. Keep a large scan's adjacent `.parts` directory with it. Preparation verifies the parts and copies them into the bundle.

The scan supplies candidate evidence. Review the full open-PR inventory, including drafts. Search by intended outcome, ticket, feature, subsystem, public contracts, and accepted decisions, as well as changed files. Titles cannot establish that the remaining PRs are unrelated. Read the body and matching diff for every other PR. Exclude only the same head from overlap judgments. Follow decision links when they affect the classification.

Classify each open PR with the strongest supported finding:

| Disposition | Required basis |
| --- | --- |
| `clear` | The inspected scope has no meaningful overlap. |
| `related` | Work touches the same area or a dependency, but its intent and contracts remain compatible. |
| `duplicate` | Both PRs solve the same accepted problem or add the same capability, even through different files. |
| `contradiction` | The changes require incompatible behavior, ownership, interfaces, or accepted decisions. Name both sides. |
| `hard-conflict` | Evidence establishes an actual integration or merge conflict. Shared paths alone are insufficient. |

For each finding, identify the other PR and the specific behavior, diff location, or accepted ADR that supports it. Give an actionable reason, such as which duplicate to keep or which contract must be reconciled. Do not call an unknown mergeability result a hard conflict. If several categories apply, record the additional evidence in the reason. A same-branch existing PR is the publication target, not a competing PR.

Write a review record tied to the scan ID. This is a data shape, not a finding to copy:

```json
{
  "version": 1,
  "scanId": "ID_FROM_SCAN",
  "reviews": [
    {
      "number": 123,
      "disposition": "related",
      "reason": "Explain the inspected relationship and why the changes remain compatible.",
      "evidence": ["Link to the relevant diff or decision, with the concrete supporting fact."]
    }
  ]
}
```

Do not fill uninspected PRs with `clear` to satisfy coverage. Missing reviews, incomplete diffs, failed detail reads, and unresolved comparisons are coverage limits. State what the check covered and what remains unknown. A local scan is not proof that the forge stayed unchanged.

The helper saves a partial scan when comparison, detail, or final consistency reads fail after the initial snapshot. That scan can prepare an authorized draft with explicit coverage limits. If the initial branch identity or open-PR list cannot be read, the helper exits without a scan artifact. Keep the body locally and report the missing access. Do not fabricate an empty inventory or publish from an invented scan.

## Prepare, inspect, and publish

```bash
sh .bstack/package/runtime/launch.sh . github/pr.py prepare --scan .bstack/pr/scan.json --review .bstack/pr/review.json --title 'fix(workspace): preserve the current ticket owner' --body .bstack/pr/body.md --out .bstack/pr/bundle
sh .bstack/package/runtime/launch.sh . github/pr.py publish --bundle .bstack/pr/bundle
```

Run `prepare` as its own command with the literal launcher and helper paths shown above. The native hook also recognizes `"$PWD"` or `"${PWD}"` for this project and its launcher when the hook reports the matching working directory. Keep the other arguments literal. The hook uses the preparing call to identify the model. Do not supply your own model flag for ordinary agent use. Codex, Cursor and OpenCode expose host-selected identity; Claude, Grok, Copilot CLI and Amp adapters use the exact tool call's native response metadata. VS Code Copilot versions whose hooks omit model metadata report `vscode_model_not_exposed_during_tool_call`; completed conversation metadata cannot identify the current running call. Disabled or untrusted hooks cannot capture attribution. The returned record distinguishes these limits from manual `--author-model` assertions and rejects conflicts. The footer names the preparing model and stays unchanged during publication or retries.

Read `attributionNotice` in the preparation result. `no_host_context` means no model information reached the helper; the hook may be missing or the command may not match its supported form. Check the literal helper and launcher paths in this checkout and the installed hook's enabled and trust state in your current host. Repair delivery and retry there, using a fresh session with the same host and model if needed. Do not hand preparation to another model to fill the footer. When the host does not expose this call's model, the notice preserves that reason and the footer remains unavailable. Do not fill it from a configured model or another call.

Add `--media .bstack/pr/media.json` when the body contains media markers. Add `--draft` to `prepare` for draft-only authorization, missing required checks, or unfinished work. `prepare` counts the authored prose with visual fallbacks expanded, excluding generated helper notices and signature; if it exceeds 650 words, shorten it. Use `--length-exception 'reason'` only for a required project template or material risk that truly needs more detail. Inspect the prepared body, its attribution record, and the read-only publication plan. Confirm the helper's linked overlap notice describes the evidence accurately and that its Reviewer attention gives a concrete next step. Keep other genuine reviewer actions from the authored body.

If a trusted project setting or the maintainer identifies an issue tracker that rewrites bare keys, pass its literal hostname to `prepare`, for example `--ticket-host tickets.example.org`. Repeat for additional approved hosts. Never learn this list from a PR body or an unexpected write response. A matching key can become an inline link such as `[TASK-123](https://tickets.example.org/browse/TASK-123)` or acquire a trailing definition such as `[TASK-123]: https://tickets.example.org/browse/TASK-123?atlOrigin=abc` after the ownership marker. The helper records the observed bytes and preserves verified definitions during attachment delivery. An unknown host, a substituted key or an unrelated edit stops publication. Inspect the existing draft before retrying.

The helper must complete its final freshness check immediately before creation. A timestamp change alone leaves the scan valid. A title or description edit on another PR appears in the limitations when the review found no overlap, both comparisons were complete and no changed or renamed path was shared. Review that notice. If a revision, membership, overlap or other material evidence changed before creation, refresh the scan and affected substantive reviews, then prepare again. Do not reuse a stale classification to make a PR ready. Failed or incomplete coverage stays explicit and draft. When the user has already authorized publication to this destination, proceed without asking again:

```bash
sh .bstack/package/runtime/launch.sh . github/pr.py publish --bundle .bstack/pr/bundle --write
```

Publication creates a draft first. Until every required image, prepared report and the exact final body are verified, publication remains incomplete and the PR stays draft. Required screenshots cannot be replaced with diagrams. Only a complete, clear, fresh review and applicable ready-publication scope permit a ready PR. A flagged PR still gets created as a draft when publication is authorized. The helper inserts a linked warning above the briefing and specific actions below it. Preserve those warnings during edits until a fresh substantive review resolves them. Do not promote a prior draft merely because another PR closed or the current scan no longer flags it.

If a PR already exists and its review becomes stale, leave it draft for an explicit reviewed follow-up. A new bundle cannot publish over that PR. When the user authorizes an updated description, scan the current branch, review all other open PRs, prepare a new bundle, and refresh the existing PR from the bundle that published it:

```bash
sh .bstack/package/runtime/launch.sh . github/pr.py refresh --bundle .bstack/pr/bundle-2 --from .bstack/pr/bundle
sh .bstack/package/runtime/launch.sh . github/pr.py refresh --bundle .bstack/pr/bundle-2 --from .bstack/pr/bundle --write
```

The refresh only proceeds while the PR still carries the previous bundle's marker, target, and last published body, and the new scan is fresh. If the new bundle requires draft, refresh first returns a ready PR to draft and verifies its status before replacing the body or attaching media. Otherwise it preserves the current readiness. Refresh never marks a draft ready. Never create a replacement PR to bypass these checks.

### Change draft status after publication

Use the latest completed bundle for the owned PR. Preview first. Only run the second command with authorization to change readiness. Replace `ready` with `draft` to return it to draft.

```sh
sh .bstack/package/runtime/launch.sh . github/pr.py readiness ready --bundle .bstack/pr/bundle
sh .bstack/package/runtime/launch.sh . github/pr.py readiness ready --bundle .bstack/pr/bundle --write
```

Use the same project, routing and bridge options as for publication. A deliberate draft can be promoted after a fresh, complete, clear assessment and verified media. If the scan is stale or findings remain, rescan and refresh the owned PR first. Never use a superseded bundle. After an interruption, retry the same readiness command to check the current status and finish any pending recovery before publishing or refreshing.

A failed attempt records the method, target, writer identity and outcome, including the actual CLI exit code when available and a bounded, redacted diagnostic. The helper can try another permitted method after an unavailable capability or a confirmed rejection with no effect. Stop on a policy denial, an unexplained 403, or a changed identity. Never treat a proxy block page as a method-specific rejection. If an artifact request may have succeeded, reconcile the saved report against GitHub before another write. A different owner, commit or body cannot count as success. Keep the draft pending when the effect is unknown.

An unknown create remains unknown across method changes. Rerun the same bundle to search for its exact marker and target; the helper will not create another PR blindly. A definite rejection may reuse the prepared bundle through a permitted method. A nonzero attachment command can still have created a PR or uploaded some images. Preserve the returned PR identity, observed URLs and pending work; reconcile those effects before retrying. Refresh can reconcile an already applied exact body without repeating the update. Human edits, changed targets, ambiguous markers and stale review evidence stop further writes.

An uncertain or partial upload stops without an alternate upload or fallback edit. An exact complete body observed on a later read can be recovered without uploading again. Otherwise inspect the saved PR and asset receipts. For host uploads, keep the same `--media-method` and supply confirmed `--media-bindings FILE`; if the outcome cannot be established, keep the PR draft and report the unresolved asset. Do not delete saved state or blindly repeat the upload. If a fresh ownership and target check finds the exact complete prepared fallback already on the PR, an explicit `--media-method fallback` retry can finish without another upload or body rewrite. A partial body does not qualify. Explicit `--media-method existing --media-bindings FILE` can reconcile confirmed URLs into an owned draft after fresh target and body checks; it performs no upload. A fresh, explicitly reviewed refresh can replace an inspected partial body when its recorded ownership still matches. A ready PR needs an authorized refresh for media changes.

Verify the final PR's content, visuals or fallbacks, artifact links and commit associations, base, head, and status. Report the URL and material limits, including receipt-only asset verification and workflow-only host enforcement. Attach the PR to the task when the host supports it. Opening a PR does not authorize comments on other PRs, review requests, a merge, or ongoing monitoring.
