import { redirect } from "next/navigation";
import { CircleX, LayoutTemplate, Sparkles } from "lucide-react";
import { api, send, type Agent, type Providers, type Template } from "@/lib/api";
import { specFromForm } from "@/lib/specform";
import { PageHeader } from "@/components/ui";
import SpecFields from "@/components/specfields";

async function create(formData: FormData) {
  "use server";
  const { spec, error } = specFromForm(formData);
  if (error) redirect(`/agents/new?err=${encodeURIComponent(error)}`);
  const r = await send<Agent>("POST", "/api/agents", {
    name: String(formData.get("name") ?? "").trim(), description: String(formData.get("description") ?? "").trim(), spec,
  });
  if (!r.ok || !r.data) redirect(`/agents/new?err=${encodeURIComponent(r.error)}`);
  redirect(spec!.knowledge.enabled ? `/agents/${r.data!.id}/knowledge?created=1` : `/agents/${r.data!.id}`);
}

async function fromTemplate(formData: FormData) {
  "use server";
  const id = String(formData.get("template_id"));
  const [provider, ...rest] = String(formData.get("model") ?? "").split("/");
  const settings: Record<string, string> = {};
  for (const [k, v] of formData.entries()) if (k.startsWith("setting:")) settings[k.slice(8)] = String(v);
  const r = await send<Agent>("POST", `/api/templates/${id}`, { provider, model: rest.join("/"), settings,
    name: String(formData.get("name") ?? "").trim() || null });
  if (!r.ok || !r.data) redirect(`/agents/new?err=${encodeURIComponent(r.error)}`);
  redirect(`/agents/${r.data!.id}/tests?ok=${encodeURIComponent("Created from the template, with its test cases approved. Run the tests to see how this model does.")}`);
}

export default async function NewAgent({ searchParams }: { searchParams: Promise<{ err?: string }> }) {
  const { err } = await searchParams;
  const [providers, tpls] = await Promise.all([api<Providers>("/api/providers"), api<Template[]>("/api/templates")]);
  const models = Object.entries(providers).flatMap(([p, v]) => v.models.map((m) => ({ value: `${p}/${m}`, label: `${v.label} · ${m}` })));
  return (
    <>
      <PageHeader title="New agent" icon={<Sparkles size={20} />}>
        Pick a model, describe the task, and choose what the agent can use. You can change everything later; each change
        is saved as a new version so test results always match the exact configuration.
      </PageHeader>
      {err && <div className="notice err"><CircleX size={20} /><div>{err}</div></div>}
      {tpls.length > 0 && models.length > 0 && (<>
        <h2 data-write><LayoutTemplate size={16} />Start from a template</h2>
        {tpls.map((t) => (
          <form data-write key={t.id} action={fromTemplate} className="card" style={{ marginBottom: 14 }}>
            <input type="hidden" name="template_id" value={t.id} />
            <div className="split" style={{ flexWrap: "wrap", gap: 8 }}>
              <div style={{ maxWidth: 760 }}><strong style={{ fontSize: 15 }}>{t.name}</strong>
                <p className="mut" style={{ fontSize: 13, margin: "4px 0 6px" }}>{t.description}</p>
                <div className="mut" style={{ fontSize: 12 }}>Tools: {t.tools.map((x) => <code key={x} style={{ marginRight: 6 }}>{x}</code>)}
                  · {t.n_cases} test cases ({t.scorer === "contains" ? "graded exactly" : "LLM judge"})
                  {t.source && <> · <a href={t.source} target="_blank" rel="noreferrer">source ↗</a></>}</div></div>
            </div>
            <div className="row" style={{ marginTop: 12, alignItems: "flex-end" }}>
              <label>Model<select name="model" defaultValue={models[0].value}>{models.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}</select></label>
              {t.settings.map((s) => (
                <label key={s.key} title={s.help}>{s.label}<input name={`setting:${s.key}`} defaultValue={s.default ?? ""} required />
                  {s.help && <span className="mut" style={{ fontSize: 11.5, fontWeight: 400 }}>{s.help}</span>}</label>))}
              <label>Name (optional)<input name="name" placeholder={t.agent.name} maxLength={120} /></label>
              <button type="submit"><LayoutTemplate size={15} />Create from template</button>
            </div>
          </form>))}
        <h2 data-write><Sparkles size={16} />Or build your own</h2>
      </>)}
      <form data-write action={create} className="wizard">
        <section className="card">
          <div className="row">
            <label>Name<input name="name" required maxLength={120} placeholder="Northwind support" /></label>
            <label>Short description<input name="description" maxLength={300} placeholder="Answers store policy questions" /></label>
          </div>
        </section>
        <SpecFields providers={providers} />
        <button type="submit">Create agent</button>
      </form>
    </>
  );
}
