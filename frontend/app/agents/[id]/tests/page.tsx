import Link from "next/link";
import { redirect } from "next/navigation";
import { CircleCheck, CircleX, FlaskConical, Play, Plus, Sparkles, Upload } from "lucide-react";
import { api, ci, pct, send, type Agent, type EvalRun, type TestCase } from "@/lib/api";
import { Empty, Pill } from "@/components/ui";
import AutoRefresh from "@/components/autorefresh";

export const dynamic = "force-dynamic";
const back = (id: string, q: string) => redirect(`/agents/${id}/tests${q ? `?${q}` : ""}`);
const msg = (r: { ok: boolean; error: string }, ok: string) => (r.ok ? `ok=${encodeURIComponent(ok)}` : `err=${encodeURIComponent(r.error)}`);

async function addCase(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  const r = await send("POST", `/api/agents/${id}/cases`, { input: String(fd.get("input") ?? ""), expected: String(fd.get("expected") ?? "") });
  back(id, msg(r, "Test case added."));
}
async function uploadCases(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  const file = fd.get("file");
  if (!(file instanceof File) || !file.size) back(id, "err=Choose+a+file");
  const body = new FormData(); body.append("file", file as File);
  const r = await send<{ added: number }>("POST", `/api/agents/${id}/cases/upload`, body);
  back(id, msg(r, `Added ${r.data?.added ?? 0} cases.`));
}
async function generate(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  const r = await send<{ drafted: number; skipped_duplicates: number }>("POST", `/api/agents/${id}/cases/generate`, { n: Number(fd.get("n") ?? 8) });
  back(id, msg(r, `Drafted ${r.data?.drafted ?? 0} cases from your documents${r.data?.skipped_duplicates ? ` (${r.data.skipped_duplicates} near-duplicates skipped)` : ""}. Review and approve them below.`));
}
async function setApproved(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  await send("PATCH", `/api/agents/${id}/cases/${fd.get("case_id")}`, { approved: fd.get("approved") === "true" });
  back(id, "");
}
async function approveAll(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  const ids = String(fd.get("ids") ?? "").split(",").filter(Boolean);
  for (const cid of ids) await send("PATCH", `/api/agents/${id}/cases/${cid}`, { approved: true });
  back(id, `ok=${encodeURIComponent(`Approved ${ids.length} cases.`)}`);
}
async function removeCase(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  await send("DELETE", `/api/agents/${id}/cases/${fd.get("case_id")}`);
  back(id, "");
}
async function runEval(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  const r = await send<EvalRun>("POST", `/api/agents/${id}/evals`, { trials: Number(fd.get("trials") ?? 1), scorer: String(fd.get("scorer") ?? "judge") });
  if (r.ok && r.data) redirect(`/agents/${id}/evals/${r.data.id}`);
  back(id, msg(r, ""));
}

function RunStatus({ r }: { r: EvalRun }) {
  if (r.status === "done") return <Pill tone="good">done</Pill>;
  if (r.status === "failed") return <Pill tone="critical">failed</Pill>;
  return <Pill tone="accent">{r.status}…</Pill>;
}

