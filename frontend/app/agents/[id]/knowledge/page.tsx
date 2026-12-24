import { redirect } from "next/navigation";
import { CircleCheck, CircleX, FileText, Search, Upload } from "lucide-react";
import { api, send, type Agent, type Doc } from "@/lib/api";
import { Empty, Pill } from "@/components/ui";

export const dynamic = "force-dynamic";
// bm25/similarity are present when meaning-based search is on (hybrid); otherwise score is the BM25 score
type Hit = { text: string; document: string; idx: number; score: number; bm25?: number; similarity?: number };

async function upload(formData: FormData) {
  "use server";
  const id = String(formData.get("agent_id"));
  const file = formData.get("file");
  if (!(file instanceof File) || file.size === 0) redirect(`/agents/${id}/knowledge?err=${encodeURIComponent("Choose a file first.")}`);
  const fd = new FormData();
  fd.append("file", file as File);
  const r = await send<{ filename: string; n_chunks: number }>("POST", `/api/agents/${id}/documents`, fd);
  redirect(`/agents/${id}/knowledge?${r.ok ? `added=${encodeURIComponent(`${r.data!.filename} (${r.data!.n_chunks} passages)`)}` : `err=${encodeURIComponent(r.error)}`}`);
}

async function remove(formData: FormData) {
  "use server";
  const id = String(formData.get("agent_id"));
  await send("DELETE", `/api/agents/${id}/documents/${formData.get("doc_id")}`);
  redirect(`/agents/${id}/knowledge`);
}

export default async function Knowledge({ params, searchParams }: {
  params: Promise<{ id: string }>; searchParams: Promise<{ added?: string; err?: string; q?: string; created?: string }>;
}) {
  const { id } = await params;
  const { added, err, q, created } = await searchParams;
  const [a, docs] = await Promise.all([api<Agent>(`/api/agents/${id}`), api<Doc[]>(`/api/agents/${id}/documents`)]);
  const hits = q ? await api<Hit[]>(`/api/agents/${id}/search?q=${encodeURIComponent(q)}&k=4`) : null;
  return (
    <>
      {created && <div className="notice"><CircleCheck size={20} /><div>Agent created. Next: upload the documents it should answer from.</div></div>}
      {!a.latest_version.spec.knowledge.enabled && <div className="verdict neutral"><FileText size={20} /><div>
        The knowledge base is <b>off</b> for the current version, so uploaded documents aren&apos;t used. Turn it on under Settings.</div></div>}
      {added && <div className="notice"><CircleCheck size={20} /><div>Added {added}.</div></div>}
      {err && <div className="notice err"><CircleX size={20} /><div>{err}</div></div>}
      <div className="card" data-write style={{ marginBottom: 18 }}>
        <form data-write action={upload} className="inline">
          <input type="hidden" name="agent_id" value={id} />
          <label>Document (PDF, Markdown, text, CSV, JSON, HTML · max 10 MB)<input type="file" name="file" required
            accept=".pdf,.md,.markdown,.txt,.csv,.json,.html,.htm,.rst" /></label>
          <button type="submit"><Upload size={16} />Upload</button>
        </form>
      </div>
      {docs.length === 0 ? <Empty icon={<FileText size={28} />} title="No documents yet">Upload files and the agent will search them before answering.</Empty> : (
        <div className="tablewrap"><table>
          <thead><tr><th>Document</th><th>Passages</th><th>Characters</th><th>Added</th><th></th></tr></thead>
          <tbody>{docs.map((d) => (
            <tr key={d.id}><td><FileText size={14} style={{ verticalAlign: -2 }} /> {d.filename}</td><td>{d.n_chunks}</td>
              <td className="mut">{d.n_chars.toLocaleString()}</td><td className="mut">{new Date(d.created_at).toLocaleString()}</td>
              <td><form data-write action={remove}><input type="hidden" name="agent_id" value={id} /><input type="hidden" name="doc_id" value={d.id} />
                <button className="ghost" type="submit">Remove</button></form></td></tr>
          ))}</tbody>
        </table></div>
      )}

      <h2><Search size={16} />What would the agent find?</h2>
      <div className="card">
        <form className="inline" method="get">
          <label style={{ flex: 1 }}>Search the knowledge base the way the agent does (by words and by meaning)<input name="q" defaultValue={q} placeholder="refund window" style={{ width: "100%" }} /></label>
          <button type="submit" className="ghost"><Search size={15} />Search</button>
        </form>
        {hits && (hits.length === 0 ? <p className="mut">No passage matches. The agent would say it doesn&apos;t know.</p> : (
          <ol style={{ paddingLeft: 18, marginBottom: 0 }}>{hits.map((h) => (
            <li key={`${h.document}-${h.idx}`} style={{ marginTop: 10 }}>
              <Pill tone="accent" icon={false}>{h.document} #{h.idx}</Pill> <span className="mut" style={{ fontSize: 12 }}>{h.similarity === undefined ? `keyword score ${h.score}`
                : [h.bm25 ? "shares words" : "no shared words", `meaning ${Math.round(h.similarity * 100)}%`].join(" · ")}</span>
              <div className="box" style={{ marginTop: 6 }}>{h.text.length > 500 ? h.text.slice(0, 500) + "…" : h.text}</div></li>
          ))}</ol>
        ))}
      </div>
    </>
  );
}
