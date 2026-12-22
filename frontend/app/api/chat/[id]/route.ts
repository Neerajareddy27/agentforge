import { API, token } from "@/lib/api";

/** Browser -> this server -> AgentForge API. The session token is added here, from the httpOnly cookie. */
export async function POST(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const t = await token();
  if (!t) return Response.json({ detail: "not signed in" }, { status: 401 });
  const { id } = await params;
  const body = await req.json().catch(() => ({}));
  const r = await fetch(`${API}/api/agents/${encodeURIComponent(id)}/chat`, {
    method: "POST", cache: "no-store",
    headers: { Authorization: `Bearer ${t}`, "content-type": "application/json" },
    body: JSON.stringify({ message: String(body.message ?? ""), history: Array.isArray(body.history) ? body.history : [] }),
  });
  return new Response(await r.text(), { status: r.status, headers: { "content-type": "application/json" } });
}
