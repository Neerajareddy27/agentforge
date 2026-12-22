import { redirect } from "next/navigation";
import { CircleCheck, KeyRound, Plus } from "lucide-react";
import { cookies } from "next/headers";
import { api, send } from "@/lib/api";
import { PageHeader } from "@/components/ui";

export const dynamic = "force-dynamic";
type Key = { id: number; name: string; prefix: string; created_at: string; last_used_at: string | null };

async function create(fd: FormData) {
  "use server";
  const r = await send<{ key: string }>("POST", "/api/auth/api-keys", { name: String(fd.get("name") ?? "").trim() || "key" });
  // shown exactly once: carried to the next render in a short-lived httpOnly cookie, never in the URL
  if (r.ok && r.data) (await cookies()).set("af_new_key", r.data.key, { httpOnly: true, sameSite: "strict", maxAge: 60, path: "/keys" });
  redirect("/keys");
}

async function revoke(fd: FormData) {
  "use server";
  await send("DELETE", `/api/auth/api-keys/${fd.get("id")}`);
  redirect("/keys");
}

async function dismiss() {
  "use server";
  (await cookies()).delete({ name: "af_new_key", path: "/keys" });
  redirect("/keys");
}

export default async function Keys() {
  const keys = await api<Key[]>("/api/auth/api-keys");
  const fresh = (await cookies()).get("af_new_key")?.value;
  return (
    <>
      <PageHeader title="API keys" icon={<KeyRound size={20} />}>
        Keys let your own programs chat with your agents (<code>Authorization: Bearer af_…</code>). They can chat but can&apos;t
        change agents or your account. Only a hash is stored, so a key is shown once.
      </PageHeader>
      {fresh && (
        <div className="notice"><CircleCheck size={20} /><div style={{ flex: 1 }}>
          <strong>Copy your new key now. It won&apos;t be shown again.</strong>
          <div className="secret" style={{ margin: "8px 0" }}>{fresh}</div>
          <form data-write action={dismiss}><button className="ghost" type="submit">I&apos;ve copied it</button></form>
        </div></div>
      )}
      <div className="card" style={{ marginBottom: 18 }}>
        <form data-write action={create} className="inline">
          <label>Name<input name="name" placeholder="my-backend" maxLength={100} /></label>
          <button type="submit"><Plus size={15} />Create key</button>
        </form>
      </div>
      <div className="tablewrap"><table>
        <thead><tr><th>Name</th><th>Key</th><th>Created</th><th>Last used</th><th></th></tr></thead>
        <tbody>
          {keys.map((k) => (
            <tr key={k.id}><td>{k.name}</td><td><code>{k.prefix}…</code></td><td className="mut">{new Date(k.created_at).toLocaleString()}</td>
              <td className="mut">{k.last_used_at ? new Date(k.last_used_at).toLocaleString() : "never"}</td>
              <td><form data-write action={revoke}><input type="hidden" name="id" value={k.id} /><button className="ghost" type="submit">Revoke</button></form></td></tr>
          ))}
          {!keys.length && <tr><td colSpan={5} className="mut">No keys yet.</td></tr>}
        </tbody>
      </table></div>
    </>
  );
}
