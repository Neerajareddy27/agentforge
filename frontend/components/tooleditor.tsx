"use client";
import { useState } from "react";
import { Braces, CirclePlay, Plus, Trash2 } from "lucide-react";

type Param = { name: string; type: string; description: string; required: boolean };
type Tool = { name: string; description: string; method: "GET" | "POST"; url: string; params: Param[]; headers: Record<string, string> };
type Header = { key: string; value: string };
type Draft = Omit<Tool, "headers"> & { headers: Header[] };
type TestResult = { ok: boolean; request: { method: string; url: string; json: unknown } | null; result: string } | { error: string };

const NAME = /^[a-zA-Z_][a-zA-Z0-9_]{0,48}$/;
const TYPES = ["string", "number", "integer", "boolean"];
const EXAMPLE: Tool = { name: "order_status", description: "Look up an order's shipping status by order number", method: "GET",
  url: "https://api.example.com/orders/{order_id}", params: [{ name: "order_id", type: "string", description: "the order number", required: true }], headers: {} };

// pasted JSON may leave fields out: fill the same defaults the API uses
const toDraft = (t: Tool): Draft => ({ ...t, method: t.method ?? "GET", description: t.description ?? "", params: (t.params ?? []).map((p: Partial<Param>) =>
  ({ name: p.name ?? "", type: p.type ?? "string", description: p.description ?? "", required: p.required ?? true })),
  headers: Object.entries(t.headers ?? {}).map(([key, value]) => ({ key, value })) });
const fromDraft = (d: Draft): Tool => ({ ...d, headers: Object.fromEntries(d.headers.filter((h) => h.key.trim()).map((h) => [h.key.trim(), h.value])) });
const placeholders = (url: string) => [...url.matchAll(/\{(\w+)\}/g)].map((m) => m[1]);

/** Problems the server would reject, shown while typing (the API still validates on save). */
function problems(d: Draft, all: Draft[]): string[] {
  const out: string[] = [];
  if (!NAME.test(d.name)) out.push("Name: letters, digits and _, starting with a letter or _ (no spaces).");
  else if (d.name === "search_documents") out.push("search_documents is built in; pick another name.");
  else if (all.filter((t) => t.name === d.name).length > 1) out.push("Two tools have this name.");
  if (d.description.trim().length < 3) out.push("Description: tell the agent when to use this tool.");
  if (!/^https?:\/\/[^\s/]+/.test(d.url)) out.push("URL must start with https:// (or http://) and include a host.");
  else if (/\{/.test(d.url.split("//")[1].split("/")[0])) out.push("Placeholders are not allowed in the host.");
  const names = d.params.map((p) => p.name);
  const missing = placeholders(d.url).filter((p) => !names.includes(p));
  if (missing.length) out.push(`The URL uses ${missing.map((m) => `{${m}}`).join(", ")} but there is no parameter with that name.`);
  d.params.forEach((p, i) => { if (!NAME.test(p.name)) out.push(`Parameter ${i + 1}: name must be letters, digits and _.`); });
  if (new Set(names).size !== names.length) out.push("Two parameters have the same name.");
  return out;
}

export default function ToolEditor({ initial, enabled }: { initial: Tool[]; enabled: boolean }) {
  const [on, setOn] = useState(enabled);
  const [tools, setTools] = useState<Draft[]>((initial.length ? initial : [EXAMPLE]).map(toDraft));
  const [json, setJson] = useState<string | null>(null);  // non-null: JSON mode
  const [jsonError, setJsonError] = useState("");
  const value = json ?? JSON.stringify(tools.map(fromDraft));

  const update = (i: number, patch: Partial<Draft>) => setTools((ts) => ts.map((t, j) => (j === i ? { ...t, ...patch } : t)));

  function toggleJson() {
    if (json === null) { setJson(JSON.stringify(tools.map(fromDraft), null, 2)); return; }
    try {
      const parsed = JSON.parse(json);
      if (!Array.isArray(parsed)) throw new Error("must be a JSON array");
      setTools(parsed.map(toDraft)); setJson(null); setJsonError("");
    } catch (e) { setJsonError(`Can't switch back to the form: ${(e as Error).message}`); }
  }

  return (
    <>
      <label className="choice"><input type="checkbox" name="use_tools" checked={on} onChange={(e) => setOn(e.target.checked)} />
        <span><b>Let the agent call APIs</b><span className="mut">Public HTTPS endpoints only: internal and private addresses are blocked for safety.
          Put <code>{"{name}"}</code> in the URL where the agent fills in a value.</span></span></label>
      <input type="hidden" name="tools" value={on ? value : "[]"} />
      {on && (
        <div style={{ marginTop: 12 }}>
          <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 8 }}>
            <button type="button" className="ghost" onClick={toggleJson}><Braces size={15} />{json === null ? "Edit as JSON" : "Back to the form"}</button>
          </div>
          {jsonError && <p className="bad">{jsonError}</p>}
          {json !== null
            ? <textarea className="code" aria-label="Tools as JSON" value={json} onChange={(e) => setJson(e.target.value)} />
            : <>
                {tools.map((t, i) => <ToolCard key={i} t={t} issues={problems(t, tools)} onChange={(p) => update(i, p)}
                  onRemove={() => setTools((ts) => ts.filter((_, j) => j !== i))} />)}
                {tools.length < 10 && <button type="button" className="ghost" onClick={() => setTools((ts) => [...ts,
                  { name: `tool_${ts.length + 1}`, description: "", method: "GET", url: "https://", params: [], headers: [] }])}>
                  <Plus size={15} />Add another API</button>}
              </>}
        </div>
      )}
    </>
  );
}

