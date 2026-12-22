import AuthForm from "@/components/authform";
import { signup } from "@/lib/session";

export default async function Signup({ searchParams }: { searchParams: Promise<{ err?: string }> }) {
  return <AuthForm mode="signup" action={signup} err={(await searchParams).err} />;
}
