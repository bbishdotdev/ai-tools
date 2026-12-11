# Publish a reviewed briefing

Use the [GitHub helper](../../../github/pr.py) for GitHub. It needs Python 3 and an explicitly selected, authenticated route for the selected host. Choose `--transport cli`, `rest`, or `mcp`; `cli` remains the default. Inspect its help and available operations before use. Other forges follow the same review policy through supported tools. If those tools are unavailable, keep a local draft and name the missing delivery step. Do not claim GitHub commands support another forge.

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

Put `<!-- bstack-visual:screen -->` in the body for this example. Required media must have a successful upload or a verified existing URL before PR writes. Keep screenshots and prepared assets in ignored local work storage; uploading an attachment does not commit those files to the repository. Inspect rendered images and verify screenshot provenance before publication.

Choose media delivery before writes. Required screenshots need `native`, `host` or `existing`; `auto` and `cli` reject assets without a fallback before PR writes. For assets with a fallback, `--media-method auto` uses the selected route's attachment capability when available, otherwise the supplied diagram. It never switches transports. `cli` explicitly requires CLI attachment support. `fallback` is available only when every asset has a fallback. `existing` binds approved image URLs to the prepared files. `native` uploads attachments directly to GitHub.com, independently of the PR connection. `host` asks the current host to use an available, permitted browser upload, native upload or discovered MCP upload tool. Neither bundled MCP profile currently has an upload tool; do not invent one. Do not add an external image service or commit PR-only files to obtain URLs without authorization.

`native` needs an existing `GH_TOKEN` or `GITHUB_TOKEN` with attachment access to the selected repository. It does not read gh's credential store or call `gh pr edit`. It validates the repository using that token before uploading the prepared bytes. The uploader supports nonempty PNG, JPEG, GIF, WebP and SVG images up to 10 MiB on github.com. Other hosts, unsupported files and redirects are rejected before credentials can be sent to another destination. This method uses the [upload protocol implemented by the official GitHub CLI](https://github.com/cli/cli/blob/trunk/internal/attachments/client.go), rather than a general documented REST attachment API. Token and server support still need a real upload check.

For an MCP PR writer with native attachment upload, select both explicitly:

```sh
python3 "$PR_HELPER" publish --bundle .bstack/pr/bundle --write --transport mcp --mcp-profile codex --project "$PWD" --media-method native
```

For `existing`, pass `--media-bindings .bstack/pr/asset-bindings.json`. The array must cover every prepared asset exactly once:

```json
[
  {
    "id": "flow",
    "sha256": "HASH_FROM_BUNDLE_FILES",
    "url": "https://github.com/user-attachments/assets/UPLOADED_ASSET",
    "verification": "host-receipt",
    "receipt": "Observed native upload; image bytes were not retrieved"
  }
]
```

Prefer `verification: "readback"` with a `readback_file` containing bytes downloaded from that exact URL through an approved tool. The helper compares those bytes with the prepared file hash. A host receipt verifies the reported mapping only; report that the uploaded bytes were not independently read back. URLs must use HTTPS without credentials on the selected GitHub host. A separate approved destination needs `--media-host assets.example`. Do not substitute a local source file for a URL download and call it readback evidence. The selected CLI verifies its exact prepared upload inputs and final body placement. Its first returned URL mapping is uploader evidence; it does not independently read back image bytes. The result reports that limit. The helper saves the exact resolved body; later URL substitutions fail the body check.

## Select the GitHub route

Use the same selection on `scan`, `publish`, and `refresh`. Reads use the selected transport too. If a permitted mixed route is needed, set `--read-transport` explicitly before the run. Selection is a capability choice, never an automatic reaction to a denial.

| Route | Requirements and limits |
| --- | --- |
| `cli` | Authenticated `gh` for the selected host. Supports reads, draft creation, body updates and readiness. Attachments require the CLI's advertised `--attach` support on github.com. |
| `rest` | Direct HTTPS and an existing `GH_TOKEN` or `GITHUB_TOKEN`. Enterprise hosts can use `GH_ENTERPRISE_TOKEN` or `GITHUB_ENTERPRISE_TOKEN`. It does not read gh's credential store. Supports reads, draft creation and body updates. Readiness transitions are unavailable, so publication keeps a draft and a refresh requiring a draft transition stops before writing. |
| `mcp` | A live host bridge and an authenticated connection with the documented tools. `--mcp-profile github --mcp-server NAME` binds the official GitHub MCP tools, including an explicitly configured enterprise host. `--mcp-profile codex` binds the Codex GitHub connector on github.com. Discover and check actual schemas before dispatch. |

