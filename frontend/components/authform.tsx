import Link from "next/link";
import { CircleX, Workflow } from "lucide-react";

export default function AuthForm({ mode, action, err, demo }: {
  mode: "login" | "signup"; action: (f: FormData) => Promise<void>; err?: string;
  demo?: { action: () => Promise<void>; chats: number | null };
}) {
  const signup = mode === "signup";
  return (
    <div className="authcard card">
      <div className="brand" style={{ padding: "0 0 14px" }}><span className="logo"><Workflow size={17} /></span>
        <span>AgentForge<small>build &amp; test AI agents</small></span></div>
      <h1 style={{ fontSize: 20, margin: "4px 0 4px" }}>{signup ? "Create your account" : "Sign in"}</h1>
      <p className="mut" style={{ margin: "0 0 16px" }}>{signup
        ? "Describe a task, pick a model, add documents and tools, and test your agent against real cases."
        : "Welcome back."}</p>
      {err && <div className="notice err"><CircleX size={18} /><div>{err}</div></div>}
      {demo && (
        <div style={{ marginBottom: 18 }}>
          <form action={demo.action}><button type="submit" style={{ width: "100%", justifyContent: "center" }}>Try the live demo</button></form>
          <p className="mut" style={{ fontSize: 12.5, margin: "8px 0 0" }}>A read-only workspace with a real agent, its documents and its test
            runs. You can chat with it{demo.chats ? ` (${demo.chats} messages)` : ""}; building your own needs a self-hosted copy.</p>
        </div>
      )}
      {!demo && <form action={action} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        {signup && <label>Name<input name="name" autoComplete="name" /></label>}
        <label>Email<input name="email" type="email" required autoComplete="email" /></label>
        <label>Password<input name="password" type="password" required minLength={signup ? 8 : 1}
          autoComplete={signup ? "new-password" : "current-password"} /></label>
        {signup && <span className="mut" style={{ fontSize: 12 }}>At least 8 characters.</span>}
        <button type="submit" style={{ justifyContent: "center", marginTop: 4 }}>{signup ? "Create account" : "Sign in"}</button>
      </form>}
      {!demo && <p className="mut" style={{ marginTop: 16, fontSize: 13 }}>{signup
        ? <>Already have an account? <Link href="/login">Sign in</Link></>
        : <>New here? <Link href="/signup">Create an account</Link></>}</p>}
      {demo && <p className="mut" style={{ fontSize: 12.5 }}>Source and setup: <a href="https://github.com/Neerajareddy27/agentforge">github.com/Neerajareddy27/agentforge</a></p>}
    </div>
  );
}
