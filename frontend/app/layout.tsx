import "./globals.css";
import Sidebar from "@/components/nav";
import { api, token, type User } from "@/lib/api";

export const metadata = { title: "AgentForge", description: "Build, test and ship AI agents: pick a stack, add documents and tools, test against cases." };

const THEME_INIT = `try{var q=new URLSearchParams(location.search).get("theme");var t=q||localStorage.getItem("agentforge-theme");if(t==="dark"||t==="light")document.documentElement.dataset.theme=t;}catch(e){}`;

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  let user: User | null = null;
  if (await token()) user = await api<User>("/api/auth/me").catch(() => null);
  const meta = await api<{ demo: boolean; session_chats: number | null }>("/api/meta").catch(() => ({ demo: false, session_chats: null }));
  return (
    <html lang="en" suppressHydrationWarning>
      <head><script dangerouslySetInnerHTML={{ __html: THEME_INIT }} /></head>
      <body data-readonly={meta.demo ? "" : undefined}>
        {user ? (
          <div className="app"><Sidebar email={user.email} /><main className="content">
            {meta.demo && <div className="demobar">Live demo, read-only: a real agent with its documents and test runs. Chat is
              limited to {meta.session_chats} messages. <a href="https://github.com/Neerajareddy27/agentforge" target="_blank" rel="noreferrer">Build your own →</a></div>}
            {children}</main></div>
        ) : (
          <main className="authshell">{children}</main>
        )}
      </body>
    </html>
  );
}
