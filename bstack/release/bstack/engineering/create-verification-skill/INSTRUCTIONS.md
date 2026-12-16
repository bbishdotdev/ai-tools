---
name: create-verification-skill
description: Build a project verifier for a substantial new product feature when no verifier exists, following the project's verification setting. The verifier drives real user behavior and records evidence.
metadata:
  author: Brenden Bishop
  attribution: ../../ATTRIBUTION.md
disable-model-invocation: false
---

# Create a verification skill

Build one `verify-<app>` skill for the current Git repository. It teaches the next agent how to start the app, drive a real user path, and tell whether it worked. Put its source in `.agents/skills/verify-<app>/`. Do not put the only copy under `.cursor/`, `.claude/`, or another host directory.

Read the [project verification policy](../../shared/references/verification-policy.md) first. Follow its `off`, `ask`, or `auto` setting before creating a verifier as part of other work. A direct request to create one can proceed. A throwaway prototype or exploration does not need one.

## 1. Find the real user path

Read the repo's run commands and existing tests or control scripts. Identify the primary user surface: UI, CLI, API, mobile app, or library. Use the existing harness if it can drive that surface. If it cannot, make the smallest local driver that can. Do not add a browser or test framework dependency just for this skill when a working tool is already available.

Record what the driver needs: runtime, startup command, environment variables, test account or fixture, port or data directory, and the command that proves the app is ready. Explain each missing prerequisite in plain language before trying to run it. Never invent credentials or treat an unavailable external service as a passing check.

## 2. Write the shared skill

Create `.agents/skills/verify-<app>/SKILL.md` with valid `name` and `description` frontmatter. Use these short sections with commands and expected results from this repo, not placeholders:

- **Launch** starts an isolated instance. For stateful apps, start with a new, empty data directory or disposable database. Include required migrations and seed commands. Never clear existing data to simulate first use.
- **Doctor** checks the instance, build, data location and access without writing. Verify the schema and required fixtures through a read the app depends on. A health check can pass while initialization is still running.
- **Drive** gives exact user actions or requests using stable UI labels, CLI prompts or public endpoints.
- **Evidence** captures both the action and its visible result. Check persisted or external effects from a second view when relevant. Name a private artifact location outside the scratch data.
- **Cleanup** removes only the run's test state and stops the instance it started.

When the user path runs through a desktop app, editor panel, or interactive terminal that no headless driver reaches, build that part with the [computer-use kit](computer-use/README.md): a harness, a shared probe set, one script per surface, and a handoff for a computer-use agent, graded by code.

If a helper script is needed, save it beside this skill and show its exact command in the skill. Do not ask an agent to rewrite the helper from prose each time.

Create `features/README.md` as the feature index. During ordinary feature work, start with the changed feature's user path and only the nearby smoke path needed to prove it. A full product feature map is a separate audit. Give each mapped feature a short file with `Sub-features`, `How to get to it (user POV)`, `Driving it with <harness>`, and `Gotchas`. Every path listed as verified needs an observed result; a different entry point cannot stand in for it.

## 3. Bind the hosts

The `.agents/skills/` directory is the common source. Codex reads it directly. Claude Code, Cursor, and Grok need links from their project skill directories unless those directories already resolve to `.agents/skills/`. From the project root, preview the links and then apply them.

```sh
sh .bstack/package/runtime/launch.sh . engineering/create-verification-skill/scripts/bind.py --project . --name verify-<app>
sh .bstack/package/runtime/launch.sh . engineering/create-verification-skill/scripts/bind.py --project . --name verify-<app> --apply
```

The first command previews the links for hosts selected in `.bstack/config.json`. The second creates only missing links. A conflicting path stops the entire operation without replacing anything. If BStack is not installed in this repo, tell the user that binding cannot infer its hosts; leave the shared skill intact and give the exact missing step. After links change, start a fresh agent session. A Claude desktop Code chat may retain its old skill list until then.

## 4. Prove the verifier

Follow the generated instructions from a clean start. Launch, check readiness, drive one mapped feature and save evidence. If a fixture is missing, record the failed prerequisite in that feature's `Gotchas`. Keep the original acceptance condition. Clean up only this run's processes and data after each attempt, including failures. Confirm the proof survives cleanup.

If the app cannot run, name the blocker and mark the skill unverified. When using a substitute environment, list each setup step it handled for you or skipped. Leave those steps unverified until observed on the intended target.

Point the user to `maintain-verification-skill` when they want a full feature-map audit. During ordinary implementation, follow the project verification setting and update or run only the affected feature recipe.
