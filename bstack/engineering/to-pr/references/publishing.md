# Publish a reviewed briefing

Use the [GitHub helper](../../../github/pr.py) for GitHub. Run these examples from the installed project root. The launcher selects Python 3.11 or newer. Check the project’s `github-writes status` before choosing methods. The calling agent inspects available capabilities and supplies method choices; the user does not need to configure each route. `--transport` sets a default, and repeatable `--route OP=METHOD` options select individual operations. Honor explicit choices and exclusions, including no-gh or MCP-only requests. Other forges follow the same review policy through supported tools. If those tools are unavailable, keep a local draft and name the missing delivery step. Do not claim GitHub commands support another forge.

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

Put `<!-- bstack-visual:screen -->` in the body for this example. Required media must have a successful upload or a verified existing URL before publication completes or the PR becomes ready. A draft may exist while attachments are pending. Keep screenshots and prepared assets in ignored local work storage; uploading an attachment does not commit those files to the repository. Inspect rendered images and verify screenshot provenance before publication.

Choose media delivery before writes. `--media-method auto` or `cli` can use standard GitHub CLI attachments, including required screenshots. Inspect the selected create or edit command's attachment support. With CLI creation, the helper can include images in `gh pr create --attach`. With another creator, it can create an owned draft and attach images through `gh pr edit --attach`. Select `--route attach=cli` independently of the create and body methods. A missing screenshot keeps publication incomplete and the PR draft.

`fallback` is available only when every asset has an explicitly supplied fallback. `existing` binds approved image URLs to the prepared files. `host` asks the current host to use an available, permitted browser upload or discovered upload tool. Neither bundled MCP profile currently has an upload tool; do not invent one. REST and GraphQL body operations embed existing URLs, not image bytes. Do not add an external image service or commit PR-only files to obtain URLs without authorization.

BStack delegates uploads to the selected capability. It does not provide an attachment HTTP client. Check that uploader's actual schema, authentication, destination and file limits before starting. If no permitted uploader is available, keep the screenshot local and report the missing capability. An MCP PR writer can embed an uploaded image URL without having its own upload tool.

For MCP creation with permitted CLI attachment support:

```sh
sh .bstack/package/runtime/launch.sh . github/pr.py publish --bundle .bstack/pr/bundle --write --transport mcp --mcp-profile codex --route attach=cli --project "$PWD" --media-method cli
```

For `existing`, pass `--media-bindings .bstack/pr/asset-bindings.json`. The array must cover every prepared asset exactly once:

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

Inspect capabilities for the operations needed by `scan`, `publish`, or `refresh`. `--transport` remains the default, not a workflow-wide lock. An explicit `--route OP=METHOD` wins for that operation; `--route read=METHOD` supplies the default for reads. `--read-transport` remains a spelling for that read choice. Conflicting choices are input errors. Keep the agent's selections within the user's permissions and stated exclusions.

When the project requires MCP writes, the helper enforces that choice even on retries. Leave read routes independent. Omit CLI attachment overrides and use a permitted host uploader or approved existing URLs.

Use `--no-gh` to exclude `cli`, `gh-rest` and `gh-graphql`, or repeat `--exclude-method METHOD` for individual exclusions. `attach` defaults to `cli` independently of the PR creator unless explicitly selected or excluded. Explicit attachment methods and exclusions also govern combined create-and-attach commands. An MCP default alone does not prohibit CLI attachments. An MCP-only request does.

When current instructions and the environment permit a previously excluded method, use repeatable `--allow-method METHOD` to remove its inherited exclusion. Current `--no-gh` or `--exclude-method METHOD` still wins. Selecting a route alone never removes an exclusion. The caller must make this choice explicitly; method availability does not override a policy restriction.

```sh
sh .bstack/package/runtime/launch.sh . github/pr.py capabilities --repo owner/repo --host github.com --transport mcp --mcp-profile codex --route attach=cli
```

