import "./globals.css";
import Sidebar from "@/components/nav";
import { api, token, type User } from "@/lib/api";

export const metadata = { title: "AgentForge", description: "Build, test and ship AI agents: pick a stack, add documents and tools, test against cases." };

const THEME_INIT = `try{var q=new URLSearchParams(location.search).get("theme");var t=q||localStorage.getItem("agentforge-theme");if(t==="dark"||t==="light")document.documentElement.dataset.theme=t;}catch(e){}`;

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  let user: User | null = null;
  if (await token()) user = await api<User>("/api/auth/me").catch(() => null);
  return (
    <html lang="en" suppressHydrationWarning>
      <head><script dangerouslySetInnerHTML={{ __html: THEME_INIT }} /></head>
      <body>
        {user ? (
          <div className="app"><Sidebar email={user.email} /><main className="content">{children}</main></div>
        ) : (
          <main className="authshell">{children}</main>
        )}
      </body>
    </html>
  );
}
