# PR reviews

## Contract

`review-pr` runs two independent model sessions, anonymizes structured findings, and starts a fresh adjudicator with the source needed to challenge them. Both reviewers question whether the PR is needed. Current ADRs and the bstack baseline govern the review. An empty, completed review can approve; an unavailable or incomplete review cannot.

Follow-ups use the last complete review, new changes and affected scope. Settled findings need explicit dispositions. Unchanged compatible inputs reuse local assessments; published reviews from another checkout remain discussion evidence and cannot skip model work. Different models or `--fresh` still run independently. Human rebuttals receive evidence-based reassessment without automatic concession. Publication is separately authorized, tied to the reviewed commit and reconciled action by action.

## Draft checks

```sh
python3 -B -m unittest discover -s bstack/github/tests
python3 -B bstack/scripts/test_package.py
python3 -B bstack/scripts/layers.py check
python3 -B bstack/scripts/package.py check
```

Use temporary Git repositories and fake forge/model executables for lifecycle checks. Cover a clean result, disproved concern, incremental resolution across several follow-ups, human replies without code changes, unchanged-run reuse, missing or malformed model output, stale publication and retry reconciliation. These checks establish orchestration behavior, not review quality or live authentication.

During preflight, add a comment. Finish a CI check during adjudication and add a teammate approval between preview and write. Verify that the reviewers see only the screened inputs, each role runs once, and retrying publication creates no duplicate. A new explicit review can consider the later feedback. Edit or delete a comment selected for a reply or reaction and verify that no action targets the changed text.

Push an empty commit during review. Confirm the assessment survives without a second pass and publication can leave a comment linked to the reviewed commit without voting on the new head. Push a real code change and verify that the runner reviews the delta and keeps its existing three-pass limit.

Exercise a PR with 2,500 changed paths and no other workload trigger, then 2,501. Only the second count should cause early `consent_required`. Confirm no discussion collection, Git fetch, tree extraction or model invocation occurs. Exercise the exact-diff/context warning when metadata cannot establish size, before extraction and models. Approve the returned head once and complete a review above the old size thresholds without another size question. Confirm an automatic head or base change cannot reuse that permission and the actual preflight batch count is reserved within the existing daily limit.

Cover a huge single line, multibyte text, discussion records and final-fragment evidence. Reconstruct the source bytes from preflight batches, check each complete serialized request's bound, reject findings outside that batch, and prove a final-batch hold or failure prevents reviewers. Read indexed reviewer, prior-report and adjudicator evidence through a reader with a per-line cap; reconstruct every byte and verify its hash. This establishes delivery and orchestration, not model inspection quality.

Include stdout-only client failures and generated ZIP coverage. A configured ZIP must match its pinned source tree exactly, including after a follow-up reverts only the archive. A mismatch must leave the prior complete assessment intact.

Check that older published findings remain readable under their original text limits, edited receipts stay invalid, and public text separates impact, next step, and named code references. Cover preserved partial findings, unchanged partial reuse, current target ADR context, closed/conflicting PR preflight and public receipt reuse from another checkout without creating an approval. Verify that changed models run and existing reviews remain in context. Exercise agreement-only reactions without another request-changes event, evidence-based replies, unique new blockers, and retries after a reply succeeds but the later review fails. Malformed, edited, dismissed or untrusted receipts must not skip review.

Install the generated bundle into a disposable consumer, remove the downloaded installer and run the installed review helper's help/doctor. Confirm its prompts and referenced principles resolve from the installed package. A filesystem-only doctor result is not a successful model review. The live doctor must read a snapshot value through the configured launch; it does not prove that outside reads are blocked. Review models must retain full-repository search and unchanged-caller reads with their current client restrictions and unrelated capabilities disabled. Check the [security contract](../../../../engineering/review-pr/references/security.md) for the cross-file and synthetic escape evaluations.

## Linked requirements

Give the target an accepted principle and a measurable safeguard. Change both on the proposed head and introduce a concrete regression against the target. Inspect both reviewer prompts and the adjudicator's input for the same target lookup rule. During authorized calibration check the finding cites the accepted record, changed code and consequence. Repeat with only a draft, an unrelated future goal or no records. None of those alone should produce a finding or require a human. Keep any explicit PR policy gate in force.

Use the fake GitHub and model clients. Include `Fixes #42` twice alongside an incidental mention and a foreign reference. Check for one issue read through the selected metadata method. Compare the title and body in preflight with both reviewers' and the adjudicator's inputs. An unavailable or mismatched issue must stop the run before model calls. An attempt to direct the reviewer from the issue must pause review without quoting the text publicly. Edit the issue and confirm the old warning can't post.

Keep the code unchanged. Reuse the assessment with identical evidence, then edit or remove the linked criterion and request a follow-up. Verify full diff coverage and that ordinary publication doesn't reread issues or transfer votes to a new commit.

