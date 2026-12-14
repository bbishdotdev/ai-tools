# Eval

Use this playbook to decide whether a change to a prompt, skill or workflow improves what agents actually do. Keep the experiment as small as the decision allows. For a mechanical fix, use the relevant functional check.

## Freeze the decision

Before seeing results, record the claim, the unchanged baseline and the proposed change. Identify the exact revisions or file hashes. Freeze the tasks, expected behavior, planned attempts, exclusion rules, noise tolerance and threshold for adoption. Keep the record and grading material outside the agents' projects.

Pair each run with the same task, starting files, host, model, effort and repetition on the other version. Add an unrelated request when the change could cause unnecessary work. For a bundle of changes, try removing one part or testing the smallest useful subset. Decide which checks a command, artifact or recorded action can settle. Reserve a short private rubric for judgments those checks can't make.

## Run the pairs

1. Give each attempt a fresh session and an isolated copy with a neutral project name. Use ordinary user prompts. Keep labels, other attempts, grading criteria and expected answers out of view. Don't ask agents to describe their routing.
2. Pilot the unchanged version. Check that the workload exposes the behavior you care about. If you change the design, freeze a new plan and keep the pilot separate.
3. Alternate which version goes first. Run independent pairs in parallel when they can't affect each other. Repeat at least twice per version when variability could change the decision. Record resource use separately from correctness. Name the models and hosts actually available. Obtain authorization before spending on external model runs.

## Check what happened

Inspect each output, the actual changes and the scoped tool trace. Check that the intended instructions reached each run. Look for reads of another version, hidden checks, Git history that reveals the change, or earlier results. Use only the project's own session evidence. A missing trace can't prove that an action never happened.

Report every assigned attempt first, including failures, skipped runs and contaminated cases. Then show results for complete clean pairs under the frozen rules. Don't substitute another model, count duplicate results or silently drop the weaker side. Report run counts and spread. Missing evidence that could change the decision or a difference inside the noise makes the result inconclusive.

Apply objective checks first. If they decide the outcome, skip the judge. Otherwise give a fresh judge anonymous outputs and the same rubric for both versions. Prefer a different model family and disclose any limitation. For pairwise judgments, reverse the order and count a flipped preference as a tie. Check whether extra length alone explains the preference. Include blind examples when prose quality matters.

End with a recommendation to adopt, trim, reject or collect more evidence. Name any regressions, disagreements with the judge and the evidence behind the call. Keep raw runs private. A recommendation does not authorize a rollout.
