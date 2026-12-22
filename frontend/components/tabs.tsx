"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { BookOpen, FlaskConical, MessageSquare, Settings } from "lucide-react";

export default function Tabs({ id }: { id: number }) {
  const path = usePathname();
  const base = `/agents/${id}`;
  const tabs = [
    { href: base, label: "Chat", icon: MessageSquare, on: path === base },
    { href: `${base}/knowledge`, label: "Knowledge", icon: BookOpen, on: path.startsWith(`${base}/knowledge`) },
    { href: `${base}/tests`, label: "Tests", icon: FlaskConical, on: path.startsWith(`${base}/tests`) || path.startsWith(`${base}/evals`) },
    { href: `${base}/settings`, label: "Settings & export", icon: Settings, on: path.startsWith(`${base}/settings`) },
  ];
  return (
    <nav className="tabs">
      {tabs.map(({ href, label, icon: Icon, on }) => (
        <Link key={href} href={href} aria-current={on ? "page" : undefined}><Icon size={15} />{label}</Link>
      ))}
    </nav>
  );
}
