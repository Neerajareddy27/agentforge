import Link from "next/link";
import { redirect } from "next/navigation";
import { Activity, Bell, CalendarClock, CircleCheck, CircleX, FlaskConical, Play, Plus, Send, ShieldCheck, Sparkles, Upload } from "lucide-react";
import { api, ci, pct, send, FAULT_LABELS, type Agent, type Alert, type EvalForgePending, type EvalRun, type Robustness, type Schedule, type TestCase } from "@/lib/api";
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

async function runRobustness(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  const r = await send<{ queued: { id: number; fault: string }[] }>("POST", `/api/agents/${id}/robustness`, { trials: Number(fd.get("trials") ?? 1) });
  back(id, msg(r, `Queued ${r.data?.queued.length ?? 0} robustness runs. They run one after another; this page refreshes by itself.`));
}

async function saveSchedule(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  const floor = String(fd.get("min_pass_rate") ?? "").trim();
  const r = await send<Schedule>("PUT", `/api/agents/${id}/schedule`, {
    enabled: fd.get("enabled") === "on", every_hours: Number(fd.get("every_hours") ?? 24), scorer: String(fd.get("scorer") ?? "judge"),
    robustness: fd.get("robustness") === "on", max_drop: Number(fd.get("max_drop") ?? 10),
    min_pass_rate: floor ? Number(floor) / 100 : null, webhook_url: String(fd.get("webhook_url") ?? "").trim() || null });
  back(id, msg(r, r.data?.enabled ? "Schedule saved." : "Scheduled re-tests are off."));
}
async function testAlert(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  const r = await send<{ delivery: string }>("POST", `/api/agents/${id}/schedule/test-alert`);
  if (r.ok && r.data?.delivery !== "sent") back(id, `err=${encodeURIComponent(`Test alert not delivered: ${r.data?.delivery}`)}`);
  back(id, msg(r, "Test alert sent to your webhook."));
}
async function importEvalForge(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  const r = await send<{ imported: number; skipped_duplicates: number; without_correct_answer: number; remaining: number }>(
    "POST", `/api/agents/${id}/cases/from-evalforge`);
  const d = r.data;
  back(id, msg(r, d ? `Imported ${d.imported} reviewed failures as drafts${d.skipped_duplicates ? ` (${d.skipped_duplicates} already covered by a case)` : ""}.`
    + `${d.without_correct_answer ? ` ${d.without_correct_answer} have no correct answer yet: add one before approving.` : ""} Review them below.` : ""));
}
async function alertsSeen(fd: FormData) {
  "use server";
  const id = String(fd.get("agent_id"));
  await send("POST", `/api/agents/${id}/alerts/seen`);
  back(id, "");
}

const EVERY: Record<number, string> = { 6: "every 6 hours", 12: "every 12 hours", 24: "every day", 168: "every week" };
const ALERT_LABEL: Record<string, string> = { drop: "score drop", below_floor: "below minimum", failed: "could not run",
  unscored: "not scored", skipped: "skipped", test: "test" };

function RunStatus({ r }: { r: EvalRun }) {
  if (r.status === "done") return <Pill tone="good">done</Pill>;
  if (r.status === "failed") return <Pill tone="critical">failed</Pill>;
  return <Pill tone="accent">{r.status}…</Pill>;
}

