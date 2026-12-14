---
name: recall
description: Catch up on a chat, project or topic and identify decisions still waiting on the user. Use for catch-me-up and where-did-I-leave-off requests.
metadata:
  author: Brenden Bishop
  attribution: ../../ATTRIBUTION.md
disable-model-invocation: false
---

# Recall

Stay read-only. For a catch-up on this chat, start after the user's previous message unless they give another starting point. Notifications and agent reports don't reset that boundary. Include earlier decisions still waiting on the user.

For broader recall, use the requested scope or default to the active project and the last seven days. Skip the search when the supplied context suffices. Otherwise use the [session reader](../../shared/session_history.py) to list sessions and open only relevant ones. Never search unrelated projects. For Amp, confirm project and time window independently before passing `--allow-unverified-amp`. To resume one identified chat or handoff, use session-pickup or [handoff](../../shared/handoff/INSTRUCTIONS.md).

Recheck consequential claims against current Git, PR, ticket or workspace evidence when available. Cite the session or artifact. Flag gaps and distinguish what an agent reported from what you verified.

For a catch-up, lead with what needs the user's decision or say nothing's waiting on them. For each call, give the options, your pick, the evidence and the risk or cost. Link the item when available. Summarize what changed for the user, what's unfinished and what you can do next. Keep work you can handle off their action list. Don't create durable memory.
