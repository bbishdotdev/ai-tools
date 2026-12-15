---
name: maintain-verification-skill
description: Audit a project verification skill against source and live user behavior, then repair only proven drift. Use for an explicit verifier or feature-map maintenance pass.
disable-model-invocation: true
metadata:
  author: Brenden Bishop
  attribution: ../../ATTRIBUTION.md
---

# Maintain a verification skill

Use this for a requested full audit of a project's verifier. Keep repairs within the user's scope and the [project verification policy](../../shared/references/verification-policy.md). For a normal feature or bug fix, run or update only the affected recipe.

## Find the verifier

Look first under `.agents/skills/verify-*/` for a skill with Launch, Doctor, Drive, Evidence, Cleanup, and a `features/` index. Also check existing project skill locations so a verifier created before BStack is not ignored. If several match, ask which one to audit. If none match, use `create-verification-skill` when creating one is in scope.

The shared location for a new BStack verifier is `.agents/skills/verify-<app>/`. For an existing verifier elsewhere, keep its files in place until the user requests a move. Do not make a second copy that can drift. To bind a shared verifier to the hosts selected for this repo, use the binder in the installed `create-verification-skill/scripts/` directory. Preview before `--apply`; stop on a collision. A new agent session may be needed to discover changed links.

## Audit

1. Read the feature index and every listed file. Check each feature against source. Parallel read-only agents can divide independent features.
2. Look beyond the map. When history is available, sample a short, stated range of recent commits for frequently changed paths, including unmapped ones. Check available defect reports and PR feedback. Count a gap only when you can name a user action and a failure the current recipes would miss.
3. Rank gaps by strength of evidence and risk to users. Cite the evidence and the missing action or assertion. Fix dead, duplicate, missing or inaccurate entries only when source or live behavior proves the change. Group checks into as few live app states as practical.
4. Follow the verifier's launch and doctor steps. Check [clean startup and readiness](../create-verification-skill/INSTRUCTIONS.md#2-write-the-shared-skill) before driving every mapped feature through its user-facing entry point. Save the action and result. Mark unreachable paths and setup steps skipped by a substitute environment as unverified. Name the missing prerequisite.
5. When a drive fails, check the instance again and reset to known state before retrying. Keep earlier proof. Clean up processes and test data after the final drive.
6. Classify each result: stale map, broken driver, product defect, or missing prerequisite. Repair only the verifier's skill, map, and owned helper scripts. A product defect belongs in a separate implementation task.

Report one outcome: `clean`, `changed`, or `blocked`, with the ranked gaps, features covered and evidence location. If changes were made, rerun the corrected path. Use `to-pr` when PR delivery is requested or already authorized; this maintenance pass does not create a PR by default.
