import { existsSync } from "node:fs"

const sharedPlugin = new URL("../../.agents/skills-src/hooks/opencode.js", import.meta.url)

async function loadHooks(context) {
  if (!existsSync(sharedPlugin)) return {}
  const { SkillsHooks } = await import(sharedPlugin.href)
  return SkillsHooks(context)
}

export default {
  id: "modelica-tools.skills-hooks",
  server: loadHooks,
  // OpenCode 2 loads the upstream adapter from the adjacent skills-v2 directory.
  setup() {},
}