function ToolCard({ t, issues, onChange, onRemove }: { t: Draft; issues: string[]; onChange: (p: Partial<Draft>) => void; onRemove: () => void }) {
  const [args, setArgs] = useState<Record<string, string>>({});
  const [test, setTest] = useState<TestResult | null>(null);
  const [busy, setBusy] = useState(false);
  const setParam = (i: number, patch: Partial<Param>) => onChange({ params: t.params.map((p, j) => (j === i ? { ...p, ...patch } : p)) });
  const missing = placeholders(t.url).filter((p) => !t.params.some((x) => x.name === p));

  async function run() {
    setBusy(true); setTest(null);
    try {
      const r = await fetch("/api/tools/test", { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ tool: fromDraft(t), args }) });
      const data = await r.json().catch(() => ({}));
      setTest(r.ok ? data : { error: typeof data.detail === "string" ? data.detail
        : Array.isArray(data.detail) ? data.detail.map((e: { msg: string }) => e.msg).join("; ") : `request failed (${r.status})` });
    } catch { setTest({ error: "could not reach the server" }); } finally { setBusy(false); }
  }

  return (
    <div className="toolcard">
      <div className="row">
        <label>Name the agent sees<input value={t.name} onChange={(e) => onChange({ name: e.target.value })} placeholder="order_status" /></label>
        <label>Method<select value={t.method} onChange={(e) => onChange({ method: e.target.value as "GET" | "POST" })}>
          <option>GET</option><option>POST</option></select></label>
      </div>
      <label>When should the agent use it?<input value={t.description} onChange={(e) => onChange({ description: e.target.value })}
        placeholder="Look up an order's shipping status by order number" /></label>
      <label>URL<input className="mono" value={t.url} onChange={(e) => onChange({ url: e.target.value })} placeholder="https://api.example.com/orders/{order_id}" /></label>
      {missing.length > 0 && <button type="button" className="ghost" onClick={() => onChange({ params: [...t.params,
        ...missing.map((name) => ({ name, type: "string", description: "", required: true }))] })}>
        <Plus size={15} />Add parameter{missing.length > 1 ? "s" : ""} {missing.map((m) => `{${m}}`).join(", ")}</button>}

      <div className="sub">Parameters <span className="mut">the agent fills these in. Used in the URL where named; the rest go in the
        {t.method === "GET" ? " query string" : " JSON body"}.</span></div>
      {t.params.map((p, i) => (
        <div className="paramrow" key={i}>
          <input aria-label="parameter name" className="mono" value={p.name} onChange={(e) => setParam(i, { name: e.target.value })} placeholder="order_id" />
          <select aria-label="type" value={p.type} onChange={(e) => setParam(i, { type: e.target.value })}>{TYPES.map((x) => <option key={x}>{x}</option>)}</select>
          <input aria-label="parameter description" value={p.description} onChange={(e) => setParam(i, { description: e.target.value })} placeholder="what it means, e.g. the order number" />
          <label className="check"><input type="checkbox" checked={p.required} onChange={(e) => setParam(i, { required: e.target.checked })} />required</label>
          <button type="button" className="ghost icon" aria-label="remove parameter" onClick={() => onChange({ params: t.params.filter((_, j) => j !== i) })}><Trash2 size={15} /></button>
        </div>
      ))}
      {t.params.length < 12 && <button type="button" className="ghost" onClick={() => onChange({ params: [...t.params, { name: "", type: "string", description: "", required: true }] })}>
        <Plus size={15} />Add parameter</button>}

      <div className="sub">Headers <span className="mut">optional, sent with every call (for example a public API key). Stored with the agent.</span></div>
      {t.headers.map((h, i) => (
        <div className="paramrow headers" key={i}>
          <input aria-label="header name" className="mono" value={h.key} placeholder="X-Api-Key"
            onChange={(e) => onChange({ headers: t.headers.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)) })} />
          <input aria-label="header value" className="mono" value={h.value}
            onChange={(e) => onChange({ headers: t.headers.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)) })} />
          <button type="button" className="ghost icon" aria-label="remove header" onClick={() => onChange({ headers: t.headers.filter((_, j) => j !== i) })}><Trash2 size={15} /></button>
        </div>
      ))}
      <button type="button" className="ghost" onClick={() => onChange({ headers: [...t.headers, { key: "", value: "" }] })}><Plus size={15} />Add header</button>

      {issues.length > 0 && <ul className="bad issues">{issues.map((x) => <li key={x}>{x}</li>)}</ul>}

      <div className="testbox">
        <div className="sub">Try it <span className="mut">one real call, with the same safety checks the agent gets.</span></div>
        <div className="paramrow tryrow">
          {t.params.filter((p) => NAME.test(p.name)).map((p) => (
            <input key={p.name} aria-label={`value for ${p.name}`} placeholder={p.name} value={args[p.name] ?? ""}
              onChange={(e) => setArgs((a) => ({ ...a, [p.name]: e.target.value }))} />))}
          <button type="button" onClick={run} disabled={busy || issues.length > 0}><CirclePlay size={15} />{busy ? "Calling…" : "Test this call"}</button>
        </div>
        {test && ("error" in test ? <p className="bad">{test.error}</p> : (
          <div style={{ marginTop: 8 }}>
            <span className={`pill ${test.ok ? "good" : "warning"}`}>{test.ok ? "worked" : "did not work"}</span>
            {test.request && <code className="mut" style={{ marginLeft: 8, fontSize: 12 }}>{test.request.method} {test.request.url}</code>}
            <div className="box mono" style={{ marginTop: 6, maxHeight: 220, overflow: "auto", fontSize: 12 }}>{test.result}</div>
            <p className="mut" style={{ fontSize: 12, margin: "6px 0 0" }}>This is exactly what the agent would read.</p>
          </div>))}
      </div>
      <div style={{ display: "flex", justifyContent: "flex-end" }}>
        <button type="button" className="ghost" onClick={onRemove}><Trash2 size={15} />Remove this API</button>
      </div>
    </div>
  );
}
