import { BookOpen, Cpu, MessageSquareText, Wrench } from "lucide-react";
import type { Providers, Spec } from "@/lib/api";

const TOOL_EXAMPLE = `[
  {
    "name": "order_status",
    "description": "Look up an order's shipping status by order number",
    "method": "GET",
    "url": "https://api.example.com/orders/{order_id}",
    "params": [{ "name": "order_id", "description": "the order number" }]
  }
]`;

/** The spec part of the wizard / settings form. Plain form fields: works without client JavaScript. */
export default function SpecFields({ providers, spec }: { providers: Providers; spec?: Spec }) {
  const current = spec ? `${spec.model.provider}:${spec.model.model}` : undefined;
  return (
    <>
      <section className="card">
        <h3><MessageSquareText size={17} />What should the agent do?</h3>
        <p className="hint">Describe the task in plain language: who it helps, what it answers, what it must not do.</p>
        <textarea className="big" name="instructions" required minLength={10} maxLength={8000} defaultValue={spec?.instructions}
          placeholder="You are the support assistant for Northwind Outfitters. Answer questions about returns, shipping and warranty. If the documents don't say, say you don't know." />
      </section>

      <section className="card">
        <h3><Cpu size={17} />Model</h3>
        <p className="hint">Only providers this server has an API key for are listed.</p>
        <div className="row">
          <label>Provider and model
            <select name="model" required defaultValue={current}>
              {Object.entries(providers).map(([p, v]) => (
                <optgroup key={p} label={v.label}>{v.models.map((m) => <option key={m} value={`${p}:${m}`}>{m}</option>)}</optgroup>
              ))}
            </select>
          </label>
          <label>Temperature<input name="temperature" type="number" min="0" max="1.5" step="0.1" defaultValue={spec?.model.temperature ?? 0} /></label>
          <label>Max steps per answer<input name="max_steps" type="number" min="1" max="15" defaultValue={spec?.max_steps ?? 6} /></label>
        </div>
        {Object.keys(providers).length === 0 && <p className="bad">No provider is configured on the server: set GROQ_API_KEY or GEMINI_API_KEY.</p>}
      </section>

      <section className="card">
        <h3><BookOpen size={17} />Knowledge base</h3>
        <label className="choice"><input type="checkbox" name="use_knowledge" defaultChecked={spec ? spec.knowledge.enabled : true} />
          <span><b>Answer from my documents</b><span className="mut">Upload PDFs, Markdown or text after creating the agent. It searches them and cites sources.</span></span></label>
        <div className="row" style={{ marginTop: 10 }}>
          <label>Passages per search<input name="top_k" type="number" min="1" max="12" defaultValue={spec?.knowledge.top_k ?? 4} /></label>
        </div>
      </section>

      <section className="card">
        <h3><Wrench size={17} />Tools (HTTP APIs)</h3>
        <label className="choice"><input type="checkbox" name="use_tools" defaultChecked={Boolean(spec?.tools.length)} />
          <span><b>Let the agent call APIs</b><span className="mut">Public HTTPS endpoints only: internal and private addresses are blocked for safety.
            Use <code>{"{param}"}</code> in the URL for values the agent fills in.</span></span></label>
        <textarea className="code" name="tools" style={{ marginTop: 10 }}
          defaultValue={spec?.tools.length ? JSON.stringify(spec.tools, null, 2) : TOOL_EXAMPLE} />
      </section>
    </>
  );
}
