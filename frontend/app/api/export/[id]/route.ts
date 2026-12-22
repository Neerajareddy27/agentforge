import { API, token } from "@/lib/api";

/** Streams the exported project zip, authenticated with the session cookie. */
export async function GET(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const t = await token();
  if (!t) return new Response("not signed in", { status: 401 });
  const { id } = await params;
  const version = new URL(req.url).searchParams.get("version");
  const r = await fetch(`${API}/api/agents/${encodeURIComponent(id)}/export${version ? `?version=${encodeURIComponent(version)}` : ""}`,
    { headers: { Authorization: `Bearer ${t}` }, cache: "no-store" });
  return new Response(r.body, { status: r.status, headers: {
    "content-type": r.headers.get("content-type") ?? "application/octet-stream",
    "content-disposition": r.headers.get("content-disposition") ?? "attachment",
  } });
}
