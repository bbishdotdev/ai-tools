---
name: no-comments
description: Remove redundant commentary while preserving documentation and tool directives. Use before review or when comments obscure the implementation.
disable-model-invocation: true
metadata:
  author: Brenden Bishop
  attribution: ../../ATTRIBUTION.md
---

# No comments

Inspect the caller's files or diff. If no scope is given, use the current change. Do not expand into unrelated code.

Follow the project's documentation conventions. Preserve public API documentation, license and generated-file notices, build tags, compiler directives and annotations read by tools. If a comment might affect behavior, identify its consumer before editing it.

Remove dead code and comments that only repeat what the code does. Prefer clearer names and structure when they explain the same behavior. Keep explanations of non-obvious constraints that readers need. Investigate suppressions individually and remove one only after fixing its cause and verifying the relevant check.

If a comment records a fundamental architecture choice that the code cannot express, consult the [architecture decision process](../../shared/references/architecture-decisions.md). Most explanations do not meet the ADR threshold. Do not create an ADR just to move a comment somewhere else.

Use a fresh delegate for an independent pass only when the host supports one and the scope warrants it. Pass this skill and the exact files to the delegate; no named Cursor agent or model is required. Review its findings against the code before editing. Do not claim independent review if none ran.

Run the relevant check after changes. Report what was removed or clarified and any comment or suppression that remains for a specific reason. Do not widen the task merely because a comment hints at another problem.
