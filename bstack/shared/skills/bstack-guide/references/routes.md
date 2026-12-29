# Common routes through bstack

These are examples, not a required sequence. Choose only the steps that help with the current request, and resolve the selected skill through the installed `index.json`.

| What the person wants | Useful starting point |
| --- | --- |
| Improve a prompt before sending it | Invoke `reframe` to name the problem in precise terms or `sharpen` to specify a method and a check. Ask for both to sharpen the reframed prompt. Neither runs the task. |
| Decide if a change made an agent more reliable | Ask for an Eval on matched tasks. Include an unrelated request to catch accidental routing. |
| Find recurring mistakes without a session transcript | Try `/reflect repo` with a path or commit range. The read-only report traces the cause and proposes a replay. |
| Decide whether to remove a rule | Ask Eval to compare the same tasks with and without that instruction, including a valid exception. |
| Find gaps in a verifier | Request a full `maintain-verification-skill` audit. It checks the mapped paths and ranks missing checks by risk. |
| Validate a performance claim | Use `benchmark-checklist` to check work completed, failures and variation. Perf issue and Hillclimb use it when measuring. |
| Catch up or investigate repeated mistakes | `recall` surfaces decisions waiting on you. `reflect` checks whether existing safeguards ran and how to prove a proposed fix. |
| Understand existing code | `how` for how it works; `why` for the reason behind behavior; `teach` for a fuller explanation; `bro` only to restate the last answer more plainly. |
| Fix a bug or build a clear feature | State the task normally with auto mode on, invoke `poteto-mode` for manual engineering routing, or use `implement` for an accepted plan. |
| Record how a team chooses between alternatives | `design-principles` turns a recurring choice into a preference with exceptions. |
| Agree on what success looks like | `project-goals` connects subsystem measures to project outcomes and identifies what must stay intact. |
| Check whether an idea actually helps | `empirical-research` compares against a baseline. Use `research` for source questions. |
| Shape an idea | `grill-me` for questions, `grill-with-docs` when source material matters, or `wayfinder` when several decisions need a persistent map. |
| Compare a product or UI direction | `prototype` for disposable variants and iteration; a choice can then move through `handoff` to a clean implementation context. |
| Compare several attempts at the same task | `arena` produces competing proposals or implementations within the requested scope, compares them, and combines the strongest result. The agent explains the participant count and model choices before starting. |
| Challenge existing work | `interrogate` asks separate reviewers to look for consequential problems and returns findings without applying fixes. The agent states the reviewer lineup and any limits on model diversity. |
| Turn decisions into buildable work | `to-spec` for accepted scope; `to-tickets` when slices and a board help. Either can be skipped when the request is already clear. |
| Work on a PR | `to-pr` to prepare it, `review-pr` for independent review, and `resolve-pr` to assess feedback on the author's side. Each can be used on its own. |

The local workspace app and CLI share Wayfinder maps, specs, and tickets. They work offline by default. GitHub PR operations are separate; a local ticket is not silently posted to GitHub, Jira, or Linear. `review-pr` has additional CLI and authentication needs. Check its own instructions before promising a run.

Shared personal memory is optional and separate from project installation. `bstack-setup` previews it before changing user-wide settings. The project baseline in `AGENTS.md` and `CLAUDE.md` is not personal memory.

To teach a full journey, pick one realistic example and pause at each meaningful decision: what is known, what needs a person to decide, what artifact survives, and whether a fresh context would help. Don't portray planning as a gate before every bug fix, or a ticket as a prerequisite for implementation.
