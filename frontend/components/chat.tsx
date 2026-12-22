"use client";
import { useRef, useState } from "react";
import { FileText, Send, Wrench } from "lucide-react";

type Msg = { role: "user" | "assistant"; content: string; citations?: { document: string; idx: number }[];
  tools?: { name: string }[]; error?: boolean };

export default function Chat({ agentId, examples }: { agentId: number; examples: string[] }) {
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);

  async function ask(q: string) {
    if (!q.trim() || busy) return;
    const history = msgs.filter((m) => !m.error).map(({ role, content }) => ({ role, content }));
    setMsgs((m) => [...m, { role: "user", content: q }]);
    setText("");
    setBusy(true);
    try {
      const r = await fetch(`/api/chat/${agentId}`, { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ message: q, history }) });
      const data = await r.json();
      setMsgs((m) => [...m, r.ok
        ? { role: "assistant", content: data.answer || "(no answer)", citations: data.citations, tools: data.tool_calls }
        : { role: "assistant", content: `Error: ${typeof data.detail === "string" ? data.detail : r.statusText}`, error: true }]);
    } catch {
      setMsgs((m) => [...m, { role: "assistant", content: "Error: could not reach the server", error: true }]);
    } finally {
      setBusy(false);
      setTimeout(() => end.current?.scrollIntoView({ behavior: "smooth" }), 50);
    }
  }

  return (
    <div className="card chat">
      <div className="msgs" aria-live="polite">
        {msgs.length === 0 && (
          <div className="mut" style={{ margin: "auto", textAlign: "center" }}>
            Ask your agent something.
            {examples.length > 0 && <div style={{ display: "flex", gap: 8, flexWrap: "wrap", justifyContent: "center", marginTop: 12 }}>
              {examples.map((e) => <button key={e} className="ghost" type="button" onClick={() => ask(e)}>{e}</button>)}
            </div>}
          </div>
        )}
        {msgs.map((m, i) => (
          <div key={i} className={`msg ${m.role === "user" ? "user" : "agent"}`} style={m.error ? { borderColor: "var(--critical)" } : undefined}>
            {m.content}
            {(m.citations?.length || m.tools?.length) ? (
              <div className="src">
                {[...new Set(m.citations?.map((c) => c.document))].map((d) => <span key={d} className="pill accent"><FileText size={12} />{d}</span>)}
                {m.tools?.map((t, j) => <span key={j} className="pill"><Wrench size={12} />{t.name}</span>)}
              </div>
            ) : null}
          </div>
        ))}
        {busy && <div className="msg agent mut">Thinking…</div>}
        <div ref={end} />
      </div>
      <form className="composer" onSubmit={(e) => { e.preventDefault(); ask(text); }}>
        <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder="Type a question…" rows={2}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(text); } }} />
        <button type="submit" disabled={busy || !text.trim()}><Send size={16} />Send</button>
      </form>
    </div>
  );
}
