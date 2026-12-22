"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Bot, KeyRound, LogOut, Moon, Plus, Sun, Workflow } from "lucide-react";
import { useEffect, useState } from "react";
import { logout } from "@/lib/session";

function ThemeToggle() {
  const [dark, setDark] = useState<boolean | null>(null);
  useEffect(() => {
    const t = document.documentElement.dataset.theme;
    setDark(t ? t === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches);
  }, []);
  const flip = () => {
    const next = dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("agentforge-theme", next);
    setDark(!dark);
  };
  return (
    <button className="iconbtn" type="button" onClick={flip} aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}>
      {dark ? <Sun size={16} /> : <Moon size={16} />}
    </button>
  );
}

export default function Sidebar({ email }: { email: string }) {
  const path = usePathname();
  const links = [
    { href: "/", label: "Agents", icon: Bot, active: path === "/" || (path.startsWith("/agents/") && !path.startsWith("/agents/new")) },
    { href: "/agents/new", label: "New agent", icon: Plus, active: path.startsWith("/agents/new") },
    { href: "/keys", label: "API keys", icon: KeyRound, active: path.startsWith("/keys") },
  ];
  return (
    <aside className="sidebar">
      <Link href="/" className="brand">
        <span className="logo"><Workflow size={17} /></span>
        <span>AgentForge<small>build &amp; test AI agents</small></span>
      </Link>
      <div className="navgroup">Workspace</div>
      {links.map(({ href, label, icon: Icon, active }) => (
        <Link key={href} href={href} className="navlink" aria-current={active ? "page" : undefined}
          data-write={href === "/" ? undefined : ""}><Icon size={16} />{label}</Link>
      ))}
      <div className="foot">
        <span title={email} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 110 }}>{email}</span>
        <span style={{ display: "flex", gap: 6 }}>
          <form action={logout}><button className="iconbtn" type="submit" aria-label="Sign out" title="Sign out"><LogOut size={15} /></button></form>
          <ThemeToggle />
        </span>
      </div>
    </aside>
  );
}
