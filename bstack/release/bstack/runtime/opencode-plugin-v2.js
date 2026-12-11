import { spawnSync } from "node:child_process"

const HOOK = __BSTACK_HOOK__
const GUARD = __BSTACK_GUARD__
const AUTO = __BSTACK_AUTO__

function run(command, payload, project) {
  if (!project) return { permissionDecision: "deny", permissionDecisionReason: "BStack needs a project directory from the host." }
  const result = spawnSync("/bin/sh", ["-c", command], {
    cwd: project,
    env: { ...process.env, BSTACK_PROJECT_DIR: project },
    input: JSON.stringify(payload),
    encoding: "utf8",
    timeout: 5000,
  })
  const failure = { permissionDecision: "deny", permissionDecisionReason: "BStack hook could not run. Check the local Python runtime with bstack-setup." }
  if (result.error || result.status !== 0) {
    console.error(failure.permissionDecisionReason)
    return failure
  }
  try {
    const response = JSON.parse(result.stdout || "{}")
    if (!response || typeof response !== "object" || Array.isArray(response)) throw new Error("Invalid response")
    return response
  } catch {
    console.error(failure.permissionDecisionReason)
    return failure
  }
}

function reminder(event, sessionID, project) {
  return run(`${HOOK} --event ${event}`, { hook_event_name: event, sessionID }, project).additionalContext
}

export default {
  id: "bstack",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", async (event) => {
      if (!["bash", "shell"].includes(event.tool)) return
      const payload = { toolName: "bash", toolArgs: event.input, sessionID: event.sessionID, callID: event.id }
      let decision = run(GUARD, payload, ctx.location.directory)
      if (decision.permissionDecision === "deny") throw new Error(decision.permissionDecisionReason)
      if (!decision.modifiedArgs) return
      try {
        const messages = await Promise.race([
          ctx.session.context({ sessionID: event.sessionID }),
          new Promise((_, reject) => setTimeout(() => reject(new Error("Model lookup timed out")), 1500)),
        ])
        const message = messages.find((item) => item.type === "assistant" && item.id === event.messageID &&
          item.content.some((part) => part.type === "tool" && part.id === event.id))
        if (typeof message?.model?.providerID === "string" && message.model.providerID.length > 0 &&
            typeof message.model.id === "string" && message.model.id.length > 0) decision = run(GUARD, {
          ...payload, response_model: `${message.model.providerID}/${message.model.id}`,
        }, ctx.location.directory)
      } catch {}
      if (decision.permissionDecision === "deny") throw new Error(decision.permissionDecisionReason)
      if (!decision.modifiedArgs) return
      event.input.command = decision.modifiedArgs.command
    })
    if (!AUTO) return
    for (const [name, hook] of [["context", "chat.system.transform"], ["compaction", "session.compacting"]]) {
      await ctx.session.hook(name, (event) => {
        const text = reminder(hook, event.sessionID, ctx.location.directory)
        if (text) event.system.push({ type: "text", text })
      })
    }
  },
}