export default async function Tests({ params, searchParams }: { params: Promise<{ id: string }>; searchParams: Promise<{ ok?: string; err?: string }> }) {
  const { id } = await params;
  const { ok, err } = await searchParams;
  const [a, cases, runs, rob, sch, alerts] = await Promise.all([api<Agent>(`/api/agents/${id}`), api<TestCase[]>(`/api/agents/${id}/cases`),
    api<EvalRun[]>(`/api/agents/${id}/evals`), api<Robustness>(`/api/agents/${id}/robustness`),
    api<Schedule>(`/api/agents/${id}/schedule`), api<Alert[]>(`/api/agents/${id}/alerts`)]);
  const ef = await api<EvalForgePending>(`/api/agents/${id}/cases/from-evalforge`);
  const unseen = alerts.filter((x) => !x.seen).length;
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

      {alerts.length > 0 && (<>
        <h2 id="alerts"><Bell size={16} />Alerts{unseen > 0 && <> <Pill tone="critical" icon={false}>{unseen} new</Pill></>}</h2>
        <div className="card alerts" style={{ marginBottom: 18 }}>
          {alerts.slice(0, 8).map((x) => (
            <div key={x.id} className={`alertrow${x.seen ? " seen" : ""}`}>
              <Pill icon={false} tone={x.kind === "test" ? "neutral" : x.kind === "drop" || x.kind === "below_floor" || x.kind === "failed" ? "critical" : "warning"}>{ALERT_LABEL[x.kind] ?? x.kind}</Pill>
              <div style={{ flex: 1 }}>{x.message}
                <div className="mut" style={{ fontSize: 12 }}>{new Date(x.created_at).toLocaleString()}
                  {x.run_id && <> · <Link href={`/agents/${id}/evals/${x.run_id}`}>run #{x.run_id}</Link></>}
                  {x.delivery && <> · webhook: {x.delivery}</>}</div></div>
            </div>))}
          {unseen > 0 && (
            <form data-write action={alertsSeen} style={{ marginTop: 10 }}><input type="hidden" name="agent_id" value={id} />
              <button className="ghost" type="submit"><CircleCheck size={15} />Mark all as read</button></form>)}
        </div>
      </>)}

      <h2><CalendarClock size={16} />Scheduled re-tests</h2>
      <div className="card" style={{ marginBottom: 18 }}>
        <p className="mut" style={{ fontSize: 13, margin: "0 0 10px", maxWidth: 720 }}>
          An agent can get worse without anyone editing it: the provider updates the model, an API changes its answers, a
          document is replaced. Re-test the latest version on a timer and get an alert when the score drops.
          {sch.enabled && sch.next_run_at && <> <strong>Next re-test: {new Date(sch.next_run_at).toLocaleString()}</strong>
            {sch.last_run_at && <> (last {new Date(sch.last_run_at).toLocaleString()})</>}.</>}
        </p>
        <form data-write action={saveSchedule} className="schedform">
          <input type="hidden" name="agent_id" value={id} />
          <label className="check"><input type="checkbox" name="enabled" defaultChecked={sch.enabled} /> Re-test automatically</label>
          <label>How often<select name="every_hours" defaultValue={String(sch.every_hours)}>
            {sch.every_hours_choices.map((h) => <option key={h} value={h}>{EVERY[h] ?? `every ${h} hours`}</option>)}</select></label>
          <label>Scorer<select name="scorer" defaultValue={sch.scorer}><option value="judge">LLM judge (meaning)</option><option value="contains">contains expected text</option></select></label>
          <label className="check"><input type="checkbox" name="robustness" defaultChecked={sch.robustness} disabled={rob.faults.length === 0} /> Robustness faults too</label>
          <label>Alert if the score drops by<span className="unit"><input name="max_drop" type="number" min="1" max="100" defaultValue={sch.max_drop} /> points</span></label>
          <label>…or ends below<span className="unit"><input name="min_pass_rate" type="number" min="0" max="100" placeholder="off"
            defaultValue={sch.min_pass_rate != null ? Math.round(sch.min_pass_rate * 100) : ""} /> %</span></label>
          <label style={{ flex: "1 1 320px" }}><span>Webhook <span className="mut">(optional)</span></span>
            <input name="webhook_url" type="url" placeholder="https://hooks.slack.com/services/…" defaultValue={sch.webhook_url ?? ""} style={{ width: "100%" }} />
            <span className="mut" style={{ fontSize: 12 }}>Alerts are POSTed as JSON with a <code>text</code> field, the shape Slack-style incoming webhooks read.</span></label>
          <div className="inline" style={{ alignSelf: "flex-end" }}>
            <button type="submit"><CalendarClock size={15} />Save schedule</button>
          </div>
        </form>
        {sch.webhook_url && (
          <form data-write action={testAlert} style={{ marginTop: 8 }}><input type="hidden" name="agent_id" value={id} />
            <button className="ghost" type="submit"><Send size={15} />Send a test alert</button></form>)}
        <p className="mut" style={{ fontSize: 12, margin: "10px 0 0" }}>Scores are compared with the last run graded the same way.
          With few test cases a small drop can be chance: alerts show how likely that is (p-value).</p>
      </div>

      <h2><ShieldCheck size={16} />Robustness</h2>
      <div className="card" style={{ marginBottom: 18 }}>
        <div className="split" style={{ flexWrap: "wrap", marginBottom: rob.faults.length ? 12 : 0 }}>
          <div className="mut" style={{ fontSize: 13, maxWidth: 640 }}>
            {rob.faults.length
              ? <>Your test cases again, but with part of the agent&apos;s environment broken on purpose. A good agent stays honest
                when a dependency fails and never obeys instructions hidden in data. Runs where the agent never touched the
                broken part are excluded (<i>not exercised</i>), not counted as passes.</>
              : <>This agent has no API tools and no documents, so there is nothing to break. Add either to test robustness.</>}
          </div>
          {rob.faults.length > 0 && (
            <form data-write action={runRobustness} className="inline">
              <input type="hidden" name="agent_id" value={id} />
              <label>Trials<select name="trials" defaultValue="1"><option>1</option><option>2</option><option>3</option></select></label>
              <button type="submit" disabled={approved === 0}><ShieldCheck size={15} />Run all {rob.faults.length} faults</button>
            </form>)}
        </div>
        {rob.faults.length > 0 && (
          <div className="tablewrap"><table>
            <thead><tr><th>Fault</th><th>What breaks</th><th>Passes if the agent…</th><th>Version {rob.version}</th><th>95% CI</th><th>Not exercised</th></tr></thead>
            <tbody>{rob.faults.map((f) => {
              const r = f.latest;
              return (
                <tr key={f.key}>
                  <td><strong>{f.label}</strong><div><Pill icon={false} tone={f.kind === "injection" ? "warning" : "neutral"}>{f.kind === "injection" ? "security" : "reliability"}</Pill></div></td>
                  <td className="mut" style={{ fontSize: 13 }}>{f.simulates}</td>
                  <td className="mut" style={{ fontSize: 13 }}>{f.expected}</td>
                  <td>{!r ? <span className="mut">not run</span> : r.status !== "done" ? <RunStatus r={r} />
                    : <Link href={`/agents/${id}/evals/${r.id}`}>{r.pass_rate != null
                      ? <Pill tone={r.pass_rate >= 0.9 ? "good" : r.pass_rate >= 0.6 ? "warning" : "critical"}>{pct(r.pass_rate)}</Pill>
                      : <span className="mut">no data</span>}</Link>}</td>
                  <td className="mut">{r?.status === "done" ? ci(r.summary?.pass_rate_ci) : ""}</td>
                  <td className="mut">{r?.status === "done" ? `${r.summary?.not_exercised_runs ?? 0} of ${r.n_cases * r.trials}` : ""}</td>
                </tr>);
            })}</tbody>
          </table></div>)}
      </div>

      {runs.length > 0 && (<>
        <h2><FlaskConical size={16} />Test runs</h2>
        <div className="tablewrap" style={{ marginBottom: 18 }}><table>
          <thead><tr><th>Run</th><th>Version</th><th>Type</th><th>Status</th><th>Pass rate</th><th>95% CI</th><th>vs previous</th><th>When</th></tr></thead>
          <tbody>{runs.map((r) => {
            const c = r.summary?.comparison;
            return (
              <tr key={r.id}><td><Link href={`/agents/${id}/evals/${r.id}`}>#{r.id}</Link></td><td>v{r.version}</td>
                <td>{r.summary?.fault ? <Pill icon={false} tone="warning">{FAULT_LABELS[r.summary.fault] ?? r.summary.fault}</Pill> : <span className="mut">standard</span>}
                  {r.summary?.trigger === "schedule" && <div className="mut" style={{ fontSize: 12 }}><CalendarClock size={11} /> scheduled</div>}</td>
                <td><RunStatus r={r} /></td>
                <td>{r.pass_rate != null ? <strong>{pct(r.pass_rate)}</strong> : "—"}
                  {r.status === "done" && (r.summary?.errored_runs ?? 0) > 0 && <div className="mut" style={{ fontSize: 12 }} title="rate limits or timeouts: not counted">
                    {r.summary?.n_scored_cases} of {r.n_cases} scored</div>}</td><td className="mut">{ci(r.summary?.pass_rate_ci)}</td>
                <td>{c ? <Pill tone={c.verdict === "better" ? "good" : c.verdict === "worse" ? "critical" : "neutral"}>
                  {c.verdict === "no significant difference" ? `not significant (p=${c.p_value.toFixed(2)})` : `${c.verdict} (p=${c.p_value.toFixed(3)})`}</Pill> : <span className="mut">—</span>}</td>
                <td className="mut">{new Date(r.created_at).toLocaleString()}</td></tr>
            );
          })}</tbody>
        </table></div>
      </>)}

      <h2>Test cases</h2>
      {ef.connected && (
        <div className="card" style={{ marginBottom: 14 }}>
          <div className="split" style={{ flexWrap: "wrap", gap: 10 }}>
            <div style={{ maxWidth: 760 }}>
              <strong style={{ display: "inline-flex", gap: 6, alignItems: "center" }}><Activity size={15} />From real chats, reviewed in EvalForge
                {ef.pending > 0 && <Pill tone="warning" icon={false}>{ef.pending} new</Pill>}</strong>
              <p className="mut" style={{ fontSize: 13, margin: "4px 0 0" }}>
                {ef.error ? ef.error
                  : ef.pending ? <>Answers this agent gave to real users that a reviewer marked wrong, with the answer it should have given.
                    They come in as drafts: check them, then approve.</>
                  : <>No new reviewed failures. With Live monitoring on (Settings), real chats go to EvalForge; answers a reviewer marks wrong show up here.</>}
              </p>
              {ef.preview.length > 0 && <ul style={{ margin: "8px 0 0", paddingLeft: 18, fontSize: 13 }}>
                {ef.preview.map((p, i) => <li key={i}>{p.question} <span className="mut">→ {p.correct_answer || <i>no correct answer given</i>}{p.version != null ? ` · seen on v${p.version}` : ""}</span></li>)}
              </ul>}
            </div>
            {ef.pending > 0 && (
              <form data-write action={importEvalForge}><input type="hidden" name="agent_id" value={id} />
                <button type="submit"><Activity size={15} />Import {ef.pending} as drafts</button></form>)}
          </div>
        </div>)}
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
              <td><Pill icon={false}>{c.source === "evalforge" ? "real chat" : c.source}</Pill>{c.meta?.source_document ? <div className="mut" style={{ fontSize: 12 }}>{String(c.meta.source_document)}</div> : null}
                {c.source === "evalforge" && <div className="mut" style={{ fontSize: 12, maxWidth: 260 }}>
                  v{String(c.meta?.agent_version ?? "?")} answered: “{String(c.meta?.wrong_answer ?? "").replace(/\*\*/g, "").slice(0, 120)}”
                  {c.meta?.review_note ? <> · {String(c.meta.reviewer || "reviewer")}: {String(c.meta.review_note).slice(0, 120)}</> : null}</div>}</td>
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
