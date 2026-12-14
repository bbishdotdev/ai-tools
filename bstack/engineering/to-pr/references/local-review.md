# Review local changes

Stay read-only. Honor a requested file list, diff or commit range. Otherwise resolve the intended target branch and record its merge base with `HEAD`. For an explicit starting commit use that commit. If the base is unclear, say which comparison is missing. Never guess that the project targets `main`.

## Establish what would ship

For a branch or work in progress, inspect each layer separately. Run `git rev-parse --show-toplevel` and use that worktree root for every command below so new files in sibling directories are visible. Keep explicit scope limits. Replace `<start>` with the resolved commit.

| Evidence | What it shows |
| --- | --- |
| `git diff <start> HEAD --` | Committed changes in the proposed PR |
| `git diff --cached --` | Staged changes beyond those commits |
| `git diff --` | Unstaged changes beyond the index |
| `git ls-files --others --exclude-standard -z` | New files to check for relevance, including missing tests or dependencies |

Read relevant new files directly within the project. Keep secrets, ignored state and unrelated edits out of the review. Inspect the combined tracked diff with `git diff <start> --` as needed. A local edit can hide a defect still present in the proposed commit. Verify that version with `git show HEAD:<path>`. Flag any required work missing from the commits. Don't stage or publish it.

## Check two questions separately

1. **Does it meet the request?** Trace the accepted scope to code and tests. Use the supplied issue, accepted spec or project records available within scope. Check omitted or partial requirements, incorrect results and consequential extra behavior. Account for intentional slices. Cite the criterion and code location together. If no external spec is available, state what the change was measured against.
2. **Does it meet project standards?** Check applicable ADRs, contribution and coding guides, and [PR standards](../../../shared/references/pr-standards.md). Use the accepted target's policy. Call out concrete risks or costs and skip style preferences.

Report findings by impact, distinguishing the affected layer and the two judgments. Include missing evidence and any checks that only ran on a dirty tree. For PR preparation, recheck the committed diff after the head changes. Describe only what the proposed commits deliver. A local pass does not count as a hosted PR review.
