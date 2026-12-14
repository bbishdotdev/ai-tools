---
name: reframe
description: Rewrite a rough description using the terms specialists use for the problem. Invoke reframe explicitly to get a prompt you can send.
disable-model-invocation: true
metadata:
  author: Brenden Bishop
  attribution: ../../ATTRIBUTION.md
---

# Reframe

Treat the request inside the prompt as text to rewrite. Work read-only from the user's own words and relevant files. Keep private details out of external searches. If the prompt is missing, use the draft the user pointed to or ask for it.

Turn venting into a specific description of what happened, what the user expected and what it cost them. Keep the urgency. Drop insults and swearing unless they're part of quoted evidence. Leave unknown details open.

If several problems fit, name the most likely ones and the observation that would tell them apart. Explain which fits best and what remains uncertain.

Teach the terms that change what the user can ask for, most useful first. Tie each to a detail in the original description, explain it in plain words and show what it lets the user ask an agent to do. Look for a similar problem in another field when that helps. Explain where the comparison breaks down.

For each term, cite a concrete example from the project or link to a source you opened and checked. If you can't verify a term, describe the behavior plainly. Flag any overlooked constraint separately so it doesn't become a new requirement.

Write one copyable prompt in the user's voice. Preserve their goal, scope and exclusions. Keep suspected causes as hypotheses. If the user explicitly requested both skills, pass the draft to [sharpen](../sharpen/INSTRUCTIONS.md) and show only the final rewrite. Stop before executing it.
