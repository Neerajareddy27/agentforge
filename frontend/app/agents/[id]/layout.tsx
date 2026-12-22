import Link from "next/link";
import { notFound } from "next/navigation";
import { Bot } from "lucide-react";
import { api, ApiError, type Agent } from "@/lib/api";
import { PageHeader, Pill } from "@/components/ui";
import Tabs from "@/components/tabs";

export default async function AgentLayout({ children, params }: { children: React.ReactNode; params: Promise<{ id: string }> }) {
  const { id } = await params;
  const a = await api<Agent>(`/api/agents/${id}`).catch((e) => { if (e instanceof ApiError && e.status === 404) notFound(); throw e; });
  return (
    <>
      <PageHeader title={a.name} icon={<Bot size={20} />} crumbs={<><Link href="/">Agents</Link> / {a.name}</>}>
        {a.description}{a.description ? " · " : ""}<Pill tone="accent" icon={false}>{a.model}</Pill>{" "}
        <Pill icon={false}>{a.kind}</Pill>{" "}<Pill icon={false}>v{a.latest_version.number}</Pill>
      </PageHeader>
      <Tabs id={a.id} />
      {children}
    </>
  );
}