The official MCP profile has no complete compare operation. It records incomplete comparison coverage and keeps the PR draft. An explicitly selected capable read route can supply that comparison. Required branch and PR metadata must still be available; missing initial identity or inventory blocks publication. Returned PR URLs must match the selected host. Before uploads and again immediately before each PR mutation, the selected MCP writer reads the pinned head commit through its own connection and verifies its SHA and HTTPS host/repository URL. The official profile requires `get_commit` with `detail: "none"`; the Codex profile uses its API fetch operation. A separate reader cannot establish the writer's destination. If that identity read is unavailable or mismatched, publication stops before dispatch and does not record an uncertain create attempt. Other tools, profiles, or enterprise connection configurations need an explicit supported binding; a similarly named tool is not proof of compatibility.

MCP operations and host uploads use the [host bridge procedure](host-bridge.md). Start the helper as a live process with stdin open and pass `--project /absolute/consumer/project` so its pending action lives in the project whose native hooks will receive the call. MCP PR operations need no gh binary or gh credentials. A separately selected native uploader uses its own environment token. Do not restart the helper between requests.

```bash
python3 "$PR_HELPER" scan --repo owner/repo --host github.com --base main --head codex/change --out .bstack/pr/scan.json --transport mcp --mcp-profile github --project "$PWD"
python3 "$PR_HELPER" publish --bundle .bstack/pr/bundle --write --transport mcp --mcp-profile github --project "$PWD" --media-method existing --media-bindings .bstack/pr/asset-bindings.json
```

Check package integrity with normal doctor, then inspect the selected connection's tools and run the read-only scan through that route. The `to-pr` live doctor checks the model used for visuals; it does not certify GitHub writes, MCP hook delivery, or attachment upload. Report those checks separately.

## Read all open work

Set `PR_HELPER` to the resolved helper path. The repository and branch names below are illustrative; replace them with the verified values.

```bash
python3 "$PR_HELPER" scan --repo owner/repo --host github.com --base main --head codex/change --out .bstack/pr/scan.json
python3 "$PR_HELPER" show --scan .bstack/pr/scan.json
python3 "$PR_HELPER" show --scan .bstack/pr/scan.json --target
```

Default `show` returns compact inventory and coverage. `--target` returns the proposed change, and `--number N` returns one PR's details. Use `--full` only when the complete raw scan is needed; it can include every patch.

