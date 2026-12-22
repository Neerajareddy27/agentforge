import AuthForm from "@/components/authform";
import { login } from "@/lib/session";

export default async function Login({ searchParams }: { searchParams: Promise<{ err?: string }> }) {
  return <AuthForm mode="login" action={login} err={(await searchParams).err} />;
}
