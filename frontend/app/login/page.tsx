import AuthForm from "@/components/authform";
import { API } from "@/lib/api";
import { demoLogin, login } from "@/lib/session";

export default async function Login({ searchParams }: { searchParams: Promise<{ err?: string }> }) {
  const meta = await fetch(`${API}/api/meta`, { cache: "no-store" }).then((r) => r.json()).catch(() => ({ demo: false }));
  return <AuthForm mode="login" action={login} err={(await searchParams).err}
    demo={meta.demo ? { action: demoLogin, chats: meta.session_chats } : undefined} />;
}