The scan supplies candidate evidence. Review the full open-PR inventory, including drafts. Search by intended outcome, ticket, feature, subsystem, public contracts, and accepted decisions, as well as changed files. Titles cannot establish that the remaining PRs are unrelated. Read the body and matching diff for each relevant PR. Follow decision links when they affect the classification.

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
python3 /absolute/path/to/github/pr.py prepare --scan .bstack/pr/scan.json --review .bstack/pr/review.json --title 'fix(workspace): preserve the current ticket owner' --body .bstack/pr/body.md --out .bstack/pr/bundle
python3 "$PR_HELPER" publish --bundle .bstack/pr/bundle
```

Replace the illustrative absolute helper path with the resolved installed path. Write that path literally in the `prepare` command so the native hook can attach attribution to that invocation. Other helper commands can keep using `PR_HELPER`. Do not supply your own model flag for ordinary agent use. Codex, Cursor and OpenCode expose host-selected identity; Claude, Grok, Copilot CLI and Amp adapters use the exact tool call's native response metadata. VS Code Copilot versions whose hooks omit model metadata report `vscode_model_not_exposed_during_tool_call`; completed conversation metadata cannot identify the current running call. Disabled or untrusted hooks cannot capture attribution. The returned record distinguishes these limits from manual `--author-model` assertions and rejects conflicts. The footer names the preparing model and stays unchanged during publication or retries.

Read `attributionNotice` in the preparation result. `no_host_context` means no model information reached the helper; the hook may be missing or the command may not match its supported form. Check the literal absolute helper path and the installed hook's enabled and trust state in your current host. Repair delivery and retry there, using a fresh session with the same host and model if needed. Do not hand preparation to another model to fill the footer. When the host does not expose this call's model, the notice preserves that reason and the footer remains unavailable. Do not fill it from a configured model or another call.

Add `--media .bstack/pr/media.json` when the body contains media markers. Add `--draft` to `prepare` for draft-only authorization, missing required checks, or unfinished work. `prepare` counts the authored prose with visual fallbacks expanded, excluding generated helper notices and signature; if it exceeds 650 words, shorten it. Use `--length-exception 'reason'` only for a required project template or material risk that truly needs more detail. Inspect the prepared body, its attribution record, and the read-only publication plan. Confirm the helper's linked overlap notice describes the evidence accurately and that its Reviewer attention gives a concrete next step. Keep other genuine reviewer actions from the authored body.

The helper must complete its final freshness check immediately before creation. If the head, base, or open-PR evidence changed before creation, refresh the scan and affected substantive reviews, then prepare again. Do not reuse a stale classification to make a PR ready. Failed or incomplete coverage stays explicit and draft. When the user has already authorized publication to this destination, proceed without asking again:

```bash
python3 "$PR_HELPER" publish --bundle .bstack/pr/bundle --write
```

Publication creates a draft first, using either the exact resolved image body or an explicitly supplied complete diagram fallback. Required screenshots cannot be replaced with diagrams. Only a complete, clear, fresh review and applicable ready-publication scope permit a ready PR. A flagged PR still gets created as a draft when publication is authorized. The helper inserts a linked warning above the briefing and specific actions below it. Preserve those warnings during edits until a fresh substantive review resolves them. Do not promote a prior draft merely because another PR closed or the current scan no longer flags it.

If a PR already exists and its review becomes stale, leave it draft for an explicit reviewed follow-up. A new bundle cannot publish over that PR. When the user authorizes an updated description, scan the current branch, review all other open PRs, prepare a new bundle, and refresh the existing PR from the bundle that published it:

```bash
python3 "$PR_HELPER" refresh --bundle .bstack/pr/bundle-2 --from .bstack/pr/bundle
python3 "$PR_HELPER" refresh --bundle .bstack/pr/bundle-2 --from .bstack/pr/bundle --write
```

The refresh only proceeds while the PR still carries the previous bundle's marker, target, and last published body, and the new scan is fresh. If the new bundle requires draft, refresh first returns a ready PR to draft and verifies its status before replacing the body or attaching media. Otherwise it preserves the current readiness. Refresh never marks a draft ready. Never create a replacement PR to bypass these checks.

A rejected write stops all remaining writes in that invocation. The saved mutation includes the actual CLI exit code when available and a bounded, redacted diagnostic; MCP and REST do not invent a CLI status. Resolve the restriction before retrying or explicitly selecting another permitted route. Do not rename operations or switch APIs to evade a policy denial.

An unknown create remains unknown across route changes. Rerun the same bundle to search for its exact marker and target; the helper will not create another PR blindly. A definite rejection may reuse the prepared bundle after the restriction is resolved. Refresh can reconcile an already applied exact body without repeating the update. Human edits, changed targets, ambiguous markers and stale review evidence stop further writes.

An uncertain or partial upload stops without an alternate upload or fallback edit. An exact complete body observed on a later read can be recovered without uploading again. Otherwise inspect the saved PR and asset receipts. For native or host uploads, keep the same `--media-method` and supply confirmed `--media-bindings FILE`; if the outcome cannot be established, keep the PR draft and report the unresolved asset. Do not delete saved state or blindly repeat the upload. If a fresh ownership and target check finds the exact complete prepared fallback already on the PR, an explicit `--media-method fallback` retry can finish without another upload or body rewrite. A partial body does not qualify. Explicit `--media-method existing --media-bindings FILE` can reconcile confirmed URLs into an owned draft after fresh target and body checks; it performs no upload. A fresh, explicitly reviewed refresh can replace an inspected partial body when its recorded ownership still matches. A ready PR needs an authorized refresh for media changes.

Verify the final PR's content, visuals or fallbacks, base, head, and status through the selected read route. Report the URL and any limits, including receipt-only asset verification and workflow-only host enforcement. Use the host's PR attachment capability when available. Opening a PR does not authorize comments on other PRs, review requests, a merge, or ongoing monitoring.
