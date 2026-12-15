---
name: reflect
description: Reflect on an agent session and propose workflow improvements. Audit repository history for recurring mistakes only on /reflect repo or a clear request for that audit.
metadata:
  author: Brenden Bishop
  attribution: ../../ATTRIBUTION.md
disable-model-invocation: false
---

# Reflect

## Choose the evidence

For `/reflect repo` or a clear request to audit repository history for recurring mistakes, follow the [repository audit](repository.md). Use local Git history without reading sessions. Keep the audit read-only. Apply the checks below and stop at a proposal and replay plan.

Otherwise, `/reflect` reviews the current session or the sessions the user names. Use the [session reader](../../shared/session_history.py) only when that history is available and in scope. For Amp, confirm the thread belongs to the selected project before passing `--allow-unverified-amp`. An in-context conversation summary is a valid narrower source when a transcript is unavailable. Keep raw transcripts out of the resulting skill and repository.

## Weigh the evidence

Group mistakes by cause. Call a pattern recurring only when you can cite two independent incidents. A review comment and the commit that fixes it count once. Rank findings by impact and frequency. Keep serious one-offs visible.

Before proposing another check, read the project's check commands, hooks and CI jobs. For the affected change, did the check exist, run, cover that path and fail the build on error? Check logs when available. Distinguish a missing check from one that was skipped, broken or ignored. Flag unknowns.

Prefer removing the cause or making the invalid state impossible. Repair existing checks before adding a lint rule or behavioral test. Reserve written guidance for judgment calls or hard-to-find information.

Show the proposed change and why you ruled out alternatives. For repository audits, describe the replay and stop. For session reflection, implement and verify only within existing authorization. To prove a check, replay a real past mistake in isolation. Show how it slipped through before, then run the revised check on the same mistake and on a valid case. Confirm the expected failure and clean pass. Report local and CI evidence separately and name any unverified steps.

For independent reviews, use the host's supported agents and model choices. Say when the review used one model or incomplete history. Use the installed memory policy for any personal-memory proposal and get approval for its exact content. Do not file external tickets automatically.
