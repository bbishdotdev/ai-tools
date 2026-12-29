---
name: design-principles
description: Define, apply or revise project principles that decide recurring product and engineering trade-offs.
disable-model-invocation: true
metadata:
  author: Brenden Bishop
  attribution: ../../ATTRIBUTION.md
---

# Design principles

Follow [project direction](../../shared/references/project-direction.md) to locate, evaluate and record principles. For a choice between options, apply the relevant accepted principles and show what each option gives up. Stop there if the user only wants a recommendation.

When drafting, start with a real decision. Look for recurring tensions in approved plans, prior choices, user feedback and counterexamples. Cite the source. A pattern in the code may be an accident. Ask the owner about a consequential preference only when the evidence leaves it open.

Write one short entry per recurring trade-off. Say where it applies, what to favor, why the other option is tempting, what cost the team accepts and when the preference changes. Test it against a representative decision and a boundary case. If every option satisfies it, sharpen or drop it. Link measurable outcomes to [project goals](../project-goals/INSTRUCTIONS.md).

For example, a draft principle for note editing might favor recoverable drafts over immediate sync. Save locally before acknowledging an edit, even if collaborators see it later. Disconnect during a save and reopen the note to check recovery. A guest preview that promises to leave no local data falls outside this rule.
