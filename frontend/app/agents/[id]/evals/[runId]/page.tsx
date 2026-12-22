import Link from "next/link";
import { CircleCheck, CircleX, FileText, Scale, TriangleAlert } from "lucide-react";
import { api, ci, pct, type EvalRun } from "@/lib/api";
import { Pill, Stat } from "@/components/ui";
import AutoRefresh from "@/components/autorefresh";

export const dynamic = "force-dynamic";

export default async function RunPage({ params }: { params: Promise<{ id: string; runId: string }> }) {
  const { id, runId } = await params;
  const r = await api<EvalRun>(`/api/agents/${id}/evals/${runId}`);
  const s = r.summary ?? {};
  const c = s.comparison;
  const active = r.status === "queued" || r.status === "running";
  const results = r.results ?? [];
  return (
    <>
      {active && <AutoRefresh seconds={3} />}
      <p className="mut" style={{ marginTop: 0 }}><Link href={`/agents/${id}/tests`}>← all test runs</Link></p>
      {active && <div className="verdict neutral"><Scale size={20} /><div><strong>Running {r.n_cases} cases × {r.trials} trial(s)…</strong>
        <div className="mut">This page refreshes by itself. Free model tiers are rate-limited, so this can take a few minutes.</div></div></div>}
      {r.status === "failed" && <div className="notice err"><CircleX size={20} /><div><strong>The run failed.</strong><div className="mut">{r.error}</div></div></div>}
      {r.status === "done" && (<>
        <div className="cards">
          <Stat label={`Pass rate · version ${r.version}`} value={r.pass_rate != null ? pct(r.pass_rate) : "—"} sub={s.pass_rate_ci ? `95% CI ${ci(s.pass_rate_ci)}` : undefined} />
          <Stat label="Cases scored" value={s.n_scored_cases ?? 0} sub={`${r.trials} trial(s) each`} />
          <Stat label="Errored (excluded)" value={s.errored_runs ?? 0} sub="rate limits / timeouts" tone={s.errored_runs ? "warn" : undefined} />
          {r.trials > 1 && <Stat label="Flaky cases" value={s.flaky_cases?.length ?? 0} sub="passed and failed across trials" tone={s.flaky_cases?.length ? "warn" : undefined} />}
        </div>
        {c && (
          <div className={`verdict ${c.verdict === "better" ? "better" : c.verdict === "worse" ? "worse" : "neutral"}`}>
            {c.verdict === "better" ? <CircleCheck size={22} /> : c.verdict === "worse" ? <CircleX size={22} /> : <Scale size={22} />}
            <div><strong>{c.verdict === "better" ? "Significantly better" : c.verdict === "worse" ? "Significantly worse" : "No significant difference"}</strong>
              <span className="mut"> than version {c.vs_version} · p = {c.p_value.toFixed(3)}</span>
              <div>{c.improvements} cases improved, {c.regressions} regressed ({c.mean_diff >= 0 ? "+" : ""}{(c.mean_diff * 100).toFixed(1)} pts).</div>
              {c.verdict === "no significant difference" && <div className="mut" style={{ fontSize: 13 }}>With this many cases, the change could be chance. Add more test cases to tell.</div>}
              {r.evalforge_experiment_id && <div className="mut" style={{ fontSize: 12 }}>EvalForge experiment #{r.evalforge_experiment_id}</div>}
            </div>
          </div>
        )}
        {!c && <p className="mut" style={{ fontSize: 13 }}>{r.evalforge_experiment_id ? `Saved as EvalForge experiment #${r.evalforge_experiment_id}. Run tests on the next version to get a significance verdict.` : "Connect EvalForge (EVALFORGE_URL) to get confidence-checked comparisons between versions."}</p>}
      </>)}
      {results.length > 0 && (
        <div className="tablewrap"><table>
          <thead><tr><th>Result</th><th>Question</th><th>Expected</th><th>Agent&apos;s answer</th><th>Why</th></tr></thead>
          <tbody>{[...results].sort((a, b) => (a.status === b.status ? 0 : a.status === "passed" ? 1 : -1)).map((x, i) => (
            <tr key={i}>
              <td>{x.status === "passed" ? <Pill tone="good">pass</Pill> : x.status === "failed" ? <Pill tone="critical">fail</Pill>
                : <Pill tone="warning">errored</Pill>}{r.trials > 1 && <div className="mut" style={{ fontSize: 12 }}>trial {x.trial + 1}</div>}</td>
              <td>{x.input}</td><td className="mut">{x.expected}</td>
              <td>{x.answer ?? <span className="mut">{x.error}</span>}
                {x.citations.length > 0 && <div style={{ marginTop: 6 }}>{[...new Set(x.citations)].map((d) => <span key={d} className="pill accent" style={{ marginRight: 4 }}><FileText size={12} />{d}</span>)}</div>}</td>
              <td className="mut" style={{ fontSize: 13 }}>{x.status === "errored" ? <><TriangleAlert size={13} /> infrastructure error, not counted</> : x.reason}</td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
    </>
  );
}
