import AuthForm from "@/components/authform";
import { redirect } from "next/navigation";
import { API } from "@/lib/api";
import { signup } from "@/lib/session";

export default async function Signup({ searchParams }: { searchParams: Promise<{ err?: string }> }) {
  const meta = await fetch(`${API}/api/meta`, { cache: "no-store" }).then((r) => r.json()).catch(() => ({ demo: false }));
  if (meta.demo) redirect("/login");
  return <AuthForm mode="signup" action={signup} err={(await searchParams).err} />;
}
