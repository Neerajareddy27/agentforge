import Link from "next/link";
import { api, ci, pct, type Agent, type TestCase, type Tracing } from "@/lib/api";
import Chat from "@/components/chat";
import { Pill } from "@/components/ui";

export const dynamic = "force-dynamic";

export default async function AgentChat({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [a, cases, tracing] = await Promise.all([api<Agent>(`/api/agents/${id}`), api<TestCase[]>(`/api/agents/${id}/cases`),
    api<Tracing>(`/api/agents/${id}/tracing`)]);
  const s = a.latest_version.spec;
  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) 300px", gap: 18 }} className="chatlayout">
      <Chat agentId={a.id} examples={cases.filter((c) => c.approved).slice(0, 3).map((c) => c.input)} traceBase={tracing.enabled ? tracing.evalforge_ui : null} />
      <aside style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div className="card">
          <small className="mut">Latest test</small>
          {a.last_eval?.pass_rate != null ? (
            <><div style={{ fontSize: 24, fontWeight: 650 }}>{pct(a.last_eval.pass_rate)}</div>
              <div className="mut" style={{ fontSize: 12 }}>95% CI {ci(a.last_eval.ci)} · version {a.last_eval.version}</div></>
          ) : <div className="mut" style={{ marginTop: 4 }}>Not tested yet. <Link href={`/agents/${a.id}/tests`}>Add test cases →</Link></div>}
        </div>
        <div className="card" style={{ fontSize: 13 }}>
          <small className="mut">Configuration (v{a.latest_version.number})</small>
          <p style={{ margin: "6px 0 10px", whiteSpace: "pre-wrap" }}>{s.instructions.length > 280 ? s.instructions.slice(0, 280) + "…" : s.instructions}</p>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <Pill tone={s.knowledge.enabled ? "good" : "neutral"}>{s.knowledge.enabled ? `documents (${a.n_documents})` : "no documents"}</Pill>
            <Pill tone={s.tools.length ? "good" : "neutral"}>{s.tools.length ? `${s.tools.length} tools` : "no tools"}</Pill>
          </div>
          {s.tools.length > 0 && <ul style={{ margin: "10px 0 0", paddingLeft: 18 }}>{s.tools.map((t) => <li key={t.name}><code>{t.name}</code></li>)}</ul>}
        </div>
      </aside>
    </div>
  );
}
