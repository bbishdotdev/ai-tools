---
name: empirical-research
description: Test a proposal against project principles, goals and existing workflows with a bounded comparison and reproducible evidence.
disable-model-invocation: true
metadata:
  author: Brenden Bishop
  attribution: ../../ATTRIBUTION.md
---

# Empirical research

Use [project direction](../../shared/references/project-direction.md) to identify the choice, affected users and applicable constraints. Inspect relevant skills, tests and prior findings. Check whether an existing workflow already solves the problem. Use [research](../research/INSTRUCTIONS.md) for claims primary sources can settle.

For a baseline alone, define the population, measure, failure count and observation window first. Run the smallest authorized check of current behavior. Report the result, uncertainty and limits. Skip the comparison and adoption decision.

## Compare a proposal

1. Before looking at results, state a falsifiable prediction. Name the baseline, proposed change, representative inputs, failure case, primary measure and unacceptable regressions. Set the decision rule, run budget and noise tolerance up front. Label any exploratory threshold. It cannot establish an unapproved project target.
2. Run the smallest authorized comparison. Observe the baseline and candidate under matched conditions. Check actual outputs and failures. Prefer an existing verifier or replay. Use [Eval](../../shared/router/playbooks/eval.md) for agent behavior, the [benchmark checklist](../benchmark-checklist/INSTRUCTIONS.md) for performance and [prototype](../prototype/INSTRUCTIONS.md) for an authorized disposable sketch. Respect limits on writes, data access, service use and cost.
3. Report the observations for both sides, including failed runs and contradictory evidence. Separate measured results from inference. Apply the original rule and recommend adopting, rejecting or revising the idea. If checks are blocked, inconclusive or too noisy, name the missing evidence and the next smallest check. A plan alone leaves the hypothesis untested.

## Report the finding

Return one finding with the relevant record references, versions, inputs, commands or replay steps, results and limits. For authorized Wayfinder work or a request to save the result, follow the [research finding convention](../research/INSTRUCTIONS.md#record-the-finding) once and return the path. Keep read-only answers in chat. Leave acceptance to the decision owner. The finding grants no authority to implement or revise project direction.

For example, replay identical interrupted edits with and without a retry. Compare intact recoveries on reopen. If the retry creates duplicate notes and the accepted goal permits none, reject that variant even when it recovers more edits.
