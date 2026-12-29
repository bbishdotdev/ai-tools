---
name: project-goals
description: Define or assess success for a project and its subsystems using measurable outcomes and checks for harmful tradeoffs.
disable-model-invocation: true
metadata:
  author: Brenden Bishop
  attribution: ../../ATTRIBUTION.md
---

# Project goals

Follow [project direction](../../shared/references/project-direction.md) to locate, evaluate and record goals. Start with the outcome users need. Link each subsystem goal to the project outcome it should improve. Explain how the link could fail. A local improvement alone cannot establish project success.

Make each goal reproducible. Include the population, measurement window, unit and calculation, dated baseline and source, target and deadline. Identify a countermetric and its acceptable limit. Give the command, query or observation that checks both. Use [design principles](../design-principles/INSTRUCTIONS.md) to identify costs the project will not accept.

Keep unknowns explicit. For a missing baseline give the smallest way to measure it. Label proposed targets and limits as proposals until the decision owner accepts them. When assessing progress, compare like populations and time windows. Report missing or stale evidence and what would settle the question. Use [empirical research](../../engineering/empirical-research/INSTRUCTIONS.md) to establish a baseline or run a comparison.

For example, a draft goal might track the weekly share of interrupted edits recovered intact on reopen. Divide recovered edits by all interrupted edits in the replay suite. Track the local store's durable writes as a contributor and count duplicate notes as a countermetric. Rerun the same interruption cases and compare reopened text and note IDs with the originals. Leave the baseline unknown until measured.
