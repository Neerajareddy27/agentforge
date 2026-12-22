import { redirect } from "next/navigation";
import { CircleCheck, CircleX, Code2, Download, History } from "lucide-react";
import { api, send, type Agent, type Providers, type Version } from "@/lib/api";
import { specFromForm } from "@/lib/specform";
import SpecFields from "@/components/specfields";

export const dynamic = "force-dynamic";

async function saveVersion(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  const { spec, error } = specFromForm(fd);
  if (error) redirect(`/agents/${id}/settings?err=${encodeURIComponent(error)}`);
  const r = await send<Agent>("POST", `/api/agents/${id}/versions`, { spec, note: String(fd.get("note") ?? "") });
  redirect(`/agents/${id}/settings?${r.ok ? `ok=${encodeURIComponent(`Saved as version ${r.data!.latest_version.number}.`)}` : `err=${encodeURIComponent(r.error)}`}`);
}

export default async function Settings({ params, searchParams }: { params: Promise<{ id: string }>; searchParams: Promise<{ ok?: string; err?: string }> }) {
  const { id } = await params;
  const { ok, err } = await searchParams;
  const [a, providers, versions] = await Promise.all([api<Agent>(`/api/agents/${id}`), api<Providers>("/api/providers"), api<Version[]>(`/api/agents/${id}/versions`)]);
  const apiBase = process.env.AGENTFORGE_PUBLIC_API_URL ?? "http://localhost:8200";
  return (
    <>
      {ok && <div className="notice"><CircleCheck size={20} /><div>{ok}</div></div>}
      {err && <div className="notice err"><CircleX size={20} /><div>{err}</div></div>}
      <div className="grid2" style={{ marginBottom: 18 }}>
        <div className="card">
          <strong style={{ display: "inline-flex", gap: 6, alignItems: "center" }}><Download size={16} />Export as code</strong>
          <p className="mut" style={{ fontSize: 13 }}>A runnable LangGraph + FastAPI project: the agent runtime, its spec, the knowledge base, your
            approved test cases, a Dockerfile and an eval script. No lock-in.</p>
          <a href={`/api/export/${a.id}`}><button type="button"><Download size={15} />Download v{a.latest_version.number} (.zip)</button></a>
        </div>
        <div className="card" data-write>
          <strong style={{ display: "inline-flex", gap: 6, alignItems: "center" }}><Code2 size={16} />Call it from your code</strong>
          <p className="mut" style={{ fontSize: 13 }}>Create a key under <a href="/keys">API keys</a>, then:</p>
          <pre className="box" style={{ fontSize: 12, margin: 0 }}>{`curl -X POST ${apiBase}/api/agents/${a.id}/chat \\
  -H "Authorization: Bearer af_..." \\
  -H "content-type: application/json" \\
  -d '{"message": "your question"}'`}</pre>
        </div>
      </div>

      <h2 data-write>Edit configuration</h2>
      <p data-write className="mut" style={{ marginTop: -6 }}>Saving creates version {a.latest_version.number + 1}; earlier versions and their test results stay as they were.</p>
      <form data-write action={saveVersion} className="wizard">
        <input type="hidden" name="agent_id" value={a.id} />
        <SpecFields providers={providers} spec={a.latest_version.spec} />
        <div className="inline" style={{ display: "flex", gap: 12, alignItems: "flex-end", flexWrap: "wrap" }}>
          <label style={{ flex: 1 }}>What changed? (optional)<input name="note" placeholder="turned on the knowledge base" style={{ width: "100%" }} /></label>
          <button type="submit">Save as new version</button>
        </div>
      </form>

      <h2><History size={16} />Versions</h2>
      <div className="tablewrap"><table>
        <thead><tr><th>Version</th><th>Model</th><th>Documents</th><th>Tools</th><th>Note</th><th>Created</th><th></th></tr></thead>
        <tbody>{versions.map((v) => (
          <tr key={v.id}><td>v{v.number}</td><td>{v.spec.model.model}</td><td>{v.spec.knowledge.enabled ? "on" : "off"}</td>
            <td>{v.spec.tools.map((t) => t.name).join(", ") || "—"}</td><td className="mut">{v.note}</td>
            <td className="mut">{new Date(v.created_at).toLocaleString()}</td>
            <td><a href={`/api/export/${a.id}?version=${v.number}`}>export</a></td></tr>
        ))}</tbody>
      </table></div>
    </>
  );
}