The report separates supported operations from observed availability. `--probe` adds targeted read-only identity checks for selected methods. Inspect the connected MCP schemas separately; a profile declaration cannot prove that the host exposes its tools.

| Method | Requirements and limits |
| --- | --- |
| `cli` | Standard `gh pr` commands and existing `gh api` reads, using gh's configured authentication. Attachments need the selected command's advertised `--attach` support. |
| `gh-rest` | Official REST requests through `gh api`, using gh's existing host authentication. |
| `gh-graphql` | Official GraphQL operations through `gh api graphql`, using gh's existing host authentication. |
| `rest` | Direct official REST requests with an existing environment token. No gh credential-store lookup. REST has no PR readiness transition or image-byte upload operation. |
| `graphql` | Direct official GraphQL operations with an existing environment token. Supports bound PR mutations, including readiness, but does not supply a complete compare patch or upload image bytes. |
| `mcp` | A live host bridge and an authenticated connection with the documented tools. `--mcp-profile github --mcp-server NAME` binds the official GitHub MCP tools, including an explicitly configured enterprise host. `--mcp-profile codex` binds the Codex GitHub connector on github.com. Discover and check actual schemas before dispatch. |

Direct API methods use `GH_TOKEN` or `GITHUB_TOKEN`; supported enterprise hosts can use `GH_ENTERPRISE_TOKEN` or `GITHUB_ENTERPRISE_TOKEN`. Method support does not prove that the executable, server capability, authentication or permission is available. Use nonmutating capability discovery and targeted identity probes for selected methods. Do not probe every configured account or attempt writes to discover permission.

PR read operations are `refs`, `inventory`, `metadata`, `compare` and `files`. Write operations are `create`, `body`, `attach`, `ready` and `draft`. For example, MCP creation can use `--route compare=gh-rest` for a complete comparison and `--route ready=gh-graphql` for readiness. The official MCP profile has no complete API compare operation. Pinned Git comparisons can supply the missing evidence. If neither route covers the change, the PR stays draft. Missing required identity or inventory blocks publication.

Each selected writer verifies its own actor and canonical target before dispatch. A separate reader cannot establish the writer's destination. Returned PR URLs must match the selected host. MCP's official profile requires `get_commit` with `detail: "none"` for the pinned-commit check; the Codex profile uses its API fetch operation. Missing or mismatched identity stops before the write. Other tools, profiles or server configurations need an explicit supported binding; a similarly named tool is not proof of compatibility.

