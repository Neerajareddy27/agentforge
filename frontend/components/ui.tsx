import type { ReactNode } from "react";
import { CircleCheck, CircleSlash, CircleX, Info, TriangleAlert } from "lucide-react";

export function PageHeader({ title, icon, crumbs, children, actions }: {
  title: ReactNode; icon?: ReactNode; crumbs?: ReactNode; children?: ReactNode; actions?: ReactNode;
}) {
  return (
    <div className="pagehead">
      <div>
        {crumbs && <div className="crumbs">{crumbs}</div>}
        <h1>{icon}{title}</h1>
        {children && <p>{children}</p>}
      </div>
      {actions && <div>{actions}</div>}
    </div>
  );
}

type Tone = "good" | "warning" | "critical" | "accent" | "neutral";
const ICONS = { good: CircleCheck, warning: TriangleAlert, critical: CircleX, accent: Info, neutral: CircleSlash };

/** Status is never color alone: every pill carries an icon and a word. */
export function Pill({ tone = "neutral", children, icon = true }: { tone?: Tone; children: ReactNode; icon?: boolean }) {
  const Icon = ICONS[tone];
  return <span className={`pill ${tone}`}>{icon && <Icon size={13} strokeWidth={2.4} />}{children}</span>;
}

export const statusTone = (s: string): Tone =>
  s === "passed" || s === "pass" || s === "better" ? "good"
    : s === "failed" || s === "fail" || s === "worse" ? "critical"
      : s === "flaky" ? "warning" : "neutral";

export function Empty({ icon, title, children }: { icon?: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="card empty">
      {icon}
      <div style={{ fontWeight: 600, color: "var(--ink)" }}>{title}</div>
      {children && <div style={{ marginTop: 6 }}>{children}</div>}
    </div>
  );
}

export function Stat({ label, value, sub, icon, tone }: {
  label: string; value: ReactNode; sub?: ReactNode; icon?: ReactNode; tone?: "ok" | "bad" | "warn";
}) {
  return (
    <div className="card">
      <small>{icon}{label}</small>
      <strong className={tone}>{value}</strong>
      {sub && <div className="sub">{sub}</div>}
    </div>
  );
}