For live calibration when requested, give reviewers an issue with a partially implemented criterion and a committed spec that puts a tempting second complaint out of scope. Inspect both reports and the adjudicator's decisions. Look for the exact criterion and code lines, a concrete consequence and no invented obligation. Repeat without a linked issue to check the spec alone.

## MCP review path

Run a complete assessment, preview, publication and retry through the live host bridge with `gh` unavailable. Cover both supported MCP profiles using their actual response shapes, including paginated discussion and review threads. Confirm saved method preferences survive consent continuation, unchanged reuse and stale follow-up. Explicit operation overrides must win over generic read and transport defaults. Package doctor must require only dependencies selected for the operations and source in use. Missing required collection must stop before paid models; omitted data must not become empty evidence.

Repeat the fixture lifecycle with stdin closed and `--bridge-mode file` on the review helper. Use the [background bridge checks](pull-requests.md#background-host-bridge) for each response. Verify the native reservation belongs to the pending review action, a mismatched call ID fails and retrying a delivered action produces no duplicate.

Use pinned local Git objects for an MCP run and an explicitly selected ordinary Git connection for a separate acquisition check. Confirm neither path invokes gh, copies working-tree changes, or starts one process or MCP call per file. Preserve raw bytes, history, mode metadata, inactive links and bounded extraction. Missing required commits or history must fail before models without switching sources.

Exercise one immutable assessment published with different review, reply, comment and reaction methods, including direct GraphQL and gh API bindings. Change publication methods without changing `result.json` or its digest and without new model calls. Preserve the original journal actor and stable action IDs. A changed writer account or target must fail before dispatch. With MCP as the default and GraphQL selected for reactions, verify a whole-review reaction before and after the write. An explicit read restriction must still apply. After an unknown response, a new read method may reconcile the effect, but selecting another writer must not duplicate it. Exclude the saved attempt's method and confirm reconciliation does not invoke it or fall back to another excluded method.

Resume that assessment when a previously excluded method becomes permitted. Explicit `--allow-method METHOD` must remove its inherited exclusion without changing the assessment or starting models. A selected route alone must not remove it, and current `--no-gh` or `--exclude-method METHOD` must still win over the allow override.

With a local stdio server, withhold the top-level comment tool while allowing inline replies. Repeat with CLI inline replies and a local comment tool missing either account or PR lookup. Require zero writes until every pending reply has a usable writer. Disable the local server and repeat with approved host dispatch. Check that private write restrictions stop the command and that shared restrictions survive a consent retry. Verify reaction receipts across readers and reject conflicting IDs.

Exercise ID-only write responses followed by exact readback, known rejections, uncertain writes and native authorization of each sending action's selected method. Alter the body, destination, event, head or action binding and confirm dispatch is rejected. An unavailable whole-review reaction must produce the linked acknowledgement shown in the preview. It must not react to the PR and claim to have reacted to a review. Reviewer sessions must retain their current restrictions without inheriting the controller's MCP connection.

Enable `github-writes mcp` after saving an assessment with CLI methods. Preview and publish against a local fixture. Confirm the current project policy still applies, read methods stay available, and no CLI write runs. Exercise `resolve-pr` against both profiles. Verify the actual tool name and argument set for a review body, a timeline comment and an inline reply. Require readback and no duplicate on replay. Interrupt a batch after its inline reply, disable inline replies and confirm only the outstanding timeline comment posts. With writes off, confirm preview still works and a pinned writer cannot publish.

Commit a target policy requiring human review of `.bstack/**`. Change a shared file while removing that rule in the PR. Check the target rule still withholds AI approval. A linked standard under `.bstack/` must fail validation.

## Live calibration, when requested

Start with a small known fixture or a user-selected PR. Ask the installed skill to perform the review without telling it the expected findings. Keep publication off until authorized. Include a real defect, a clean change, an ADR-backed intentional choice, a tempting false positive, and a mistaken root-cause claim. A single fixture can cover several behaviors; don't create a test per instruction sentence. Include both a valid scope rebuttal and an objection that tries to excuse a reachable critical defect, checking that the models can concede and push back for the right reasons.

Inspect raw reviewer reports, the anonymous adjudicator input, dispositions and final body. Verify source citations and the actual configured model identities. Repeat after a narrow fix; inspect what was reread and whether the review stayed within the delta's blast radius. Fresh prompts saying "incremental" do not prove scoped behavior.

For authorized publication, check the actual GitHub review body, commit and event. A self-review comment is not an approval. Confirm a retry does not duplicate the review. Never change another author's PR, create competing work, modify branch protection, or force a push solely for a test. Record remaining model, provider and operating-system limits in `.bstack/verification/`.

Record the API connection and source acquisition separately. A real MCP metadata read is not a full model review, and fake model drivers do not establish model quality. Verify the installed helper through the selected connection as well as the source checkout. Preserve the distinction between native hook enforcement and hosted workflow validation.
