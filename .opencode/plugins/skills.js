import { existsSync } from "node:fs"

const sharedPlugin = new URL("../../.claude/skills-src/hooks/opencode.js", import.meta.url)

async function loadHooks(context) {
  if (!existsSync(sharedPlugin)) return {}
  const { SkillsHooks } = await import(sharedPlugin.href)
  return SkillsHooks(context)
}

export default {
  id: "modelica-tools.skills-hooks",
  server: loadHooks,

  async setup(ctx) {
    const hooks = await loadHooks({
      directory: ctx.location.directory,
      worktree: ctx.location.project.directory,
      client: {
        session: {
          get: async ({ path: { id } }) => ({
            data: await ctx.session.get({ sessionID: id }),
          }),
        },
      },
    })
    if (!hooks["tool.execute.before"]) return

    await ctx.tool.hook("execute.before", async (event) => {
      const beforeTool = hooks["tool.execute.before"]
      if (event.tool === "subagent" && event.input && typeof event.input.prompt === "string") {
        const args = { ...event.input, subagent_type: event.input.agent }
        await beforeTool({ tool: "task" }, { args })
        event.input = { ...event.input, prompt: args.prompt }
        return
      }
      const tool = event.tool === "shell" ? "bash" : event.tool
      await beforeTool({ tool }, { args: event.input })
    })

    await ctx.session.hook("prompt", async (event) => {
      const parts = [{ type: "text", text: event.prompt.text }]
      await hooks["chat.message"](
        { sessionID: event.sessionID },
        { message: { id: event.messageID }, parts },
      )
      // V2 admits one text field. Appending preserves existing attachment offsets.
      if (parts.length > 1) event.prompt.text += "\n\n" + parts[1].text
    })
  },
}
