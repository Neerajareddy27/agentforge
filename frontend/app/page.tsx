import Link from "next/link";
import { Bot, BookOpen, FlaskConical, Plus, Wrench } from "lucide-react";
import { api, ci, pct, type Agent } from "@/lib/api";
import { Empty, PageHeader, Pill } from "@/components/ui";

export const dynamic = "force-dynamic";

export default async function Agents() {
  const agents = await api<Agent[]>("/api/agents");
  return (
    <>
      <PageHeader title="Agents" icon={<Bot size={20} />}
        actions={<Link href="/agents/new" data-write><button><Plus size={16} />New agent</button></Link>}>
        Each agent is a configuration: model, task, documents and tools. AgentForge runs it, tests it against your cases,
        and exports it as a standalone project.
      </PageHeader>
      {agents.length === 0 ? (
        <Empty icon={<Bot size={28} />} title="No agents yet">
          <p style={{ maxWidth: 460, margin: "6px auto 14px" }}>Describe a task, pick a model, upload documents or connect an API, then
            test it against real questions before anyone relies on it.</p>
          <Link href="/agents/new"><button><Plus size={16} />Create your first agent</button></Link>
        </Empty>
      ) : (
        <div className="agentgrid">
          {agents.map((a) => (
            <Link key={a.id} href={`/agents/${a.id}`} className="card agentcard">
              <div className="split"><strong style={{ fontSize: 15 }}>{a.name}</strong><span className="mut" style={{ fontSize: 12 }}>v{a.latest_version.number}</span></div>
              <div className="mut" style={{ fontSize: 13, minHeight: 20 }}>{a.description || a.latest_version.spec.instructions.slice(0, 90) + "…"}</div>
              <div className="meta">
                <Pill tone="accent" icon={false}>{a.model.split("/").slice(1).join("/") || a.model}</Pill>
                {a.latest_version.spec.knowledge.enabled && <Pill icon={false}><BookOpen size={12} /> {a.n_documents} {a.n_documents === 1 ? "doc" : "docs"}</Pill>}
                {a.latest_version.spec.tools.length > 0 && <Pill icon={false}><Wrench size={12} /> {a.latest_version.spec.tools.length} tools</Pill>}
              </div>
              <div className="split" style={{ borderTop: "1px solid var(--border)", paddingTop: 10, fontSize: 13 }}>
                <span className="mut" style={{ display: "inline-flex", gap: 6, alignItems: "center" }}><FlaskConical size={14} />{a.n_test_cases} test cases</span>
                {a.last_eval?.pass_rate != null
                  ? <span><strong>{pct(a.last_eval.pass_rate)}</strong> <span className="mut">{ci(a.last_eval.ci)} · v{a.last_eval.version}</span></span>
                  : <span className="mut">not tested yet</span>}
              </div>
            </Link>
          ))}
        </div>
      )}
    </>
  );
}