MCP operations and host uploads use the [host bridge procedure](host-bridge.md). Use a live process with stdin open or [file mode in Claude Code](host-bridge.md#use-claude-code-in-the-background). Pass `--project /absolute/consumer/project` so its pending action lives in the project whose native hooks will receive the call. MCP operations need no gh binary or gh credentials; a separately selected CLI attachment or API method does. Host uploads use the selected uploader's existing authentication. For a no-gh workflow, use host uploads or existing URLs and exclude CLI methods. Do not restart the helper between requests.

```bash
sh .bstack/package/runtime/launch.sh . github/pr.py scan --repo owner/repo --host github.com --base main --head codex/change --out .bstack/pr/scan.json --transport mcp --mcp-profile github --project "$PWD"
sh .bstack/package/runtime/launch.sh . github/pr.py publish --bundle .bstack/pr/bundle --write --transport mcp --mcp-profile github --project "$PWD" --media-method existing --media-bindings .bstack/pr/asset-bindings.json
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

Run `prepare` as its own command with the literal launcher and helper paths shown above. The native hook uses those paths to attach model attribution. Do not supply your own model flag for ordinary agent use. Codex, Cursor and OpenCode expose host-selected identity; Claude, Grok, Copilot CLI and Amp adapters use the exact tool call's native response metadata. VS Code Copilot versions whose hooks omit model metadata report `vscode_model_not_exposed_during_tool_call`; completed conversation metadata cannot identify the current running call. Disabled or untrusted hooks cannot capture attribution. The returned record distinguishes these limits from manual `--author-model` assertions and rejects conflicts. The footer names the preparing model and stays unchanged during publication or retries.

Read `attributionNotice` in the preparation result. `no_host_context` means no model information reached the helper; the hook may be missing or the command may not match its supported form. Check the literal helper and launcher paths in this checkout and the installed hook's enabled and trust state in your current host. Repair delivery and retry there, using a fresh session with the same host and model if needed. Do not hand preparation to another model to fill the footer. When the host does not expose this call's model, the notice preserves that reason and the footer remains unavailable. Do not fill it from a configured model or another call.

Add `--media .bstack/pr/media.json` when the body contains media markers. Add `--draft` to `prepare` for draft-only authorization, missing required checks, or unfinished work. `prepare` counts the authored prose with visual fallbacks expanded, excluding generated helper notices and signature; if it exceeds 650 words, shorten it. Use `--length-exception 'reason'` only for a required project template or material risk that truly needs more detail. Inspect the prepared body, its attribution record, and the read-only publication plan. Confirm the helper's linked overlap notice describes the evidence accurately and that its Reviewer attention gives a concrete next step. Keep other genuine reviewer actions from the authored body.

The helper must complete its final freshness check immediately before creation. If the head, base, or open-PR evidence changed before creation, refresh the scan and affected substantive reviews, then prepare again. Do not reuse a stale classification to make a PR ready. Failed or incomplete coverage stays explicit and draft. When the user has already authorized publication to this destination, proceed without asking again:

```bash
sh .bstack/package/runtime/launch.sh . github/pr.py publish --bundle .bstack/pr/bundle --write
```

Publication creates a draft first. Images may arrive in the create command or a later attachment operation. Until every required image and the exact final body are verified, publication remains incomplete and the PR stays draft. Required screenshots cannot be replaced with diagrams. Only a complete, clear, fresh review and applicable ready-publication scope permit a ready PR. A flagged PR still gets created as a draft when publication is authorized. The helper inserts a linked warning above the briefing and specific actions below it. Preserve those warnings during edits until a fresh substantive review resolves them. Do not promote a prior draft merely because another PR closed or the current scan no longer flags it.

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

A failed attempt records its method, target, writer identity and outcome, including the actual CLI exit code when available and a bounded, redacted diagnostic. Once the prior effect is known, the agent may select another permitted method for the operation. An explicit policy denial is not authorization to evade that policy. No failure triggers a blind sequence of alternative writes.

An unknown create remains unknown across method changes. Rerun the same bundle to search for its exact marker and target; the helper will not create another PR blindly. A definite rejection may reuse the prepared bundle through a permitted method. A nonzero attachment command can still have created a PR or uploaded some images. Preserve the returned PR identity, observed URLs and pending work; reconcile those effects before retrying. Refresh can reconcile an already applied exact body without repeating the update. Human edits, changed targets, ambiguous markers and stale review evidence stop further writes.

An uncertain or partial upload stops without an alternate upload or fallback edit. An exact complete body observed on a later read can be recovered without uploading again. Otherwise inspect the saved PR and asset receipts. For host uploads, keep the same `--media-method` and supply confirmed `--media-bindings FILE`; if the outcome cannot be established, keep the PR draft and report the unresolved asset. Do not delete saved state or blindly repeat the upload. If a fresh ownership and target check finds the exact complete prepared fallback already on the PR, an explicit `--media-method fallback` retry can finish without another upload or body rewrite. A partial body does not qualify. Explicit `--media-method existing --media-bindings FILE` can reconcile confirmed URLs into an owned draft after fresh target and body checks; it performs no upload. A fresh, explicitly reviewed refresh can replace an inspected partial body when its recorded ownership still matches. A ready PR needs an authorized refresh for media changes.

Verify the final PR's content, visuals or fallbacks, base, head, and status through the selected read route. Report the URL and any limits, including receipt-only asset verification and workflow-only host enforcement. Use the host's PR attachment capability when available. Opening a PR does not authorize comments on other PRs, review requests, a merge, or ongoing monitoring.
