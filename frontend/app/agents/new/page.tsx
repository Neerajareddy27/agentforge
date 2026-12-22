import { redirect } from "next/navigation";
import { CircleX, Sparkles } from "lucide-react";
import { api, send, type Agent, type Providers } from "@/lib/api";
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

export default async function NewAgent({ searchParams }: { searchParams: Promise<{ err?: string }> }) {
  const { err } = await searchParams;
  const providers = await api<Providers>("/api/providers");
  return (
    <>
      <PageHeader title="New agent" icon={<Sparkles size={20} />}>
        Pick a model, describe the task, and choose what the agent can use. You can change everything later; each change
        is saved as a new version so test results always match the exact configuration.
      </PageHeader>
      {err && <div className="notice err"><CircleX size={20} /><div>{err}</div></div>}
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
