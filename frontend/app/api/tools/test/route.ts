import { API, token } from "@/lib/api";

/** Tool editor "Test this call": browser -> this server -> AgentForge API (which applies the SSRF guard). */
export async function POST(req: Request) {
  const t = await token();
  if (!t) return Response.json({ detail: "not signed in" }, { status: 401 });
  const body = await req.json().catch(() => ({}));
  const r = await fetch(`${API}/api/tools/test`, {
    method: "POST", cache: "no-store",
    headers: { Authorization: `Bearer ${t}`, "content-type": "application/json" },
    body: JSON.stringify({ tool: body.tool ?? {}, args: body.args ?? {} }),
  });
  return new Response(await r.text(), { status: r.status, headers: { "content-type": "application/json" } });
}
