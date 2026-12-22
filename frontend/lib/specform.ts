import "server-only";
import type { Spec } from "./api";

/** FormData from the spec form -> AgentSpec JSON (the API does the real validation). */
export function specFromForm(fd: FormData): { spec?: Spec; error?: string } {
  const [provider, ...rest] = String(fd.get("model") ?? "").split(":");
  const toolsRaw = String(fd.get("tools") ?? "").trim();
  let tools: Spec["tools"] = [];
  if (fd.get("use_tools") === "on" && toolsRaw) {
    try {
      const parsed = JSON.parse(toolsRaw);
      if (!Array.isArray(parsed)) return { error: "Tools must be a JSON array (see the example)." };
      tools = parsed;
    } catch (e) {
      return { error: `Tools JSON is not valid: ${(e as Error).message}` };
    }
  }
  return {
    spec: {
      instructions: String(fd.get("instructions") ?? "").trim(),
      model: { provider, model: rest.join(":"), temperature: Number(fd.get("temperature") ?? 0) },
      knowledge: { enabled: fd.get("use_knowledge") === "on", top_k: Number(fd.get("top_k") ?? 4) },
      tools,
      max_steps: Number(fd.get("max_steps") ?? 6),
    },
  };
}