export default async function Tests({ params, searchParams }: { params: Promise<{ id: string }>; searchParams: Promise<{ ok?: string; err?: string }> }) {
  const { id } = await params;
  const { ok, err } = await searchParams;
  const [a, cases, runs] = await Promise.all([api<Agent>(`/api/agents/${id}`), api<TestCase[]>(`/api/agents/${id}/cases`), api<EvalRun[]>(`/api/agents/${id}/evals`)]);
  const drafts = cases.filter((c) => !c.approved);
  const approved = cases.length - drafts.length;
  const running = runs.some((r) => r.status === "queued" || r.status === "running");
  return (
    <>
      {running && <AutoRefresh />}
      {ok && <div className="notice"><CircleCheck size={20} /><div>{ok}</div></div>}
      {err && <div className="notice err"><CircleX size={20} /><div>{err}</div></div>}

      <div className="card" data-write style={{ marginBottom: 18 }}>
        <div className="split" style={{ flexWrap: "wrap" }}>
          <div><strong style={{ fontSize: 15 }}>Test version {a.latest_version.number}</strong>
            <div className="mut" style={{ fontSize: 13 }}>{approved} approved cases{drafts.length ? ` · ${drafts.length} drafts waiting for review (not tested)` : ""}.
              Results go to EvalForge when it is configured, with a significance verdict against the previous run.</div></div>
          <form data-write action={runEval} className="inline">
            <input type="hidden" name="agent_id" value={id} />
            <label>Scorer<select name="scorer" defaultValue="judge"><option value="judge">LLM judge (meaning)</option><option value="contains">contains expected text</option></select></label>
            <label>Trials<select name="trials" defaultValue="1"><option>1</option><option>2</option><option>3</option></select></label>
            <button type="submit" disabled={approved === 0}><Play size={15} />Run tests</button>
          </form>
        </div>
      </div>

      {runs.length > 0 && (<>
        <h2><FlaskConical size={16} />Test runs</h2>
        <div className="tablewrap" style={{ marginBottom: 18 }}><table>
          <thead><tr><th>Run</th><th>Version</th><th>Status</th><th>Pass rate</th><th>95% CI</th><th>vs previous</th><th>When</th></tr></thead>
          <tbody>{runs.map((r) => {
            const c = r.summary?.comparison;
            return (
              <tr key={r.id}><td><Link href={`/agents/${id}/evals/${r.id}`}>#{r.id}</Link></td><td>v{r.version}</td><td><RunStatus r={r} /></td>
                <td>{r.pass_rate != null ? <strong>{pct(r.pass_rate)}</strong> : "—"}</td><td className="mut">{ci(r.summary?.pass_rate_ci)}</td>
                <td>{c ? <Pill tone={c.verdict === "better" ? "good" : c.verdict === "worse" ? "critical" : "neutral"}>
                  {c.verdict === "no significant difference" ? `not significant (p=${c.p_value.toFixed(2)})` : `${c.verdict} (p=${c.p_value.toFixed(3)})`}</Pill> : <span className="mut">—</span>}</td>
                <td className="mut">{new Date(r.created_at).toLocaleString()}</td></tr>
            );
          })}</tbody>
        </table></div>
      </>)}

      <h2>Test cases</h2>
      <div className="grid2" data-write style={{ marginBottom: 14 }}>
        <div className="card">
          <strong style={{ display: "inline-flex", gap: 6, alignItems: "center" }}><Sparkles size={15} />Draft cases from your documents</strong>
          <p className="mut" style={{ fontSize: 13, margin: "4px 0 10px" }}>The agent&apos;s model writes question/answer pairs from your documents. They start as
            drafts: check them before they count, because a model grading itself on questions it wrote is circular.</p>
          <form data-write action={generate} className="inline"><input type="hidden" name="agent_id" value={id} />
            <label>How many<input name="n" type="number" min="1" max="30" defaultValue="8" style={{ width: 90 }} /></label>
            <button type="submit" className="ghost" disabled={a.n_documents === 0}><Sparkles size={15} />Draft</button></form>
        </div>
        <div className="card">
          <strong style={{ display: "inline-flex", gap: 6, alignItems: "center" }}><Plus size={15} />Add your own</strong>
          <form data-write action={addCase} className="inline" style={{ marginTop: 8 }}><input type="hidden" name="agent_id" value={id} />
            <label style={{ flex: 1 }}>Question<input name="input" required style={{ width: "100%" }} /></label>
            <label style={{ flex: 1 }}>Expected answer<input name="expected" style={{ width: "100%" }} /></label>
            <button type="submit" className="ghost">Add</button></form>
          <form data-write action={uploadCases} className="inline" style={{ marginTop: 10 }}><input type="hidden" name="agent_id" value={id} />
            <label>…or upload JSONL / CSV (input, expected)<input type="file" name="file" accept=".jsonl,.json,.csv" /></label>
            <button type="submit" className="ghost"><Upload size={15} />Upload</button></form>
        </div>
      </div>
      {drafts.length > 1 && (
        <form data-write action={approveAll} style={{ marginBottom: 10 }}><input type="hidden" name="agent_id" value={id} />
          <input type="hidden" name="ids" value={drafts.map((d) => d.id).join(",")} />
          <button className="ghost" type="submit"><CircleCheck size={15} />Approve all {drafts.length} drafts</button></form>
      )}
      {cases.length === 0 ? <Empty icon={<FlaskConical size={28} />} title="No test cases yet">Draft some from your documents, add your own, or upload a file.</Empty> : (
        <div className="tablewrap"><table>
          <thead><tr><th>Question</th><th>Expected answer</th><th>Source</th><th>Status</th><th></th></tr></thead>
          <tbody>{cases.map((c) => (
            <tr key={c.id}><td>{c.input}</td><td className="mut">{c.expected || <i>none</i>}</td>
              <td><Pill icon={false}>{c.source}</Pill>{c.meta?.source_document ? <div className="mut" style={{ fontSize: 12 }}>{String(c.meta.source_document)}</div> : null}</td>
              <td>{c.approved ? <Pill tone="good">approved</Pill> : <Pill tone="warning">draft</Pill>}</td>
              <td style={{ whiteSpace: "nowrap" }}>
                <form data-write action={setApproved} style={{ display: "inline" }}><input type="hidden" name="agent_id" value={id} /><input type="hidden" name="case_id" value={c.id} />
                  <input type="hidden" name="approved" value={String(!c.approved)} /><button className="ghost" type="submit">{c.approved ? "Unapprove" : "Approve"}</button></form>{" "}
                <form data-write action={removeCase} style={{ display: "inline" }}><input type="hidden" name="agent_id" value={id} /><input type="hidden" name="case_id" value={c.id} />
                  <button className="ghost" type="submit">Delete</button></form></td></tr>
          ))}</tbody>
        </table></div>
      )}
    </>
  );
}
